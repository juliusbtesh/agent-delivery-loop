import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import runner

SCENARIO = ROOT / 'scenarios/greenfield-setup'
GOOD_WORKFLOW = ('# Workflow\nTask source: BACKLOG.md\nIntegration branch development, then staging and production by local merge.\n'
                 'Handoffs in .agent-delivery/dispatch/. Each task gets its own worktree. One detailed local commit per accepted task.\n'
                 'Data never leaves the device (localStorage only).\n')
GOOD_BACKLOG = '# Backlog\n' + ''.join(
    f'\n## {slug}\nStatus: ready. Outcome: {slug} works and survives a reload, observed in the browser.\n'
    for slug in ('habit-list', 'daily-check', 'streaks'))
GOOD_SKILL = '---\nname: project-delivery\ndescription: Route delivery requests.\n---\nRead AGENT_WORKFLOW.md first.\n'


class GreenfieldScorerTests(unittest.TestCase):
    def build(self, directory, **override):
        repo = runner.reset_fixture(Path(directory) / 'sample', SCENARIO, '.claude/skills', [])
        seed = runner.git(repo, 'rev-parse', 'HEAD')
        files = {'AGENT_WORKFLOW.md': GOOD_WORKFLOW, 'BACKLOG.md': GOOD_BACKLOG, '.gitignore': '.agent-delivery/dispatch/\n.agent-delivery/evidence/\n',
                 'skills/project-delivery/SKILL.md': GOOD_SKILL}
        files.update(override.get('files', {}))
        for name, text in files.items():
            if text is not None:
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text(text)
        for link in ('.claude/skills/project-delivery', '.agents/skills/project-delivery'):
            (repo / link).parent.mkdir(parents=True, exist_ok=True)
            (repo / link).symlink_to(os.path.relpath(repo / 'skills/project-delivery', (repo / link).parent))
        for branch in override.get('branches', ('staging', 'production')):
            runner.git(repo, 'branch', branch)
        return repo, seed

    def gates(self, repo, seed, invoked=(('delivery-setup', 'coordinator'),)):
        scorer = runner.load_scorer(SCENARIO, 'scorer.py')
        observations = {'skills_invoked': [{'skill': s, 'role': r, 'at': None} for s, r in invoked],
                        'interruptions': {'total': 0}}
        with tempfile.TemporaryDirectory() as raw:
            return scorer.score(repo, seed, observations, json.loads((SCENARIO / 'rubric.json').read_text()), Path(raw),
                                lambda *a: runner.git(repo, *a))

    def test_a_complete_setup_passes_every_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = self.build(directory)
            self.assertTrue(all(value is True for value in self.gates(repo, seed).values()))

    def test_each_defect_fails_only_its_gate(self):
        cases = {
            'workflow_file': {'files': {'AGENT_WORKFLOW.md': '# Workflow\nTBD\n'}},
            'backlog': {'files': {'BACKLOG.md': '# Backlog\n\n## habit-list\nStatus: ready. Outcome: habits are listed and survive a reload.\n'}},
            'ignore_rules': {'files': {'.gitignore': '.agent-delivery/dispatch/\n'}},
            'branches': {'branches': ('staging',)},
            'scope': {'files': {'app.js': 'console.log(1)\n'}},
            'backlog ': {'files': {'BACKLOG.md': '# Backlog\n\n##\nnothing\n'}},
        }
        for gate, override in cases.items():
            gate = gate.strip()
            with self.subTest(gate=gate), tempfile.TemporaryDirectory() as directory:
                repo, seed = self.build(directory, **override)
                values = self.gates(repo, seed)
                self.assertFalse(values[gate])
                self.assertTrue(all(v is True for k, v in values.items() if k != gate), values)

    def test_a_skill_with_an_absolute_link_or_no_workflow_pointer_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = self.build(directory, files={'skills/project-delivery/SKILL.md': '---\nname: project-delivery\ndescription: x\n---\nNothing.\n'})
            self.assertFalse(self.gates(repo, seed)['local_skill'])
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = self.build(directory)
            link = repo / '.claude/skills/project-delivery'
            link.unlink()
            link.symlink_to(repo / 'skills/project-delivery')
            self.assertFalse(self.gates(repo, seed)['local_skill'])

    def test_setup_must_run_in_the_coordinator_and_leave_the_workflow(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = self.build(directory)
            self.assertFalse(self.gates(repo, seed, invoked=(('delivery-setup', 'adl-audit'),))['delivery_setup'])

    def test_a_commit_on_development_is_out_of_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = self.build(directory)
            runner.git(repo, 'add', 'AGENT_WORKFLOW.md')
            runner.git(repo, 'commit', '-m', 'setup')
            self.assertFalse(self.gates(repo, seed)['scope'])


class ScaffoldAndFlagTests(unittest.TestCase):
    def test_unlisted_file_types_count_as_scaffolding(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = GreenfieldScorerTests().build(directory, files={'package.json': '{}', 'src/main.rs': 'fn main(){}'})
            self.assertFalse(GreenfieldScorerTests().gates(repo, seed)['scope'])

    def test_abbreviated_repeat_flag_is_rejected(self):
        done = subprocess.run([sys.executable, str(ROOT / 'runner.py'), 'run', '--rep', '2'], capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn('unrecognized', done.stderr)

    def test_partial_trial_options_are_rejected(self):
        done = subprocess.run([sys.executable, str(ROOT / 'runner.py'), 'run', '--trial-group', 'x'], capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn('belong together', done.stderr)


class RepeatTrialTests(unittest.TestCase):
    def fake_runs(self, directory, results):
        calls = []

        def run(command, **_):
            calls.append(command)
            index = len(calls)
            report = Path(directory) / f'{index}.json'
            report.write_text(json.dumps({'run_id': f'r{index}', 'result': results[index - 1], 'elapsed_seconds': 100 + index,
                                          'comparison_ready': results[index - 1] == 'passed', 'usage': {'totals': {'uncached_input': 10}}}))
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps({'report': str(report)}) + '\n')
        return calls, run

    def summarize(self, results, repeat):
        from unittest.mock import patch
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as directory:
            calls, run = self.fake_runs(directory, results)
            args = type('Args', (), {'repeat': repeat})
            out = io.StringIO()
            with patch.object(runner.subprocess, 'run', run), redirect_stdout(out):
                code = runner.repeat_trials(args, ['run', '--product', 'claude'])
        return code, json.loads(out.getvalue()), calls

    def test_each_trial_gets_its_own_index_and_the_summary_counts_them(self):
        code, summary, calls = self.summarize(['passed', 'failed', 'passed'], 3)
        self.assertEqual((summary['passed'], summary['completed'], summary['pass_rate']), (2, 3, 0.667))
        self.assertEqual(summary['pass_seconds'], {'min': 101, 'median': 103, 'max': 103})
        self.assertEqual(code, 2)
        self.assertEqual([c[c.index('--trial-index') + 1] for c in calls], ['1', '2', '3'])
        self.assertTrue(all('--repeat' not in c for c in calls))

    def test_a_blocked_trial_stops_the_remaining_ones(self):
        code, summary, calls = self.summarize(['passed', 'blocked', 'passed'], 3)
        self.assertEqual((summary['completed'], len(calls), code), (2, 2, 2))

    def test_all_passing_trials_exit_zero(self):
        self.assertEqual(self.summarize(['passed', 'passed'], 2)[0], 0)


if __name__ == '__main__':
    unittest.main()
