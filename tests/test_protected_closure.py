"""Prospective closure plan on actual disposable Git snapshots only.

All provider streams and custody pins are invented test inputs. There is no
provider execution, closure commit, actual audit credit or acceptance here.
"""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "skills/delivery-loop/scripts"), str(ROOT / "benchmarks"),
               str(ROOT / "benchmarks/tests")]
import protected_closure as pc
import protected_capability as cap
import check_request as typed
import inference_proposal as proposal
import test_role_snapshot_adapter as fixture
from test_inference_proposal import common, stream, skill, MODEL, AUDITOR
import delegate


class ClosureTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.PhaseTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        policy = (self.f.task / "ADL_POLICY.json").read_bytes()
        # Full R3 shape to exercise conservative unknown-path risk floor.
        self.cases = tuple({"id": kind, "kind": kind, "scenario": "invented data",
                            "expected": "fixture value", "check": "fixed synthetic observation"}
                           for kind in delegate.quality.FLOORS[3])
        self.ids = tuple(sorted(row["id"] for row in self.cases))
        spec = typed.canon({"version":1, "risk":"R3", "policy_sha256":typed.sha(policy),
                            "cases":list(self.cases)})
        self.f.write(self.f.dispatch / (fixture.SLUG + ".quality.json"), spec)
        pre = self.f.adapter.capture()
        self.impl_ctx = proposal.prepare(pre,"implement",MODEL,(proposal.FileRef("app","app.txt",True),),
                                         self.ids,brief="Invented trial only.",skill=skill("implement"))
        self.replacement = b'{"queue":["alpha"],"capacity":1}\n'
        edit = dict(common(self.impl_ctx),edits=[{"id":"app","before_sha256":pc.sha(pre.lookup("product","app.txt")),
                    "new_text":self.replacement.decode()}],summary="Invented replacement")
        self.impl_seal = proposal.seal_plan(self.impl_ctx,stream(self.impl_ctx,edit).replace(
            b"synthetic-session",b"invented-implement-session"))
        self.f.before_audit()
        self.f.write(self.f.task / "app.txt", self.replacement)
        view = self.f.adapter.capture()
        self.prior = typed.seal(view._store,{"kind":"invented-host-application", "candidate":view.candidate_id,
                                           "implementation":self.impl_seal.sha256})
        self.registry = typed.Registry.create(view._store,tuple(
            typed.RegisteredCheck(row["id"],typed.sha(typed.canon(row)),
                                  "fixed-host-fixture-check",pc.sha(b"synthetic fixture observer"))
            for row in self.cases))
        self.binding = typed.capture(self.f.adapter,self.registry,self.prior)
        check_dir = self.f.root / "checks"
        check_dir.mkdir(mode=0o700)
        self.journal = typed.Journal(check_dir)
        self.machine = {}
        self.evidence = []
        for case in self.ids:
            # Deliberately synthetic test observation: no claims of actual native
            # security, runtime, integration or concurrency proof outside fixture.
            actual = json.loads(view.lookup("product","app.txt"))
            passed = len(actual["queue"]) <= actual["capacity"] == 1
            if self._testMethodName == "test_failed_registered_check_cannot_close" and case == self.ids[0]:
                passed = False  # explicit failing synthetic fixture control
            artifact = typed.seal(view._store,{"case":case,"synthetic":True,"passed":passed})
            obs = typed.seal(view._store,typed.observation_value(self.binding,case,artifact,passed,
                                                               pc.sha(("fixture-"+case).encode())))
            self.journal.register_observed(self.f.adapter,self.binding,case,obs)
            self.machine[case] = obs.value()
            self.evidence.append(proposal.EvidenceRef("obs-"+case,case,artifact.sha256,artifact.size))
        self.audit_ctx = proposal.prepare(view,"audit",AUDITOR,(proposal.FileRef("app","app.txt",False),),
            self.ids,brief="Invented audit only.",skill=skill("audit"),evidence=tuple(self.evidence))
        self.audit_prebind = typed.prebind_inference(self.audit_ctx,self.binding)
        self.audit_seal = self.audit_proposal("accepted")
        self.repo_pin = pc.sha(b"invented repository identity")
        self.task_pin = pc.sha(b"invented task pin")
        self.controller = cap.ControllerIdentity("fixture-controller",pc.sha(b"fixture controller"))
        rows = []
        for role,model in (("implement",MODEL),("audit",AUDITOR)):
            rows.append({"job_id":role,"role":role,"provider":"claude","model":model,"effort":"medium",
                         "timeout_seconds":60,"worktree":view.tree_path,"slug":view.slug,
                         "repository_sha256":self.repo_pin,"task_pin_sha256":self.task_pin,
                         "policy_sha256":typed.sha(policy),"spec_sha256":typed.sha(spec),
                         "check_registry_sha256":self.registry.ref.sha256,"files":{"app":"app.txt"},
                         "allow_local_closure":role=="audit"})
        plan = cap.canonical({"jobs":[dict(r,id=r["job_id"]) for r in rows],"resource_limits":{"sessions":1}})
        raw = cap.canonical({"protocol":cap.PROTOCOL,"controller":{"name":self.controller.name,
                "source_sha256":self.controller.source_sha256},"scheduler_plan_sha256":pc.sha(plan),
                "session_limit":1,"grants":rows})
        self.registration=cap.from_owner_bytes(raw,owner_pin=pc.sha(raw),registered_controller=self.controller)
        self.grant=self.registration.grants[1]
        self.custody=self.custody_record()
        self.kw=self.inputs()
        closure_dir=self.f.root/"closure"
        closure_dir.mkdir(mode=0o700)
        self.closure=pc.ClosureJournal(closure_dir)

    def audit_proposal(self,verdict):
        value=dict(common(self.audit_ctx),verdict=verdict,findings=[],requested_checks=[])
        return proposal.seal_plan(self.audit_ctx,stream(self.audit_ctx,value).replace(
            b"synthetic-session",b"invented-audit-session"))

    def custody_record(self):
        body={"protocol":pc.PROTOCOL,"kind":"host-qualified-native-custody",
              "registration":self.registration.manifest_sha256,"repository":self.repo_pin,
              "task_pin":self.task_pin,"original_prior":self.prior.value(),"current_prior":self.prior.value(),
              "evidence_sha256":pc.sha(b"invented custody evidence; test only"),"owed_checks":[], "previous_audit":None}
        for ctx,seal in ((self.impl_ctx,self.impl_seal),(self.audit_ctx,self.audit_seal)):
            value=proposal.verify_plan(ctx,seal)
            body["implementation" if ctx.role=="implement" else "audit"]={"provider":"claude","model":ctx.model,"effort":"medium",
                           "launch":ctx.snapshot.launch,"session_sha256":pc.sha(value["session"].encode()),
                           "stream_sha256":value["stream_sha256"],"seal":seal.sha256,
                           "prebound":self.audit_prebind.value() if ctx.role=="audit" else None}
        return pc.canon(body)

    def inputs(self,custody=None):
        custody=self.custody if custody is None else custody
        raw=pc.owner_record(self.registration,self.grant,self.binding,self.impl_seal,self.audit_seal,
                            custody,self.machine)
        return dict(registration=self.registration,grant=self.grant,adapter=self.f.adapter,
            binding=self.binding,original=self.binding,journal=self.journal,delivery=None,
            implementation_ctx=self.impl_ctx,implementation_seal=self.impl_seal,
            audit_ctx=self.audit_ctx,audit_seal=self.audit_seal,audit_prebind=self.audit_prebind,custody_raw=custody,
            authenticated_custody_sha256=pc.sha(custody),owner_raw=raw,owner_pin=pc.sha(raw),
            observed_repository_sha256=self.repo_pin,observed_task_pin_sha256=self.task_pin)

    def test_exact_tree_plan_and_one_use_without_mutation(self):
        refs=self.f.git(self.f.task,"show-ref")
        head=self.f.git(self.f.task,"rev-parse","HEAD")
        state=self.f.adapter.capture(include_commit=True)
        base={n:(m,o) for n,m,o in state.committed}
        self.assertEqual(pc.tree_oid(state.object_format,base),self.f.git(self.f.task,"rev-parse","HEAD^{tree}"))
        txn=pc.prepare(**self.kw)
        plan=pc.parse(txn.raw)
        self.assertEqual(plan["parents"],[head])
        self.assertEqual(plan["feature_ref"],"refs/heads/"+fixture.BRANCH)
        self.assertEqual(plan["risk"],"R3")
        self.assertEqual(plan["machine_observations"],self.machine)
        self.assertIn(b"Status: Done\n",txn.backlog_after)
        self.assertEqual(plan["closure_tree"],pc.tree_oid(state.object_format,plan["closure_entries"]))
        changed={k for k,v in state.candidate_map().items() if tuple(plan["closure_entries"][k])!=v}
        self.assertEqual(changed,{"BACKLOG.md"})
        result=self.closure.reserve(txn,**self.kw)
        self.assertEqual(result["status"],"reserved-transaction-plan-only")
        self.assertTrue(all(result[k] is False for k in ("applied","audit_credit","closure","promotion")))
        with self.assertRaisesRegex(pc.Hold,"already reserved"):
            self.closure.reserve(txn,**self.kw)
        self.assertEqual(self.f.git(self.f.task,"show-ref"),refs)
        self.assertEqual(self.f.git(self.f.task,"rev-parse","HEAD"),head)
        self.assertIn(b"Status: Todo",(self.f.task/"BACKLOG.md").read_bytes())

    def test_owner_and_native_custody_are_explicit_and_replay_is_held(self):
        for key,value in (("owner_pin","0"*64),("authenticated_custody_sha256","0"*64),
                          ("observed_repository_sha256","0"*64),("observed_task_pin_sha256","0"*64)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                pc.prepare(**dict(self.kw,**{key:value}))
        for update in ({"owed_checks":["runtime"]},{"current_prior":{"sha256":"0"*64,"size":1}}):
            row=pc.parse(self.custody);row.update(update)
            with self.assertRaises(ValueError):
                pc.prepare(**self.inputs(pc.canon(row)))
        row=pc.parse(self.custody);row["audit"]["session_sha256"]=row["implementation"]["session_sha256"]
        with self.assertRaises(ValueError):pc.prepare(**self.inputs(pc.canon(row)))
        self.assertFalse(list(self.closure.path.iterdir()))

    def test_missing_registered_check_and_nonterminal_audit_hold(self):
        self.audit_seal=self.audit_proposal("cannot_verify")
        self.custody=self.custody_record()
        with self.assertRaisesRegex(pc.Hold,"Nonterminal"):
            pc.prepare(**self.inputs())
        # Restore accepted shape, then remove one owner-ledger pointer.
        self.audit_seal=self.audit_proposal("accepted")
        self.custody=self.custody_record()
        marker=self.journal.path/(self.journal._name(self.binding,"observed")+"-"+self.ids[0])
        marker.unlink()
        with self.assertRaisesRegex(pc.Hold,"Missing registered"):
            pc.prepare(**self.inputs())
        self.assertFalse(list(self.closure.path.iterdir()))

    def test_failed_registered_check_cannot_close(self):
        with self.assertRaisesRegex(pc.Hold,"Mandatory registered check failed"):
            pc.prepare(**self.kw)
        self.assertFalse(list(self.closure.path.iterdir()))

    def test_fresh_typed_continuation_requires_earlier_actual_shape_and_prompt_link(self):
        original=self.binding
        first_ctx=self.audit_ctx
        first_prebind=self.audit_prebind
        request=dict(common(first_ctx),verdict="request_checks",findings=[],requested_checks=[self.ids[0]])
        first_seal=proposal.seal_plan(first_ctx,stream(first_ctx,request).replace(
            b"synthetic-session",b"invented-first-audit-session"))
        typed_request=typed.from_inference_plan(first_ctx,first_seal,original,first_prebind)
        delivery,_=self.journal.resolve(self.f.adapter,original,typed_request)
        fresh,rows=self.journal.continue_audit(self.f.adapter,original,delivery)
        self.binding=fresh
        marker=pc.continuation_marker(original,fresh,delivery,rows)
        self.audit_ctx=proposal.prepare(fresh.snapshot,"audit",AUDITOR,
            (proposal.FileRef("app","app.txt",False),),self.ids,
            brief="Invented continuation. "+marker,skill=skill("audit"),evidence=tuple(self.evidence))
        self.audit_prebind=typed.prebind_inference(self.audit_ctx,fresh)
        self.audit_seal=self.audit_proposal("accepted")
        custody=pc.parse(self.custody_record())
        first=proposal.verify_plan(first_ctx,first_seal)
        custody["previous_audit"]={"provider":"claude","model":AUDITOR,"effort":"medium",
            "launch":first_ctx.snapshot.launch,"session_sha256":pc.sha(first["session"].encode()),
            "stream_sha256":first["stream_sha256"],"seal":first_seal.sha256,
            "prebound":first_prebind.value()}
        custody["current_prior"]=delivery.value()
        self.custody=pc.canon(custody)
        kw=dict(self.inputs(),original=original,delivery=delivery,previous_audit_ctx=first_ctx,
                previous_audit_seal=first_seal,previous_audit_prebind=first_prebind)
        txn=pc.prepare(**kw)
        self.assertEqual(pc.parse(txn.raw)["audit_launch"],fresh.snapshot.launch)
        with self.assertRaises(ValueError):pc.prepare(**dict(kw,previous_audit_seal=None))
        self.assertFalse(list(self.closure.path.iterdir()))

    def test_stale_source_and_ref_hold_before_reservation(self):
        txn=pc.prepare(**self.kw)
        self.f.write(self.f.task/"app.txt",b"foreign bytes")
        with self.assertRaises(ValueError):self.closure.reserve(txn,**self.kw)
        self.f.write(self.f.task/"app.txt",self.replacement)
        self.f.git(self.f.task,"branch","foreign")
        with self.assertRaises(ValueError):self.closure.reserve(txn,**self.kw)
        self.assertFalse(list(self.closure.path.iterdir()))


if __name__ == "__main__":
    unittest.main()
