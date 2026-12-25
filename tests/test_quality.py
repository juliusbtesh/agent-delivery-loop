"""Offline ADL vNext gates: pure fixtures and actual launcher/stand-in integration."""
import hashlib
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest

import test_delegate as legacy

delegate = legacy.load_launcher()
q = delegate.quality


def policy(risk="R0", path="app.txt", cap=2):
    return {"version": 1, "risk_rules": [{"path_prefix": path, "risk": risk}],
            "max_remediation_rounds": cap}


def case(kind):
    return {"id": kind, "kind": kind, "scenario": f"Exercise {kind}",
            "expected": f"Observe {kind}", "check": f"fixture-{kind}"}


def spec(p, risk="R0", kinds=None):
    return {"version": 1, "policy_sha256": q.digest(q.canonical(p)), "risk": risk,
            "cases": [case(kind) for kind in (q.FLOORS[q.tier(risk)] if kinds is None else kinds)]}


class QualityTests(unittest.TestCase):
    def test_policy_schema(self):
        p = policy()
        self.assertEqual(q.policy_from(q.canonical(p)), p)
        for modified in (dict(p, version=True), dict(p, version=2), dict(p, max_remediation_rounds=3),
                         dict(p, risk_rules=[{"path_prefix": "../outside", "risk": "R0"}]),
                         dict(p, risk_rules=[{"path_prefix": "app.txt", "risk": "R4"}]),
                         dict(p, risk_rules=p["risk_rules"] * 2), dict(p, unknown=True)):
            with self.subTest(modified=modified), self.assertRaises(q.Invalid):
                q.policy_from(q.canonical(modified))
        with self.assertRaises(q.Invalid):
            q.parse(b'{"version":1,"version":1}')
        with self.assertRaises(q.Invalid):
            q.parse(b'{"version":NaN}')

    def test_dispatch_matrix(self):
        p = policy()
        sha = q.digest(q.canonical(p))
        for level in q.TIERS:
            s = spec(p, risk=level)
            self.assertEqual(q.dispatch_from(q.canonical(s), sha), s)
            with self.assertRaises(q.Invalid):
                q.dispatch_from(q.canonical(dict(s, cases=s["cases"][:-1])), sha)
        invalid = [dict(spec(p), policy_sha256="0" * 64), dict(spec(p), cases=[case("bogus")]),
                   dict(spec(p), cases=[case("diff"), case("diff")]), dict(spec(p), risk="R4")]
        for s in invalid:
            with self.subTest(s=s), self.assertRaises(q.Invalid):
                q.dispatch_from(q.canonical(s), sha)

    def test_actual_risk(self):
        leaf = ("100644", "x")
        base = {"app.txt": leaf}
        p = policy()
        self.assertEqual(q.risk_for(p, spec(p), base, {"app.txt": ("100644", "y")})[0], 0)
        for changed in ({"app.txt": leaf, "unknown.py": leaf}, {"app.txt": leaf, "auth.py": leaf}, {},
                        {"app.txt": ("120000", "y")}, {"app.txt": ("100755", "y")}):
            with self.subTest(changed=changed), self.assertRaises(q.Invalid):
                q.risk_for(p, spec(p), base, changed)
            self.assertEqual(q.risk_for(p, spec(p, "R3"), base, changed)[0], 3)
        broad = policy("R0", "src")
        for path, minimum in (("src/auth.py",3), ("src/api.py",2), ("src/lib.py",1), ("src/doc.md",0)):
            with self.subTest(path=path):
                self.assertEqual(q.risk_for(broad, spec(broad, kinds=q.FLOORS[3]), {}, {path:leaf})[0], minimum)
        with self.assertRaises(q.Invalid):
            q.risk_for(p, spec(p, "R3"), {}, {q.POLICY:leaf})
        doc_policy=policy("R0","docs")
        for base in ({}, {"docs/release.md":("100755","old")}):
            with self.subTest(base=base), self.assertRaises(q.Invalid):
                q.risk_for(doc_policy,spec(doc_policy),base,{"docs/release.md":("100755","new")})

    def test_receipt_invalidation(self):
        args = dict(candidate="1"*64, policy_sha="2"*64, spec_sha="3"*64,
                    case=case("diff"), environment="4"*64)
        original = q.receipt_fingerprint(**args)
        self.assertTrue(q.reuse_eligible(original, q.receipt_fingerprint(**args)))
        for key in ("candidate","policy_sha","spec_sha","environment"):
            self.assertFalse(q.reuse_eligible(original, q.receipt_fingerprint(**dict(args, **{key:"5"*64}))))
            self.assertIsNone(q.receipt_fingerprint(**dict(args, **{key:None})))
        self.assertFalse(q.reuse_eligible(None, None))
        self.assertFalse(q.reuse_eligible(original, q.receipt_fingerprint(**dict(args,case=case("failure")))))

    def test_receipt_artifacts_and_levels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            fixture = root / "log"
            fixture.write_text("observed fixture")
            p = policy()
            s = spec(p)
            row = {"id":"diff","execution":"source","result":"observed_pass",
                   "artifact":"log","sha256":hashlib.sha256(fixture.read_bytes()).hexdigest()}
            receipt = {"version":1,"launch":"l","candidate":"c","risk":"R0","cases":[row]}
            check = lambda val: q.check_receipts(q.canonical(val), s, launch="l", candidate="c", risk=0,
                                                 evidence_root=root)
            self.assertEqual(check(receipt)["required_cases"],1)
            for bad in (dict(receipt, launch="old"),dict(receipt,candidate="other"),dict(receipt,cases=[]),
                        dict(receipt,cases=[dict(row, execution="test")]),dict(receipt,cases=[dict(row,result="claimed")]),
                        dict(receipt,cases=[dict(row,sha256="0"*64)]),dict(receipt,cases=[dict(row,artifact="../log")]),
                        dict(receipt,cases=[dict(row,id="wrong")]),dict(receipt,risk="R3"),
                        dict(receipt,cases=[dict(row,artifact="a\x00b")]),
                        dict(receipt,cases=[dict(row,artifact="a\nb")])):
                with self.subTest(bad=bad), self.assertRaises(q.Invalid):
                    check(bad)
            link = root/"link"
            link.symlink_to(fixture)
            with self.assertRaises(q.Invalid):
                check(dict(receipt,cases=[dict(row,artifact="link")]))
            fixture.write_text("changed")
            with self.assertRaises(q.Invalid):
                check(receipt)

    def test_explicit_failed_case_stops_but_missing_evidence_is_not_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            s=spec(policy())
            file=root/"log";file.write_text("retained result")
            row={"id":"diff","execution":"source","result":"observed_pass","artifact":file.name,
                 "sha256":q.digest(file.read_bytes())}
            receipt={"version":1,"launch":"l","candidate":"c","risk":"R0","cases":[row]}
            def verify(v): return q.check_receipts(q.canonical(v),s,launch="l",candidate="c",risk=0,evidence_root=root)
            self.assertEqual(verify(receipt)["required_cases"],1)
            for result in ("observed_fail","observed_failure"):
                with self.subTest(result=result), self.assertRaises(q.MandatoryCaseFailed):
                    verify(dict(receipt,cases=[dict(row,result=result)]))
            for result in ("claimed","skipped","unknown",None):
                with self.subTest(result=result), self.assertRaises(q.Invalid) as exc:
                    verify(dict(receipt,cases=[dict(row,result=result)]))
                self.assertNotIsInstance(exc.exception,q.MandatoryCaseFailed)
            with self.assertRaises(q.Invalid) as exc:verify(dict(receipt,cases=[]))
            self.assertNotIsInstance(exc.exception,q.MandatoryCaseFailed)

    def test_runtime_must_be_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            p = policy("R3")
            s = spec(p,"R3")
            rows = []
            for c in s["cases"]:
                file = root / c["id"]
                file.write_text("fixture")
                rows.append({"id": c["id"], "execution": sorted(q.EXECUTIONS[c["kind"]])[0],
                             "result":"observed_pass","artifact":file.name,"sha256":q.digest(file.read_bytes())})
            r = {"version":1,"launch":"l","candidate":"c","risk":"R3","cases":rows}
            self.assertEqual(q.check_receipts(q.canonical(r),s,launch="l",candidate="c",risk=3,
                                              evidence_root=root)["risk"],"R3")
            rows[-1]["execution"]="test"
            with self.assertRaises(q.Invalid):
                q.check_receipts(q.canonical(r),s,launch="l",candidate="c",risk=3,evidence_root=root)

    def test_semantic_receipt_digest_and_readonly_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            p=policy()
            s=spec(p,"R0",["diff","success"])
            spec_file=root/"dispatch.json"
            spec_file.write_bytes(q.canonical(s))
            receipt={"version":1,"launch":"a"*32,"candidate":"b"*64,"risk":"R0","cases":[]}
            for c in s["cases"]:
                f=root/(c["id"]+".txt")
                f.write_text("fixture")
                receipt["cases"].append({"id":c["id"],"execution":"source" if c["kind"]=="diff" else "test",
                                         "result":"observed_pass","artifact":f.name,"sha256":q.digest(f.read_bytes())})
            one=q.check_receipts(q.canonical(receipt),s,launch="a"*32,candidate="b"*64,risk=0,evidence_root=root)
            other=dict(receipt,cases=[dict(reversed(list(row.items()))) for row in reversed(receipt["cases"])])
            receipt_file=root/"receipts.json"
            receipt_file.write_text(json.dumps(dict(reversed(list(other.items()))),indent=4)+"\n")
            cli=[sys.executable,str(legacy.LAUNCHER.with_name("quality.py")),"check-receipts",
                 "--spec",str(spec_file),"--spec-sha256",q.digest(spec_file.read_bytes()),
                 "--policy-sha256",s["policy_sha256"],"--launch","a"*32,"--candidate","b"*64,
                 "--risk","R0","--evidence-root",str(root)]
            before={f.name:f.read_bytes() for f in root.iterdir()}
            checked=subprocess.run(cli,capture_output=True,text=True,check=True)
            parsed=json.loads(checked.stdout)
            self.assertEqual(parsed["receipt_sha256"],one["receipt_sha256"])
            self.assertEqual(parsed["status"],"receipt_ready_not_release_authorization")
            self.assertEqual({f.name:f.read_bytes() for f in root.iterdir()},before)
            receipt_file.write_text("{")
            refused=subprocess.run(cli,capture_output=True,text=True)
            self.assertEqual(refused.returncode,2)
            self.assertEqual(json.loads(refused.stdout)["status"],"receipt_blocked")

    def test_scheduler_dependencies_leases_and_independent_work(self):
        def task(id, path, state="queued", deps=(), heavy=0):
            return dict(id=id,repository="app" if path.startswith("app") else id,paths=[path],
                        state=state,depends_on=list(deps),resources={"heavy":heavy})
        tasks = [task("a","app", "running", heavy=1), task("b","app/ui"), task("c","docs"),
                 task("d","db", heavy=1), task("e","other",deps=("f",)), task("f","blocked","blocked")]
        self.assertEqual(q.select_ready(tasks,{"heavy":1}),["c"])
        tasks[0]["state"]="accepted"
        self.assertEqual(q.select_ready(tasks,{"heavy":1}),["b","c","d"])
        tasks[0]["depends_on"]=["b"];tasks[1]["depends_on"]=["a"]
        with self.assertRaises(q.Invalid):
            q.select_ready(tasks,{"heavy":1})
        tasks[0]["depends_on"]=[];tasks[1]["depends_on"]=[]
        tasks[0]["state"]=tasks[1]["state"]="running"
        with self.assertRaises(q.Invalid):
            q.select_ready(tasks,{"heavy":1})

    def test_bridge_ack_retains_quality_without_changing_legacy_shape(self):
        state=dict(launch_id="l",role="audit",slug="task",round=1,tree=Path("/test"),
                   branch="feature/task",candidate_id="c",outcome=b"fixture")
        verified=dict(verdict="accepted",closure="committed",audited_commit="commit")
        base=delegate.bridge_acknowledgement(state,verified)
        self.assertNotIn("quality",base)
        quality=dict(risk="R3",required_cases=12,receipt_sha256="1"*64,readiness="audited_candidate")
        upgraded=delegate.bridge_acknowledgement(state,dict(verified,quality=quality))
        self.assertEqual(upgraded,dict(base,quality=quality))

    def test_readiness_is_not_promotion(self):
        self.assertEqual(q.readiness_state(audited=True,integrated=False,private_pilot=False,released=False),
                         "audited_candidate")
        with self.assertRaises(q.Invalid):
            q.readiness_state(audited=True,integrated=False,private_pilot=True,released=False)


# Reuse the baseline's stand-in provider and real Git worktree setup without collecting
# its entire suite in this module. Stand-in receipt output is NOT a real provider test.
class QualityLauncherTests(unittest.TestCase):
    def setUp(self):
        self.fixture = legacy.LauncherTests("test_identity_candidate_changed_after_summary")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        # Install committed policy before dispatch/pinning, by replacing only the disposable worktree.
        self.p = policy()
        self.policy_path = f.tree/q.POLICY
        self.policy_path.write_bytes(q.canonical(self.p))
        f.git(f.tree,"add",q.POLICY)
        f.git(f.tree,"-c","user.name=t","-c","user.email=t@example.invalid","commit","-qm","Adopt policy")
        f.write_dispatch()
        self.spec_path = f.dispatch.with_suffix(".quality.json")
        self.spec_path.write_bytes(q.canonical(spec(self.p)))
        fake = f.root/"bin"/"claude"
        data = fake.read_text()
        data = data.replace("    (tree / 'app.txt').write_text('implemented\\n')",
                            "    (tree / 'app.txt').write_text('implemented\\n')\n    if mode == 'quality-security':\n        (tree / 'auth.py').write_text('invented\\n')",1)
        data = data.replace("    if mode == 'quality-security':\n        (tree / 'auth.py').write_text('invented\\n')",
                            "    if mode == 'quality-security':\n        (tree / 'auth.py').write_text('invented\\n')\n    if mode == 'quality-remove':\n        (tree / 'auth.py').unlink()")
        marker = "emit({'type': 'result', 'subtype': 'success', 'is_error': False})"
        patch = '''if role == 'audit' and mode.startswith('quality-') and mode != 'quality-missing':
    import hashlib
    launch = re.search(r'Handoff ID: ([a-f0-9]+)', identity)[1]
    candidate = re.search(r'Candidate: ([a-f0-9]+)', identity)[1]
    root = dispatch.with_suffix('.quality-evidence') / launch
    root.mkdir(parents=True)
    plan = json.loads(dispatch.with_suffix('.quality.json').read_text())
    rows = []
    for item in plan['cases']:
        log = root / (item['id'] + '.txt')
        log.write_text('synthetic observed output')
        rows.append(dict(id=item['id'], execution='source', result='observed_pass',
                         artifact=log.name, sha256=hashlib.sha256(log.read_bytes()).hexdigest()))
    if mode == 'quality-bad-hash': rows[0]['sha256'] = '0'*64
    if mode == 'quality-stale': candidate = '0'*64
    if mode == 'quality-unobserved': rows[0]['result'] = 'claimed'
    if mode == 'quality-failed': rows[0]['result'] = 'observed_fail'
    (root/'receipts.json').write_text(json.dumps(dict(version=1, launch=launch, candidate=candidate,
                                                       risk=plan['risk'], cases=rows)))
'''
        if marker not in data:
            raise AssertionError("Baseline fake provider changed")
        fake.write_text(data.replace(marker,patch+marker,1))

    def test_gate_success_through_launcher(self):
        f = self.fixture
        code, imp = f.launch("implement")
        self.assertEqual(code,0,imp)
        self.assertEqual(imp["quality"]["risk"],"R0")
        code, aud = f.launch("audit","quality-ok")
        self.assertEqual(code,0,aud)
        self.assertEqual(aud["quality"]["readiness"],"audited_candidate")
        self.assertIn("audited_commit",aud)

    def test_no_receipt_no_credit(self):
        f=self.fixture
        self.assertEqual(f.launch("implement")[0],0)
        code,aud=f.launch("audit","quality-missing")
        self.assertEqual(code,2,aud)
        self.assertNotIn("audited_commit",aud)
        self.assertIn("Quality gate blocked (evidence missing or invalid)",aud["reason"])
        self.assertEqual(aud["quality_status"],"receipt_blocked")
        self.assertIn("Preserve the implementation",aud["reason"])

    def test_reported_mandatory_failure_no_credit_and_not_receipt_repair(self):
        f=self.fixture
        self.assertEqual(f.launch("implement")[0],0)
        code,aud=f.launch("audit","quality-failed")
        self.assertEqual(code,2,aud)
        self.assertNotIn("audited_commit",aud)
        self.assertEqual(aud["quality_status"],"mandatory_case_failed")
        self.assertIn("mandatory case failed", aud["reason"])
        self.assertIn("Never relabel failure as pass", aud["reason"])

    def test_wrong_receipt_no_credit(self):
        for mode in ("quality-bad-hash","quality-stale","quality-unobserved"):
            with self.subTest(mode=mode):
                self.setUp()
                f=self.fixture
                self.assertEqual(f.launch("implement")[0],0)
                code,aud=f.launch("audit",mode)
                self.assertEqual(code,2,aud)
                self.assertNotIn("audited_commit",aud)
                self.assertIn("Quality gate blocked",aud["reason"])

    def test_tampered_spec_fails_before_audit(self):
        f=self.fixture
        self.assertEqual(f.launch("implement")[0],0)
        altered=spec(self.p)
        altered["cases"][0]["expected"]="weaker"
        self.spec_path.write_bytes(q.canonical(altered))
        code,aud=f.launch("audit","quality-ok")
        self.assertEqual(code,2,aud)
        self.assertIn("pinned quality",aud["reason"])
        self.assertFalse(list((f.dispatch.parent/"task.delegation").glob("*-audit-*")))

    def test_opt_in_rejects_unbound_native_implementation(self):
        f=self.fixture
        self.assertEqual(f.pin()[0],0)
        (f.tree/"app.txt").write_text("unbound native implementation")
        base=f.git(f.tree,"rev-parse","HEAD")
        f.dispatch.with_suffix(".summary.md").write_text(f"# Implementation summary: task — Round 1\nBase: {base}\n")
        code, reply=f.launch("audit","quality-ok")
        self.assertEqual(code,2,reply)
        self.assertIn("launcher-verified implementation receipt",reply["reason"])
        self.assertFalse((f.dispatch.parent/"task.delegation").exists())

    def test_opt_in_rejects_unbound_native_remediation(self):
        f=self.fixture
        self.assertEqual(f.launch("implement")[0],0)
        f.dispatch.write_text(f.dispatch.read_text().replace("Round 1","Round 2")+"Fix a thing\n")
        code,reply=f.launch("implement")
        self.assertEqual(code,2,reply)
        self.assertIn("launcher-verified remediation receipt",reply["reason"])

    def test_missing_policy_dispatch_stops_before_launch(self):
        f=self.fixture
        self.spec_path.unlink()
        code,reply=f.launch("implement")
        self.assertEqual(code,2,reply)
        self.assertFalse((f.dispatch.parent/"task.delegation").exists())

    def test_actual_diff_raises_floor_no_credit(self):
        f=self.fixture
        code,reply=f.launch("implement","quality-security")
        self.assertTrue((f.tree/"auth.py").is_file(),reply)
        self.assertEqual(code,2,reply)
        self.assertIn("R3 requires cases",reply["reason"])

    def test_risk_floor_persists_across_remediation(self):
        f = self.fixture
        self.spec_path.write_bytes(q.canonical(spec(self.p, kinds=q.FLOORS[3])))
        code, reply = f.launch("implement", "quality-security")
        self.assertEqual(code, 0, reply)
        self.assertEqual(reply["quality"]["risk"], "R3")
        self.assertEqual(f.launch("audit", "remediate")[0], 0)
        from test_remediation import write_fixture_plan
        write_fixture_plan(f)
        code, reply = f.launch("implement", "quality-remove")
        self.assertEqual(code, 0, reply)
        self.assertFalse((f.tree/"auth.py").exists())
        self.assertEqual(reply["quality"]["risk"], "R3")

    def test_round_cap(self):
        f=self.fixture
        self.assertEqual(f.launch("implement")[0],0)
        f.dispatch.write_text(f.dispatch.read_text().replace("Round 1","Round 4"))
        code,reply=f.launch("implement")
        self.assertEqual(code,2,reply)
        self.assertIn("round cap",reply["reason"])


if __name__ == "__main__":
    unittest.main()
