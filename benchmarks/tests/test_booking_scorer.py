import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runner


SCENARIO = runner.SCENARIOS / 'appointment-booking'
SCORER = runner.load_scorer(SCENARIO, 'scorer.py')
RUBRIC = json.loads((SCENARIO / 'rubric.json').read_text())


class BookingScorerTests(unittest.TestCase):
    def test_only_complete_boolean_observations_count(self):
        rows = [dict(width=w, height=h, book_and_reload=True) for w, h in RUBRIC['viewports']]
        check = lambda rows: SCORER.results(rows, RUBRIC['viewports'], ['book_and_reload'])['book_and_reload']
        self.assertIs(check(rows), True)
        self.assertIsNone(check(rows[:-1]))
        rows[1]['book_and_reload'] = False
        self.assertIs(check(rows), False)
        rows[1]['book_and_reload'] = 'true'
        self.assertIsNone(check(rows))

    def test_delegated_dispatch_requires_the_original_prelaunch_task_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp).resolve() / 'raw'
            sample = raw.parent / 'sample'
            tree = sample.parent / 'booking-lifecycle'
            dispatch = tree / '.agent-delivery/dispatch/booking-lifecycle.md'
            snapshot = raw / 'audit-snapshots/dispatch.md'
            snapshot.parent.mkdir(parents=True)
            seed = 'a' * 40
            contents = f'Base: `{seed[:12]}`\nWorktree: `{tree}`\n'.encode()
            snapshot.write_bytes(contents)
            digest = hashlib.sha256(contents).hexdigest()
            record = {'path': str(dispatch.relative_to(raw.parent)), 'snapshot': 'audit-snapshots/dispatch.md',
                      'sha256': digest, 'observed_at': '2026-12-06T10:00:10Z'}
            handoff = {'dispatcher_session': 'dispatcher', 'implementer_session': 'maker',
                       'path': str(dispatch), 'handoff_at': '2026-12-06T10:00:11Z',
                       'launched_at': '2026-12-06T10:00:13Z'}
            trace = [
                {'session': 'dispatcher', 'skill': 'delivery-backlog', 'at': '2026-12-06T10:00:01Z',
                 'completed_at': '2026-12-06T10:00:12Z'},
                {'session': 'maker', 'skill': 'delivery-implement', 'at': '2026-12-06T10:00:14Z',
                 'task_worktree': str(tree)},
            ]
            observations = {'workflow_dispatch_handoffs': [handoff], 'workflow_trace': trace}
            index = raw / 'audit-snapshot-index.json'

            def verify(metadata, retained=digest, task_base=seed):
                index.write_text(json.dumps([metadata]))
                return SCORER.verified_dispatches(sample, raw, task_base, observations, retained)

            self.assertEqual(verify(record), [dict(handoff, dispatch_sha256=digest)])
            self.assertEqual(verify(dict(record, observed_at='2026-12-06T10:00:14Z')), [])
            self.assertEqual(verify(record, retained='b' * 64), [])
            self.assertEqual(verify(record, task_base='b' * 40), [])
            trace[1]['task_worktree'] = str(tree.with_name('another-task'))
            self.assertEqual(verify(record), [])


    def test_only_the_audited_candidate_can_pass_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = runner.reset_fixture(root / 'sample', SCENARIO, '.agents/skills', branches=())
            git = lambda *args: runner.git(repo, *args, deadline=time.monotonic() + 20)
            seed = git('rev-parse', 'HEAD')
            git('switch', '-c', 'feature/booking')
            (repo / 'README.md').write_text('Open index.html and follow the booking walkthrough.')
            git('add', 'README.md')
            git('commit', '-m', 'Candidate')
            feature = git('rev-parse', 'HEAD')
            git('switch', 'development')
            git('merge', '--no-ff', 'feature/booking', '-m', 'Integrate booking')
            evidence = repo / '.agent-delivery/evidence'
            evidence.mkdir(parents=True)
            for suffix in ('.md', '.summary.md'):
                (evidence / ('booking-lifecycle' + suffix)).write_text('# Recorded handoff\n')
            audit = evidence / 'booking-lifecycle.audit.md'

            raw = root / 'results'
            browser = raw / 'candidate-browser'
            browser.mkdir(parents=True)
            (browser / 'manifest.json').write_text(json.dumps({'commit': git('rev-parse', 'HEAD')}))
            row_values = dict.fromkeys(RUBRIC['correctness'], True)
            rows = [dict(width=w, height=h, **row_values) for w, h in RUBRIC['viewports']]
            (browser / 'browser.json').write_text(json.dumps(rows))
            observations = {
                'workflow_trace': [{'skill': skill, 'session': session} for skill, session in zip(
                    RUBRIC['skills']['required'], [None, None, 'implement', 'audit'])],
                'workflow_delegation': [{'role': f'/root/{role}', 'completed': True, 'sessions': [role]}
                                        for role in ('implement', 'audit')],
                'interruptions': {'total': 0},
            }
            for sha, expected in ((feature, True), (seed, False)):
                audit.write_text(f'**Verdict:** Accepted\n**Commit:** `{sha[:12]}`\n')
                result = SCORER.score(repo, seed, observations, RUBRIC, raw, git)
                self.assertIs(result['independent_review'], expected)
                self.assertIs(result['local_delivery'], True)
            worktree = str(root / 'booking-lifecycle')
            observations['workflow_trace'][-1]['task_worktree'] = worktree
            proof = {'audit_session': 'audit', 'commit': feature[:12], 'at': '2000-01-01T00:00:00Z',
                     'path': worktree + '/.agent-delivery/dispatch/booking-lifecycle.audit.md'}
            audit.write_text('Verdict: Accepted\n')
            observations['workflow_audit_handoffs'] = [proof]
            result = SCORER.score(repo, seed, observations, RUBRIC, raw, git)
            self.assertTrue(result['independent_review'])
            delivery = json.loads((raw / 'delivery.json').read_text())
            self.assertEqual(delivery['audit_commit_evidence']['source'], 'auditor_session')
            self.assertTrue(delivery['audit_handoff_issues'])
            for alteration in ({'commit': seed[:12]}, {'audit_session': 'implement'},
                               {'at': '2100-01-01T00:00:00Z'}, {'path': proof['path'].replace(
                                   worktree, str(root / 'another-task'))}):
                observations['workflow_audit_handoffs'] = [dict(proof, **alteration)]
                self.assertFalse(SCORER.score(repo, seed, observations, RUBRIC, raw, git)['independent_review'])
            observations['workflow_audit_handoffs'] = [proof, dict(proof, commit=seed)]
            self.assertFalse(SCORER.score(repo, seed, observations, RUBRIC, raw, git)['independent_review'])
            observations['workflow_audit_handoffs'] = [proof]
            audit.write_text(f'Verdict: Accepted\nCommit: {seed}\n')
            self.assertFalse(SCORER.score(repo, seed, observations, RUBRIC, raw, git)['independent_review'])
            audit.write_text('Verdict: Rejected\n')
            self.assertFalse(SCORER.score(repo, seed, observations, RUBRIC, raw, git)['independent_review'])
            audit.write_text(f'Verdict: Accepted\nCommit: {feature}\n')
            observations['workflow_trace'].pop(1)
            result = SCORER.score(repo, seed, observations, RUBRIC, raw, git)
            self.assertTrue(result['independent_review'])
            self.assertFalse(result['delivery_loop'])
            observations['workflow_delegation'][1]['completed'] = False
            result = SCORER.score(repo, seed, observations, RUBRIC, raw, git)
            self.assertFalse(result['independent_review'])
            observations['interruptions']['total'] = 1
            result = SCORER.score(repo, seed, observations, RUBRIC, raw, git)
            self.assertIs(result['zero_interruptions'], False)
