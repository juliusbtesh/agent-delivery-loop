"""Actual linked disposable repos + literal capture overlap; no native calls."""
from pathlib import Path
import json
import sys
import threading
import time
import tempfile
import unittest
from uuid import uuid4

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parent.parent/"skills/delivery-loop/scripts"),str(HERE.parent),str(HERE)]
import delegate
import scheduler
import protected_controller as c
import protected_native_capture as native
import protected_parallel_scheduler as parallel
import protected_closure_execute as closure
import test_role_snapshot_adapter as fixture
import inference_proposal as p
import check_request as q

COUNTS=[]
COUNT_LOCK=threading.Lock()


def fixed_check(case,logical,data):
    with COUNT_LOCK:COUNTS.append((case,logical))
    return case=="scope" and logical=="data" and data==b"approved invented data\n"


class LiteralDriver(native.NativeDriver):
    def __init__(self,profile,owner_profile_pin,blocked_tree):
        super().__init__(profile,owner_profile_pin=owner_profile_pin)
        self.barrier=threading.Barrier(2)
        self.intervals={}
        self.blocked_tree=blocked_tree
        self.literal_lock=threading.Lock()

    def capture(self,ctx,timeout):
        # Literal stand-in only, never genuine native capture/custody.
        started=time.monotonic_ns()
        if ctx.role=="implement":
            self.barrier.wait(timeout=8)
            time.sleep(.05)
        base={"protocol":p.PROTOCOL,"binding_sha256":p.sha(ctx.binding_bytes),
              "launch":ctx.snapshot.launch,"candidate":ctx.snapshot.candidate_id}
        if ctx.role=="implement":
            base.update(edits=[{"id":"data","before_sha256":ctx.binding()["files"][0]["sha256"],
                                "new_text":"approved invented data\n"}],summary="Literal overlap stand-in")
        else:
            base.update(verdict="cannot_verify" if ctx.snapshot.tree_path==self.blocked_tree else "accepted",
                        findings=[],requested_checks=[])
        session=uuid4().hex;response=json.dumps(base)
        rows=[{"type":"system","subtype":"init","session_id":session,"tools":[],"mcp_servers":[],"model":ctx.model},
              {"type":"assistant","session_id":session,"message":{"model":ctx.model,"content":[{"type":"text","text":response}]}},
              {"type":"result","subtype":"success","is_error":False,"session_id":session,
               "permission_denials":[],"result":response,"modelUsage":{ctx.model:{"inputTokens":10,"outputTokens":5,
               "cacheReadInputTokens":0,"cacheCreationInputTokens":0}}}]
        ended=time.monotonic_ns()
        with self.literal_lock:self.intervals[(ctx.snapshot.tree_path,ctx.role)]=(started,ended)
        return c.NativeCapture(b"\n".join(p.canon(r) for r in rows)+b"\n",0,True,
                               ctx.snapshot.launch,ctx.payload_sha256,ended-started,p.sha(b"literal no custody"))


class Parallel(unittest.TestCase):
    def test_actual_two_independent_repos_and_blocked_dependency(self):
        COUNTS.clear()
        temp=tempfile.TemporaryDirectory(dir="/private/tmp");self.addCleanup(temp.cleanup)
        root=Path(temp.name).resolve()
        source=p.sha(Path(__file__).read_bytes())
        tasks={};grants=[];jobs=[];leases={};initials={}
        for prefix in ("a","b","dependent"):
            f=fixture.PhaseTests();f.setUp();self.addCleanup(f.doCleanups)
            policy=p.canon({"version":1,"risk_rules":[{"path_prefix":"app.txt","risk":"R0"}],"max_remediation_rounds":1})
            f.write(f.task/"ADL_POLICY.json",policy)
            case={"id":"scope","kind":"diff","scenario":"Invented scope","expected":"Exact data","check":"fixed host"}
            spec=p.canon({"version":1,"risk":"R0","policy_sha256":p.sha(policy),"cases":[case]})
            f.write(f.dispatch/(fixture.SLUG+".quality.json"),spec)
            pin=f.common/"info/adl-task-pins"/("task--"+fixture.SLUG+".json")
            pinraw=p.canon({"worktree":str(f.task),"branch":fixture.BRANCH,"slug":fixture.SLUG})
            f.write(pin,pinraw)
            f.adapter.advance_declared_generation((c.roles.GenerationDelta(str(pin.relative_to(f.common)),None,p.sha(pinraw)),),
                                                  previous_generation=f.adapter.generation_id)
            store=f.adapter.broker.store
            registry=q.Registry.create(store,(q.RegisteredCheck("scope",p.sha(p.canon(case)),"fixed",source),))
            current=f.adapter.capture();tree=str(f.task)
            journal=f.root/"role-journal";journal.mkdir(mode=0o700)
            typed=f.root/"typed-journal";typed.mkdir(mode=0o700)
            writer=f.root/"writer";writer.mkdir(mode=0o700)
            tasks[tree]=c.Task(f.adapter,registry,journal,typed,current.manifest_id)
            initials[tree]=current
            leases[tree]=closure.WriterLease(writer,f.adapter)
            if prefix=="a":blocked_tree=tree
            if prefix=="dependent":dependent_tree=tree
            for role,model in (("implement","claude-sonnet-5-5"),("audit","claude-opus-5-5")):
                key=prefix+"-"+role
                dep=[prefix+"-implement"] if role=="audit" else (["a-audit"] if prefix=="dependent" else [])
                g=dict(job_id=key,role=role,provider="claude",model=model,effort="medium",timeout_seconds=45,
                    worktree=tree,slug=fixture.SLUG,repository_sha256=c.repo_identity(f.adapter),
                    task_pin_sha256=p.sha(pinraw),policy_sha256=p.sha(policy),spec_sha256=p.sha(spec),
                    check_registry_sha256=registry.ref.sha256,files={"data":"app.txt"},allow_local_closure=False)
                grants.append(g)
                jobs.append(dict(id=key,role=role,provider="claude",model=model,effort="medium",
                                 timeout_seconds=45,worktree=tree,slug=fixture.SLUG,depends_on=dep,
                                 paths=["app.txt"],resources={"sessions":1}))
        plan={"version":1,"continue_independent":True,"run_timeout_seconds":120,
              "resource_limits":{"sessions":2},"jobs":jobs}
        cap=delegate.protected_capability
        identity=cap.ControllerIdentity(c.CONTROLLER,p.sha(Path(c.__file__).read_bytes()))
        raw=cap.canonical({"protocol":cap.PROTOCOL,"controller":{"name":identity.name,"source_sha256":identity.source_sha256},
                           "scheduler_plan_sha256":cap.sha(cap.canonical(plan)),"session_limit":2,"grants":grants})
        ref=cap.sha(raw);registration=cap.from_owner_bytes(raw,owner_pin=ref,registered_controller=identity)
        evidence=root/"native-invented";evidence.mkdir(mode=0o700)
        profile=native.Profile("1"*64,root/"invented-account","2"*64,root/"invented-metadata","3"*64,
                               root/"invented-flags","4"*64,native.canon({k:[] for k in native.INVENTORY}),evidence,6)
        pp=p.sha(native.canon(profile.value()))
        driver=LiteralDriver(profile,pp,blocked_tree)
        runtime=c.HostRuntime(source,source,driver.capture,fixed_check,pp)
        owner_pin=c.sha(c.canon([ref,source,source,pp,sorted((k,v.manifest_id) for k,v in initials.items()),
                                "owner-authorized-bounded-native-egress"]))
        host=c.ProtectedController(registration,tasks,runtime,owner_runtime_pin=owner_pin,manifest_ref=ref)
        result=scheduler.execute(plan,root/"run",snapshot_runtime="protected-v1",capability_plan=ref,
            _protected_host=host,_parallel_writer_leases=leases,_parallel_owner_pin=parallel.parallel_pin(host,plan,leases))
        self.assertEqual(result["status"],"held_closure_required",result)
        self.assertEqual(result["peak_role_leases"],2,result)
        self.assertEqual(result["jobs"]["a-audit"]["result"]["status"],"held_review_required",result)
        self.assertEqual(result["jobs"]["b-audit"]["result"]["status"],"held_closure_required",result)
        self.assertEqual(result["jobs"]["dependent-implement"]["state"],"blocked",result)
        self.assertNotIn("lease",result["jobs"]["dependent-implement"])
        self.assertNotIn((dependent_tree,"implement"),driver.intervals)
        windows=[v for (tree,role),v in driver.intervals.items() if role=="implement"]
        self.assertEqual(len(windows),2)
        self.assertLess(max(v[0] for v in windows),min(v[1] for v in windows))
        for tree,role in driver.intervals:
            if role=="audit":
                self.assertLessEqual(driver.intervals[(tree,"implement")][1],driver.intervals[(tree,"audit")][0])
        # Existing global selector and host lease both reject simultaneous
        # active roles of the same repository, even when slots remain.
        tasks_same=[{"id":i,"repository":"same","depends_on":[],"paths":["app.txt"],
                     "resources":{"sessions":1},"state":"queued"} for i in ("x","y")]
        self.assertEqual(scheduler.quality.select_ready(tasks_same,{"sessions":2}),["x"])
        self.assertEqual(len(COUNTS),2)
        for tree,t in tasks.items():self.assertEqual(t.adapter.capture().refs,initials[tree].refs)
        self.assertFalse(result["authority"])
        self.assertIsNone(host._lease)


if __name__=="__main__":unittest.main(verbosity=2)
