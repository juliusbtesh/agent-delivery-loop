"""Opt-in synthetic-only, host-observed check cache. Never grants audit credit."""
import argparse
from contextlib import contextmanager
import ctypes
import errno
from functools import lru_cache
import hashlib
import hmac
import json
import os
from pathlib import Path
import platform
import re
import secrets
import stat
import subprocess
import sys
import time
from types import ModuleType

# The fixed host modules are intentionally not ordinary imports. -B only
# disables bytecode writes; it does not prevent loading unchecked stale .pyc.
# Compile the exact bytes measured here, bypassing both sys.modules and pyc.
HOST_SOURCE_MAX = 64 * 1024 * 1024
HOST_SOURCE = {}


def host_source(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > HOST_SOURCE_MAX:
        raise ValueError("unknown or oversized host module source")
    data = path.read_bytes()
    if len(data) > HOST_SOURCE_MAX:
        raise ValueError("oversized host module source")
    return data


def load_host_module(name):
    path = Path(__file__).resolve().with_name(name + ".py")
    data = host_source(path)
    module = ModuleType("_adl_reuse_" + name)
    module.__file__ = str(path)
    exec(compile(data, str(path), "exec", dont_inherit=True), module.__dict__)
    HOST_SOURCE[name] = (path, hashlib.sha256(data).hexdigest())
    return module


try:
    quality = load_host_module("quality")
    scheduler_oracle = load_host_module("scheduler_oracle")
except (OSError, ValueError, SyntaxError, ImportError, RuntimeError) as exc:
    if __name__ != "__main__":
        raise
    print(json.dumps({"status": "fresh_check_required", "reason": "unverified host module source",
                      "executed": False, "audit_credit": False}, sort_keys=True))
    raise SystemExit(2) from exc

MARKER = "ADL_REUSE_SYNTHETIC"
MARKER_BYTES = b"ADL deterministic synthetic evidence reuse v1\n"
MANIFEST = "ADL_REUSE_MANIFEST.json"
POLICY = quality.POLICY
SCHEMA = 1
OPERATION = "json_scalar_equals"
SCHEDULER_OPERATION = "scheduler_oracle_v1"
OPERATIONS = {OPERATION, SCHEDULER_OPERATION}
ROLES = {"source", "test", "fixture", "lock", "config", "inert"}
REQUIRED_ROLES = ROLES - {"inert"}
CONTROL = {MARKER, MANIFEST, POLICY}
MAX_TREE = 256
MAX_BLOB = 1024 * 1024
MAX_RECORD = 65536
# No PATH lookup, Apple shim, xcrun, DEVELOPER_DIR, user-selected or app-bundle fallback.
GIT_BACKENDS = {"Darwin": Path("/Library/Developer/CommandLineTools/usr/bin/git"),
                "Linux": Path("/usr/bin/git")}
MAX_GIT_BINARY = 64 * MAX_BLOB
MACHO = {b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
         b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"}
OID = re.compile(r"[0-9a-f]{40}\Z")
GIT_ENV = {
    "PATH": "/usr/bin:/bin",
    "LANG": "C",
    "LC_ALL": "C",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
}


class Miss(quality.Invalid):
    """Invalid or unknown input. A cache miss requires a new check."""


def need(condition, reason):
    if not condition:
        raise Miss(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canon(value):
    return quality.canonical(value)


def exact(value, keys, name):
    need(type(value) is dict and set(value) == set(keys), f"invalid {name} fields")


def strict_json(data):
    need(type(data) is bytes and 0 < len(data) <= MAX_RECORD, "invalid JSON size")
    try:
        return quality.parse(data)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Miss("invalid JSON input") from exc


def digest_valid(value):
    return type(value) is str and quality.DIGEST.fullmatch(value) is not None


def oid_valid(value):
    return type(value) is str and OID.fullmatch(value) is not None


def root_path(value, name):
    path = Path(value)
    need(path.is_absolute() and path.resolve() == path and path.is_dir(), f"{name} must be an absolute, real directory")
    return path


def backend_path(system):
    need(system in GIT_BACKENDS, "no trusted direct Git backend for this OS")
    return GIT_BACKENDS[system]


def metadata(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            info.st_mode, info.st_uid, info.st_gid, info.st_nlink]


def os_owned(info):
    return info.st_uid == 0 and not info.st_mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX)


class DarwinAttrList(ctypes.Structure):
    # Native sys/attr.h ABI: 2 uint16 fields + 5 uint32 bitmap fields.
    _fields_ = [("bitmapcount", ctypes.c_uint16), ("reserved", ctypes.c_uint16),
                ("commonattr", ctypes.c_uint32), ("volattr", ctypes.c_uint32),
                ("dirattr", ctypes.c_uint32), ("fileattr", ctypes.c_uint32),
                ("forkattr", ctypes.c_uint32)]


@lru_cache(maxsize=1)
def darwin_acl_api():
    """Use only the absolute OS libc, never a PATH utility or library search."""
    try:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        lib.fgetattrlist.argtypes = [ctypes.c_int, ctypes.POINTER(DarwinAttrList), ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.c_ulong]
        lib.fgetattrlist.restype = ctypes.c_int
        lib.acl_get_fd_np.argtypes = [ctypes.c_int, ctypes.c_int]
        lib.acl_get_fd_np.restype = ctypes.c_void_p
        lib.acl_free.argtypes = [ctypes.c_void_p]
        lib.acl_free.restype = ctypes.c_int
    except (OSError, AttributeError, TypeError) as exc:
        raise Miss("Darwin descriptor ACL inspection unavailable") from exc
    return lib


def darwin_no_acl(fd):
    """Reject any extended ACL or unknown state on a live, linked descriptor.

    Darwin SDK sys/attr.h/getattrlist(2): only a valid, supported volume
    extended-security capability makes an absent ACL distinguishable from an
    unavailable ACL facility. sys/acl.h/acl_get_fd_np(3): retrieve the actual
    extended ACL from this open descriptor; no names or subprocesses.
    """
    need(not any(k.startswith("DYLD_") for k in os.environ), "ambient dynamic-loader overrides make ACL inspection unknown")
    before = os.fstat(fd)
    need(before.st_nlink > 0, "unlinked descriptor has unknown ACL")
    lib = darwin_acl_api()
    # ATTR_BIT_MAP_COUNT=5; ATTR_VOL_INFO|ATTR_VOL_CAPABILITIES=0x80020000.
    # u32 length + vol_capabilities_attr_t (4 capability and 4 validity masks).
    attrs = DarwinAttrList(5, 0, 0, 0x80020000, 0, 0, 0)
    caps = (ctypes.c_uint32 * 9)()
    need(ctypes.sizeof(attrs) == 24 and ctypes.sizeof(caps) == 36, "unknown Darwin ACL ABI")
    ctypes.set_errno(0)
    rc = lib.fgetattrlist(fd, ctypes.byref(attrs), caps, ctypes.sizeof(caps), 0x00000004)
    # FSOPT_REPORT_FULLSIZE; interfaces index=1; VOL_CAP_INT_EXTENDED_SECURITY=0x400.
    need(rc == 0 and ctypes.get_errno() == 0 and caps[0] == ctypes.sizeof(caps) and
         bool(caps[2] & 0x400) and bool(caps[6] & 0x400), "Darwin ACL capability unavailable or unknown")
    ctypes.set_errno(0)
    acl = lib.acl_get_fd_np(fd, 0x00000100)  # ACL_TYPE_EXTENDED
    error = ctypes.get_errno()
    if acl:
        # Any returned ACL, even a representable empty ACL, is conservatively not trusted.
        ctypes.set_errno(0)
        need(lib.acl_free(acl) == 0 and ctypes.get_errno() == 0, "Darwin ACL release failed")
        raise Miss("extended ACL present on trusted Git backend path")
    # Darwin returns ENOENT for no extended ACL on a valid open descriptor.
    # Only admit that exact result after proven volume support and same linked inode.
    need(error == errno.ENOENT and metadata(os.fstat(fd)) == metadata(before),
         "Darwin extended ACL absence not established")


@contextmanager
def trusted_backend_fd(path, system):
    """Only the fixed canonical OS path; no symlinks or non-root writable ancestors."""
    need(path.is_absolute() and ".." not in path.parts and os.name == "posix" and
         hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW"), "unsupported Git executable trust boundary")
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", dir_flags)
    try:
        need(os_owned(os.fstat(fd)), "untrusted Git executable parent")
        if system == "Darwin": darwin_no_acl(fd)
        for component in path.parts[1:-1]:
            child = os.open(component, dir_flags, dir_fd=fd)
            os.close(fd)
            fd = child
            need(os_owned(os.fstat(fd)) and stat.S_ISDIR(os.fstat(fd).st_mode), "untrusted Git executable parent")
            if system == "Darwin": darwin_no_acl(fd)
        executable = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            info = os.fstat(executable)
            need(stat.S_ISREG(info.st_mode) and os_owned(info) and bool(info.st_mode & stat.S_IXUSR)
                 and info.st_nlink == 1 and 4 <= info.st_size <= MAX_GIT_BINARY, "untrusted or oversized Git executable")
            if system == "Darwin": darwin_no_acl(executable)
            yield executable, info
        finally:
            os.close(executable)
    finally:
        os.close(fd)


def verify_backend(backend):
    path = Path(backend["path"])
    need(path == backend_path(backend["system"]), "foreign Git backend path")
    try:
        with trusted_backend_fd(path, backend["system"]) as (_, info):
            need(metadata(info) == backend["identity"], "Git backend changed during operation")
    except OSError as exc:
        raise Miss("missing or unsafe direct Git backend") from exc


def run_git_backend(backend, args, cwd=None):
    verify_backend(backend)
    # Fixed absolute executable and fixed environment; no ambient tool lookup.
    try:
        result = subprocess.run([backend["path"], *args], cwd=cwd, env=dict(GIT_ENV), stdin=subprocess.DEVNULL,
                                capture_output=True, check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Miss("Git read failed or timed out") from exc
    verify_backend(backend)
    need(result.returncode == 0 and len(result.stdout) <= 4 * MAX_BLOB, "Git read failed or too large")
    return result.stdout


def resolve_backend():
    system = platform.system()
    path = backend_path(system)
    try:
        with trusted_backend_fd(path, system) as (fd, before):
            identity = metadata(before)
            h = hashlib.sha256()
            prefix = os.read(fd, 4)
            need(prefix in MACHO if system == "Darwin" else prefix == b"\x7fELF", "expected direct native Git executable, not script or shim")
            h.update(prefix); count = len(prefix)
            while True:
                block = os.read(fd, 65536)
                if not block: break
                count += len(block)
                need(count <= MAX_GIT_BINARY, "Git executable exceeded bound")
                h.update(block)
            need(count == before.st_size and metadata(os.fstat(fd)) == identity, "Git executable changed during provenance measurement")
    except OSError as exc:
        raise Miss("missing or unsafe direct Git backend; no shim or ambient fallback") from exc
    backend = {"system": system, "path": str(path), "identity": identity, "sha256": h.hexdigest(),
               "access_policy": "darwin-no-extended-acl-v1" if system == "Darwin" else "linux-root-mode-posix-mask-v1"}
    version = run_git_backend(backend, ["--version"])
    need(0 < len(version) <= 256 and re.fullmatch(rb"git version [ -~]+\n?", version), "unrecognized direct Git version")
    backend["version"] = version.decode("ascii").strip()
    return backend


def git(backend, repo, *args):
    command = ["--no-optional-locks", "-c", "core.fsmonitor=false",
               "-c", "core.hooksPath=/dev/null", "-c", "core.pager=cat", "-C", str(repo), *args]
    return run_git_backend(backend, command, cwd=repo)


def blob(backend, repo, object_id):
    need(oid_valid(object_id), "unknown Git blob ID")
    size = git(backend, repo, "cat-file", "-s", object_id)
    need(size.strip().isdigit() and int(size) <= MAX_BLOB, "oversized blob")
    data = git(backend, repo, "cat-file", "blob", object_id)
    need(len(data) == int(size), "Git blob size changed")
    return data


def tree(backend, repo, commit):
    need(oid_valid(commit), "full SHA-1 commit required")
    need(git(backend, repo, "cat-file", "-t", commit).strip() == b"commit", "not an exact commit")
    raw = git(backend, repo, "ls-tree", "-r", "-z", "--full-tree", commit)
    rows = raw.split(b"\0")
    need(rows[-1] == b"" and 1 <= len(rows) - 1 <= MAX_TREE, "unknown or oversized tree")
    result = {}
    for row in rows[:-1]:
        try:
            header, path = row.split(b"\t", 1)
            mode, kind, object_id = header.decode("ascii").split()
            path = path.decode("utf-8")
        except (ValueError, UnicodeError) as exc:
            raise Miss("unrecognized tree entry") from exc
        need(quality.path_valid(path) and path not in result and
             not any(p.casefold() == ".git" for p in path.split("/")), "unsafe or duplicate tree path")
        need(mode == "100644" and kind == "blob" and oid_valid(object_id),
             "symlink, executable, changed mode or submodule in tree")
        result[path] = (mode, object_id)
    need(len({p.casefold() for p in result}) == len(result), "case-folding collision in tree")
    return result


def scalar(value):
    return value is None or type(value) is bool or type(value) is int and abs(value) <= 10**12 or (
        type(value) is str and len(value) <= 256)


def safe_inert(path):
    return (path.startswith("docs/") and path.lower().endswith((".md", ".txt", ".rst"))
            and quality.R3_NAMES.search(path) is None and quality.R2_NAMES.search(path) is None)


def manifest_from(data, tree_paths):
    m = strict_json(data)
    exact(m, ("version", "files", "checks"), "influence manifest")
    need(type(m["version"]) is int and m["version"] == SCHEMA, "unknown manifest version")
    files = m["files"]
    need(type(files) is dict and set(files) | CONTROL == set(tree_paths)
         and not set(files) & CONTROL, "influence manifest does not cover exactly every tree path")
    need(all(quality.path_valid(p) and type(role) is str and role in ROLES
             for p, role in files.items()), "unknown influence role")
    need(REQUIRED_ROLES <= set(files.values()), "missing source, test, fixture, lock or config provenance")
    need(all(safe_inert(p) for p, role in files.items() if role == "inert"),
         "only safe docs can be explicitly inert")
    checks = m["checks"]
    need(type(checks) is list and 1 <= len(checks) <= 32, "invalid check list")
    names = set()
    for check in checks:
        exact(check, ("id", "operation", "risk", "test", "inputs"), "check")
        name = check["id"]
        need(quality.identifier(name) and name not in names, "unknown or duplicate check ID")
        names.add(name)
        need(type(check["operation"]) is str and check["operation"] in OPERATIONS, "unknown or unallowlisted operation")
        need(check["risk"] in ("R0", "R1"), "unknown or elevated check risk")
        test = check["test"]
        need(type(test) is str and files.get(test) == "test" and test.endswith(".json"), "missing explicit JSON test definition")
        args = check["inputs"]
        need(type(args) is list and all(type(p) is str for p in args) and
             len(args) == len(set(args)) and set(args) == {p for p, role in files.items() if role != "inert"},
             "check omits explicit influence files")
    return m


def environment(backend):
    """Conservative runtime identity: no ambient env values captured or needed."""
    runtime = {"python": sys.version, "implementation": platform.python_implementation(),
               "system": platform.system(), "release": platform.release(), "arch": platform.machine(),
               "fixed_git_environment": GIT_ENV, "git_backend": backend, "isolated": bool(sys.flags.isolated)}
    path = Path(sys.executable).resolve()
    need(path.is_file(), "unknown interpreter")
    try:
        binaries = {}
        paths = {"python": path, "reuse": Path(__file__).resolve()}
        for name, (source, loaded_digest) in HOST_SOURCE.items():
            need(sha(host_source(source)) == loaded_digest, "host module source changed after load")
            binaries[name] = loaded_digest
            paths[name] = source
        # The interpreter and standard library are trusted host components.
        # Their installed-file hashes conservatively identify the environment;
        # they are not a claim of runtime bytecode attestation.
        for name, module in sorted(sys.modules.items()):
            file = getattr(module, "__file__", None)
            if isinstance(file, str):
                q = Path(file).resolve()
                need(q.is_file(), "unknown module source")
                if q not in paths.values():
                    paths["module:" + name] = q
        for name, q in paths.items():
            if name in HOST_SOURCE:
                continue  # already bound to the bytes actually compiled above
            need(q.is_file() and q.stat().st_size <= 64 * MAX_BLOB, "unknown or oversized toolchain input")
            binaries[name] = sha(q.read_bytes())
    except OSError as exc:
        raise Miss("unverified toolchain input") from exc
    return sha(canon(dict(runtime, toolchain=binaries)))


def snapshot(backend, repo, commit, check_id):
    entries = tree(backend, repo, commit)
    need(CONTROL <= set(entries), "synthetic marker, policy or influence manifest missing")
    read = lambda path: blob(backend, repo, entries[path][1])
    need(read(MARKER) == MARKER_BYTES, "not an explicitly marked synthetic evidence fixture")
    policy_raw = read(POLICY)
    policy = quality.policy_from(policy_raw)
    m_raw = read(MANIFEST)
    manifest = manifest_from(m_raw, entries)
    matches = [c for c in manifest["checks"] if c["id"] == check_id]
    need(len(matches) == 1, "unknown check ID")
    check = matches[0]
    test = strict_json(read(check["test"]))
    operation = check["operation"]
    if operation == SCHEDULER_OPERATION:
        exact(test, ("target", "suite"), "fixed scheduler oracle definition")
        need(test["suite"] == scheduler_oracle.SUITE, "unknown scheduler oracle suite")
    else:
        exact(test, ("target", "key", "equals"), "fixed check definition")
    target = test["target"]
    need(type(target) is str and manifest["files"].get(target) in {"source", "fixture"}
         and target.endswith(".json") and target in check["inputs"], "invalid deterministic target")
    if operation == SCHEDULER_OPERATION:
        need(manifest["files"].get(target) == "fixture", "oracle target must be an explicit fixture")
    else:
        need(quality.identifier(test["key"]) and scalar(test["equals"]), "invalid expected scalar")
    # Existing path floors also constrain the check's target role; the manifest
    # may not mislabel a security/contract/unknown target as a low-risk check.
    all_cases = [{"kind": kind} for kind in quality.FLOORS[-1]]
    target_risk, _ = quality.risk_for(policy, {"risk": check["risk"], "cases": all_cases}, {},
                                      {target: entries[target]})
    need(target_risk == quality.tier(check["risk"]) and target_risk <= 1,
         "target path requires elevated or higher declared risk")
    data = strict_json(read(target))
    if operation == SCHEDULER_OPERATION:
        need(scheduler_oracle.valid_fixture(data), "unknown or changed fixed scheduler fixture")
        actual = None
    else:
        need(type(data) is dict and test["key"] in data and scalar(data[test["key"]]), "unknown target scalar")
        actual = data[test["key"]]
    # Every source, test, fixture, lock, config, plus all control inputs.
    influences = sorted(CONTROL | set(check["inputs"]))
    fingerprints = {path: sha(read(path)) for path in influences}
    toolchain = environment(backend)
    key = sha(canon({"schema": SCHEMA, "operation": operation, "check": check["id"],
                     "inputs": fingerprints, "environment": toolchain}))
    return {"tree": entries, "policy": policy, "manifest": manifest, "fingerprint": key,
            "check_risk": check["risk"],
            "inputs": fingerprints, "test": test, "actual": actual, "operation": operation,
            "toolchain": toolchain}


def bounded_regular(path, max_bytes):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(f.fileno())
            need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                 info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600
                 and 0 < info.st_size <= max_bytes, "unsafe trusted-cache file")
            data = f.read(max_bytes + 1)
            need(len(data) == info.st_size, "cache file changed while reading")
            return data
    except OSError as exc:
        raise Miss("missing or inaccessible trusted-cache file") from exc


def trusted_cache(path, repo):
    cache = root_path(path, "trusted cache")
    need(cache != repo and repo not in cache.parents and cache not in repo.parents,
         "cache must be outside the repository and not its parent")
    info = cache.stat()
    need(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
         "trusted cache must be owner-only (0700)")
    return cache


def atomic_new(path, data):
    # Never overwrite a record or follow a pre-existing link.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except OSError as exc:
        raise Miss("could not create new trusted-cache file") from exc


def repository_id(backend, repo):
    metadata = repo / ".git"
    need(metadata.is_dir() and metadata.resolve() == metadata, "fixture must own an unlinked Git directory")
    need(git(backend, repo, "rev-parse", "--show-toplevel").rstrip(b"\n") == os.fsencode(repo),
         "not the exact synthetic repository root")
    info = metadata.stat()
    return sha(canon([str(repo), info.st_dev, info.st_ino]))


def cache_key(cache, create=False):
    path = cache / "key"
    if create and not path.exists():
        atomic_new(path, secrets.token_bytes(32))
    key = bounded_regular(path, 32)
    need(len(key) == 32, "invalid cache key")
    return key


def signed_record(payload, key):
    return {"payload": payload, "hmac_sha256": hmac.new(key, canon(payload), hashlib.sha256).hexdigest()}


def record(repo, cache, commit, check_id):
    need(quality.identifier(check_id), "invalid check ID")
    repo = root_path(repo, "synthetic repository")
    cache = trusted_cache(cache, repo)
    backend = resolve_backend()
    snap = snapshot(backend, repo, commit, check_id)
    # The host runs the fixed assertion itself. No provider, arbitrary shell,
    # executable project check, network, or dynamic project imports.
    execution = None
    started = time.perf_counter()
    if snap["operation"] == SCHEDULER_OPERATION:
        execution = scheduler_oracle.observe(quality.select_ready, quality.Invalid)
        passed = execution["passed"] is True
    else:
        passed = canon(snap["actual"]) == canon(snap["test"]["equals"])
    check_seconds = time.perf_counter() - started
    if snap["operation"] == SCHEDULER_OPERATION:
        verify_backend(backend)
        need(environment(backend) == snap["toolchain"], "oracle toolchain changed during observation")
    if not passed:
        return {"status": "observed_failure", "executed": True, "check": check_id,
                "execution": execution, "check_seconds": check_seconds, "audit_credit": False,
                "action": "correct candidate or acceptance expectation; no cache credit"}
    payload = {"version": SCHEMA, "operation": snap["operation"], "commit": commit, "check": check_id,
               "repository": repository_id(backend, repo), "risk": snap["check_risk"],
               "fingerprint": snap["fingerprint"], "inputs": snap["inputs"],
               "status": "machine_observed_pass", "executed": True}
    if execution is not None:
        payload["execution"] = execution
    identity = sha(canon(payload))
    key = cache_key(cache, create=True)
    path = cache / (identity + ".json")
    body = canon(signed_record(payload, key))
    if path.exists():
        need(bounded_regular(path, MAX_RECORD) == body, "conflicting record at immutable cache identity")
    else:
        atomic_new(path, body)
    return {"status": "machine_observed_pass", "executed": True, "record": identity,
            "candidate": commit, "check": check_id, "fingerprint": snap["fingerprint"],
            "audit_credit": False, "git_backend": backend, "execution": execution,
            "check_seconds": check_seconds}


def probe(repo, cache, identity, commit, check_id, *, current_risk, auditor_veto=False):
    need(quality.identifier(check_id) and digest_valid(identity), "invalid requested record or check")
    need(current_risk in ("R0", "R1"), "unknown or elevated risk requires fresh independent checks")
    need(auditor_veto is False, "independent auditor veto requires fresh checks")
    repo = root_path(repo, "synthetic repository")
    cache = trusted_cache(cache, repo)
    backend = resolve_backend()
    row = strict_json(bounded_regular(cache / (identity + ".json"), MAX_RECORD))
    exact(row, ("payload", "hmac_sha256"), "record envelope")
    payload = row["payload"]
    fields = ("version", "operation", "commit", "check", "repository", "risk", "fingerprint", "inputs",
              "status", "executed")
    need(type(payload) is dict, "invalid record payload")
    operation = payload.get("operation")
    need(type(operation) is str and operation in OPERATIONS, "unknown record operation")
    exact(payload, fields + (("execution",) if operation == SCHEDULER_OPERATION else ()), "record payload")
    need(digest_valid(row["hmac_sha256"]) and
         hmac.compare_digest(row["hmac_sha256"], signed_record(payload, cache_key(cache))["hmac_sha256"])
         and sha(canon(payload)) == identity, "record signature or identity mismatch")
    need(type(payload["version"]) is int and payload["version"] == SCHEMA and
         payload["check"] == check_id and
         payload["status"] == "machine_observed_pass" and payload["executed"] is True
         and oid_valid(payload["commit"]) and digest_valid(payload["fingerprint"])
         and payload["repository"] == repository_id(backend, repo) and payload["risk"] in ("R0", "R1"),
         "invalid observed-record identity or result")
    if operation == SCHEDULER_OPERATION:
        e = payload["execution"]
        exact(e, ("passed", "suite", "graphs", "controls", "valid", "invalid", "outcome_sha256"),
              "scheduler oracle execution")
        need(e["passed"] is True and e["suite"] == scheduler_oracle.SUITE and
             all(type(e[k]) is int for k in ("graphs", "controls", "valid", "invalid")) and
             e["graphs"] == scheduler_oracle.MODEL_COUNT and e["controls"] == scheduler_oracle.CONTROL_COUNT and
             e["valid"] > 0 and e["invalid"] > 0 and e["valid"] + e["invalid"] == e["graphs"] + e["controls"] and
             digest_valid(e["outcome_sha256"]), "incomplete scheduler oracle execution")
    current = snapshot(backend, repo, commit, check_id)
    origin = snapshot(backend, repo, payload["commit"], check_id)
    need(operation == current["operation"] == origin["operation"], "check operation changed")
    need(payload["risk"] == origin["check_risk"] == current["check_risk"] and
         quality.tier(current_risk) >= quality.tier(current["check_risk"]), "check risk changed or downgraded")
    need(set(current["tree"]) == set(origin["tree"]), "added, deleted or renamed path requires fresh check")
    # A candidate must descend from the observed committed tree. No mixing
    # unrelated history, repositories or branch-ownership assumptions.
    need(git(backend, repo, "merge-base", "--is-ancestor", payload["commit"], commit) == b"",
         "record origin is not a candidate ancestor")
    all_cases = [{"kind": kind} for kind in quality.FLOORS[-1]]
    computed, changed = quality.risk_for(origin["policy"], {"risk": current_risk, "cases": all_cases},
                                         origin["tree"], current["tree"])
    need(computed <= 1, "actual changed paths elevate risk and invalidate reuse")
    need(all(current["manifest"]["files"].get(p) == "inert" and
             origin["manifest"]["files"].get(p) == "inert" for p in changed),
         "changed path lies in check influence or control set")
    need(origin["inputs"] == current["inputs"] == payload["inputs"] and
         origin["fingerprint"] == current["fingerprint"] == payload["fingerprint"],
         "provenance fingerprint changed or is unknown")
    verify_backend(backend)
    return {"status": "reuse_eligible", "executed": False, "record": identity,
            "observed_on": payload["commit"], "candidate": commit, "check": check_id,
            "unchanged_influence": len(current["inputs"]), "changed_inert": changed,
            "fingerprint": current["fingerprint"], "audit_credit": False, "git_backend": backend,
            "execution": payload.get("execution"), "action": "auditor decides; never substitute for required independent receipt or release gate"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for operation in ("record", "probe"):
        p = commands.add_parser(operation)
        p.add_argument("--repo", required=True)
        p.add_argument("--cache", required=True)
        p.add_argument("--candidate", required=True)
        p.add_argument("--check", required=True)
        if operation == "probe":
            p.add_argument("--record", required=True)
            p.add_argument("--risk", required=True, choices=quality.TIERS)
            p.add_argument("--auditor-veto", action="store_true")
    args = parser.parse_args(argv)
    try:
        need(sys.flags.isolated, "use python3 -I -B for the isolated host check")
        if args.command == "record":
            result = record(args.repo, args.cache, args.candidate, args.check)
        else:
            result = probe(args.repo, args.cache, args.record, args.candidate, args.check,
                           current_risk=args.risk, auditor_veto=args.auditor_veto)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] in ("machine_observed_pass", "reuse_eligible") else 2
    except (ValueError, OSError, RuntimeError) as exc:
        print(json.dumps({"status": "fresh_check_required", "reason": str(exc),
                          "executed": False, "audit_credit": False}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
