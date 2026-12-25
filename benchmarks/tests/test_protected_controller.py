"""One actual linked-repository controller path; literal stream stand-in only.

No provider/credentials/network, no native audit/closure credit. This tests the
real host adapter, fixed checker, typed journal and ordinary scheduler route.
"""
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
import test_role_snapshot_adapter as fixture
import inference_proposal as p
import check_request as q

CALLS=[]
CHECKS=[]


def literal_capture(ctx, timeout):
    CALLS.append(ctx.role)
    base={"protocol":p.PROTOCOL,"binding_sha256":p.sha(ctx.binding_bytes),
          "launch":ctx.snapshot.launch,"candidate":ctx.snapshot.candidate_id}
    if ctx.role=="implement":
        base.update(edits=[{"id":"data","before_sha256":ctx.binding()["files"][0]["sha256"],
                            "new_text":"approved invented data\n"}],summary="Literal stand-in")
    elif CALLS.count("audit")==1:
        base.update(verdict="request_checks",findings=[],requested_checks=["scope"])
    else:
        base.update(verdict="accepted",findings=[],requested_checks=[])
    session=uuid4().hex
    response=json.dumps(base)
    rows=[{"type":"system","subtype":"init","session_id":session,"tools":[],"mcp_servers":[],"model":ctx.model},
          {"type":"assistant","session_id":session,"message":{"model":ctx.model,"content":[{"type":"text","text":response}]}},
          {"type":"result","subtype":"success","is_error":False,"session_id":session,
           "permission_denials":[],"result":response,"modelUsage":{ctx.model:{"inputTokens":10,"outputTokens":5,
          "cacheReadInputTokens":0,"cacheCreationInputTokens":0}}}]
    return c.NativeCapture(b"\n".join(p.canon(r) for r in rows)+b"\n",0,True,ctx.snapshot.launch,ctx.payload_sha256,1)


def fixed_check(case, logical, data):
    CHECKS.append((case,logical))
    return case=="scope" and logical=="data" and data==b"approved invented data\n"


class Controller(unittest.TestCase):
    def test_real_scheduler_controller_with_literal_streams(self):
        CALLS.clear(); CHECKS.clear()
        f=fixture.PhaseTests(); f.setUp(); self.addCleanup(f.doCleanups)
        policy=p.canon({"version":1,"risk_rules":[{"path_prefix":"app.txt","risk":"R0"}],"max_remediation_rounds":1})
        f.write(f.task/"ADL_POLICY.json",policy)
        f.git(f.task,"add","ADL_POLICY.json")
        f.git(f.task,"commit","-qm","owner-pinned policy baseline")
        case={"id":"scope","kind":"diff","scenario":"Bounded invented change","expected":"Exact invented data","check":"host fixed check"}
        spec=p.canon({"version":1,"risk":"R0","policy_sha256":p.sha(policy),"cases":[case]})
        f.write(f.dispatch/(fixture.SLUG+".quality.json"),spec)
        pin=f.common/"info/adl-task-pins"/("task--"+fixture.SLUG+".json")
        pinraw=p.canon({"worktree":str(f.task),"branch":fixture.BRANCH,"slug":fixture.SLUG})
        f.write(pin,pinraw)
        old=f.adapter.generation_id
        f.adapter.advance_declared_generation((c.roles.GenerationDelta(str(pin.relative_to(f.common)),None,p.sha(pinraw)),),
                                               previous_generation=old)
        store=f.adapter.broker.store
        source=p.sha(Path(__file__).read_bytes())
        registry=q.Registry.create(store,(q.RegisteredCheck("scope",p.sha(p.canon(case)),"fixed-check",source),))
        current=f.adapter.capture()
        root=f.root/"scheduler"
        journal=f.root/"role-journal"; journal.mkdir(mode=0o700)
        typed=f.root/"typed-journal"; typed.mkdir(mode=0o700)
        grants=[]; jobs=[]
        for role,model,dep in (("implement","claude-sonnet-5-5",[]),("audit","claude-opus-5-5",["implement"])):
            g=dict(job_id=role,role=role,provider="claude",model=model,effort="medium",timeout_seconds=45,
                   worktree=str(f.task),slug=fixture.SLUG,repository_sha256=c.repo_identity(f.adapter),
                   task_pin_sha256=p.sha(pinraw),policy_sha256=p.sha(policy),spec_sha256=p.sha(spec),
                   check_registry_sha256=registry.ref.sha256,files={"data":"app.txt"},allow_local_closure=(role=="audit"))
            grants.append(g)
            jobs.append(dict(id=role,role=role,provider=g["provider"],model=model,effort="medium",timeout_seconds=45,
                            worktree=g["worktree"],slug=g["slug"],depends_on=dep,paths=["app.txt"],resources={"sessions":1}))
        plan={"version":1,"continue_independent":True,"run_timeout_seconds":120,"resource_limits":{"sessions":1},"jobs":jobs}
        cap=delegate.protected_capability
        identity=cap.ControllerIdentity(c.CONTROLLER,p.sha(Path(c.__file__).read_bytes()))
        raw=cap.canonical({"protocol":cap.PROTOCOL,"controller":{"name":identity.name,"source_sha256":identity.source_sha256},
                           "scheduler_plan_sha256":cap.sha(cap.canonical(plan)),"session_limit":1,"grants":grants})
        ref=cap.sha(raw)
        registration=cap.from_owner_bytes(raw,owner_pin=ref,registered_controller=identity)
        runtime=c.HostRuntime(source,source,literal_capture,fixed_check)
        owner_pin=c.sha(c.canon([ref,source,source,None,[(str(f.task),current.manifest_id)],
                                "owner-authorized-bounded-native-egress"]))
        host=c.ProtectedController(registration,{str(f.task):c.Task(f.adapter,registry,journal,typed,current.manifest_id)},
                                   runtime,owner_runtime_pin=owner_pin,manifest_ref=ref)
        report=scheduler.execute(plan,root,snapshot_runtime="protected-v1",capability_plan=ref,_protected_host=host)
        self.assertEqual(report["status"],"held_closure_required",report)
        self.assertEqual(report["jobs"]["implement"]["state"],"implementation_candidate",report)
        self.assertEqual(report["jobs"]["audit"]["result"]["status"],"held_closure_required",report)
        self.assertEqual(CALLS,["implement","audit","audit"])
        self.assertEqual(CHECKS,[("scope","data")])
        self.assertEqual((f.task/"app.txt").read_bytes(),b"approved invented data\n")
        self.assertEqual(f.adapter.capture().refs,current.refs)
        self.assertFalse(report["authority"])
        record=host.audit_records[str(f.task)]
        self.assertIsNotNone(record["delivery"])
        import protected_closure as closure
        delivered=record["typed_journal"].verify_staged_continuation(f.adapter,record["original_binding"],
                    record["delivery"],record["binding"])
        self.assertTrue(p.parse(record["audit_ctx"].payload)["brief"].endswith(
                    closure.continuation_marker(record["original_binding"],record["binding"],
                                                record["delivery"],delivered["delivered"])))
        self.assertTrue(q.verify_prebound_inference(record["audit_ctx"],record["binding"],record["audit_prebind"]))
        self.assertTrue(q.verify_prebound_inference(record["previous_audit_ctx"],record["original_binding"],
                                                   record["previous_audit_prebind"]))
        self.assertIs(closure.capability,delegate.protected_capability)
        # Prospective closure interoperability only. These literal streams and
        # test custody pin are NOT actual native capture/owner authorization.
        implement, audit=registration.grants
        self.assertTrue(audit.allow_local_closure)
        grant=audit
        reg=registration
        def witness(ctx,seal,prebind,g):
            plan=p.verify_plan(ctx,seal)
            return {"provider":g.provider,"model":g.model,"effort":g.effort,
                    "launch":plan["binding"]["launch"],"session_sha256":p.sha(plan["session"].encode()),
                    "stream_sha256":plan["stream_sha256"],"seal":seal.sha256,
                    "prebound":prebind.value() if prebind else None}
        custody=closure.canon({"protocol":closure.PROTOCOL,"kind":"host-qualified-native-custody",
            "registration":reg.manifest_sha256,"repository":grant.repository_sha256,"task_pin":grant.task_pin_sha256,
            "implementation":witness(record["implementation_ctx"],record["implementation_seal"],None,implement),
            "audit":witness(record["audit_ctx"],record["audit_seal"],record["audit_prebind"],grant),
            "previous_audit":witness(record["previous_audit_ctx"],record["previous_audit_seal"],
                                    record["previous_audit_prebind"],grant),
            "original_prior":record["original_binding"].prior.value(),"current_prior":record["binding"].prior.value(),
            "evidence_sha256":closure.sha(b"literal test custody, no native claim"),"owed_checks":[]})
        journal=record["typed_journal"]; original=record["original_binding"]; current_binding=record["binding"]
        with journal.lock(current_binding) as fd:
            machine={"scope":journal._pointer(fd,journal._name(original,"observed")+"-scope").value()}
        owner=closure.owner_record(reg,grant,current_binding,record["implementation_seal"],record["audit_seal"],custody,machine)
        txn=closure.prepare(registration=reg,grant=grant,adapter=f.adapter,binding=current_binding,
            original=original,journal=journal,delivery=record["delivery"],implementation_ctx=record["implementation_ctx"],
            implementation_seal=record["implementation_seal"],audit_ctx=record["audit_ctx"],audit_seal=record["audit_seal"],
            audit_prebind=record["audit_prebind"],previous_audit_ctx=record["previous_audit_ctx"],
            previous_audit_seal=record["previous_audit_seal"],previous_audit_prebind=record["previous_audit_prebind"],
            custody_raw=custody,authenticated_custody_sha256=closure.sha(custody),owner_raw=owner,owner_pin=closure.sha(owner),
            observed_repository_sha256=grant.repository_sha256,observed_task_pin_sha256=grant.task_pin_sha256)
        plan_only=closure.parse(txn.raw)
        self.assertFalse(plan_only["closure"])
        self.assertFalse(plan_only["applied"])
        self.assertEqual(f.adapter.capture().refs,current.refs)

if __name__=="__main__":unittest.main(verbosity=2)
