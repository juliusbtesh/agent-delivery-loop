from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_history import parse


class VerdictParsingTests(unittest.TestCase):
    def verdict(self, body):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'audit.md'
            path.write_text(body)
            return parse(path, {'path': 'task/.agent-delivery/dispatch/task.audit.md'})

    def test_heading_verdict_is_read(self):
        _, kind, round_number, outcome, _ = self.verdict(
            '# Audit: task — Round 1\n\n## Findings\nNone.\n\n## Verdict: ACCEPTED\n\nAll met.\n')
        self.assertEqual((kind, round_number, outcome), ('audit', 1, 'accepted'))

    def test_heading_that_only_starts_with_a_status_word_is_not_a_verdict(self):
        outcome = self.verdict('# Audit — Round 1\n\n## Accepted risks\nNone.\n')[3]
        self.assertIsNone(outcome)

    def test_remediation_heading_verdict(self):
        outcome = self.verdict('# Audit — Round 1\n\n## Verdict: Remediation needed\n')[3]
        self.assertEqual(outcome, 'remediation_needed')


if __name__ == '__main__':
    unittest.main()
