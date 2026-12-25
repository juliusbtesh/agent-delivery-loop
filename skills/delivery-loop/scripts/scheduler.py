"""Opt-in local ADL role scheduler. Executes only the existing guarded delegate launcher."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

try:
    import fcntl
except ImportError:  # native Windows is not supported
    fcntl = None

import delegate
quality = delegate.quality  # exact sibling module selected by the guarded launcher

MAX_PLAN = 65536
MAX_REPLY = 65536
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
LAUNCHER = Path(__file__).resolve().with_name("delegate.py")
OUTER_GRACE = 30.0
NATIVE_CLAUDE_HOLD = (
    "Native Claude scheduler route unavailable: authenticated worker isolation, "
    "host-owned telemetry and descendant-complete process custody are not integrated. "
    "No provider launched; no legacy fallback."
)


class Invalid(ValueError):
    """Malformed plan or a closed scheduler gate."""


def need(condition, reason):
    if not condition:
        raise Invalid(reason)


def exact(value, fields, name):
    need(type(value) is dict and set(value) == set(fields), f"Invalid {name} fields")


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def read_json(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    need(0 < len(raw) <= limit, f"Missing or oversized file: {path.name}")
    try:
        return raw, json.loads(raw, object_pairs_hook=quality.no_duplicates,
                               parse_constant=lambda _: (_ for _ in ()).throw(Invalid("Non-finite JSON")))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Invalid(f"Malformed JSON: {path.name}") from exc


def safe_token(value):
    return (type(value) is str and 0 < len(value) <= 256 and
            not value.startswith("-") and all(32 < ord(char) < 127 for char in value))


def within(path, parent):
    return path == parent or parent in path.parents


def repo_identity(tree):
    """Use Git's actual shared directory, not a caller-provided repository label."""
    need(tree.is_absolute() and tree.resolve() == tree and tree.is_dir(),
         "Worktree must be an existing canonical absolute directory")
    try:
        lines = subprocess.run(
            ["git", *delegate.SAFE_GIT, "-C", str(tree), "rev-parse",
             "--path-format=absolute", "--show-toplevel", "--git-common-dir", "--absolute-git-dir"],
            capture_output=True, env=delegate.git_environment(), timeout=3, check=True,
        ).stdout.decode("utf-8", errors="strict").splitlines()
        need(len(lines) == 3, "Ambiguous Git directory output")
        top, common, own = map(Path, lines)
        common = common.resolve(strict=True)
        own = own.resolve(strict=True)
        st = common.stat()
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        raise Invalid(f"Cannot establish repository identity for {tree}") from exc
    need(top.resolve() == tree and own != common and (tree / ".git").is_file(),
         "Only linked task worktrees are schedulable")
    need(common.is_dir(), "Invalid common Git directory")
    key = "r-" + hashlib.sha256(f"{st.st_dev}:{st.st_ino}".encode()).hexdigest()[:40]
    return {"repository": key, "common_dir": str(common), "git_dir": str(own)}


def validate_plan(plan, *, _identity=repo_identity):
    exact(plan, ("version", "continue_independent", "run_timeout_seconds", "resource_limits", "jobs"), "plan")
    need(type(plan["version"]) is int and plan["version"] == 1, "Unsupported scheduler version")
    need(plan["continue_independent"] is True, "Explicit independent-job continuation permission required")
    need(integer(plan["run_timeout_seconds"], 1, 21600), "Run timeout must be 1–21600 seconds")
    caps = plan["resource_limits"]
    need(type(caps) is dict and integer(caps.get("sessions"), 1, 8)
         and all(quality.identifier(k) and integer(v, 0, 1024) for k, v in caps.items()),
         "Resource limits must include 1–8 session slots")
    items = plan["jobs"]
    need(type(items) is list and 1 <= len(items) <= 100, "Expected 1–100 explicitly approved role jobs")
    jobs, pairs, seen_trees = {}, {}, {}
    for row in items:
        exact(row, ("id", "worktree", "slug", "role", "provider", "model", "effort",
                    "timeout_seconds", "depends_on", "paths", "resources"), "job")
        job_id = row["id"]
        need(quality.identifier(job_id) and job_id not in jobs, "Invalid or duplicate role job ID")
        need(quality.identifier(row["slug"]), "Invalid dispatch slug")
        need(row["role"] in delegate.ROLES and row["provider"] in delegate.PROVIDERS,
             "Unsupported launcher role or provider")
        need(all(row[k] is None or safe_token(row[k]) for k in ("model", "effort")),
             "Invalid model or effort token")
        need(integer(row["timeout_seconds"], 1, 3600) and
             row["timeout_seconds"] <= plan["run_timeout_seconds"], "Invalid role timeout")
        need(type(row["worktree"]) is str and 0 < len(row["worktree"]) <= 4096 and
             not any(ord(c) < 32 or ord(c) == 127 for c in row["worktree"]), "Invalid worktree path")
        tree = Path(row["worktree"])
        need(str(tree) == row["worktree"], "Worktree path must use its canonical spelling")
        resources = row["resources"]
        need(type(resources) is dict and type(resources.get("sessions")) is int and resources["sessions"] == 1
             and all(k in caps and integer(v, 0, caps[k]) for k, v in resources.items()),
             "Each job must reserve one session and fit its declared resource limits")
        if tree not in seen_trees:
            seen_trees[tree] = _identity(tree)
        pair = pairs.setdefault(str(tree), {})
        # One dispatch per task worktree, and one fresh role per pair.
        need(not pair or next(iter(pair.values()))["slug"] == row["slug"], "Multiple tasks share one worktree")
        need(row["role"] not in pair, "Duplicate implementation or audit role")
        pair[row["role"]] = row
        jobs[job_id] = dict(row, **seen_trees[tree])
    for pair in pairs.values():
        need(set(pair) == {"implement", "audit"}, "Every worktree needs explicit implementation and audit jobs")
    for pair in pairs.values():
        impl, audit = pair["implement"], pair["audit"]
        need(type(audit["depends_on"]) is list and impl["id"] in audit["depends_on"],
             "Audit must depend on its exact implementation job")
        for row in (impl, audit):
            deps = row["depends_on"]
            need(type(deps) is list and all(quality.identifier(d) and d in jobs for d in deps),
                 "Unknown job dependency")
            need(all(jobs[d]["role"] == "audit" or
                     (row["role"] == "audit" and d == impl["id"]) for d in deps),
                 "Only the paired audit may depend on a bare implementation")
    graph = graph_rows(jobs, {key: {"state": "queued"} for key in jobs})
    try:
        quality.select_ready(graph, caps)
    except quality.Invalid as exc:
        raise Invalid(str(exc)) from exc
    return jobs


def graph_rows(jobs, status):
    return [{"id": job["id"], "repository": job["repository"],
             "depends_on": job["depends_on"], "paths": job["paths"],
             "resources": job["resources"],
             "state": "blocked" if status[job["id"]]["state"] == "unresolved" else status[job["id"]]["state"]}
            for job in jobs.values()]


def atomic_write(path, payload):
    content = quality.canonical(payload) + b"\n"
    fd, tmp = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        sync_dir(path.parent)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def sync_dir(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def local_dir(path):
    need(path.is_absolute() and path.resolve() == path, "State root must be canonical and absolute")
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    st = path.lstat()
    need(stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077,
         "State root must be an owner-private, real directory")
    return path


class RunStore:
    """One cooperative coordinator per private state root; unresolved runs fail closed."""

    def __init__(self, root, jobs, plan):
        need(fcntl is not None and os.name == "posix", "Scheduler requires macOS, Linux or WSL")
        need(root.is_absolute() and root.resolve() == root, "State root must be canonical and absolute")
        need(all(not within(root, Path(j[field])) for j in jobs.values()
                 for field in ("worktree", "common_dir")), "State root may not be under task worktree or Git directory")
        self.root = local_dir(root)
        self.plan_sha = quality.digest(quality.canonical(plan))
        self.active = root / "active.json"
        self.fd = None
        self.directory = None

    def __enter__(self):
        self.fd = os.open(self.root / "coordinator.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            st = os.fstat(self.fd)
            need(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077,
                 "Unsafe coordinator lock file")
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Invalid("Another coordinator owns this state root") from exc
            need(not os.path.lexists(self.active),
                 "Unresolved previous run; inspect the recorded leases before any new launch")
            self.run_id = uuid4().hex
            runs = local_dir(self.root / "runs")
            self.directory = runs / self.run_id
            self.directory.mkdir(mode=0o700)
            sync_dir(runs)
            atomic_write(self.active, {"version": 1, "run_id": self.run_id,
                                      "owner_pid": os.getpid(), "plan_sha256": self.plan_sha})
            return self
        except BaseException:
            os.close(self.fd)
            self.fd = None
            raise

    def __exit__(self, *_):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def snapshot(self, payload):
        atomic_write(self.directory / "state.json", payload)

    def finish(self, payload, resolved):
        self.snapshot(payload)
        if resolved:
            self.active.unlink()
            sync_dir(self.root)


def command(job):
    cmd = [sys.executable, str(LAUNCHER), job["role"], "--provider", job["provider"],
           "--worktree", job["worktree"], "--slug", job["slug"],
           "--timeout", str(job["timeout_seconds"])]
    for key in ("model", "effort"):
        if job[key] is not None:
            cmd += ["--" + key, job[key]]
    return cmd


def owns_group(process):
    # Only signal a direct, unreaped child created with start_new_session=True.
    # No stored PID is ever used for signals, and no global scanning or pid matching.
    if process.poll() is not None:
        return False
    try:
        return os.getpgid(process.pid) == process.pid
    except ProcessLookupError:
        return False


def stop_owned(process):
    if owns_group(process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        return False
    return True


def outcome(job, reply_path, code, status):
    """Gate scheduling on the guarded launcher's actual contract, never on text praise."""
    try:
        _, reply = read_json(reply_path, MAX_REPLY)
        need(type(reply) is dict and reply.get("role") == job["role"] and
             reply.get("provider") == job["provider"], "Launcher reply does not identify this role/provider")
        if code == 2 and reply.get("status") == "blocked" and type(reply.get("reason")) is str:
            # A local launcher timeout has no provider exit code; a failed
            # provider also does not prove all descendants stopped. Its group
            # cleanup is not evidence of all descendants; retain the lease.
            # Pre-launch blocks have no exit_code field and remain known blocks.
            if "exit_code" in reply and (type(reply["exit_code"]) is not int or reply["exit_code"] != 0):
                return "unresolved", "Provider timeout/failure; descendant cleanup unverified: " + reply["reason"][:400], None
            return "blocked", reply["reason"][:512], None
        need(code == 0 and reply.get("status") == "completed" and reply.get("exit_code") == 0 and
             type(reply.get("exit_code")) is int and reply.get("worktree") == job["worktree"] and
             reply.get("slug") == job["slug"], "Launcher outcome is missing or contradictory")
        if job["role"] == "audit":
            verdict = reply.get("verdict")
            need(verdict in ("accepted", "remediation_needed", "cannot_verify"), "Audit verdict missing")
            if verdict != "accepted":
                return "blocked", "Audit requires coordinator decision: " + verdict, None
            if reply.get("closure") in ("pending_visual", "no_commit"):
                return "blocked", "Audit closure needs coordinator/owner decision", None
        candidate = reply.get("candidate")
        need(type(candidate) is str and bool(DIGEST.fullmatch(candidate)), "Missing exact candidate identity")
        if job["role"] == "implement":
            return "accepted", None, {"candidate": candidate, "verified_outcome": "implementation_candidate"}
        paired = [status[key] for key in job["depends_on"] if status[key]["role"] == "implement"]
        need(len(paired) == 1 and paired[0].get("candidate") == candidate, "Audit candidate differs from paired implementation")
        commit = reply.get("audited_commit")
        need(reply.get("closure") == "committed" and type(commit) is str and SHA.fullmatch(commit)
             and reply.get("head") == commit, "Audit has no exact committed closure")
        if reply.get("owed_verification") != []:
            return "blocked", "Owed verification requires coordinator bookkeeping; no automatic dependency release", None
        return "accepted", None, {"candidate": candidate, "audited_commit": commit,
                                  "verified_outcome": "audited_candidate"}
    except (Invalid, OSError) as exc:
        return "unresolved", str(exc), None


def require_runtime_route(mode, capability_plan=None):
    try:
        delegate.protected_capability.require_route(mode, capability_plan)
    except delegate.protected_capability.Hold as exc:
        raise Invalid(str(exc)) from exc


def protected_plan(plan,root,host,ref):
    """Shared full validation with protected topology before any role."""
    try:
        host = delegate.protected_host_type(host)
        need(ref == host.manifest_ref, "Owner capability reference mismatch")
        host.registration.scheduler(quality.canonical(plan))
        jobs = validate_plan(plan, _identity=host.topology)
        for job in jobs.values():
            grant = host.registration.role(job_id=job["id"],role=job["role"],provider=job["provider"],
                model=job["model"],effort=job["effort"],timeout_seconds=job["timeout_seconds"],
                worktree=job["worktree"],slug=job["slug"])
            need(set(job["paths"]) == {n for _,n in grant.files}, "Scheduler write scope differs from grant")
        for task in host.tasks.values():
            for p in (task.adapter.broker.worker, task.adapter.broker.store.path, task.journal, task.typed_journal):
                need(not within(root,p) and not within(p,root), "Scheduler state overlaps task custody")
    except (delegate.Blocked, ValueError, OSError) as exc:
        raise Invalid(str(exc)) from exc
    return host,jobs


def execute_protected(plan, root, host, ref):
    """Serial protected host adapter; no closure authority."""
    host,jobs=protected_plan(plan,root,host,ref)
    need(host._parallel_abort is None and plan["resource_limits"]["sessions"]==1,
         "Parallel plan requires explicit registered parallel route; no serial fallback")
    states = {key: {"state":"queued", "role":job["role"]} for key,job in jobs.items()}
    report = {"status":"running", "jobs":states, "authority":False}
    deadline = time.monotonic() + plan["run_timeout_seconds"]
    with RunStore(root, jobs, plan) as store:
        report["run_id"]=store.run_id
        store.snapshot(report)
        while True:
            selected = quality.select_ready(graph_rows(jobs,states),plan["resource_limits"])
            if not selected or time.monotonic()>=deadline:
                break
            key=selected[0]
            job=jobs[key]
            request=dict(job_id=key, role=job["role"], provider=job["provider"], model=job["model"],
                         effort=job["effort"],timeout_seconds=job["timeout_seconds"],
                         worktree=job["worktree"],slug=job["slug"])
            grant=host.registration.role(**request)
            lease=uuid4().hex
            states[key].update(state="running",lease=lease,lease_status="held")
            store.snapshot(report)
            try:
                host.claim(grant,lease,store.run_id)
                remaining=int(deadline-time.monotonic())
                need(remaining>0,"Run deadline reached before role")
                result=delegate.protected_role(host,ref,request,lease=lease,run=store.run_id,max_timeout=remaining)
                host.release(grant,lease,store.run_id)
            except BaseException as exc:
                states[key].update(state="unresolved",lease_status="unresolved",
                                   reason=type(exc).__name__)
                report["status"]="held_for_owner"
                store.finish(report,resolved=False)
                # No additional provider calls on unknown custody.
                return report
            states[key].update(result=result,lease_status="released",
                               state="accepted" if result["status"]=="implementation_candidate" else "blocked")
            store.snapshot(report)
        for row in states.values():
            if row["state"]=="queued":
                row.update(state="blocked",reason="No accepted closure/dependency or run budget")
            elif row["state"]=="accepted":
                # Scheduler's internal dependency says implementation ready for
                # its paired audit, never closure/feature accepted.
                row["state"]="implementation_candidate"
        report["status"]="held_closure_required"
        store.finish(report,resolved=True)
        return report


def execute(plan, root, *, native_claude=False, snapshot_runtime="legacy",
            capability_plan=None, _protected_host=None, _parallel_writer_leases=None, _parallel_owner_pin=None,
            _command=command, _outer_grace=OUTER_GRACE):
    """One bounded run. _command/_outer_grace are internal injectable test seams, not CLI options."""
    # Owner-selected route must never enter the inherited-environment legacy
    # launcher, even when a worker omits or changes its own request.
    if _protected_host is not None:
        need(snapshot_runtime == "protected-v1" and not native_claude and
             not os.environ.get(delegate.BRIDGE_ENV), "Owner protected route cannot downgrade or use legacy bridge")
        if _parallel_writer_leases is not None or _parallel_owner_pin is not None:
            module=sys.modules.get("protected_parallel_scheduler")
            expected=Path(__file__).resolve().parents[3]/"benchmarks/protected_parallel_scheduler.py"
            need(module is not None and Path(getattr(module,"__file__","")).resolve()==expected,
                 "No exact trusted parallel controller; no serial fallback")
            return module.execute(plan,root,_protected_host,capability_plan,
                                  _parallel_writer_leases,_parallel_owner_pin)
        return execute_protected(plan, root, _protected_host, capability_plan)
    need(_parallel_writer_leases is None and _parallel_owner_pin is None,
         "Parallel owner lease requires protected host; no legacy fallback")
    require_runtime_route(snapshot_runtime, capability_plan)
    need(type(native_claude) is bool, "Unknown native scheduler route")
    need(not native_claude, NATIVE_CLAUDE_HOLD)
    need(not os.environ.get(delegate.BRIDGE_ENV), "Benchmark bridge is not supported by the local scheduler")
    jobs = validate_plan(plan)
    status = {key: {"role": j["role"], "repository": j["repository"], "worktree": j["worktree"],
                    "slug": j["slug"], "provider": j["provider"], "state": "queued"} for key, j in jobs.items()}
    active = {}
    quarantined = set()
    held = False
    deadline = time.monotonic() + plan["run_timeout_seconds"]

    with RunStore(root, jobs, plan) as store:
        atomic_write(store.directory / "plan.json", plan)
        report = {"version": 1, "run_id": store.run_id, "plan_sha256": store.plan_sha,
                  "jobs": status, "status": "running"}
        store.snapshot(report)

        def finish(key, state, reason=None, info=None):
            row = status[key]
            row.update(state=state, ended_ns=time.time_ns())
            if "lease" in row:
                row["lease_status"] = "unresolved" if state == "unresolved" else "released"
            if reason:
                row["reason"] = reason
            if info:
                row.update(info)
            # Any failed role quarantines its repository for this run, retaining
            # the legacy all-other-branch-tips integrity invariant.
            if state != "accepted":
                quarantined.add(jobs[key]["repository"])
            store.snapshot(report)

        def hold_running(reason):
            nonlocal held
            held = True
            for key, (process, _) in list(active.items()):
                stopped = stop_owned(process)
                finish(key, "unresolved", reason, {"owned_launcher_reaped": stopped})
                active.pop(key)
            # A hard termination or failure before Popen returns its handle
            # can leave a launching lease with unknown PID. Never guess custody.
            for key, row in status.items():
                if row["state"] == "running" and key not in active:
                    finish(key, "unresolved", reason)

        def clear_blocked():
            changed = True
            while changed:
                changed = False
                for key, job in jobs.items():
                    if status[key]["state"] != "queued":
                        continue
                    if held:
                        reason = "Run held after an unresolved launcher; no further launches"
                    elif job["repository"] in quarantined:
                        reason = "Repository quarantined after a blocked role"
                    elif any(status[d]["state"] in ("blocked", "unresolved") for d in job["depends_on"]):
                        reason = "Prerequisite did not receive accepted closure"
                    else:
                        continue
                    finish(key, "blocked", reason)
                    changed = True

        # Python's default SIGINT exception (and an exception-raising SIGTERM
        # handler) can interrupt Popen after child creation but before assignment
        # of its direct handle. Defer these shutdowns to explicit checkpoints.
        # Do not mask signals: the launcher must inherit its normal signal mask.
        # Keep handlers nonthrowing during owned cleanup as well.
        old_handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        pending_interrupt = False

        def interrupted(_signum, _frame):
            nonlocal pending_interrupt
            pending_interrupt = True

        def interrupt_checkpoint():
            if pending_interrupt:
                raise KeyboardInterrupt

        try:
            for sig in old_handlers:
                signal.signal(sig, interrupted)
            while any(row["state"] in ("queued", "running") for row in status.values()):
                interrupt_checkpoint()
                now = time.monotonic()
                for key, (process, cutoff) in list(active.items()):
                    code = process.poll()
                    if code is not None:
                        active.pop(key)
                        state, reason, info = outcome(jobs[key], store.directory / f"{key}.stdout", code, status)
                        interrupt_checkpoint()
                        finish(key, state, reason, dict(info or {}, launcher_exit_code=code))
                        held |= state == "unresolved"
                    elif now >= cutoff:
                        # The provider launcher itself has a bounded inner timeout.
                        # If it exceeded that + grace, a nested provider group may
                        # be unresolved; don't assume killing our direct group cleans it.
                        stopped = stop_owned(process)
                        active.pop(key)
                        finish(key, "unresolved", "Outer launcher deadline exceeded; provider cleanup unverified",
                               {"owned_launcher_reaped": stopped})
                        held = True
                if now >= deadline:
                    if active:
                        hold_running("Run deadline reached; provider cleanup unverified")
                    else:
                        for key, row in status.items():
                            if row["state"] == "queued":
                                finish(key, "blocked", "Run deadline reached before launch")
                clear_blocked()
                interrupt_checkpoint()
                chosen = [] if held or now >= deadline else quality.select_ready(
                    graph_rows(jobs, status), plan["resource_limits"])
                for key in chosen:
                    interrupt_checkpoint()
                    if time.monotonic() >= deadline:
                        break
                    job = jobs[key]
                    try:
                        ident = repo_identity(Path(job["worktree"]))
                        need(all(ident[k] == job[k] for k in ident), "Repository identity changed since plan validation")
                    except Invalid as exc:
                        finish(key, "blocked", str(exc))
                        continue
                    interrupt_checkpoint()
                    if time.monotonic() >= deadline:
                        break
                    # Durable owned lease exists before any process can mutate its repo.
                    row = status[key]
                    row.update(state="running", lease=uuid4().hex, owner_run=store.run_id,
                               lease_status="held", resources=job["resources"], leased_ns=time.time_ns(),
                               stdout=f"{key}.stdout", stderr=f"{key}.stderr")
                    store.snapshot(report)
                    interrupt_checkpoint()
                    try:
                        with (store.directory / row["stdout"]).open("xb") as out, (store.directory / row["stderr"]).open("xb") as err:
                            process = subprocess.Popen(_command(job), cwd=job["worktree"],
                                                       stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                                       start_new_session=True)
                            # Register the actual returned handle before stream
                            # cleanup or any pending shutdown can run.
                            active[key] = (process, time.monotonic() + job["timeout_seconds"] + _outer_grace)
                            row["launcher_pid"] = process.pid
                    except OSError as exc:
                        if key in active:
                            raise  # handle exists; the owned cleanup path must reap it
                        # Popen may fail during process creation; keep the lease
                        # unresolved rather than silently claiming no child exists.
                        finish(key, "unresolved", f"Launcher could not be started: {type(exc).__name__}")
                        held = True
                        break
                    store.snapshot(report)
                    interrupt_checkpoint()
                interrupt_checkpoint()
                clear_blocked()
                if not active:
                    if not any(row["state"] == "queued" for row in status.values()):
                        break
                    if not chosen:
                        for key, row in status.items():
                            if row["state"] == "queued":
                                finish(key, "blocked", "No eligible dependency/resource slot")
                        break
                else:
                    time.sleep(.025)
            interrupt_checkpoint()
        except BaseException:
            hold_running("Coordinator interrupted; provider cleanup unverified")
            clear_blocked()
            report["status"] = "held_for_owner"
            store.finish(report, resolved=False)
            raise
        finally:
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)
        report["status"] = ("held_for_owner" if held else "completed"
                            if all(row["state"] == "accepted" for row in status.values()) else "blocked")
        store.finish(report, resolved=not held)
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--state-root", type=Path, help="Private persistent coordinator state; required to execute")
    parser.add_argument("--execute", action="store_true", help="Explicitly run the approved plan through delegate.py")
    parser.add_argument("--native-claude", action="store_true",
                        help="Explicit strict native Claude route; held pending authenticated role custody")
    parser.add_argument("--snapshot-runtime", choices=("legacy", "protected-v1"), default="legacy")
    parser.add_argument("--capability-plan", help="Owner-registered protected capability digest, not a path")
    args = parser.parse_args(argv)
    try:
        require_runtime_route(args.snapshot_runtime, args.capability_plan)
        if args.execute and args.native_claude:
            raise Invalid(NATIVE_CLAUDE_HOLD)
        _, plan = read_json(args.plan, MAX_PLAN)
        if not args.execute:
            jobs = validate_plan(plan)
            print(json.dumps({"status": "validated_not_executed", "jobs": list(jobs),
                              "plan_sha256": quality.digest(quality.canonical(plan))}))
            return 0
        need(args.state_root is not None, "--execute requires --state-root")
        report = execute(plan, args.state_root, native_claude=args.native_claude,
                         snapshot_runtime=args.snapshot_runtime, capability_plan=args.capability_plan)
        print(json.dumps(report, sort_keys=True))
        return 0 if report["status"] == "completed" else 2
    except (Invalid, OSError, KeyboardInterrupt) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc) or "Interrupted; inspect durable run state"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
