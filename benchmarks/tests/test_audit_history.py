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


    def test_outcome_heading_is_a_verdict(self):
        self.assertEqual(self.verdict('# Audit: task — Round 1\n\n## Outcome: ACCEPTED\n')[3], 'accepted')

    def test_an_audit_without_a_round_is_read_as_round_one(self):
        from audit_history import summarize
        with tempfile.TemporaryDirectory() as directory:
            raw = Path(directory)
            (raw / 'a.md').write_text('# Audit: task\n\n## Verdict: ACCEPTED\n')
            task = summarize(raw, [{'path': 'w/.agent-delivery/dispatch/task.audit.md', 'snapshot': 'a.md',
                                    'sha256': 'x', 'observed_at': 't'}])['tasks']['task']
        self.assertEqual((task['first_audit_verdict'], task['first_pass_accepted']), ('accepted', True))


    def test_the_skill_defined_audit_record_is_read(self):
        record = ('# Audit: task — Round 2\nVerdict: Remediation needed\nReviewed: working-tree diff against abc1234\n'
                  'Reviewer: audit session\nDepth: product logic, full\n\n## Findings\n- Blocking: clear does not persist\n')
        _, kind, round_number, outcome, findings = self.verdict(record)
        self.assertEqual((kind, round_number, outcome), ('audit', 2, 'remediation_needed'))

    def test_every_verdict_the_skill_defines_is_read(self):
        for label, value in (('Accepted', 'accepted'), ('Remediation needed', 'remediation_needed'), ('Cannot verify', 'cannot_verify')):
            self.assertEqual(self.verdict(f'# Audit: task — Round 1\nVerdict: {label}\n')[3], value)


if __name__ == '__main__':
    unittest.main()
