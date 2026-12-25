"""One disposable end-to-end handoff across core and promotion gate.

The provider is the existing stand-in, not a real model. Runtime evidence is
explicitly synthetic; the promotion reader independently binds the actual
launcher-generated receipt and closure to the fixture Git objects.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_quality as quality_tests


PROMOTE = Path(__file__).resolve().parents[1] / "skills/delivery-promote/scripts/readiness.py"
SCHEDULER = Path(__file__).resolve().parents[1] / "skills/delivery-loop/scripts/scheduler.py"


class ConvergenceTests(unittest.TestCase):
    def test_core_verified_closure_feeds_read_only_promotion(self):
        harness = quality_tests.QualityLauncherTests("test_gate_success_through_launcher")
        self.addCleanup(harness.doCleanups)
        harness.setUp()
        f = harness.fixture
        release = {"version": 1, "steps": [{"source": "refs/heads/development",
                    "target": "refs/heads/staging", "from": "integrated_candidate",
                    "to": "private_pilot_ready", "checks": {}}]}
        release_file = f.tree / "ADL_RELEASE.json"
        release_file.write_text(json.dumps(release))
        f.git(f.tree, "add", "ADL_RELEASE.json")
        f.git(f.tree, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
              "-c", "commit.gpgSign=false", "commit", "-qm", "Adopt fixture release policy")
        base = f.git(f.tree, "rev-parse", "HEAD")
        f.git(f.repo, "merge", "--ff-only", base)
        f.git(f.repo, "branch", "staging", base)
        f.write_dispatch()
        # Use the same isolated fake provider used by the scheduler lane;
        # the real public scheduler and actual guarded launcher execute the
        # two roles, with an explicitly empty owed-verification list.
        fake = f.root / "bin" / "claude"
        fake.write_text(fake.read_text().replace("    body = audit.read_text()",
                                                 "    body = audit.read_text() + 'Owed verification: None\\n'", 1))
        self.assertIn("Owed verification: None", fake.read_text())
        common = dict(worktree=str(f.tree), slug="task", provider="claude", model=None, effort=None,
                      timeout_seconds=10, paths=["app.txt"], resources={"sessions": 1})
        plan = {"version": 1, "continue_independent": True, "run_timeout_seconds": 30,
                "resource_limits": {"sessions": 1},
                "jobs": [dict(common, id="impl", role="implement", depends_on=[]),
                         dict(common, id="audit", role="audit", depends_on=["impl"])]}
        plan_file = f.root / "plan.json"
        plan_file.write_text(json.dumps(plan))
        state = f.root / "scheduler-state"
        command = [sys.executable, str(SCHEDULER), "--plan", str(plan_file), "--state-root", str(state)]
        preview = subprocess.run(command, capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(json.loads(preview.stdout)["status"], "validated_not_executed")
        self.assertFalse(state.exists())
        execution = subprocess.run(command + ["--execute"], env=dict(f.env, FAKE_MODE="quality-ok"),
                                   capture_output=True, text=True, timeout=30)
        self.assertEqual(execution.returncode, 0, execution.stdout + execution.stderr)
        report = json.loads(execution.stdout)
        self.assertEqual(report["status"], "completed")
        implementation = report["jobs"]["impl"]
        audit = report["jobs"]["audit"]
        self.assertEqual(implementation["candidate"], audit["candidate"])
        self.assertEqual(audit["verified_outcome"], "audited_candidate")
        self.assertFalse((state / "active.json").exists())
        accepted = audit["audited_commit"]
        pin_file, = f.pin_folder().glob("*.json")
        pin = json.loads(pin_file.read_text())
        round_receipt = json.loads(pin_file.with_name(pin_file.name + ".round").read_text())
        closure = json.loads(pin_file.with_name(pin_file.name + ".closure").read_text())
        self.assertEqual(closure["commit"], accepted)
        self.assertEqual(round_receipt["candidate"], implementation["candidate"])
        f.git(f.repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
              "-c", "commit.gpgSign=false", "merge", "--no-ff", accepted, "-m",
              "Synthetic integrated accepted task")
        source = f.git(f.repo, "rev-parse", "HEAD")
        evidence = f.root / "release-evidence"
        evidence.mkdir()
        checks = []
        for key, execution in (("integration-runtime", "runtime"), ("regression", "test"), ("rollback", "runtime")):
            artifact = evidence / (key + ".txt")
            data = ("Synthetic stand-in attestation for " + key).encode()
            artifact.write_bytes(data)
            checks.append({"id": key, "execution": execution, "result": "observed_pass",
                           "artifact": artifact.name, "sha256": hashlib.sha256(data).hexdigest()})
        receipt = {"version": 1, "source_ref": "refs/heads/development", "source_commit": source,
                   "source_tree": f.git(f.repo, "rev-parse", source + "^{tree}"),
                   "target_ref": "refs/heads/staging", "target_commit": base,
                   "from": "integrated_candidate", "to": "private_pilot_ready",
                   "quality_policy_sha256": pin["quality"]["policy_sha256"],
                   "release_policy_sha256": hashlib.sha256(release_file.read_bytes()).hexdigest(),
                   "accepted": [{"pin": pin_file.name, "candidate": round_receipt["candidate"],
                                 "commit": accepted}],
                   "rollback_commit": base, "checks": checks}
        file = evidence / "receipt.json"
        file.write_text(json.dumps(receipt))
        command = [sys.executable, "-B", str(PROMOTE), "check", "--repo", str(f.repo),
                   "--source-ref", receipt["source_ref"], "--target-ref", receipt["target_ref"],
                   "--receipt", str(file), "--evidence-root", str(evidence)]
        refs = f.git(f.repo, "show-ref")
        proc = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["status"], "eligible_for_authorized_step")
        self.assertEqual(result["authorization"], "not_granted")
        self.assertEqual(f.git(f.repo, "show-ref"), refs)
        # A forged candidate reference cannot substitute for the actual core closure.
        receipt["accepted"][0]["candidate"] = "0" * 64
        file.write_text(json.dumps(receipt))
        denied = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(denied.returncode, 2, denied.stdout + denied.stderr)
        self.assertEqual(json.loads(denied.stdout)["status"], "blocked")
        self.assertEqual(f.git(f.repo, "show-ref"), refs)


if __name__ == "__main__":
    unittest.main()
