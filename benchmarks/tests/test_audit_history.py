from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_history import audit_candidate, named_audit_commit, parse


class VerdictParsingTests(unittest.TestCase):
    def verdict(self, body):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / 'audit.md'
            path.write_text(body)
            return parse(path, {'path': 'task/.agent-delivery/dispatch/task.audit.md'})

    def test_heading_verdict_is_read(self):
        _, kind, round_number, outcome, _ = self.verdict(
            '# Audit: task — Round 1\n\n## Findings\nNone.\n\n## Verdict: ACCEPTED\n\nAll met.\n')
        self.assertEqual((kind, round_number, outcome), ('audit', 1, 'accepted'))

    def test_heading_that_only_starts_with_a_status_word_is_not_a_verdict(self):
        outcome = self.verdict('# Audit — Round 1\n\n## Accepted risks\nNone.\n')[3]
        self.assertIsNone(outcome)

    def test_named_commit_accepts_handoff_layouts_and_rejects_ambiguous_evidence(self):
        sha = '66a001ee0216e00ea097fd787a9a92e0d0b91080'
        for body in (
            'Commit: ' + sha,
            '**Commit:** `' + sha + '` on `feature/checklist-reliability`',
            '1. **Accepted commit:** `' + sha + '`',
            '## Commit\n' + sha[:7] + ' (feature/checklist-reliability) — task-only files staged and committed.',
            '## Accepted commit\n\n- `' + sha + '`',
            '**Commit**\n' + sha,
            '\ufeff•\u00a0**Accepted\u202fcommit：** “' + sha + '”',
            'Commit: **' + sha + '** (feature/checklist-reliability)',
            '| Field | Value |\n| --- | --- |\n| Feature commit | `' + sha + '` |',
            'Commit: ' + sha[:7] + '\n## Feature commit\n' + sha,
        ):
            with self.subTest(body=body):
                self.assertTrue(sha.startswith(named_audit_commit(body) or 'missing'))
                self.assertTrue(sha.startswith(audit_candidate('Verdict: Accepted\n' + body) or 'missing'))
        for body in (
            'Reviewed diff against ' + sha,
            '> Commit: ' + sha,
            '~~~md\nCommit: ' + sha + '\n~~~',
            '## Commit\n\n## Notes\n' + sha,
            '## Commit\npending\n\nAccepted commit: ' + sha,
            '## Commit\n' + sha + '\n\nAccepted commit: eeeeeee',
            'Commit: ' + sha[:7] + '\u200b' + sha[7:],
            'Commit: ' + sha[:7] + '**' + sha[7:],
            'Commit: ' + sha[:7] + '_',
            'Commit: ' + sha[:7] + '.suffix',
        ):
            with self.subTest(body=body):
                self.assertIsNone(named_audit_commit(body))

    def test_completion_sentence_before_the_verdict(self):
        # Antigravity's final reply in benchmark runs 20261208T060633Z-4543b187 and 20261208T060912Z-c53d18da.
        sha = '5558c43fe7395502d46f9640ef6a1054ae141da4'
        reply = ('Audit of `checklist-reliability` (Round 1) is complete: **Accepted**.\n\n'
                 f'- **Feature commit:** `{sha}` on `feature/checklist-reliability` (`app.js`, `index.html`)\n'
                 '- **Verification (observed):** 15/15 checks passed.\n')
        self.assertEqual(audit_candidate(reply), sha)
        self.assertEqual(audit_candidate(reply.replace(' (`app.js`, `index.html`)', '')), sha)
        self.assertIsNone(audit_candidate(reply.replace('**Accepted**', '**Rejected**')))
        self.assertIsNone(audit_candidate(reply.replace(f'`{sha}`', 'pending')))
        self.assertIsNone(audit_candidate(reply + f'- **Commit:** `{"b" * 40}`\n'))
        self.assertEqual(audit_candidate('Audit round 1 complete: **Accepted** (`cfaeb67`).'), 'cfaeb67')

    def test_a_historical_commit_mention_is_not_current_acceptance(self):
        historical = 'Verdict: Accepted\n## History\nPreviously accepted commit 66a001e survived earlier tests.'
        self.assertIsNone(audit_candidate(historical))
        self.assertEqual(audit_candidate(historical + '\n## Commit\nabcdef0'), 'abcdef0')

    def test_verdict_is_explicit_outside_examples_and_conflicts_stay_unverified(self):
        for body in ('## Verdict\n\nAccepted', '| Verdict | Accepted |', '- **Verdict:** Accepted',
                     '•\u00a0**Verdict：** **Accepted**'):
            self.assertEqual(self.verdict('# Audit: task — Round 1\n' + body)[3], 'accepted')
        self.assertEqual(audit_candidate('**Verdict**: **Accepted** (“66a001e”).'), '66a001e')
        self.assertIsNone(audit_candidate('Verdict: Accepted (“66a001e\u200bf”).'))
        for body in (
            'Verdict: Accepted\n## Verdict\nRejected',
            '~~~md\nVerdict: Accepted\n~~~',
            '> Verdict: Accepted',
            '## Findings\n- Accepted risks',
        ):
            self.assertIsNone(self.verdict('# Audit: task — Round 1\n' + body)[3])

    def test_remediation_heading_verdict(self):
        outcome = self.verdict('# Audit — Round 1\n\n## Verdict: Remediation needed\n')[3]
        self.assertEqual(outcome, 'remediation_needed')


    def test_outcome_heading_is_a_verdict(self):
        self.assertEqual(self.verdict('# Audit: task — Round 1\n\n## Outcome: ACCEPTED\n')[3], 'accepted')

    def test_an_audit_without_a_round_is_read_as_round_one(self):
        from audit_history import summarize
        with tempfile.TemporaryDirectory() as directory:
            raw = Path(directory).resolve()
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
