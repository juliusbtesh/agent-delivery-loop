"""Focused contract/refusal checks only. No roles, providers, or test commands invoked."""
import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/delivery-loop/scripts"))
import delegate
import scheduler
sys.path.pop(0)
cap = delegate.protected_capability


class Contract(unittest.TestCase):
    def fixture(self):
        pin = "1" * 64
        controller = cap.ControllerIdentity("reviewed-host", pin)
        grant = dict(job_id="j1", role="implement", provider="claude", model="example-model",
                     effort="medium", timeout_seconds=45, worktree="/invented/worktree", slug="example",
                     repository_sha256=pin, task_pin_sha256=pin, policy_sha256=pin, spec_sha256=pin,
                     check_registry_sha256=pin, files={"data": "data.json"}, allow_local_closure=False)
        job = {k: grant[k] for k in ("role", "provider", "model", "effort", "timeout_seconds", "worktree", "slug")}
        job["id"] = grant["job_id"]
        plan = cap.canonical({"jobs": [job], "resource_limits": {"sessions": 1}})
        manifest = dict(protocol=cap.PROTOCOL, controller={"name": controller.name, "source_sha256": pin},
                        scheduler_plan_sha256=cap.sha(plan), session_limit=1, grants=[grant])
        return manifest, controller, plan

    def test_exact_binding_and_mutations(self):
        obj, controller, plan = self.fixture()
        raw = cap.canonical(obj)
        registration = cap.from_owner_bytes(raw, owner_pin=cap.sha(raw), registered_controller=controller)
        self.assertIs(registration.scheduler(plan), registration)
        with self.assertRaises(cap.Hold):
            registration.scheduler(plan + b" ")
        with self.assertRaises(cap.Hold):
            cap.from_owner_bytes(raw, owner_pin="0"*64, registered_controller=controller)
        with self.assertRaises(cap.Hold):
            cap.from_owner_bytes(raw, owner_pin=cap.sha(raw), registered_controller=None)
        for path in ("../outside", "/outside", "sub/../outside", ".git/config"):
            obj["grants"][0]["files"]["data"] = path
            mutated = cap.canonical(obj)
            with self.assertRaises(cap.Hold):
                cap.from_owner_bytes(mutated, owner_pin=cap.sha(mutated), registered_controller=controller)

    def test_signed_bytes_do_not_authorize_mismatched_plan(self):
        obj, controller, _ = self.fixture()
        plan = cap.canonical({"jobs": [{"id": "foreign"}], "resource_limits": {"sessions": 1}})
        obj["scheduler_plan_sha256"] = cap.sha(plan)
        raw = cap.canonical(obj)
        registration = cap.from_owner_bytes(raw, owner_pin=cap.sha(raw), registered_controller=controller)
        with self.assertRaises(cap.Hold):
            registration.scheduler(plan)

    def test_ordinary_entry_holds_before_worker_reads(self):
        for route, token in (("protected-v1", []), ("protected-v1", ["--capability", "a"*64]),
                             ("legacy", ["--capability", "a"*64])):
            with patch.object(delegate, "task_state", side_effect=AssertionError("read worker")), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(delegate.main(["implement", "--provider", "claude", "--worktree",
                                                "/unread", "--slug", "example", "--snapshot-runtime", route,
                                                *token]), 2)
        with patch.object(scheduler, "read_json", side_effect=AssertionError("read plan")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(scheduler.main(["--plan", "/unread", "--execute", "--snapshot-runtime",
                                             "protected-v1", "--capability-plan", "a"*64]), 2)
        with patch.object(scheduler, "validate_plan", side_effect=AssertionError("read worker")):
            with self.assertRaises(scheduler.Invalid):
                scheduler.execute(None, None, snapshot_runtime="protected-v1", capability_plan="a"*64)


if __name__ == "__main__":
    unittest.main(verbosity=2)
