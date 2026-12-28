"""Exercise the explicit stdin command with invented bytes only."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = (ROOT / "benchmarks/handoff_v1/example.json").read_bytes()
LEGACY = b'{"slug":"garden","role":"audit","status":"blocked","verdict":"accepted","closure":"blocked"}'


class HandoffReportCLI(unittest.TestCase):
    def call(self, args, data, code=0):
        result = subprocess.run(
            [sys.executable, "-ISB", "benchmarks/handoff_report.py", *args],
            cwd=ROOT, input=data, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, code, result.stderr)
        if code:
            self.assertFalse(result.stdout)
            self.assertTrue(result.stderr)
            self.assertNotIn(b"unlisted-example", result.stderr)
        else:
            self.assertFalse(result.stderr)
        return result.stdout.decode()

    def test_v1_example(self):
        report = self.call(["synthetic-v1"], EXAMPLE)
        self.assertEqual(report.splitlines(), [
            "Synthetic preview only. No evidence verified or authority granted.",
            "Input: adl.handoff/1 | Task: garden-intro | Role: audit",
            "Content verdict (as supplied): accepted",
            "Local closure: no-commit",
            "Integration: unknown/unobserved",
            "Review attempt: 2",
            "Dispatch round: 1",
            "Independently verified acceptance: unknown/unobserved",
        ])

    def test_legacy_accepted_with_blocked_closure(self):
        report = self.call(["synthetic-legacy-301"], LEGACY)
        for text in ("Launcher status (as supplied): blocked", "Content verdict (as supplied): accepted",
                     "Local closure: blocked", "Integration: unknown/unobserved",
                     "Review attempt: unknown/unobserved", "Dispatch round: unknown/unobserved",
                     "Independently verified acceptance: unknown/unobserved"):
            self.assertIn(text, report)

    def test_legacy_ignores_unmapped_metadata(self):
        data = b'{"slug":"garden","role":"implement","status":"completed","verified":true,"log":"unlisted-example"}'
        report = self.call(["synthetic-legacy-301"], data)
        self.assertNotIn("unlisted-example", report)
        self.assertEqual(report.count("unknown/unobserved"), 6)

    def test_no_fallback_or_implicit_format(self):
        for args, data in (([], EXAMPLE), (["synthetic-v1"], LEGACY),
                           (["synthetic-legacy-301"], EXAMPLE),
                           (["synthetic-v1", "unlisted-example"], EXAMPLE)):
            with self.subTest(args=args):
                self.call(args, data, 2)

    def test_invalid_or_oversized_input_has_no_report(self):
        for data in (b"", b"unlisted-example", EXAMPLE * 2, EXAMPLE.ljust(65537),
                     json.dumps(dict(json.loads(EXAMPLE), verified=True)).encode()):
            with self.subTest(length=len(data)):
                self.call(["synthetic-v1"], data, 2)

    def test_byte_limit_is_inclusive(self):
        self.assertIn("garden-intro", self.call(["synthetic-v1"], EXAMPLE.ljust(65536)))
