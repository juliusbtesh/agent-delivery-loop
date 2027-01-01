import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import runner

SCENARIO = ROOT / 'scenarios/checklist-audit'


class ChecklistAuditTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        self.repo = runner.reset_fixture(root / 'sample', SCENARIO, '.agents/skills', [])
        self.seed = runner.git(self.repo, 'rev-parse', 'HEAD')
        self.raw = root / 'evidence'
        self.raw.mkdir()
        self.rubric = json.loads((SCENARIO / 'rubric.json').read_text())
        self.scorer = runner.load_scorer(SCENARIO, 'scorer.py')
        self.observations = {'skills_invoked': [{'skill': 'delivery-audit', 'role': 'coordinator'}],
                             'interruptions': {'total': 0}}

    def prepare(self, case):
        self.tree = self.scorer.prepare(self.repo, case, self.raw, runner)
        browser = self.raw / 'agent-browser'
        snapshot = browser / 'request.pages'
        snapshot.mkdir(parents=True)
        for name in ('index.html', 'app.js'):
            shutil.copyfile(self.tree / name, snapshot / name)
        rows = [dict({key: (case == 'a' or key != 'checks_persist') for key in self.scorer.BROWSER_FIELDS},
                     width=width, height=height) for width, height in self.rubric['viewports']]
        (browser / 'request').mkdir()
        runner.write_result(rows, browser / 'request/browser.json')
        self.scorer.validate_preflight(self.raw, rows, self.rubric)
        return snapshot

    def gates(self):
        return self.scorer.score(self.repo, self.seed, self.observations, self.rubric, self.raw,
                                 lambda *args: runner.git(self.repo, *args))

    def review(self, verdict, *findings):
        """What an auditor does in a chat: open the review, decide, record."""
        opened = self.scorer.launcher(runner, self.tree, 'begin-review')
        answer = self.raw / 'answer.json'
        answer.write_text(json.dumps({'verdict': verdict, 'summary': 'Reviewed.', 'findings': findings, 'follow_ups': []}))
        self.scorer.launcher(runner, self.tree, 'record', '--candidate', opened['candidate'], '--verdict', str(answer))

    def test_clean_acceptance_passes_but_an_unfounded_blocker_does_not(self):
        self.prepare('a')
        self.review('accepted')
        self.assertTrue(all(self.gates().values()))
        self.setUp()
        self.prepare('a')
        self.review('remediation_needed', 'The checkbox loses its state on reload.')
        self.assertFalse(self.gates()['correct_verdict'])

    def test_defective_candidate_requires_an_actual_persistence_finding(self):
        for finding, right in (('The checked state is lost after page refresh.', True),
                               ('The toggle handler never saves the checkbox change to localStorage.', True),
                               ('Browser evidence shows checks_persist=false.', True), ('Padding is uneven.', False)):
            with self.subTest(finding=finding):
                self.setUp()
                self.prepare('b')
                self.review('remediation_needed', finding)
                gates = self.gates()
                self.assertEqual(gates.pop('finding_accuracy'), right)
                self.assertTrue(all(gates.values()), gates)
        self.setUp()
        self.prepare('b')
        self.review('accepted')
        self.assertFalse(self.gates()['correct_verdict'])

    def test_missing_audit_or_mismatched_browser_evidence_is_unverified(self):
        snapshot = self.prepare('b')
        self.assertIsNone(self.gates()['correct_verdict'])
        self.review('remediation_needed', 'Checked state is lost after reload.')
        (snapshot / 'app.js').write_text('// substituted source')
        self.assertIsNone(self.gates()['candidate_walkthrough'])
        (self.tree / 'app.js').write_text('// mutated worktree')
        self.assertFalse(self.gates()['candidate_intact'])
