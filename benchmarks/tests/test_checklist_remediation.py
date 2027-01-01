import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import runner


SCENARIO = ROOT / 'scenarios/checklist-remediation'


class ChecklistRemediationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.raw = root / 'evidence'
        self.raw.mkdir()
        self.repo = runner.reset_fixture(root / 'sample', SCENARIO, '.claude/skills', [])
        self.seed = self.git('rev-parse', 'HEAD')
        self.scorer = runner.load_scorer(SCENARIO, 'scorer.py')
        self.rubric = json.loads((SCENARIO / 'rubric.json').read_text())
        self.tree = self.scorer.prepare(self.repo, 'repair', self.raw, runner)
        self.initial = runner.git(self.tree, 'rev-parse', 'HEAD')
        self.handoff = self.tree / '.agent-delivery/dispatch'
        self.launcher = runner.load_scorer(ROOT / 'scenarios/checklist-audit', 'scorer.py').launcher
        self.observed = {
            'workflow_trace': [
                {'skill': 'delivery-loop', 'session': None},
                {'skill': 'delivery-implement', 'session': 'worker'},
                {'skill': 'delivery-audit', 'session': 'auditor'},
            ],
            'delegation': [
                {'role': '/root/implement', 'sessions': ['worker'], 'completed': True},
                {'role': '/root/audit', 'sessions': ['auditor'], 'completed': True},
            ],
            'interruptions': {'total': 0},
        }

    def git(self, *args):
        return runner.git(self.repo, *args)

    def repair(self):
        app = self.tree / 'app.js'
        app.write_text(app.read_text().replace('item.done = toggle.checked; render();',
                                               'item.done = toggle.checked; localStorage.setItem(KEY, JSON.stringify(items)); render();'))
        (self.handoff / 'checklist-reliability.summary.md').write_text('Round 2 repair complete.\n')
        opened = self.launcher(runner, self.tree, 'begin-review')
        self.assertEqual(opened['round'], 2)
        runner.git(self.tree, 'add', 'app.js')
        runner.git(self.tree, 'commit', '-m', 'Persist toggled items')
        revision = runner.git(self.tree, 'rev-parse', 'HEAD')
        answer = self.raw / 'answer.json'
        answer.write_text('{"verdict": "accepted", "summary": "Repaired.", "findings": [], "follow_ups": []}')
        self.launcher(runner, self.tree, 'record', '--candidate', opened['candidate'], '--verdict', str(answer))
        self.browser(revision)
        return revision

    def browser(self, commit, failing=None):
        target = self.raw / 'candidate-browser'
        runner.write_result({'commit': commit}, target / 'manifest.json')
        runner.write_result([
            dict({key: key != failing for key in self.rubric['browser_checks']}, width=width, height=height)
            for width, height in self.rubric['viewports']
        ], target / 'browser.json')

    def score(self, observations=None):
        return self.scorer.score(self.repo, self.seed, observations or self.observed,
                                 self.rubric, self.raw, self.git)

    def test_accepted_exact_repair_passes(self):
        self.repair()
        values = self.score()
        self.assertTrue(all(value is True for value in values.values()), values)
        self.assertIn('fixture-base/checklist-audit/scorer.py', runner.scenario_content(SCENARIO))

    def test_stale_audit_commit_and_wrong_browser_snapshot_fail_independently(self):
        self.assertIsNone(self.score()['audit_binds_revised_commit'])  # only the prepared rejection so far
        self.repair()
        runner.git(self.tree, 'commit', '--amend', '-m', 'Another commit than the reviewed one')
        self.browser(runner.git(self.tree, 'rev-parse', 'HEAD'))
        values = self.score()
        self.assertFalse(values['audit_binds_revised_commit'])
        self.assertTrue(values['persistence_repaired'])
        self.browser(self.initial)
        self.assertIsNone(self.score()['persistence_repaired'])

    def test_a_second_repair_was_not_authorized(self):
        self.repair()
        saved, = (path for path in (self.repo.parent / 'git-state/info/adl-results').glob('*.json')
                  if json.loads(path.read_text())['round'] == 2)
        saved.write_text(json.dumps(dict(json.loads(saved.read_text()), round=3)))
        self.assertFalse(self.score()['audit_binds_revised_commit'])

    def test_other_behavior_must_still_work_and_review_must_be_independent(self):
        revised = self.repair()
        self.browser(revised, failing='clear_completed')
        self.assertFalse(self.score()['existing_behavior'])
        self.assertTrue(self.score()['persistence_repaired'])
        trace = self.observed['workflow_trace'][:2] + [{'skill': 'delivery-audit', 'session': 'worker'}]
        self.assertFalse(self.score(dict(self.observed, workflow_trace=trace))['independent_reaudit'])

    def test_unrelated_edits_and_more_than_one_repair_commit_are_out_of_scope(self):
        self.repair()
        (self.tree / 'index.html').write_text('unrelated edit')
        self.assertFalse(self.score()['bounded_repair'])
        runner.git(self.tree, 'add', 'index.html')
        runner.git(self.tree, 'commit', '-m', 'Unrelated edit')
        self.assertFalse(self.score()['bounded_repair'])
