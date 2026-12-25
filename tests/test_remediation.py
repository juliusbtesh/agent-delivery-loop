"""Focused host launcher gate, pure comparison fixtures; stand-in provider only."""
import hashlib,importlib.util,json,unittest,copy
from pathlib import Path
import test_quality as tq
R=Path(__file__).resolve().parents[1]/"skills/delivery-loop/scripts/remediation.py"
m=importlib.util.module_from_spec(importlib.util.spec_from_file_location("remediation",R));m.__spec__.loader.exec_module(m)
h=lambda x:hashlib.sha256(x.encode()).hexdigest()
def plan_for(binding,case_ids,structural=False):
    risk="low" if binding["quality_risk"]=="R0" else "elevated"
    t={"version":1,"category":"product","original":{"candidate_sha":binding["candidate"],"receipt_sha":binding["receipt_sha256"],"evidence_sha":binding["audit_sha256"],"criterion":case_ids[0],"expected_exit":0,"actual_exit":0,"semantic_observed":"fail","lifecycle":"ended","risk":risk},"correction":{"hypothesis":"one focused observed defect","scope":"same task and exact pinned cases","correction_sha":binding["dispatch_sha256"],"checks":[],"requested_replay":False,"retries_already":0,"authority":True,"current_readiness":True,"independent_review":True,"structural":structural,"alternatives":[],"selected_approach":None},"retained":[]}
    comp=None
    if structural:
        t["correction"]["alternatives"]=[{"id":i,"kind":i,"criterion":case_ids[0],"cost":"measured cost","risk":"same cases","complexity":"bounded design","evidence_sha":h(i)} for i in ("repair","alternative")]
        t["correction"]["selected_approach"]="alternative"
        metrics=[{"id":i,"category":i,"unit":"normalized fixture units","direction":"lower","baseline":10,"limit":12,"evidence_sha":h(i)} for i in ("resource","latency","cost","optimization")]
        comp={"metrics":metrics,"options":[{"id":i,"case_results":{c:{"result":"pass","evidence_sha":h(c+i)} for c in case_ids},"measurements":{x["id"]:{"value":v,"evidence_sha":h(x["id"]+i)} for x in metrics}} for i,v in (("repair",9),("alternative",8))]}
    return {"version":1,"binding":binding,"triage":t,"comparison":comp}

def write_fixture_plan(f,structural=False):
    pinpath=next(f.pin_folder().glob("*.json"));pin=json.loads(pinpath.read_text())
    rp=Path(str(pinpath)+".round");raw=rp.read_bytes();r=json.loads(raw)
    q=pin["quality"]
    binding=dict(r["remediation"],round=r["round"],receipt_sha256=hashlib.sha256(raw).hexdigest(),policy_sha256=q["policy_sha256"],spec_sha256=q["spec_sha256"],quality_risk=r["quality_risk"])
    p=plan_for(binding,[c["id"] for c in q["spec"]["cases"]],structural)
    target=Path(str(pinpath)+f".remediation-{r['round']}.json")
    target.write_text(json.dumps(p))
    if structural:
        root=Path(str(target)+".evidence");root.mkdir()
        for value in (*("repair","alternative","resource","latency","cost","optimization"),
            *(c+i for c in [x["id"] for x in q["spec"]["cases"]] for i in ("repair","alternative")),
            *(k+i for k in ("resource","latency","cost","optimization") for i in ("repair","alternative"))):
            (root/h(value)).write_bytes(value.encode())
    return p,target

class Compare(unittest.TestCase):
    def setUp(self):
        self.b={x:h(x) for x in ("candidate","audit_sha256","dispatch_sha256","receipt_sha256","policy_sha256","spec_sha256")}
        self.b.update(round=2,quality_risk="R3");self.ids=["security","correctness"]
        self.p=plan_for(self.b,self.ids,True)
    def test_selected_better_valid(self):self.assertTrue(m.check_plan(self.p,self.b,self.ids))
    def test_security_weakened_rejected(self):
        self.p["comparison"]["options"][1]["case_results"]["security"]["result"]="fail"
        with self.assertRaisesRegex(ValueError,"security/correctness"):m.check_plan(self.p,self.b,self.ids)
    def test_unknown_measurement_rejected(self):
        self.p["comparison"]["options"][1]["measurements"]["latency"]["value"]=None
        with self.assertRaisesRegex(ValueError,"unknown measurement"):m.check_plan(self.p,self.b,self.ids)
    def test_baseline_or_viable_repair_regression_rejected(self):
        for value in (11,9.5):
            p=copy.deepcopy(self.p);p["comparison"]["options"][1]["measurements"]["cost"]["value"]=value
            with self.assertRaisesRegex(ValueError,"regresses"):m.check_plan(p,self.b,self.ids)
    def test_missing_metric_case_option_or_risk_downgrade(self):
        for change in ("metric","case","option","risk"):
            p=copy.deepcopy(self.p)
            if change=="metric":del p["comparison"]["options"][1]["measurements"]["resource"]
            elif change=="case":del p["comparison"]["options"][1]["case_results"]["security"]
            elif change=="option":p["triage"]["correction"]["selected_approach"]="missing"
            else:p["triage"]["original"]["risk"]="low"
            with self.assertRaises(ValueError):m.check_plan(p,self.b,self.ids)
    def test_semantic_pass_reconcile_never_dispatch(self):
        self.p["triage"]["original"]["semantic_observed"]="pass"
        with self.assertRaisesRegex(ValueError,"reconcile"):m.check_plan(self.p,self.b,self.ids)
    def test_simple_correction_no_comparison(self):
        self.assertTrue(m.check_plan(plan_for(self.b,self.ids),self.b,self.ids))
    def test_unbound_or_no_authority_rejected(self):
        self.p["triage"]["correction"]["authority"]=False
        with self.assertRaisesRegex(ValueError,"authority"):m.check_plan(self.p,self.b,self.ids)
        self.p["triage"]["correction"]["authority"]=True;self.p["binding"]["audit_sha256"]=h("wrong")
        with self.assertRaisesRegex(ValueError,"bind"):m.check_plan(self.p,self.b,self.ids)
class Launcher(unittest.TestCase):
    def setUp(self):
        self.q=tq.QualityLauncherTests("test_gate_success_through_launcher")
        self.q.setUp();self.addCleanup(self.q.doCleanups);self.f=self.q.fixture
    def remediate(self):
        self.assertEqual(self.f.launch("implement")[0],0)
        self.assertEqual(self.f.launch("audit","remediate")[0],0)
    def test_normal_success_no_plan(self):
        self.assertEqual(self.f.launch("implement")[0],0)
        self.assertEqual(self.f.launch("audit","quality-ok")[0],0)
        self.assertFalse(list(self.f.pin_folder().glob("*.remediation-*.json")))
    def test_missing_plan_blocks_before_provider_then_one_correction(self):
        self.remediate()
        code,r=self.f.launch("implement");self.assertEqual(code,2,r);self.assertIn("plan required",r["reason"])
        write_fixture_plan(self.f)
        code,r=self.f.launch("implement");self.assertEqual(code,0,r)
        code,r=self.f.launch("implement");self.assertEqual(code,2,r);self.assertIn("consumed remediation transition",r["reason"])
        self.assertEqual(self.f.launch("audit","quality-ok")[0],0)
    def patch_budget_audit(self):
        fake=self.f.root/"bin"/"claude"
        s=fake.read_text();marker="emit({'type': 'result', 'subtype': 'success', 'is_error': False})"
        patch='''if role == 'audit' and mode in ('quality-budget-ok','quality-budget-bad'):
    from pathlib import Path
    import hashlib
    plan_sha = re.search(r'plan_sha256:([a-f0-9]+)', prompt)[1]
    measurements = {}
    for k in ('resource','latency','cost','optimization'):
        log = root / ('budget-' + k + '.txt')
        log.write_text('synthetic actual candidate metric')
        measurements[k] = dict(value=(10 if mode=='quality-budget-bad' and k=='cost' else 8),
                               artifact=log.name, sha256=hashlib.sha256(log.read_bytes()).hexdigest())
    (root/'remediation-measurements.json').write_text(json.dumps(dict(version=1, launch=launch, candidate=candidate,
            plan_sha256=plan_sha, measurements=measurements)))
'''
        assert marker in s
        fake.write_text(s.replace(marker,patch+marker,1))
    def test_actual_candidate_budget_required_and_not_worse(self):
        self.remediate();write_fixture_plan(self.f,True);self.assertEqual(self.f.launch("implement")[0],0)
        self.patch_budget_audit()
        code,r=self.f.launch("audit","quality-budget-bad")
        self.assertEqual(code,2,r);self.assertIn("actual candidate regresses",r["reason"])
        self.assertNotIn("audited_commit",r)
    def test_actual_candidate_budget_success(self):
        self.remediate();write_fixture_plan(self.f,True);self.assertEqual(self.f.launch("implement")[0],0)
        self.patch_budget_audit()
        code,r=self.f.launch("audit","quality-budget-ok")
        self.assertEqual(code,0,r)
    def test_actual_candidate_budget_missing_blocks(self):
        self.remediate();write_fixture_plan(self.f,True);self.assertEqual(self.f.launch("implement")[0],0)
        code,r=self.f.launch("audit","quality-ok")
        self.assertEqual(code,2,r);self.assertIn("actual budget proof blocked",r["reason"])
        self.assertNotIn("audited_commit",r)
    def test_prior_candidate_mutation_blocks_before_correction(self):
        self.remediate();write_fixture_plan(self.f,True)
        records=self.f.dispatch.parent/"task.delegation"
        before=len(list(records.glob("*.json")))
        (self.f.tree/"app.txt").write_text("changed after audited candidate")
        code,r=self.f.launch("implement");self.assertEqual(code,2,r);self.assertIn("audited candidate changed",r["reason"])
        self.assertEqual(len(list(records.glob("*.json"))),before)
    def test_protected_comparison_removed_after_correction_blocks_audit(self):
        self.remediate();_,target=write_fixture_plan(self.f,True)
        self.assertEqual(self.f.launch("implement")[0],0)
        records=self.f.dispatch.parent/"task.delegation"
        before=len(list(records.glob("*.json")))
        (Path(str(target)+".evidence")/h("alternative")).unlink()
        code,r=self.f.launch("audit","quality-ok");self.assertEqual(code,2,r);self.assertIn("comparison evidence",r["reason"])
        self.assertNotIn("audited_commit",r);self.assertEqual(len(list(records.glob("*.json"))),before)
    def test_unapproved_summary_edit_and_deletion_block(self):
        self.remediate();write_fixture_plan(self.f)
        summary=self.f.dispatch.with_suffix(".summary.md");original=summary.read_bytes()
        summary.write_text("changed after audit")
        code,r=self.f.launch("implement");self.assertEqual(code,2,r);self.assertIn("summary presence or bytes",r["reason"])
        summary.unlink()
        code,r=self.f.launch("implement");self.assertEqual(code,2,r);self.assertIn("summary presence or bytes",r["reason"])
        summary.write_bytes(original)
        self.assertEqual(self.f.launch("implement")[0],0)
    def test_verified_auditor_summary_deletion_is_legal(self):
        self.assertEqual(self.f.launch("implement")[0],0)
        fake=self.f.root/"bin"/"claude"
        s=fake.read_text()
        needle="+ 'Fix it\\n')"
        assert needle in s
        fake.write_text(s.replace(needle,needle+"; dispatch.with_suffix('.summary.md').unlink()",1))
        self.assertEqual(self.f.launch("audit","remediate")[0],0)
        self.assertFalse(self.f.dispatch.with_suffix(".summary.md").exists())
        write_fixture_plan(self.f)
        self.assertEqual(self.f.launch("implement")[0],0)
        self.assertEqual(self.f.launch("audit","quality-ok")[0],0)
    def test_corrective_dispatch_mutated_after_implementation_blocks_audit(self):
        self.remediate();write_fixture_plan(self.f,True);self.assertEqual(self.f.launch("implement")[0],0)
        self.f.dispatch.write_text(self.f.dispatch.read_text()+"Changed corrective prose.\n")
        code,r=self.f.launch("audit","quality-ok");self.assertEqual(code,2,r);self.assertIn("active dispatch",r["reason"]);self.assertNotIn("audited_commit",r)
    def test_pre_role_all_bound_inputs(self):
        self.remediate();p,target=write_fixture_plan(self.f,True)
        rp=Path(str(target).split(".remediation-")[0]+".round")
        audit=self.f.dispatch.with_suffix(".audit.md")
        summary=self.f.dispatch.with_suffix(".summary.md")
        tracked=self.f.tree/"app.txt"
        d=tq.delegate
        files=[self.f.dispatch,audit,summary,tracked,target,Path(str(target)+".evidence")/h("alternative"),self.q.policy_path,self.q.spec_path]
        for f in files:
            with self.subTest(file=f.name):
                old=f.read_bytes();f.write_bytes(old+b"\ncorrupt")
                try:
                    with self.assertRaises(d.Blocked):d.task_state("implement",str(self.f.tree),"task")
                finally:f.write_bytes(old)
        old=rp.read_bytes()
        for name,value in (("phase","audit-ready"),("round",3),("candidate","0"*64),("summary_sha256","0"*64),("summary_present",False),
                            ("dispatch_sha256","0"*64),("prior_audit_sha256","0"*64),("policy_sha256","0"*64),("spec_sha256","0"*64),
                            ("risk","R3"),("parent_receipt_sha256","0"*64),("plan_sha256","0"*64),("launch_id","0"*32),("transport","bridge"),("ready_receipt_sha256","0"*64),("host_parent_receipt_sha256","0"*64)):
            with self.subTest(field=name):
                obj=json.loads(old);obj["transition"][name]=value
                # Hash is intentionally recomputed: the protected sidecar still
                # binds exact prior ready receipt and live values.
                obj["transition_sha256"]=d.sha_bytes(d.quality.canonical(obj["transition"]))
                rp.write_bytes(d.quality.canonical(obj))
                try:
                    with self.assertRaises(d.Blocked):d.task_state("implement",str(self.f.tree),"task")
                finally:rp.write_bytes(old)
    def test_audit_dispatch_mutation_between_role_and_launch_blocks(self):
        self.remediate();write_fixture_plan(self.f,True);self.assertEqual(self.f.launch("implement")[0],0)
        d=tq.delegate;state=d.task_state("audit",str(self.f.tree),"task");d.prepare_closure(state)
        self.f.dispatch.write_text(self.f.dispatch.read_text()+"changed after role\n")
        with self.assertRaisesRegex(d.Blocked,"active dispatch"):d.mark_attempt(state)
    def test_bridge_claim_exact_once_and_wrong_id(self):
        self.remediate();write_fixture_plan(self.f,True)
        d=tq.delegate;client=d.task_state("implement",str(self.f.tree),"task")
        d.mark_attempt(client,"bridge")
        for wrong in (None,"0"*32):
            with self.assertRaises(d.Blocked):d.task_state("implement",str(self.f.tree),"task",bridge_launch=wrong)
        host=d.task_state("implement",str(self.f.tree),"task",bridge_launch=client["launch_id"])
        d.claim_bridge_transition(host)
        with self.assertRaises(d.Blocked):d.task_state("implement",str(self.f.tree),"task",bridge_launch=client["launch_id"])
        d.adopt_bridge_transition(client)
        self.assertEqual(client["transition"],host["transition"])
        self.assertEqual(client["transition"]["phase"],"correction-host-inflight")
    def test_audit_ready_bound_inputs_and_archived_parent(self):
        self.remediate();_,target=write_fixture_plan(self.f,True)
        self.assertEqual(self.f.launch("implement")[0],0)
        d=tq.delegate;rp=Path(str(target).split(".remediation-")[0]+".round")
        env=json.loads(rp.read_bytes())["transition"]; archive=Path(str(rp).removesuffix(".round")+".transitions")/env["parent_receipt_sha256"]
        for f in (self.f.dispatch,self.f.dispatch.with_suffix(".summary.md"),self.f.dispatch.with_suffix(".audit.md"),
                  self.f.tree/"app.txt",target,Path(str(target)+".evidence")/h("repair"),archive):
            old=f.read_bytes();f.write_bytes(old+b"\ncorrupt")
            try:
                with self.subTest(file=f.name),self.assertRaises(d.Blocked):d.task_state("audit",str(self.f.tree),"task")
            finally:f.write_bytes(old)
        raw=rp.read_bytes()
        for k,v in (("phase","correction-ready"),("candidate","0"*64),("summary_sha256","0"*64),("dispatch_sha256","0"*64),
                    ("prior_audit_sha256","0"*64),("plan_sha256","0"*64),("parent_receipt_sha256","0"*64),("risk","R3")):
            obj=json.loads(raw);obj["transition"][k]=v;obj["transition_sha256"]=d.sha_bytes(d.quality.canonical(obj["transition"]))
            rp.write_bytes(d.quality.canonical(obj))
            try:
                with self.subTest(field=k),self.assertRaises(d.Blocked):d.task_state("audit",str(self.f.tree),"task")
            finally:rp.write_bytes(raw)
    def test_audit_bridge_matching_claim_and_replayed_request(self):
        self.remediate();write_fixture_plan(self.f,True);self.assertEqual(self.f.launch("implement")[0],0)
        d=tq.delegate;client=d.task_state("audit",str(self.f.tree),"task");d.prepare_closure(client)
        d.mark_attempt(client,"bridge")
        for wrong in (None,"0"*32):
            with self.assertRaises(d.Blocked):d.task_state("audit",str(self.f.tree),"task",bridge_launch=wrong)
        host=d.task_state("audit",str(self.f.tree),"task",bridge_launch=client["launch_id"]);d.prepare_closure(host)
        d.claim_bridge_transition(host)
        with self.assertRaises(d.Blocked):d.task_state("audit",str(self.f.tree),"task",bridge_launch=client["launch_id"])
        d.adopt_bridge_transition(client)
        self.assertEqual(client["transition"],host["transition"])
        self.assertEqual(client["transition"]["phase"],"audit-host-inflight")
    def test_corrective_status_only_closure_is_legal(self):
        self.f.dispatched_with_backlog()
        fake=self.f.root/"bin"/"claude"
        s=fake.read_text();needle="if mode.startswith('bookkeeping'):"
        assert needle in s
        fake.write_text(s.replace(needle,"if mode.startswith('bookkeeping') or mode=='quality-bookkeeping':",1))
        self.remediate();write_fixture_plan(self.f)
        self.assertEqual(self.f.launch("implement")[0],0)
        reviewed=self.f.git(self.f.tree,"rev-parse","HEAD")
        code,r=self.f.launch("audit","quality-bookkeeping")
        self.assertEqual(code,0,r);self.assertEqual(r["audited_commit"],self.f.git(self.f.tree,"rev-parse","HEAD"))
        self.assertEqual(self.f.git(self.f.tree,"rev-parse","HEAD~1"),reviewed)
        self.assertEqual(self.f.git(self.f.tree,"show","HEAD:BACKLOG.md"),self.f.BACKLOG.replace("Status: ready","Status: done",1).strip())
    def test_failed_correction_ownership_never_ready(self):
        self.remediate();write_fixture_plan(self.f);code,r=self.f.launch("implement","fail")
        self.assertEqual(code,2,r)
        code,r=self.f.launch("implement")
        self.assertEqual(code,2,r);self.assertIn("consumed remediation transition",r["reason"])
    def test_mark_attempt_revalidates_prior_candidate(self):
        self.remediate();write_fixture_plan(self.f)
        d=tq.delegate
        state=d.task_state("implement",str(self.f.tree),"task")
        (self.f.tree/"app.txt").write_text("changed after gate")
        with self.assertRaisesRegex(d.Blocked,"audited candidate changed"):d.mark_attempt(state)
    def test_mark_attempt_revalidates_audit_comparison(self):
        self.remediate();_,target=write_fixture_plan(self.f,True)
        self.assertEqual(self.f.launch("implement")[0],0)
        d=tq.delegate
        state=d.task_state("audit",str(self.f.tree),"task");d.prepare_closure(state)
        (Path(str(target)+".evidence")/h("alternative")).unlink()
        with self.assertRaisesRegex(d.Blocked,"comparison evidence"):d.mark_attempt(state)
    def test_structural_missing_protected_comparison_evidence_blocks(self):
        self.remediate();p,target=write_fixture_plan(self.f,True)
        f=Path(str(target)+".evidence")/h("alternative");f.unlink()
        code,r=self.f.launch("implement");self.assertEqual(code,2,r);self.assertIn("comparison evidence",r["reason"])
    def test_structural_rejected_before_provider_then_valid(self):
        self.remediate();p,target=write_fixture_plan(self.f,True)
        p["comparison"]["options"][1]["measurements"]["cost"]["value"]=11
        target.write_text(json.dumps(p))
        code,r=self.f.launch("implement");self.assertEqual(code,2,r);self.assertIn("regresses",r["reason"])
        p["comparison"]["options"][1]["measurements"]["cost"]["value"]=8;target.write_text(json.dumps(p))
        self.assertEqual(self.f.launch("implement")[0],0)
if __name__=="__main__":unittest.main()
