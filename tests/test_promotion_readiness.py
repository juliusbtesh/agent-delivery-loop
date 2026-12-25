"""Isolated synthetic Git fixtures; no real promotions, provider calls, or network."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "skills/delivery-promote/scripts/readiness.py"
spec = importlib.util.spec_from_file_location("promotion_readiness", SCRIPT)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class PromotionGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="adl-promotion-test-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        self.repo, self.evidence = root / "repo", root / "evidence"
        self.repo.mkdir()
        self.evidence.mkdir()
        self.receipt_path = self.evidence / "step.json"
        self.git("init", "-b", "development")
        self.git("config", "user.name", "Synthetic fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.policy = {"version": 1, "risk_rules": [], "max_remediation_rounds": 2}
        self.release = {"version": 1, "steps": [
            {"source": "refs/heads/development", "target": "refs/heads/staging",
             "from": "integrated_candidate", "to": "private_pilot_ready", "checks": {"site-smoke": "runtime"}},
            {"source": "refs/heads/staging", "target": "refs/heads/main",
             "from": "private_pilot_ready", "to": "released", "checks": {}}
        ]}
        self.write("ADL_POLICY.json", self.policy)
        self.write("ADL_RELEASE.json", self.release)
        (self.repo / "README.md").write_text("before")
        self.git("add", ".")
        self.git("commit", "-m", "Fixture base")
        self.base = self.git("rev-parse", "HEAD")
        for ref in ("staging", "main"):
            self.git("branch", ref)
        self.git("checkout", "-b", "feature")
        (self.repo / "README.md").write_text("accepted changes")
        self.git("commit", "-am", "Accepted implementation and closure")
        self.accepted = self.git("rev-parse", "HEAD")
        self.git("checkout", "development")
        self.git("merge", "--no-ff", "feature", "-m", "Synthetic integration")
        self.source = self.git("rev-parse", "HEAD")
        self.pin_name = "test-worktree--task.json"
        self.pin = self.repo / ".git/info/adl-task-pins" / self.pin_name
        self.pin.parent.mkdir()
        # Stand-ins for protected launcher files written on verified closure;
        # the gate is testing their exact binding, not executing a real auditor.
        self.pin.write_text(json.dumps({"base": self.base, "branch": "feature", "slug": "task",
                                        "quality": {"policy_sha256": self.policy_hash()}}))
        self.pin.with_name(self.pin_name + ".closure").write_text(json.dumps(
            {"commit": self.accepted, "slug": "task", "branch": "feature"}))
        self.candidate = "b" * 64
        self.pin.with_name(self.pin_name + ".round").write_text(json.dumps(
            {"round": 1, "candidate": self.candidate, "quality_risk": "R0"}))
        self.receipt = self.make_receipt("development", "staging", "integrated_candidate", "private_pilot_ready")
        self.save()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], stderr=subprocess.DEVNULL).decode().strip()

    def write(self, name, obj):
        (self.repo / name).write_text(json.dumps(obj))

    def policy_hash(self):
        return gate.sha((self.repo / "ADL_POLICY.json").read_bytes())

    def evidence_for(self, key, execution, label="pre"):
        name = key + "-" + label + ".txt"
        data = f"synthetic independently attested check: {key}".encode()
        (self.evidence / name).write_bytes(data)
        return {"id": key, "execution": execution, "result": "observed_pass",
                "artifact": name, "sha256": gate.sha(data)}

    def make_receipt(self, source, target, before, after):
        source_ref, target_ref = ("refs/heads/" + x for x in (source, target))
        source_sha, target_sha = self.git("rev-parse", source_ref), self.git("rev-parse", target_ref)
        checks = dict(gate.FLOORS[after])
        if target == "staging":
            checks["site-smoke"] = "runtime"
        return {"version": 1, "source_ref": source_ref, "source_commit": source_sha,
                "source_tree": self.git("rev-parse", source_sha + "^{tree}"), "target_ref": target_ref,
                "target_commit": target_sha, "from": before, "to": after,
                "quality_policy_sha256": self.policy_hash(),
                "release_policy_sha256": gate.sha((self.repo / "ADL_RELEASE.json").read_bytes()),
                "accepted": [{"pin": self.pin_name, "commit": self.accepted, "candidate": self.candidate}],
                "rollback_commit": target_sha,
                "checks": [self.evidence_for(k, v) for k, v in checks.items()]}

    def save(self, record=None):
        self.receipt_path.write_text(json.dumps(self.receipt if record is None else record))

    def check(self, record=None, post=False):
        record = self.receipt if record is None else record
        self.save(record)
        return gate.verify(gate.Repo(self.repo), record["source_ref"], record["target_ref"],
                           self.receipt_path, self.evidence, post=post)

    def blocked(self, pattern, mutate):
        value = copy.deepcopy(self.receipt)
        mutate(value)
        with self.assertRaisesRegex(gate.Blocked, pattern):
            self.check(value)

    def simulate_local_fixture_promotion(self, source, target):
        self.git("checkout", target)
        self.git("merge", "--no-ff", source, "-m", "Synthetic target merge")
        return self.git("rev-parse", "HEAD")

    def test_missing_promised_policy_blocks_without_fetch(self):
        oid = self.git("rev-parse", self.source + ":ADL_RELEASE.json")
        original = self.repo / ".git/objects" / oid[:2] / oid[2:]
        donor = self.repo.parent / "donor.git"
        subprocess.run(["git", "init", "--bare", "-q", str(donor)], check=True)
        destination = donor / "objects" / oid[:2] / oid[2:]
        destination.parent.mkdir(parents=True, exist_ok=True)
        original.rename(destination)
        self.git("config", "remote.origin.url", str(donor))
        self.git("config", "remote.origin.promisor", "true")
        self.git("config", "remote.origin.partialclonefilter", "blob:none")
        self.git("config", "protocol.file.allow", "always")
        before = self.git("show-ref")
        with self.assertRaisesRegex(gate.Blocked, "Git verification failed"):
            self.check()
        self.assertEqual(before, self.git("show-ref"))
        self.assertFalse(original.exists())
        self.assertTrue(destination.exists())

    def test_entrypoint_and_no_ref_movement(self):
        before = self.git("show-ref")
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "check",
                                 "--repo", str(self.repo), "--source-ref", self.receipt["source_ref"],
                                 "--target-ref", self.receipt["target_ref"], "--receipt", str(self.receipt_path),
                                 "--evidence-root", str(self.evidence)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual(value["status"], "eligible_for_authorized_step")
        self.assertEqual(value["readiness"], "integrated_candidate")
        self.assertEqual(value["authorization"], "not_granted")
        self.assertEqual(before, self.git("show-ref"))

    def test_post_result_requires_exact_tree_and_check(self):
        target = self.simulate_local_fixture_promotion("development", "staging")
        self.receipt["post"] = {"target_commit": target, "target_tree": self.git("rev-parse", target + "^{tree}"),
                                "checks": [self.evidence_for("post-merge-runtime", "runtime", "post")]}
        self.assertEqual(self.check(post=True)["readiness"], "private_pilot_ready")
        self.receipt["post"]["target_commit"] = self.base
        with self.assertRaisesRegex(gate.Blocked, "Post-step evidence"):
            self.check(post=True)

    def test_release_requires_pilot_and_release_observation(self):
        self.simulate_local_fixture_promotion("development", "staging")
        self.receipt = self.make_receipt("staging", "main", "private_pilot_ready", "released")
        self.assertEqual(self.check()["next_readiness"], "released")
        target = self.simulate_local_fixture_promotion("staging", "main")
        self.receipt["post"] = {"target_commit": target, "target_tree": self.git("rev-parse", target + "^{tree}"),
                                "checks": [self.evidence_for("post-merge-runtime", "runtime", "post")]}
        with self.assertRaisesRegex(gate.Blocked, "Incomplete"):
            self.check(post=True)
        self.receipt["post"]["checks"].append(self.evidence_for("release-observed", "runtime", "post"))
        self.assertEqual(self.check(post=True)["readiness"], "released_attested")

    def test_policy_floor_and_no_skipping(self):
        modified = copy.deepcopy(self.release)
        modified["steps"][0]["checks"]["rollback"] = "test"
        with self.assertRaisesRegex(gate.Blocked, "weaken"):
            gate.release_step(json.dumps(modified).encode(), self.receipt["source_ref"], self.receipt["target_ref"])
        modified = copy.deepcopy(self.release)
        modified["steps"] = modified["steps"][1:]
        with self.assertRaisesRegex(gate.Blocked, "skip pilot"):
            gate.release_step(json.dumps(modified).encode(), "refs/heads/staging", "refs/heads/main")

    def test_stale_candidate_policy_rollback_and_identity(self):
        for name, value, message in (
            ("source_tree", "0" * 40, "Stale identity"),
            ("release_policy_sha256", "a" * 64, "Stale identity"),
            ("rollback_commit", self.accepted, "Rollback"),
            ("from", "audited_candidate", "Stale identity"),
        ):
            with self.subTest(name=name):
                self.blocked(message, lambda r: r.update({name: value}))
        self.blocked("does not match", lambda r: r["accepted"][0].update(candidate="a" * 64))

    def test_check_floor_and_unique_hashed_artifact(self):
        self.blocked("Incomplete", lambda r: r["checks"].pop())
        self.blocked("insufficient", lambda r: next(x for x in r["checks"] if x["id"] == "rollback").update(execution="test"))
        self.blocked("not observed", lambda r: r["checks"][0].update(result="skipped"))
        self.blocked("hash mismatch", lambda r: r["checks"][0].update(sha256="0" * 64))
        for name in ("../private", "x\x00y", "step.json"):
            self.blocked("unsafe or duplicate", lambda r: r["checks"][0].update(artifact=name))
        p = self.evidence / "linked"
        p.symlink_to(self.evidence / self.receipt["checks"][0]["artifact"])
        self.blocked("linked regular file", lambda r: r["checks"][0].update(artifact="linked"))

    def test_missing_launcher_closure_blocks(self):
        self.pin.with_name(self.pin_name + ".closure").unlink()
        with self.assertRaisesRegex(gate.Blocked, "Missing or linked"):
            self.check()

    def test_unaccepted_commit_blocks_even_when_rebinding(self):
        (self.repo / "README.md").write_text("unaccepted change")
        self.git("commit", "-am", "Not audited")
        self.receipt = self.make_receipt("development", "staging", "integrated_candidate", "private_pilot_ready")
        with self.assertRaisesRegex(gate.Blocked, "Unaccepted non-merge"):
            self.check()

    def test_unaccepted_merge_injects_new_content(self):
        self.git("checkout", "-b", "other", self.base)
        (self.repo / "other.txt").write_text("clean")
        self.git("add", "other.txt")
        self.git("commit", "-m", "Synthetic other")
        other = self.git("rev-parse", "HEAD")
        self.git("checkout", "development")
        self.git("merge", "--no-ff", "--no-commit", other)
        (self.repo / "extra.txt").write_text("injected into merge")
        self.git("add", "extra.txt")
        self.git("commit", "-m", "Unexpected merge content")
        merge = self.git("rev-parse", "HEAD")
        with self.assertRaisesRegex(gate.Blocked, "introduced new content"):
            gate.Repo(self.repo).clean_merge(merge)

    def test_target_moved_since_record(self):
        self.git("checkout", "staging")
        self.git("commit", "--allow-empty", "-m", "Drift")
        with self.assertRaisesRegex(gate.Blocked, "Target moved"):
            self.check()

    def test_legacy_never_requires_receipt(self):
        self.git("checkout", "--orphan", "legacy")
        self.git("rm", "-rf", ".")
        (self.repo / "README.md").write_text("legacy")
        self.git("add", ".")
        self.git("commit", "-m", "Legacy")
        self.git("branch", "legacy-target")
        result = gate.verify(gate.Repo(self.repo), "refs/heads/legacy", "refs/heads/legacy-target",
                             self.evidence / "absent", self.evidence)
        self.assertEqual(result["status"], "legacy_no_quality_policy")

    def test_semantic_record_reordering(self):
        first = self.check()["receipt_sha256"]
        self.receipt["checks"].reverse()
        self.assertEqual(self.check()["receipt_sha256"], first)


if __name__ == "__main__":
    unittest.main()
