"""Focused real small-command and deterministic projection validation, no provider or browser."""
import copy,hashlib,importlib.util,json,sys,tempfile,unittest
from pathlib import Path
import test_quality as tq
q=tq.q
p=Path(__file__).resolve().parents[1]/"skills/delivery-loop/scripts/r1_observe.py"
spec_import=importlib.util.spec_from_file_location("r1_observe",p)
r=importlib.util.module_from_spec(spec_import);spec_import.loader.exec_module(r)
H=lambda x:hashlib.sha256(x).hexdigest()
class Projections(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name).resolve()
        self.e=self.root/"evidence";self.e.mkdir();self.launch="a"*32;self.candidate="b"*64
        self.policy=tq.policy(risk="R1")
        self.rawspec=tq.spec(self.policy,risk="R1")
        self.argv=[sys.executable,"fixture.py"]
        self.fixture=self.root/"fixture.py"
        self.fixture.write_text('from pathlib import Path\nimport json\np=Path("evidence/count");p.write_text(str(int(p.read_text())+1) if p.exists() else "1")\nprint(json.dumps({"checks":{"success":True,"failure":False,"boundary":[375,768,1280],"recovery":0}}))\n')
        self.expected={"success":True,"failure":False,"boundary":[375,768,1280],"recovery":0}
        for c in self.rawspec["cases"]:
            if c["id"] in self.expected:
                d={"argv":self.argv,"pointer":"/checks/"+c["id"],"expect":self.expected[c["id"]],"execution":"runtime"}
                c["check"]=r.PREFIX+json.dumps(d,separators=(",",":"))
        self.spec=q.dispatch_from(q.canonical(self.rawspec),self.rawspec["policy_sha256"])
    def observed(self):
        rows=r.observe(self.spec,launch=self.launch,candidate=self.candidate,root=self.e,cwd=self.root,case_id="success")
        f=self.e/"diff.txt";f.write_text("independent source diff review")
        rows.append({"id":"diff","execution":"source","result":"observed_pass","artifact":f.name,"sha256":H(f.read_bytes())})
        return {"version":1,"launch":self.launch,"candidate":self.candidate,"risk":"R1","cases":rows}
    def verify(self,v, spec=None,risk=1):
        return q.check_receipts(q.canonical(v),spec or self.spec,launch=self.launch,candidate=self.candidate,risk=risk,evidence_root=self.e)
    def test_actual_once_distinct_projections_and_unchanged_schema(self):
        v=self.observed();self.assertEqual(self.verify(v)["required_cases"],5)
        self.assertEqual((self.e/"count").read_text(),"1")
        self.assertEqual(len({x["artifact"] for x in v["cases"]}),5)
        with self.assertRaisesRegex(ValueError,"already observed"):r.observe(self.spec,launch=self.launch,candidate=self.candidate,root=self.e,cwd=self.root,case_id="failure")
        self.assertEqual((self.e/"count").read_text(),"1")
    def test_duplicate_or_overlapping_pinned_pointer_blocked(self):
        for pointer in ("/checks/success","/checks/success/nested"):
            s=copy.deepcopy(self.rawspec)
            c=next(x for x in s["cases"] if x["id"]=="failure")
            d=r.descriptor(c);d["pointer"]=pointer;c["check"]=r.PREFIX+json.dumps(d)
            with self.assertRaisesRegex(ValueError,"Overlapping or duplicate"):q.dispatch_from(q.canonical(s),s["policy_sha256"])
    def test_forged_projection_actual_and_missing_artifact_rejected(self):
        v=self.observed();row=next(x for x in v["cases"] if x["id"]=="recovery")
        f=self.e/row["artifact"];data=json.loads(f.read_bytes());data["actual"]=False
        f.write_bytes(q.canonical(data));row["sha256"]=H(f.read_bytes())
        with self.assertRaisesRegex(ValueError,"Projection does not match"):self.verify(v)
        f.unlink()
        with self.assertRaisesRegex(ValueError,"missing"):self.verify(v)
    def test_integrity_checked_wrong_typed_actual_cannot_be_relabelled_pass(self):
        # Construct one consistent raw-run fixture with a wrong typed assertion. A matching
        # artifact hash and optimistic receipt cannot turn that actual observation into pass.
        v=self.observed()
        run_file=self.e/r.names(self.argv)[0]
        raw_file=self.e/r.names(self.argv)[1]
        obj=json.loads(raw_file.read_bytes());obj["checks"]["success"]=False
        raw_file.write_bytes(q.canonical(obj))
        run=json.loads(run_file.read_bytes());run["stdout_sha256"]=H(raw_file.read_bytes())
        run_file.write_bytes(q.canonical(run))
        row=next(x for x in v["cases"] if x["id"]=="success")
        path=self.e/row["artifact"]
        proj=json.loads(path.read_bytes());proj["run_sha256"]=H(run_file.read_bytes());proj["actual"]=False
        path.write_bytes(q.canonical(proj));row["sha256"]=H(path.read_bytes())
        # The failing case is first in the already-pinned shared group. The validator
        # rejects it on the actual typed value before any other projection can pass.
        with self.assertRaises(q.MandatoryCaseFailed):self.verify(v)

    def test_raw_stdout_tamper_rejected_even_receipt_hash_unchanged(self):
        v=self.observed();(self.e/r.names(self.argv)[1]).write_text('{"checks":{"success":true}}')
        with self.assertRaisesRegex(ValueError,"Raw stdout digest mismatch"):self.verify(v)
    def test_wrong_candidate_command_launch_or_nonzero_run_not_credit(self):
        v=self.observed();f=self.e/r.names(self.argv)[0];original=f.read_bytes()
        for key,value in (("candidate","c"*64),("launch","d"*32),("argv",["python3","other.py"]),("exit",2)):
            run=json.loads(original);run[key]=value;f.write_bytes(q.canonical(run))
            x=copy.deepcopy(v)
            for row in x["cases"]:
                if row["id"]=="diff":continue
                p=self.e/row["artifact"];obj=json.loads(p.read_bytes());obj["run_sha256"]=H(f.read_bytes());p.write_bytes(q.canonical(obj));row["sha256"]=H(p.read_bytes())
            with self.subTest(key=key),self.assertRaises(ValueError):self.verify(x)
    def test_actual_wrong_value_missing_and_prose_not_projected(self):
        for body in ('print("not structured proof")','print("{}")','print(\'{"checks":{"success":false}}\')'):
            t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);cwd=Path(t.name).resolve();root=cwd/"e";root.mkdir()
            (cwd/"fixture.py").write_text(body)
            with self.subTest(body=body),self.assertRaises(ValueError):r.observe(self.spec,launch=self.launch,candidate=self.candidate,root=root,cwd=cwd,case_id="success")
            self.assertTrue((root/r.attempt_name(self.argv)).exists())
            self.assertFalse(list(root.glob("*.projection.json")))
    def test_nonzero_actual_exit_preserved_no_replay(self):
        self.fixture.write_text('print(\'{"checks":{"success":true}}\');raise SystemExit(2)')
        with self.assertRaisesRegex(ValueError,"exited nonzero"):r.observe(self.spec,launch=self.launch,candidate=self.candidate,root=self.e,cwd=self.root,case_id="success")
        self.assertEqual(json.loads((self.e/r.names(self.argv)[0]).read_bytes())["exit"],2)
        with self.assertRaisesRegex(ValueError,"already observed"):r.observe(self.spec,launch=self.launch,candidate=self.candidate,root=self.e,cwd=self.root,case_id="success")
    def test_r2_r3_and_risk_elevation_block_projections(self):
        v=self.observed()
        for risk in ("R2","R3"):
            s=tq.spec(self.policy,risk=risk)
            for c in s["cases"]:
                if c["id"] in self.expected:c["check"]=next(x["check"] for x in self.rawspec["cases"] if x["id"]==c["id"])
            with self.assertRaisesRegex(ValueError,"R1"):q.dispatch_from(q.canonical(s),s["policy_sha256"])
        with self.assertRaises(ValueError):self.verify(v,risk=2)
    def test_prose_aggregate_and_shell_not_accepted(self):
        for change in ("aggregate","shell"):
            s=copy.deepcopy(self.rawspec);c=next(x for x in s["cases"] if x["id"]=="success");d=r.descriptor(c)
            if change=="aggregate":d["pointer"]="/passed"
            else:d["argv"]=["bash","-c","echo true"]
            c["check"]=r.PREFIX+json.dumps(d)
            with self.subTest(change=change),self.assertRaises(ValueError):q.dispatch_from(q.canonical(s),s["policy_sha256"])
    def test_unmapped_case_cannot_relabel_a_projection(self):
        v=self.observed();row=next(x for x in v["cases"] if x["id"]=="recovery")
        other=next(x for x in v["cases"] if x["id"]=="success")
        self.assertNotEqual(row["artifact"],other["artifact"])
        f=self.e/row["artifact"];f.write_bytes((self.e/other["artifact"]).read_bytes());row["sha256"]=H(f.read_bytes())
        with self.assertRaisesRegex(ValueError,"Projection does not match"):self.verify(v)
class BoundsAndDuplicate(unittest.TestCase):
    def test_actual_output_and_time_bound(self):
        with tempfile.TemporaryDirectory() as t:
            cwd=Path(t).resolve();old_limit,old_time=r.LIMIT,r.TIMEOUT
            try:
                r.LIMIT=64
                (cwd/"large.py").write_text("print('x'*1024)")
                with self.assertRaisesRegex(ValueError,"exceeded bound"):r.run_bounded([sys.executable,"large.py"],cwd)
                r.LIMIT=old_limit;r.TIMEOUT=.05
                (cwd/"slow.py").write_text("import time;time.sleep(5)")
                with self.assertRaisesRegex(ValueError,"timed out"):r.run_bounded([sys.executable,"slow.py"],cwd)
            finally:r.LIMIT=old_limit;r.TIMEOUT=old_time
    def _check_cross_command_observation(self,second_source,duplicate=True):
        with tempfile.TemporaryDirectory() as t:
            cwd=Path(t).resolve();root=cwd/"e";root.mkdir()
            (cwd/"first.py").write_text("import json; print(json.dumps({'checks':{'x':True,'y':True}}))")
            (cwd/"second.py").write_text(second_source)
            policy=tq.policy(risk="R1");s=tq.spec(policy,risk="R1")
            choices=[("first.py","x"),("first.py","y"),("second.py","x"),("second.py","y")]
            for c in s["cases"]:
                if c["id"]=="diff":continue
                f,k=choices.pop(0);c["check"]=r.PREFIX+json.dumps({"argv":[sys.executable,f],"pointer":"/checks/"+k,"expect":True,"execution":"runtime"},separators=(",",":"))
            s=q.dispatch_from(q.canonical(s),s["policy_sha256"])
            rows=r.observe(s,launch="a"*32,candidate="b"*64,root=root,cwd=cwd,case_id="success")
            rows+=r.observe(s,launch="a"*32,candidate="b"*64,root=root,cwd=cwd,case_id="boundary")
            file=root/"diff.txt";file.write_text("reviewed")
            rows.append({"id":"diff","execution":"source","result":"observed_pass","artifact":file.name,"sha256":H(file.read_bytes())})
            def verify():return q.check_receipts(q.canonical({"version":1,"launch":"a"*32,"candidate":"b"*64,"risk":"R1","cases":rows}),s,launch="a"*32,candidate="b"*64,risk=1,evidence_root=root)
            if duplicate:
                with self.assertRaisesRegex(ValueError,"Duplicate semantic observation"):verify()
            else:self.assertEqual(verify()["required_cases"],5)
    def test_identical_raw_observation_across_two_commands_not_new_coverage(self):
        self._check_cross_command_observation("import json; print(json.dumps({'checks':{'x':True,'y':True}}))")
    def test_reformatted_semantically_identical_observation_not_new_coverage(self):
        self._check_cross_command_observation("import json; print(json.dumps({'checks':{'y':True,'x':True}},indent=4))")
    def test_distinct_typed_document_remains_valid(self):
        self._check_cross_command_observation("import json; print(json.dumps({'checks':{'x':True,'y':True},'fixture':'other'}))",duplicate=False)
class LauncherIntegration(unittest.TestCase):
    def setUp(self):
        self.q=tq.QualityLauncherTests("test_gate_success_through_launcher");self.q.setUp();self.addCleanup(self.q.doCleanups)
        self.f=self.q.fixture
        script=self.f.tree/"fixture.py"
        script.write_text('import json\nfrom pathlib import Path\nassert Path("app.txt").read_text()=="implemented\\n"\nprint(json.dumps({"checks":{"success":True,"failure":False,"boundary":200,"recovery":True}}))\n')
        self.f.git(self.f.tree,"add","fixture.py");self.f.git(self.f.tree,"commit","-qm","Pinned fixture")
        self.f.write_dispatch()
        s=tq.spec(self.q.p,risk="R1")
        argv=[sys.executable,"fixture.py"]
        for c in s["cases"]:
            if c["id"]!="diff":
                c["check"]=r.PREFIX+json.dumps({"argv":argv,"pointer":"/checks/"+c["id"],"expect":{"success":True,"failure":False,"boundary":200,"recovery":True}[c["id"]],"execution":"runtime"},separators=(",",":"))
        self.q.spec_path.write_bytes(q.canonical(s))
        fake=self.f.root/"bin"/"claude";data=fake.read_text()
        marker="emit({'type': 'result', 'subtype': 'success', 'is_error': False})"
        patch=f"""if role == 'audit' and mode=='quality-shared':
    proc=subprocess.run([sys.executable,'-B',{str(Path(__file__).resolve().parents[1]/"skills/delivery-loop/scripts/r1_observe.py")!r},'--spec',str(dispatch.with_suffix('.quality.json')),
        '--spec-sha256',hashlib.sha256(dispatch.with_suffix('.quality.json').read_bytes()).hexdigest(),'--policy-sha256',plan['policy_sha256'],'--risk','R1',
        '--launch',launch,'--candidate',candidate,'--evidence-root',str(root),'--worktree',str(tree),'--case-id','success'],capture_output=True,text=True)
    if proc.returncode: raise RuntimeError(proc.stdout+proc.stderr)
    observed=json.loads(proc.stdout)['cases']
    receipts=json.loads((root/'receipts.json').read_text());receipts['cases']=[x for x in receipts['cases'] if x['id']=='diff']+observed
    (root/'receipts.json').write_text(json.dumps(receipts))
"""
        fake.write_text(data.replace(marker,patch+marker,1))
    def test_actual_launcher_receipt_projection_path(self):
        code,res=self.f.launch("implement");self.assertEqual(code,0,res)
        code,res=self.f.launch("audit","quality-shared");self.assertEqual(code,0,res)
        self.assertEqual(res["quality"]["required_cases"],5)
        roots=list(self.f.dispatch.with_suffix(".quality-evidence").glob("*"))
        self.assertEqual(sum(len(list(x.glob("*.run.json"))) for x in roots),1)
        self.assertEqual(sum(len(list(x.glob("*.projection.json"))) for x in roots),4)
if __name__=="__main__":unittest.main()
