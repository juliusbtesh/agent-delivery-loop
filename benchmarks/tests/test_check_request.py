"""Typed request policy on actual disposable linked Git snapshot + host data facts."""
import dataclasses
import json
import inspect
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_request as c
import inference_proposal as p
import test_role_snapshot_adapter as fixture
from test_inference_proposal import stream, common, skill

CASES = tuple({"id":name, "kind":kind, "scenario":scenario,
               "expected":expected, "check":"registered host queue check"}
              for name,kind,scenario,expected in (
    ("scope","diff","ordinary queue configuration","exact scope"),
    ("success","success","queue fits capacity","used <= capacity"),
    ("failure","failure","reject invalid input","bad data denied"),
    ("boundary","boundary","positive capacity","capacity > 0"),
    ("recovery","recovery","repeat after bad input","restored result")))
def queue_observe(raw, case):
    data=json.loads(raw)
    passed=(len(data["queue"])<=data["capacity"] if case=="success" else data["capacity"]>0)
    return {"case":case,"source_sha256":c.sha(raw),"used":len(data["queue"]),
            "capacity":data["capacity"],"observed_pass":passed},passed

# Pin the exact host check implementation used by this test, not a model
# description or imagined executor.
EXECUTOR_SHA = c.sha(inspect.getsource(queue_observe).encode())
DATA = {"queue":["alpha","beta"],"capacity":1}
J = "3"*32


class CheckRequestTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.PhaseTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        policy=(self.f.task/"ADL_POLICY.json").read_bytes()
        self.spec=c.canon({"version":1,"risk":"R1","policy_sha256":c.sha(policy),"cases":list(CASES)})
        self.f.write(self.f.dispatch/(fixture.SLUG+".quality.json"),self.spec)
        self.f.before_audit()
        # Invented non-CSV queue configuration under existing host-only snapshot.
        self.f.write(self.f.task/"app.txt",c.canon(DATA))
        view=self.f.adapter.capture()
        self.store=view._store
        self.prior=c.seal(self.store,{"kind":"synthetic-host-prior","candidate":view.candidate_id,
                                     "authority":False})
        self.registry=c.Registry.create(self.store,tuple(c.RegisteredCheck(row["id"],c.sha(c.canon(row)),
                       "host-queue-check",EXECUTOR_SHA) for row in CASES))
        self.binding=c.capture(self.f.adapter,self.registry,self.prior)
        path=self.f.root/"checks";path.mkdir(mode=0o700)
        self.journal=c.Journal(path)

    def request(self,*ids,binding=None):
        return c.canon(c.request_for(binding or self.binding,list(ids)))

    def observe(self, case, binding=None, register=True):
        # Actual fixed host calculation from immutable bytes, no provider or
        # arbitrary command. One negative and one positive machine observation.
        binding=binding or self.binding
        raw=binding.snapshot.lookup("product","app.txt")
        facts,passed=queue_observe(raw,case)
        artifact=c.seal(self.store,facts)
        observation=c.seal(self.store,c.observation_value(binding,case,artifact,passed,
                                    c.sha(c.canon(["actual-host-queue-observation",case,c.sha(raw)]))))
        if register:self.journal.register_observed(self.f.adapter,binding,case,observation)
        return artifact,observation,passed

    def no_request_marker(self):
        self.assertFalse(any(p.name.startswith("request-") for p in self.journal.path.iterdir()))

    def test_actual_negative_and_positive_evidence_delivery_fresh_continuation(self):
        refs=self.f.git(self.f.task,"show-ref")
        _,a,pa=self.observe("success")
        _,b,pb=self.observe("boundary")
        self.assertFalse(pa);self.assertTrue(pb)
        raw=self.request("success","boundary")
        delivered,value=self.journal.resolve(self.f.adapter,self.binding,raw)
        self.assertEqual(value["status"],"delivered_continuation_required")
        self.assertEqual([e["id"] for e in value["delivered"]],["boundary","success"])
        self.assertEqual([e["observed_pass"] for e in value["delivered"]],[True,False])
        self.assertEqual([e["observation"] for e in value["delivered"]],[b.value(),a.value()])
        self.assertTrue(all(value[k] is False for k in ("checks_executed","authority","audit_credit","closure")))
        with self.assertRaisesRegex(c.Hold,"fulfilled"):
            self.journal.resolve(self.f.adapter,self.binding,raw)
        with self.assertRaises(ValueError):
            self.f.adapter._stage_check_continuation(self.f.adapter.profile,self.binding.snapshot)
        fresh,rows=self.journal.continue_audit(self.f.adapter,self.binding,delivered)
        self.assertEqual(rows,value["delivered"])
        self.assertEqual(fresh.prior,delivered)
        self.assertNotEqual(fresh.snapshot.launch,self.binding.snapshot.launch)
        self.assertRegex(fresh.snapshot.launch,r"^[a-f0-9]{32}$")
        self.assertEqual(fresh.source_sha256,self.binding.source_sha256)
        self.assertEqual(fresh.generation_key,self.binding.generation_key)
        self.assertEqual(fresh.snapshot.candidate_id,self.binding.snapshot.candidate_id)
        self.assertNotEqual(fresh.sha256,self.binding.sha256)
        with self.assertRaisesRegex(c.Hold,"fulfilled"):
            self.journal.resolve(self.f.adapter,fresh,self.request("scope",binding=fresh))
        with self.assertRaises(c.Hold):
            self.journal.continue_audit(self.f.adapter,fresh,delivered)
        self.assertEqual(self.f.git(self.f.task,"show-ref"),refs)
        self.assertEqual((self.f.task/"app.txt").read_bytes(),c.canon(DATA))
        self.assertFalse((self.f.dispatch/(fixture.SLUG+".audit.md")).exists())
        self.assertIn("Status: Todo",(self.f.task/"BACKLOG.md").read_text())
        self.assertEqual(self.f.adapter.profile.phase,"before_audit")

    def test_missing_means_registered_execution_hold_then_explicit_one_time_delivery(self):
        _,_,_=self.observe("boundary")
        raw=self.request("boundary","success")
        hold,value=self.journal.resolve(self.f.adapter,self.binding,raw)
        self.assertEqual(value["status"],"registered_execution_required_hold")
        self.assertEqual(value["required"],[{"id":"success","executor_id":"host-queue-check","executor_sha256":EXECUTOR_SHA}])
        self.assertIs(value["checks_executed"],False)
        self.assertNotIn("delivered",value)
        with self.assertRaisesRegex(c.Hold,"pending receipt required"):
            self.journal.resolve(self.f.adapter,self.binding,raw)
        with self.assertRaisesRegex(c.Hold,"still required"):
            self.journal.resolve(self.f.adapter,self.binding,raw,pending=hold)
        self.observe("success")  # explicit trusted host execution outside resolve
        forged=c.seal(self.store,dict(value,authority=True))
        with self.assertRaises(c.Hold):
            self.journal.resolve(self.f.adapter,self.binding,raw,pending=forged)
        result,delivery=self.journal.resolve(self.f.adapter,self.binding,raw,pending=hold)
        self.assertEqual(delivery["previous_hold"],hold.value())
        self.assertEqual(delivery["status"],"delivered_continuation_required")
        self.assertNotEqual(result,hold)
        with self.assertRaises(c.Hold):self.journal.resolve(self.f.adapter,self.binding,raw,pending=hold)

    def test_unregistered_machine_object_cannot_satisfy_request(self):
        self.observe("success",register=False)
        _,value=self.journal.resolve(self.f.adapter,self.binding,self.request("success"))
        self.assertEqual(value["status"],"registered_execution_required_hold")
        self.assertEqual([r["id"] for r in value["required"]],["success"])

    def test_unknown_id_duplicate_path_command_and_foreign_binding_hold(self):
        good=c.request_for(self.binding,["success"])
        for bad in (dict(good,requested_checks=["unknown"]),dict(good,requested_checks=["success","success"]),
                    dict(good,command="forbidden"),dict(good,path="/invented/foreign"),
                    dict(good,role="implement"),dict(good,launch="9"*32),
                    dict(good,candidate="0"*64),dict(good,binding_sha256="0"*64)):
            with self.assertRaises(c.Hold):
                self.journal.resolve(self.f.adapter,self.binding,c.canon(bad))
        duplicate=c.canon(good).replace(b'"kind":"request_checks"',b'"kind":"request_checks","kind":"request_checks"')
        with self.assertRaises(c.Hold):self.journal.resolve(self.f.adapter,self.binding,duplicate)
        self.no_request_marker()

    def test_actual_source_and_all_ref_drift_hold_before_delivery(self):
        raw=self.request("success")
        self.observe("success")
        self.f.write(self.f.task/"app.txt",c.canon(dict(DATA,capacity=8)))
        with self.assertRaises(ValueError):
            self.journal.resolve(self.f.adapter,self.binding,raw)
        self.no_request_marker()
        self.f.write(self.f.task/"app.txt",c.canon(DATA))
        self.f.git(self.f.task,"branch","unexpected")
        with self.assertRaises(ValueError):self.journal.resolve(self.f.adapter,self.binding,raw)
        self.no_request_marker()
        self.f.git(self.f.task,"branch","-D","unexpected")
        self.f.git(self.f.task,"tag","unexpected-tag")
        with self.assertRaises(ValueError):self.journal.resolve(self.f.adapter,self.binding,raw)
        self.no_request_marker()

    def test_exact_policy_spec_registry_prior_and_foreign_evidence(self):
        _,observation,_=self.observe("success",register=False)
        value=c.sealed_value(self.store,observation)
        for bad in (dict(value,scope_sha256="f"*64),dict(value,executor_sha256="f"*64),
                    dict(value,check_id="boundary"),dict(value,audit_credit=True),
                    dict(value,executed=False),dict(value,artifact={"sha256":"f"*64,"size":1})):
            with self.assertRaises(ValueError):
                self.journal.register_observed(self.f.adapter,self.binding,"success",c.seal(self.store,bad))
        changed_registry=c.Registry.create(self.store,(c.RegisteredCheck("success","f"*64,"host-queue-check",EXECUTOR_SHA),))
        with self.assertRaises(c.Hold):c.capture(self.f.adapter,changed_registry,self.prior)
        other_prior=c.seal(self.store,{"kind":"other-prior","authority":False})
        other=c.capture(self.f.adapter,self.registry,other_prior)
        with self.assertRaises(c.Hold):
            self.journal.register_observed(self.f.adapter,other,"success",observation)
        changed=json.loads(self.spec)
        changed["cases"][0]["expected"]="different"
        self.f.write(self.f.dispatch/(fixture.SLUG+".quality.json"),c.canon(changed))
        with self.assertRaises(ValueError):self.journal.resolve(self.f.adapter,self.binding,self.request("success"))
        self.no_request_marker()

    def test_pending_request_cannot_register_evidence_for_changed_source_or_other_id(self):
        hold,_=self.journal.resolve(self.f.adapter,self.binding,self.request("success"))
        _,foreign,_=self.observe("boundary",register=False)
        with self.assertRaisesRegex(c.Hold,"outside held request"):
            self.journal.register_observed(self.f.adapter,self.binding,"boundary",foreign)
        self.f.write(self.f.task/'app.txt',c.canon(dict(DATA,capacity=2)))
        changed=c.capture(self.f.adapter,self.registry,self.prior)
        _,other,_=self.observe("success",binding=changed,register=False)
        with self.assertRaises(c.Hold):
            self.journal.register_observed(self.f.adapter,changed,"success",other)
        with self.assertRaises(c.Hold):
            self.journal.resolve(self.f.adapter,changed,self.request("success",binding=changed),pending=hold)

    def test_inference_adapter_keeps_nonterminal_and_refuses_blocking_findings(self):
        ctx=p.prepare(self.binding.snapshot,"audit","claude-opus-5-5",(p.FileRef("app","app.txt"),),
                      tuple(sorted(row["id"] for row in CASES)),brief="Invented queue data only.",
                      skill=skill("audit"))
        # Literal synthetic parser input, never actual provider telemetry.
        response=dict(common(ctx),verdict="request_checks",findings=[],requested_checks=["success"])
        prebound=c.prebind_inference(ctx,self.binding)
        sealed=p.seal_plan(ctx,stream(ctx,response))
        typed=c.from_inference_plan(ctx,sealed,self.binding,prebound)
        other_prior=c.seal(self.store,{"kind":"different-prior","authority":False})
        other_binding=c.capture(self.f.adapter,self.registry,other_prior)
        with self.assertRaisesRegex(c.Hold,"prebound"):
            c.from_inference_plan(ctx,sealed,other_binding,prebound)
        self.assertEqual(c.parse_request(self.binding,typed),c.request_for(self.binding,["success"]))
        artifact,_,_=self.observe("success")
        ctx2=p.prepare(self.binding.snapshot,"audit","claude-opus-5-5",(p.FileRef("app","app.txt"),),
                       tuple(sorted(row["id"] for row in CASES)),brief="Invented queue data only.",
                       skill=skill("audit"),evidence=(p.EvidenceRef("obs","success",artifact.sha256,artifact.size),))
        blocked=dict(common(ctx2),verdict="request_checks",requested_checks=["boundary"],
                     findings=[{"case":"success","evidence_id":"obs","detail":"Queue capacity failed."}])
        with self.assertRaisesRegex(c.Hold,"blocking findings"):
            c.from_inference_plan(ctx2,p.seal_plan(ctx2,stream(ctx2,blocked)),self.binding,
                                  c.prebind_inference(ctx2,self.binding))

    def test_interrupted_generation_and_unbound_continuation_fail_closed(self):
        self.observe("success")
        raw=self.request("success")
        with self.journal.lock(self.binding) as fd:
            c._new(fd,self.journal._name(self.binding,"request"),raw)
        with self.assertRaises(c.Hold):
            self.journal.resolve(self.f.adapter,self.binding,raw)
        forged=c.seal(self.store,{"status":"delivered_continuation_required","authority":False})
        with self.assertRaises(c.Hold):
            self.journal.continue_audit(self.f.adapter,self.binding,forged)
        self.assertEqual(self.f.adapter.profile.launch,self.binding.snapshot.launch)
        # Ordinary adapter state machine is not weakened.
        with self.assertRaises(ValueError):
            self.f.adapter.use_profile(dataclasses.replace(self.f.adapter.profile,launch=J))


if __name__ == "__main__":
    unittest.main()
