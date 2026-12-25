"""Host-observed synthetic evidence reuse: real Git snapshots and CLI."""
import json
import ctypes
import errno
import hashlib
import importlib.util
import platform
import py_compile
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import statistics
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "skills/delivery-loop/scripts/evidence_reuse.py"
MODULE = importlib.util.spec_from_file_location("reuse_test_backend",SCRIPT)
reuse = importlib.util.module_from_spec(MODULE)
MODULE.loader.exec_module(reuse)


class BackendTests(unittest.TestCase):
    def test_fixed_os_paths_no_shim_or_unknown_fallback(self):
        self.assertEqual(reuse.backend_path("Darwin"),Path("/Library/Developer/CommandLineTools/usr/bin/git"))
        self.assertEqual(reuse.backend_path("Linux"),Path("/usr/bin/git"))
        with self.assertRaises(reuse.Miss):reuse.backend_path("Windows")

    def test_missing_and_user_owned_or_symlink_backend_refused_without_exec(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve(); fake=root/"git"; fake.write_bytes(b"\x7fELFfake");fake.chmod(0o700)
            link=root/"alias";link.symlink_to(fake)
            with patch.object(reuse.platform,"system",return_value="Linux"):
                for path in (root/"missing",fake,link):
                    with self.subTest(path=path),patch.dict(reuse.GIT_BACKENDS,{"Linux":path}), \
                         patch.object(reuse.subprocess,"run") as run:
                        with self.assertRaises(reuse.Miss):reuse.resolve_backend()
                        run.assert_not_called()

    def test_actual_backend_proof_and_changed_stamp_refusal(self):
        backend=reuse.resolve_backend();path=Path(backend["path"])
        self.assertEqual(path,reuse.backend_path(platform.system()))
        self.assertEqual(backend["sha256"],hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertTrue(backend["version"].startswith("git version "))
        changed=dict(backend,identity=list(backend["identity"]));changed["identity"][1]+=1
        with patch.object(reuse.subprocess,"run") as run:
            with self.assertRaisesRegex(reuse.Miss,"changed"):reuse.run_git_backend(changed,["--version"])
            run.assert_not_called()



@unittest.skipUnless(platform.system()=="Darwin","native Darwin ACL controls")
class DarwinACLTests(unittest.TestCase):
    def test_real_descriptor_absence_and_present_write_acl_refused(self):
        # Only a disposable synthetic file; mutate no OS/backend/project ACL.
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"fixture";path.write_bytes(b"synthetic");path.chmod(0o600)
            fd=os.open(path,os.O_RDWR|os.O_NOFOLLOW)
            try:
                reuse.darwin_no_acl(fd)
                lib=reuse.darwin_acl_api()
                signatures={
                    "acl_init":([ctypes.c_int],ctypes.c_void_p),
                    "acl_create_entry":([ctypes.POINTER(ctypes.c_void_p),ctypes.POINTER(ctypes.c_void_p)],ctypes.c_int),
                    "acl_set_tag_type":([ctypes.c_void_p,ctypes.c_int],ctypes.c_int),
                    "acl_set_qualifier":([ctypes.c_void_p,ctypes.c_void_p],ctypes.c_int),
                    "acl_get_permset":([ctypes.c_void_p,ctypes.POINTER(ctypes.c_void_p)],ctypes.c_int),
                    "acl_add_perm":([ctypes.c_void_p,ctypes.c_int],ctypes.c_int),
                    "acl_set_fd_np":([ctypes.c_int,ctypes.c_void_p,ctypes.c_int],ctypes.c_int),
                }
                for name,(args,result) in signatures.items():
                    fn=getattr(lib,name);fn.argtypes=args;fn.restype=result
                acl=ctypes.c_void_p(lib.acl_init(1));self.assertTrue(acl.value)
                try:
                    entry=ctypes.c_void_p();self.assertEqual(lib.acl_create_entry(ctypes.byref(acl),ctypes.byref(entry)),0)
                    self.assertEqual(lib.acl_set_tag_type(entry,1),0) # ACL_EXTENDED_ALLOW
                    guid=(ctypes.c_ubyte*16).from_buffer_copy(bytes.fromhex("123456789abc4def8123456789abcdef"))
                    self.assertEqual(lib.acl_set_qualifier(entry,guid),0)
                    perms=ctypes.c_void_p();self.assertEqual(lib.acl_get_permset(entry,ctypes.byref(perms)),0)
                    self.assertEqual(lib.acl_add_perm(perms,1<<2),0) # ACL_WRITE_DATA
                    self.assertEqual(lib.acl_set_fd_np(fd,acl,0x100),0)
                finally:self.assertEqual(lib.acl_free(acl),0)
                self.assertEqual(os.fstat(fd).st_mode & 0o777,0o600)
                with self.assertRaisesRegex(reuse.Miss,"extended ACL present"):reuse.darwin_no_acl(fd)
            finally:os.close(fd)

    def test_native_errors_and_unsupported_capability_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"fixture";path.write_bytes(b"synthetic");fd=os.open(path,os.O_RDONLY)
            try:
                class Fake:
                    def __init__(self,mode):self.mode=mode;self.called=False
                    def fgetattrlist(self,fd,attrs,caps,size,opts):
                        if self.mode=="volume-error":ctypes.set_errno(errno.EIO);return -1
                        caps[0]=36;caps[2]=0x400;caps[6]=0x400
                        if self.mode=="unsupported":caps[2]=0
                        if self.mode=="unknown":caps[6]=0
                        if self.mode=="truncated":caps[0]=32
                        return 0
                    def acl_get_fd_np(self,fd,kind):
                        self.called=True
                        ctypes.set_errno({"denied":errno.EACCES,"unsupported-acl":errno.EOPNOTSUPP,"unknown-acl":0,
                                          "absent":errno.ENOENT}.get(self.mode,errno.EINVAL));return None
                for mode in ("volume-error","unsupported","unknown","truncated","denied","unsupported-acl","unknown-acl"):
                    fake=Fake(mode)
                    with self.subTest(mode=mode),patch.object(reuse,"darwin_acl_api",return_value=fake):
                        with self.assertRaises(reuse.Miss):reuse.darwin_no_acl(fd)
                    if mode in ("volume-error","unsupported","unknown","truncated"):self.assertFalse(fake.called)
                with patch.object(reuse,"darwin_acl_api",return_value=Fake("absent")):
                    reuse.darwin_no_acl(fd)
                with patch.dict(os.environ,{"DYLD_LIBRARY_PATH":"/unused"}),patch.object(reuse,"darwin_acl_api") as api:
                    with self.assertRaisesRegex(reuse.Miss,"dynamic-loader"):reuse.darwin_no_acl(fd)
                    api.assert_not_called()
            finally:os.close(fd)

    def test_missing_native_api_fails_closed(self):
        reuse.darwin_acl_api.cache_clear()
        try:
            with patch.object(reuse.ctypes,"CDLL",side_effect=OSError("synthetic unavailable")) as load:
                with self.assertRaisesRegex(reuse.Miss,"unavailable"):reuse.darwin_acl_api()
                load.assert_called_once_with("/usr/lib/libSystem.B.dylib",use_errno=True)
        finally:reuse.darwin_acl_api.cache_clear()


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="adl-reuse-")
        self.root = Path(self.tmp.name).resolve()
        self.repo = self.root / "fixture"
        self.repo.mkdir()
        self.cache = self.root / "cache"
        self.cache.mkdir(mode=0o700)
        self.backend = reuse.resolve_backend()
        self.git("init", "-q")
        self.write("ADL_REUSE_SYNTHETIC", "ADL deterministic synthetic evidence reuse v1\n")
        self.write("ADL_POLICY.json", {"version": 1, "max_remediation_rounds": 2, "risk_rules": [
            {"path_prefix": "docs", "risk": "R0"}, {"path_prefix": "src", "risk": "R1"}]})
        self.write("src/value.json", {"enabled": True})
        self.write("checks/value.json", {"target": "src/value.json", "key": "enabled", "equals": True})
        self.write("fixtures/input.json", {"seed": 42})
        self.write("dependencies.lock", "pinned\n")
        self.write("config.json", {"offline": True})
        self.write("docs/note.md", "original\n")
        files = {"src/value.json": "source", "checks/value.json": "test",
                 "fixtures/input.json": "fixture", "dependencies.lock": "lock",
                 "config.json": "config", "docs/note.md": "inert"}
        self.manifest = {"version": 1, "files": files,
                         "checks": [{"id": "toggle", "operation": "json_scalar_equals", "risk": "R1",
                                     "test": "checks/value.json", "inputs":
                                         sorted(p for p, r in files.items() if r != "inert")}]}
        self.write("ADL_REUSE_MANIFEST.json", self.manifest)
        self.base = self.commit()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, data):
        p = self.repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def git(self, *args):
        return subprocess.check_output(
            [self.backend["path"], "-c", "user.name=Test Fixture", "-c",
             "user.email=fixture@example.invalid", "-c", "commit.gpgSign=false",
             "-c", "core.hooksPath=/dev/null", "-C", str(self.repo), *args],
            stderr=subprocess.PIPE, env=dict(reuse.GIT_ENV)).decode().strip()

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "synthetic fixture")
        return self.git("rev-parse", "HEAD")

    def invoke(self, operation, commit, extra=(), *, checks="toggle", repo=None, isolation=True, script=SCRIPT, cache=None):
        command = [sys.executable, *(["-I", "-B"] if isolation else ["-B"]), str(script), operation,
                   "--repo", str(repo or self.repo), "--cache", str(cache or self.cache),
                   "--candidate", commit, "--check", checks, *extra]
        p = subprocess.run(command, capture_output=True, text=True, timeout=90)
        self.assertIn(p.returncode, (0, 2), p.stderr)
        self.assertFalse(p.stderr, p.stderr)
        return p.returncode, json.loads(p.stdout)

    def record(self, commit=None):
        code, result = self.invoke("record", commit or self.base)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["status"], "machine_observed_pass")
        self.assertIs(result["executed"], True)
        self.assertIs(result["audit_credit"], False)
        self.assertEqual(result["git_backend"],self.backend)
        return result["record"]

    def probe(self, identity, commit=None, risk="R1", *, extra=(), repo=None):
        return self.invoke("probe", commit or self.base, ("--record", identity, "--risk", risk, *extra), repo=repo)

    def miss(self, identity, commit=None, **kwargs):
        code, result = self.probe(identity, commit, **kwargs)
        self.assertEqual(code, 2, result)
        self.assertEqual(result["status"], "fresh_check_required")
        self.assertIs(result["audit_credit"], False)
        return result

    def test_missing_promised_object_fails_closed_without_fetch(self):
        # A disposable local promisor fixture only. Keep the missing blob in a
        # throwaway donor; do not enable any remote transport in the host check.
        oid = self.git("rev-parse", self.base + ":src/value.json")
        original = self.repo / ".git/objects" / oid[:2] / oid[2:]
        donor = self.root / "donor"
        subprocess.run([self.backend["path"], "init", "--bare", "-q", str(donor)], check=True, env=dict(reuse.GIT_ENV))
        destination = donor / "objects" / oid[:2] / oid[2:]
        destination.parent.mkdir(parents=True, exist_ok=True)
        original.rename(destination)
        self.git("config", "remote.origin.url", str(donor))
        self.git("config", "remote.origin.promisor", "true")
        self.git("config", "remote.origin.partialclonefilter", "blob:none")
        self.git("config", "protocol.file.allow", "always")
        code, result = self.invoke("record", self.base)
        self.assertEqual(code, 2, result)
        self.assertEqual(result["status"], "fresh_check_required")
        self.assertFalse(original.exists())
        self.assertTrue(destination.exists())
        self.assertEqual(list(self.cache.iterdir()), [])

    def configure_scheduler_oracle(self):
        self.write("ADL_POLICY.json", {"version": 1, "max_remediation_rounds": 2, "risk_rules": [
            {"path_prefix": "docs", "risk": "R0"}, {"path_prefix": "src", "risk": "R1"},
            {"path_prefix": "fixtures", "risk": "R1"}]})
        self.manifest["checks"][0]["operation"] = reuse.SCHEDULER_OPERATION
        self.write("ADL_REUSE_MANIFEST.json", self.manifest)
        self.write("checks/value.json", {"target": "fixtures/input.json", "suite": reuse.scheduler_oracle.SUITE})
        self.write("fixtures/input.json", reuse.scheduler_oracle.FIXTURE)
        return self.commit()

    def test_scheduler_oracle_actual_record_cross_commit_probe_and_invalidation(self):
        base = self.configure_scheduler_oracle()
        start = time.perf_counter()
        code, result = self.invoke("record", base)
        full_record = time.perf_counter() - start
        self.assertEqual(code, 0, result)
        self.assertIs(result["executed"], True)
        self.assertIs(result["audit_credit"], False)
        identity = result["record"]
        e = result["execution"]
        self.assertEqual(e["graphs"], 294912)
        self.assertEqual(e["controls"], 12)
        self.assertEqual(e["valid"] + e["invalid"], e["graphs"] + e["controls"])
        self.assertGreater(e["valid"], 0)
        self.assertGreater(e["invalid"], 0)
        self.assertEqual(e["outcome_sha256"], "8c52bf8923b88e85fa9f6964c362b1079129e6eec819f6db002a99ec1a3fd7e5")
        signed = json.loads((self.cache / (identity + ".json")).read_text())["payload"]
        self.assertEqual(signed["operation"], reuse.SCHEDULER_OPERATION)
        self.assertEqual(signed["execution"], e)
        self.write("docs/note.md", "new wording only\n")
        candidate = self.commit()
        probes = []
        for _ in range(3):
            start = time.perf_counter()
            code, probed = self.probe(identity, candidate)
            probes.append(time.perf_counter() - start)
            self.assertEqual(code, 0, probed)
            self.assertEqual(probed["status"], "reuse_eligible")
            self.assertIs(probed["executed"], False)
            self.assertIs(probed["audit_credit"], False)
            self.assertEqual(probed["execution"], e)
            self.assertEqual(probed["observed_on"], base)
            self.assertEqual(probed["changed_inert"], ["docs/note.md"])
        # Wall clock includes complete CLI and trusted Git/provenance checks;
        # timing is evidence, not a brittle pass/fail performance assertion.
        print("SCHEDULER_ORACLE_TIMING " + json.dumps({"observed_check_seconds": result["check_seconds"],
              "full_record_seconds": full_record, "full_probe_seconds": probes,
              "median_probe_seconds": statistics.median(probes), "graphs": e["graphs"],
              "controls": e["controls"], "valid": e["valid"], "invalid": e["invalid"],
              "outcome_sha256": e["outcome_sha256"]}, sort_keys=True), flush=True)
        self.miss(identity, candidate, extra=("--auditor-veto",))
        self.miss(identity, candidate, risk="R3")
        # Trusted fixture simulates a signed but incomplete record; HMAC
        # verification alone may never grant credit to a partial oracle run.
        signed["execution"]["graphs"] -= 1
        invalid_id = hashlib.sha256(reuse.canon(signed)).hexdigest()
        invalid_path = self.cache / (invalid_id + ".json")
        invalid_path.write_bytes(reuse.canon(reuse.signed_record(signed, (self.cache/"key").read_bytes())))
        invalid_path.chmod(0o600)
        self.assertIn("incomplete scheduler oracle", self.miss(invalid_id, candidate)["reason"])
        self.write("config.json", {"offline": False})
        changed = self.commit()
        self.miss(identity, changed)
        # Changed fixture and unknown suite cannot trigger arbitrary workload.
        self.write("fixtures/input.json", dict(reuse.scheduler_oracle.FIXTURE, task_count=1000))
        changed = self.commit()
        self.assertIn("fixed scheduler fixture", self.miss(identity, changed)["reason"])
        # Change only the trusted host planner source in an isolated copy.
        # The independently authored oracle must actually catch a real fault.
        other = self.root / "mutant-toolchain"; other.mkdir()
        for name in ("quality.py", "scheduler_oracle.py", SCRIPT.name):
            shutil.copyfile(SCRIPT.parent / name, other / name)
        quality_file = other / "quality.py"
        original = quality_file.read_text()
        mutant = original.replace('selected.append(task["id"])', 'pass  # fault: lose eligible ready task')
        self.assertNotEqual(original, mutant)
        quality_file.write_text(mutant)
        mutant_script = other / SCRIPT.name
        code, refused = self.invoke("probe", candidate, ("--record", identity, "--risk", "R1"), script=mutant_script)
        self.assertEqual(code, 2, refused)
        self.assertIn("fingerprint", refused["reason"])
        mutant_cache = self.root / "mutant-cache"; mutant_cache.mkdir(mode=0o700)
        code, failed = self.invoke("record", base, script=mutant_script, cache=mutant_cache)
        self.assertEqual(code, 2, failed)
        self.assertEqual(failed["status"], "observed_failure")
        self.assertIs(failed["executed"], True)
        self.assertIs(failed["audit_credit"], False)
        self.assertEqual(failed["execution"]["reason"], "planner differs from finite feasibility oracle")
        self.assertEqual(list(mutant_cache.iterdir()), [])
        print("SCHEDULER_ORACLE_MUTANT " + json.dumps({"failure": failed["execution"],
              "cache_entries": len(list(mutant_cache.iterdir())), "old_probe_refused": True}, sort_keys=True), flush=True)
        # Independent oracle source is a required provenance input as well.
        quality_file.write_text(original)
        oracle_file = other / "scheduler_oracle.py"
        oracle_file.write_text(oracle_file.read_text() + "\n# changed oracle source\n")
        code, refused = self.invoke("probe", candidate, ("--record", identity, "--risk", "R1"), script=mutant_script)
        self.assertEqual(code, 2, refused)
        self.assertIn("fingerprint", refused["reason"])

    def test_scheduler_oracle_reference_and_input_priority(self):
        q = reuse.quality
        oracle = reuse.scheduler_oracle
        def task(name, repo, state="queued", deps=(), cpu=1):
            return {"id": name, "repository": repo, "state": state, "depends_on": list(deps),
                    "paths": [name + ".txt"], "resources": {"cpu": cpu}}
        a, b = task("a", "same"), task("b", "same")
        c, accepted = task("c", "other", deps=("d",)), task("d", "third", state="accepted")
        limits = {"cpu": 2}
        for graph, expected in (([a, b, c, accepted], ["a", "c"]),
                                ([b, a, c, accepted], ["b", "c"]),
                                ([a, b, c, dict(accepted, state="blocked")], ["a"])):
            self.assertEqual(oracle.expected_for_valid_graph(graph, limits), expected)
            self.assertEqual(q.select_ready(graph, limits), expected)
        invalid = [dict(a, state="running"), dict(b, state="running"), c, accepted]
        self.assertIsNone(oracle.expected_for_valid_graph(invalid, limits))
        with self.assertRaises(q.Invalid):
            q.select_ready(invalid, limits)

    def test_scheduler_oracle_rejects_unallowlisted_fixture_without_cache(self):
        self.configure_scheduler_oracle()
        self.write("checks/value.json", {"target": "fixtures/input.json", "suite": "execute-anything"})
        code, result = self.invoke("record", self.commit())
        self.assertEqual(code, 2, result)
        self.assertIn("unknown scheduler oracle", result["reason"])
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_same_candidate_hit_never_audit_credit(self):
        identity = self.record()
        code, result = self.probe(identity)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["status"], "reuse_eligible")
        self.assertIs(result["executed"], False)
        self.assertIs(result["audit_credit"], False)
        self.assertEqual(result["observed_on"], self.base)

    def test_hostile_ambient_git_lookup_ignored_and_old_fingerprint_misses(self):
        fake_dir=self.root/"ambient";fake_dir.mkdir()
        fake=fake_dir/"git";sentinel=self.root/"ambient-invoked"
        fake.write_text("#!/bin/sh\ntouch "+str(sentinel)+"\nexit 99\n");fake.chmod(0o700)
        with patch.dict(os.environ,{"PATH":str(fake_dir),"DEVELOPER_DIR":str(fake_dir),
                                    "GIT_EXEC_PATH":str(fake_dir),"GIT_CONFIG_GLOBAL":str(fake_dir/"config")}):
            identity=self.record()
            code,result=self.probe(identity)
            self.assertEqual(code,0,result)
            self.assertEqual(result["git_backend"],self.backend)
        self.assertFalse(sentinel.exists())
        # Simulated previously signed record with pre-change provenance; valid
        # HMAC and immutable identity do not grant reuse on a different fingerprint.
        payload=json.loads((self.cache/(identity+".json")).read_text())["payload"]
        payload["fingerprint"]="f"*64
        old=hashlib.sha256(reuse.canon(payload)).hexdigest()
        signed=reuse.signed_record(payload,(self.cache/"key").read_bytes())
        path=self.cache/(old+".json");path.write_bytes(reuse.canon(signed));path.chmod(0o600)
        result=self.miss(old)
        self.assertIn("fingerprint",result["reason"])

    def test_cross_candidate_inert_docs_hit(self):
        identity = self.record()
        self.write("docs/note.md", "new wording only\n")
        candidate = self.commit()
        self.assertNotEqual(candidate, self.base)
        code, result = self.probe(identity, candidate)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["status"], "reuse_eligible")
        self.assertEqual(result["changed_inert"], ["docs/note.md"])
        self.assertEqual(result["candidate"], candidate)
        self.assertIs(result["executed"], False)

    def test_candidate_source_changes_invalidate_even_same_semantic_result(self):
        identity = self.record()
        self.write("src/value.json", {"enabled": True, "other": 1})
        self.miss(identity, self.commit())

    def test_fixture_change_invalidates(self):
        identity = self.record()
        self.write("fixtures/input.json", {"seed": 43})
        self.miss(identity, self.commit())

    def test_config_change_invalidates(self):
        identity = self.record()
        self.write("config.json", {"offline": False})
        self.miss(identity, self.commit())

    def test_lock_change_invalidates(self):
        identity = self.record()
        self.write("dependencies.lock", "other\n")
        self.miss(identity, self.commit())

    def test_test_definition_change_invalidates(self):
        identity = self.record()
        self.write("checks/value.json", {"target": "src/value.json", "key": "enabled", "equals": False})
        self.miss(identity, self.commit())

    def test_missing_unknown_input_is_rejected(self):
        self.manifest["checks"][0]["inputs"].remove("dependencies.lock")
        self.write("ADL_REUSE_MANIFEST.json", self.manifest)
        code, result = self.invoke("record", self.commit())
        self.assertEqual(code, 2, result)
        self.assertIn("omits", result["reason"])

    def test_unknown_path_rejected(self):
        identity = self.record()
        self.write("src/unknown.json", {})
        self.miss(identity, self.commit())

    def test_delete_path_rejected(self):
        identity = self.record()
        (self.repo / "docs/note.md").unlink()
        self.miss(identity, self.commit())

    def test_rename_even_with_manifest_update_rejected(self):
        identity = self.record()
        (self.repo / "docs/note.md").rename(self.repo / "docs/new.md")
        self.manifest["files"]["docs/new.md"] = self.manifest["files"].pop("docs/note.md")
        self.write("ADL_REUSE_MANIFEST.json", self.manifest)
        self.miss(identity, self.commit())

    def test_executable_mode_rejected(self):
        identity = self.record()
        (self.repo / "docs/note.md").chmod(0o755)
        self.miss(identity, self.commit())

    def test_symlink_rejected(self):
        identity = self.record()
        p = self.repo / "docs/note.md"
        p.unlink()
        p.symlink_to("../src/value.json")
        self.miss(identity, self.commit())

    def test_risk_and_auditor_veto_reject(self):
        identity = self.record()
        for risk in ("R2", "R3", "R0"):
            with self.subTest(risk=risk):
                self.miss(identity, risk=risk)
        self.miss(identity, extra=("--auditor-veto",))

    def test_risk_policy_raises_even_inert_doc(self):
        self.write("ADL_POLICY.json", {"version": 1, "max_remediation_rounds": 2, "risk_rules": [
            {"path_prefix": "docs", "risk": "R3"}, {"path_prefix": "src", "risk": "R1"}]})
        base = self.commit()
        identity = self.record(base)
        self.write("docs/note.md", "different\n")
        self.miss(identity, self.commit())

    def test_policy_change_invalidates(self):
        identity = self.record()
        self.write("ADL_POLICY.json", {"version": 1, "max_remediation_rounds": 1, "risk_rules": [
            {"path_prefix": "docs", "risk": "R0"}]})
        self.miss(identity, self.commit())

    def test_true_machine_failure_no_record(self):
        self.write("src/value.json", {"enabled": False})
        code, result = self.invoke("record", self.commit())
        self.assertEqual(code, 2, result)
        self.assertEqual(result["status"], "observed_failure")
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_tampered_record_reject(self):
        identity = self.record()
        p = self.cache / (identity + ".json")
        record = json.loads(p.read_text())
        record["payload"]["fingerprint"] = "0" * 64
        p.write_text(json.dumps(record))
        self.miss(identity)

    def test_record_missing_and_symlink_reject(self):
        identity = self.record()
        p = self.cache / (identity + ".json")
        p.unlink()
        self.miss(identity)
        p.symlink_to(self.cache / "key")
        self.miss(identity)

    def test_other_repository_cannot_reuse(self):
        identity = self.record()
        other = self.root / "other"
        shutil.copytree(self.repo, other)
        self.miss(identity, repo=other)

    def test_source_only_host_modules_ignore_unchecked_pyc(self):
        # The disposable cache deliberately differs from the source. -B alone
        # still imports it, so first prove the synthetic defect is present.
        other = self.root / "stale-toolchain"
        other.mkdir()
        for name in (SCRIPT.name, "quality.py", "scheduler_oracle.py"):
            shutil.copyfile(SCRIPT.parent / name, other / name)
        for name in ("quality", "scheduler_oracle"):
            path = other / (name + ".py")
            clean = path.read_bytes()
            path.write_bytes(clean + b"\nraise RuntimeError('stale unchecked module marker')\n")
            py_compile.compile(str(path), doraise=True,
                               invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
            path.write_bytes(clean)
            ordinary = subprocess.run(
                [sys.executable, "-I", "-B", "-c",
                 "import sys; sys.path.insert(0, sys.argv[1]); __import__(sys.argv[2])",
                 str(other), name], capture_output=True, text=True, timeout=30)
            self.assertNotEqual(ordinary.returncode, 0)
            self.assertIn("stale unchecked module marker", ordinary.stderr)
        identity = self.record()
        script = other / SCRIPT.name
        code, result = self.invoke("record", self.base, script=script)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["record"], identity)
        code, result = self.invoke("probe", self.base, ("--record", identity, "--risk", "R1"),
                                   script=script)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["status"], "reuse_eligible")
        self.assertIs(result["audit_credit"], False)

    def test_executed_host_source_drift_fails_closed(self):
        other = self.root / "changed-loaded-toolchain"
        other.mkdir()
        for name in (SCRIPT.name, "quality.py", "scheduler_oracle.py"):
            shutil.copyfile(SCRIPT.parent / name, other / name)
        spec = importlib.util.spec_from_file_location("reuse_drift_fixture", other / SCRIPT.name)
        loaded = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(loaded)
        q = other / "quality.py"
        q.write_bytes(q.read_bytes() + b"\n# source drift after execution\n")
        with self.assertRaisesRegex(loaded.Miss, "host module source changed after load"):
            loaded.environment(self.backend)

    def test_toolchain_source_change_invalidates(self):
        identity = self.record()
        other = self.root / "changed-toolchain"
        other.mkdir()
        shutil.copyfile(SCRIPT.parent / "quality.py", other / "quality.py")
        shutil.copyfile(SCRIPT.parent / "scheduler_oracle.py", other / "scheduler_oracle.py")
        changed = other / SCRIPT.name
        changed.write_text(SCRIPT.read_text() + "\n# local toolchain change\n")
        command = [sys.executable, "-I", "-B", str(changed), "probe", "--repo", str(self.repo),
                   "--cache", str(self.cache), "--candidate", self.base, "--check", "toggle",
                   "--record", identity, "--risk", "R1"]
        p = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 2, p)
        result = json.loads(p.stdout)
        self.assertEqual(result["status"], "fresh_check_required")
        self.assertIn("fingerprint", result["reason"])

    def test_risk_floor_manifest_rejects_r3_record(self):
        self.manifest["checks"][0]["risk"] = "R3"
        self.write("ADL_REUSE_MANIFEST.json", self.manifest)
        code, result = self.invoke("record", self.commit())
        self.assertEqual(code, 2, result)
        self.assertIn("elevated", result["reason"])

    def test_target_risk_floor_denies_disguised_auth_check(self):
        old = self.repo / "src/value.json"
        old.rename(self.repo / "src/auth.json")
        self.manifest["files"]["src/auth.json"] = self.manifest["files"].pop("src/value.json")
        self.manifest["checks"][0]["inputs"].remove("src/value.json")
        self.manifest["checks"][0]["inputs"].append("src/auth.json")
        self.write("checks/value.json", {"target":"src/auth.json","key":"enabled","equals":True})
        self.write("ADL_REUSE_MANIFEST.json", self.manifest)
        code, result = self.invoke("record", self.commit())
        self.assertEqual(code, 2, result)
        self.assertIn("elevated", result["reason"])

    def test_inert_role_cannot_disguise_auth_docs(self):
        (self.repo / "docs/note.md").rename(self.repo / "docs/auth.md")
        self.manifest["files"]["docs/auth.md"] = self.manifest["files"].pop("docs/note.md")
        self.write("ADL_REUSE_MANIFEST.json", self.manifest)
        code, result = self.invoke("record", self.commit())
        self.assertEqual(code, 2, result)
        self.assertIn("only safe docs", result["reason"])

    def test_unknown_operation_reject(self):
        self.manifest["checks"][0]["operation"] = "execute_shell"
        self.write("ADL_REUSE_MANIFEST.json", self.manifest)
        code, result = self.invoke("record", self.commit())
        self.assertEqual(code, 2, result)
        self.assertIn("unallowlisted", result["reason"])

    def test_missing_marker_denies(self):
        (self.repo / "ADL_REUSE_SYNTHETIC").unlink()
        code, result = self.invoke("record", self.commit())
        self.assertEqual(code, 2, result)
        self.assertIn("marker", result["reason"])

    def test_requires_isolated_interpreter(self):
        code, result = self.invoke("record", self.base, isolation=False)
        self.assertEqual(code, 2, result)
        self.assertIn("isolated", result["reason"])

    def test_untrusted_cache_permissions_denied(self):
        self.cache.chmod(0o755)
        code, result = self.invoke("record", self.base)
        self.assertEqual(code, 2, result)
        self.assertIn("owner-only", result["reason"])


if __name__ == "__main__":
    unittest.main()
