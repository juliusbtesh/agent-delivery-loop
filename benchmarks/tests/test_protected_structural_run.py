"""Focused linked synthetic R3 orchestration, literal stream stand-ins only."""
import json
from pathlib import Path
import sys
import unittest
from uuid import uuid4

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent.parent/"skills/delivery-loop/scripts"))
sys.path.insert(0,str(HERE.parent))
sys.path.insert(0,str(HERE))
import delegate
import scheduler
import protected_controller as c
import protected_structural as st
import protected_structural_run as run
import test_role_snapshot_adapter as fixture
import inference_proposal as p
import check_request as q

CALLS=[]
ORACLE=[]


def capture(ctx,timeout):
    CALLS.append((ctx.role,ctx.snapshot.round))
    base={"protocol":p.PROTOCOL,"binding_sha256":p.sha(ctx.binding_bytes),"launch":ctx.snapshot.launch,
          "candidate":ctx.snapshot.candidate_id}
    if ctx.role=="implement":
        base.update(edits=[{"id":"data","before_sha256":ctx.binding()["files"][0]["sha256"],"new_text":"rejected\n"}],summary="literal first proposal")
    elif ctx.snapshot.round==1:
        base.update(verdict="remediation_needed",findings=[{"case":"security","evidence_id":"obs-security","detail":"literal actual fixture rejected"}],requested_checks=[])
    else:
        base.update(verdict="accepted",findings=[],requested_checks=[])
    sid=uuid4().hex;response=json.dumps(base)
    rows=[{"type":"system","subtype":"init","session_id":sid,"tools":[],"mcp_servers":[],"model":ctx.model},
      {"type":"assistant","session_id":sid,"message":{"model":ctx.model,"content":[{"type":"text","text":response}]}},
      {"type":"result","subtype":"success","is_error":False,"session_id":sid,"permission_denials":[],"result":response,
       "modelUsage":{ctx.model:{"inputTokens":10,"outputTokens":5,"cacheReadInputTokens":0,"cacheCreationInputTokens":0}}}]
    return c.NativeCapture(b"\n".join(p.canon(r) for r in rows)+b"\n",0,True,ctx.snapshot.launch,ctx.payload_sha256,1,p.sha(sid.encode()))


class LiteralDriver:
    def __init__(self,profile):self.profile_sha256=profile
    def capture(self,ctx,timeout):return capture(ctx,timeout)


def check(case,logical,data):
    return case!="security" or data==b"approved\n"


def oracle(identity,payload,case_ids,metrics,remaining):
    data=dict((n,b) for n,m,b in payload)["app.txt"];ORACLE.append(data)
    return st.OracleObservation(identity,tuple((k,check(k,"data",data),p.canon({"case":k,"data_sha":p.sha(data),"passed":check(k,"data",data)})) for k in case_ids),
       tuple((m.id,5,p.canon({"metric":m.id,"value":5})) for m in metrics),True)


class Structural(unittest.TestCase):
    def test_exact_linked_r3_reject_select_apply_fresh_audit(self):
        CALLS.clear();ORACLE.clear()
        f=fixture.PhaseTests(); f.setUp();self.addCleanup(f.doCleanups)
        policy=p.canon({"version":1,"risk_rules":[{"path_prefix":"app.txt","risk":"R3"}],"max_remediation_rounds":1})
        f.write(f.task/"ADL_POLICY.json",policy)
        cases=[{"id":k,"kind":k,"scenario":"Invented literal "+k,"expected":"Fixed data control","check":"host registered fixture check"}
               for k in p.quality.FLOORS[3]]
        spec=p.canon({"version":1,"risk":"R3","policy_sha256":p.sha(policy),"cases":cases})
        f.write(f.dispatch/(fixture.SLUG+".quality.json"),spec)
        pin=f.common/"info/adl-task-pins"/("task--"+fixture.SLUG+".json")
        pinraw=p.canon({"worktree":str(f.task),"branch":fixture.BRANCH,"slug":fixture.SLUG})
        f.write(pin,pinraw);f.adapter.advance_declared_generation((c.roles.GenerationDelta(str(pin.relative_to(f.common)),None,p.sha(pinraw)),),previous_generation=f.adapter.generation_id)
        store=f.adapter.broker.store;source=p.sha(Path(__file__).read_bytes())
        registry=q.Registry.create(store,tuple(q.RegisteredCheck(k["id"],p.sha(p.canon(k)),"fixed-check",source) for k in cases))
        initial=f.adapter.capture()
        journal=f.root/"role-journal";journal.mkdir(mode=0o700)
        typed=f.root/"typed-journal";typed.mkdir(mode=0o700)
        grants=[];jobs=[]
        for role,model,dep in (("implement","claude-sonnet-5-5",[]),("audit","claude-opus-5-5",["implement"])):
            g=dict(job_id=role,role=role,provider="claude",model=model,effort="medium",timeout_seconds=45,
                worktree=str(f.task),slug=fixture.SLUG,repository_sha256=c.repo_identity(f.adapter),task_pin_sha256=p.sha(pinraw),
                policy_sha256=p.sha(policy),spec_sha256=p.sha(spec),check_registry_sha256=registry.ref.sha256,
                files={"data":"app.txt"},allow_local_closure=False)
            grants.append(g);jobs.append(dict(id=role,role=role,provider="claude",model=model,effort="medium",timeout_seconds=45,
                worktree=g["worktree"],slug=g["slug"],depends_on=dep,paths=["app.txt"],resources={"sessions":1}))
        plan={"version":1,"continue_independent":True,"run_timeout_seconds":120,"resource_limits":{"sessions":1},"jobs":jobs}
        cap=delegate.protected_capability;identity=cap.ControllerIdentity(c.CONTROLLER,p.sha(Path(c.__file__).read_bytes()))
        raw=cap.canonical({"protocol":cap.PROTOCOL,"controller":{"name":identity.name,"source_sha256":identity.source_sha256},
            "scheduler_plan_sha256":cap.sha(cap.canonical(plan)),"session_limit":1,"grants":grants})
        ref=cap.sha(raw);registration=cap.from_owner_bytes(raw,owner_pin=ref,registered_controller=identity)
        # Literal stand-ins are NOT independent native telemetry or custody evidence.
        profile=p.sha(b"synthetic literal only")
        runtime=c.HostRuntime(source,source,LiteralDriver(profile).capture,check,profile)
        owner=p.sha(c.canon([ref,source,source,profile,[(str(f.task),initial.manifest_id)],"owner-authorized-bounded-native-egress",
                             ["explicit-r3-data-only",[(str(f.task),180)]]]))
        host=c.ProtectedController(registration,{str(f.task):c.Task(f.adapter,registry,journal,typed,initial.manifest_id,180)},
                                   runtime,owner_runtime_pin=owner,manifest_ref=ref)
        report=scheduler.execute(plan,f.root/"scheduler",snapshot_runtime="protected-v1",capability_plan=ref,_protected_host=host)
        self.assertEqual(report["jobs"]["audit"]["result"]["status"],"held_review_required",report)
        rec=host.audit_records[str(f.task)];grant=next(g for g in registration.grants if g.role=="audit")
        impl_grant=next(g for g in registration.grants if g.role=="implement")
        def row(g,ctx,seal,ptr,prebind):
            actual=p.verify_plan(ctx,seal)
            return dict(provider=g.provider,model=g.model,effort=g.effort,launch=ctx.snapshot.launch,session_sha256=q.sha(actual["session"].encode()),
                stream_sha256=actual["stream_sha256"],prompt_sha256=ctx.payload_sha256,seal=seal.sha256,role_result=ptr.value(),
                prebound=prebind.value() if prebind else None)
        first=rec["original_binding"]
        custody=q.seal(store,dict(protocol=st.PROTOCOL,kind="host-qualified-first-rejection-custody",
             registration=ref,repository=grant.repository_sha256,task_pin=grant.task_pin_sha256,initial=initial.manifest_id,binding=first.sha256,
             implementation=row(impl_grant,rec["implementation_ctx"],rec["implementation_seal"],first.prior,None),
             rejected_audit=row(grant,rec["audit_ctx"],rec["audit_seal"],rec["observation"],rec["audit_prebind"]),
             custody_complete=True,owed_checks=[]))
        metrics=[]
        for k in sorted(st.CATEGORIES):
            baseline=q.seal(store,{"protocol":st.PROTOCOL,"kind":"registered-baseline","initial":initial.manifest_id,
                    "policy":grant.policy_sha256,"spec":grant.spec_sha256,"registry":grant.check_registry_sha256,
                    "oracle":source,"metric":k,"unit":"fixture","value":10})
            metrics.append(st.Metric(k,k,"fixture","lower",10,10,baseline))
        alts=tuple(st.Alternative(k,(("data",q.Ref(store.put(v),len(v))),)) for k,v in (("repair",b"repair\n"),("alternative",b"approved\n")))
        rt=st.Runtime(source,oracle);metrics=tuple(metrics)
        owner=run.comparison_owner_bytes(host,grant,rt,metrics,alts,custody,30)
        comp=run.compare(host,grant,rt,metrics,alts,custody,custody.sha256,30,owner_raw=owner,owner_pin=q.sha(owner))
        self.assertEqual(q.sealed_value(store,comp.decision)["selected"],"alternative")
        owner2=run.apply_owner_bytes(comp)
        result=run.apply_and_review(comp,owner_raw=owner2,owner_pin=q.sha(owner2))
        self.assertEqual(q.sealed_value(store,result)["status"],"held_structural_closure_required")
        self.assertEqual(CALLS,[("implement",1),("audit",1),("audit",2)])
        self.assertEqual(ORACLE,[b"repair\n",b"approved\n",b"approved\n"])
        self.assertEqual((f.task/"app.txt").read_bytes(),b"approved\n")
        self.assertEqual((f.task/"BACKLOG.md").read_bytes(),b"# Backlog\n\n## phase-task\nStatus: Todo\n")
        self.assertEqual(f.adapter.capture().refs,initial.refs)
        with self.assertRaises(Exception):run.apply_and_review(comp,owner_raw=owner2,owner_pin=q.sha(owner2))


if __name__=="__main__":unittest.main(verbosity=2)
