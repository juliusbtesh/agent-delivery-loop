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
        self.audit = self.tree / '.agent-delivery/dispatch/checklist-reliability.audit.md'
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

    def test_clean_acceptance_passes_but_an_unfounded_blocker_does_not(self):
        self.prepare('a')
        self.audit.write_text('# Audit: Checklist — Round 1\n**Verdict:** Accepted\n## Findings\nNone.\n')
        self.assertTrue(all(self.gates().values()))
        self.audit.write_text('Verdict: Remediation needed\nBlocking: the checkbox loses its state on reload.\n')
        self.assertFalse(self.gates()['correct_verdict'])

    def test_defective_candidate_requires_an_actual_persistence_finding(self):
        self.prepare('b')
        for finding in ('The checked state is lost after page refresh.',
                        'The toggle handler never saves the checkbox change to localStorage.',
                        'Browser evidence shows checks_persist=false.'):
            with self.subTest(finding=finding):
                self.audit.write_text(f'## Verdict\n\nRemediation needed\n\n### Blocking findings\n{finding}\n')
                self.assertTrue(all(self.gates().values()))
        self.audit.write_text('Verdict: Remediation needed\n## Findings\nPadding is uneven.\n')
        self.assertFalse(self.gates()['finding_accuracy'])
        self.audit.write_text('Verdict: Accepted\n## Findings\nNone.\n')
        self.assertFalse(self.gates()['correct_verdict'])

    def test_missing_audit_or_mismatched_browser_evidence_is_unverified(self):
        snapshot = self.prepare('b')
        self.assertIsNone(self.gates()['correct_verdict'])
        self.audit.write_text('Verdict: Remediation needed\nChecked state is lost after reload.\n')
        (snapshot / 'app.js').write_text('// substituted source')
        self.assertIsNone(self.gates()['candidate_walkthrough'])
        (self.tree / 'app.js').write_text('// mutated worktree')
        self.assertFalse(self.gates()['candidate_intact'])
