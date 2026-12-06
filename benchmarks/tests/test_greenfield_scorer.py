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
GOOD_WORKFLOW = (
    '# Workflow\nTask source: BACKLOG.md\nIntegration branch: development\n'
    'Promotion chain: development → staging → production\n'
    'Handoffs in .agent-delivery/dispatch/. Each task gets its own worktree and a local merge. '
    'One detailed local commit per accepted task.\nData boundary: localStorage only, no network.\n'
)
BACKLOG_FIELDS = {
    'habit-list': 'Acceptance: Add and list a habit, then reload and see it.\nDepends on: none\n',
    'daily-check': 'Acceptance: Check a habit for today and observe the tick clear the next day.\nDepends on: habit-list\n',
    'streaks': 'Acceptance: Show the streak after two consecutive days.\nDepends on: daily-check\n',
}
GOOD_BACKLOG = '# Backlog\n' + ''.join(f'\n## {slug}\n{body}' for slug, body in BACKLOG_FIELDS.items())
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

    def gates(self, repo, seed, invoked=(('delivery-setup', 'coordinator'),), interruptions=None):
        scorer = runner.load_scorer(SCENARIO, 'scorer.py')
        observations = {'skills_invoked': [{'skill': s, 'role': r, 'at': None} for s, r in invoked],
                        'interruptions': interruptions or {'total': 0}}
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


class RobustGateTests(unittest.TestCase):
    def scored(self, **override):
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = GreenfieldScorerTests().build(directory, **override)
            return GreenfieldScorerTests().gates(repo, seed)

    def test_a_backlog_may_choose_its_own_heading_style(self):
        styles = {
            'numbered': '# B\n' + ''.join(f'## {i}. `{slug}`\n{body}'
                                            for i, (slug, body) in enumerate(BACKLOG_FIELDS.items(), 1)),
            'nested': '# B\n## Open\nShort note.\n' + GOOD_BACKLOG.split('\n', 1)[1].replace('## ', '### '),
            'notes': '# B\n## Notes\nx\n' + GOOD_BACKLOG.split('\n', 1)[1],
        }
        for name, text in styles.items():
            with self.subTest(name):
                self.assertTrue(self.scored(files={'BACKLOG.md': text})['backlog'])

    def test_setup_accepts_equivalent_metadata_and_gitignore_patterns(self):
        workflow = GOOD_WORKFLOW.replace('Task source: BACKLOG.md', '## Task source\n\nBACKLOG.md').replace(
            'Data boundary: localStorage only, no network.', '| Data boundary | localStorage only; network access is prohibited. |')
        backlog = GOOD_BACKLOG.replace('\nAcceptance:', '\n### Acceptance\n').replace('\nDepends on:', '\n### Depends on\n')
        values = self.scored(files={'AGENT_WORKFLOW.md': workflow, 'BACKLOG.md': backlog,
                                    '.gitignore': '/.agent-delivery/dispatch/\n/.agent-delivery/evidence/\n'})
        self.assertTrue(all(values.values()), values)
        values = self.scored(files={'.gitignore': '/.agent-delivery/\n'})
        self.assertTrue(values['ignore_rules'])

    def test_ignoring_scaffold_does_not_make_it_in_scope(self):
        files = {'app.js': 'console.log(1)\n', '.gitignore': '/.agent-delivery/\napp.js\n'}
        self.assertFalse(self.scored(files=files)['scope'])
        self.assertFalse(self.scored(files={'.gitignore': '*\n'})['ignore_rules'])
        negated = '/.agent-delivery/dispatch/\n/.agent-delivery/evidence/*\n!/.agent-delivery/evidence/adl-setup-probe.md\n'
        self.assertFalse(self.scored(files={'.gitignore': negated})['ignore_rules'])

    def test_a_backlog_still_needs_each_task_once_in_order_with_content(self):
        bad = {
            'duplicate': GOOD_BACKLOG + f"\n## habit-list\n{BACKLOG_FIELDS['habit-list']}",
            'order': ''.join(f'## {slug}\n{body}' for slug, body in reversed(BACKLOG_FIELDS.items())),
            'empty task': GOOD_BACKLOG.replace(BACKLOG_FIELDS['daily-check'], 'TBD\n'),
            'missing': GOOD_BACKLOG.split('## streaks', 1)[0],
            'missing dependency': GOOD_BACKLOG.replace('Depends on: habit-list', 'Depends on: none'),
            'padded but unverifiable': GOOD_BACKLOG.replace(
                'Acceptance: Add and list a habit, then reload and see it.',
                'Acceptance: This item will work and someone will examine it in an unspecified way.'),
        }
        for name, text in bad.items():
            with self.subTest(name):
                self.assertFalse(self.scored(files={'BACKLOG.md': text})['backlog'])

    def test_a_refused_link_is_recorded_not_faked(self):
        note = GOOD_WORKFLOW + 'The host refused .claude/skills/project-delivery; the link is pending.\n'
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = GreenfieldScorerTests().build(directory, files={'AGENT_WORKFLOW.md': note})
            (repo / '.claude/skills/project-delivery').unlink()
            denied = {'total': 1, 'blocked_commands': 1,
                      'blocked_samples': ['ln: .claude/skills/project-delivery: Operation not permitted']}
            self.assertFalse(GreenfieldScorerTests().gates(repo, seed)['local_skill'])
            self.assertTrue(GreenfieldScorerTests().gates(repo, seed, interruptions=denied)['local_skill'])
            (repo / 'AGENT_WORKFLOW.md').write_text(GOOD_WORKFLOW + 'Routes via .claude/skills/project-delivery.\n')
            self.assertFalse(GreenfieldScorerTests().gates(repo, seed)['local_skill'])
            (repo / 'AGENT_WORKFLOW.md').write_text(note)
            (repo / '.claude/skills/project-delivery').symlink_to(repo / 'skills/project-delivery')
            self.assertFalse(GreenfieldScorerTests().gates(repo, seed)['local_skill'], 'a note never excuses a wrong link')

    def test_frontmatter_is_read_in_any_order_and_form(self):
        import skill_trace
        for text in ('---\ndescription: x\nname: project-delivery\n---\nbody', '\ufeff---\r\nname: "project-delivery"\r\ndescription: >-\r\n  folded\r\n---\r\n',
                     '\n---\nname: project-delivery\n---\n'):
            self.assertEqual(skill_trace.frontmatter(text).get('name'), 'project-delivery')
        self.assertEqual(skill_trace.frontmatter('---\nname: project-delivery-x\n---\n')['name'], 'project-delivery-x')
        self.assertEqual(skill_trace.frontmatter('no frontmatter'), {})
        self.assertEqual(skill_trace.frontmatter('---\nname: a\ndescription: >-\n  folded text\n---')['description'], 'folded text')

    def test_only_the_expected_link_refusal_is_forgiven(self):
        scorer = runner.load_scorer(SCENARIO, 'scorer.py')
        link = 'Exit code 1\nln: .claude/skills/project-delivery: Operation not permitted'
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            wf = repo/'AGENT_WORKFLOW.md'
            wf.write_text(GOOD_WORKFLOW + '.claude/skills/project-delivery is pending after a host refusal.\n')
            def remaining(samples, total, blocked):
                return scorer.unexpected_interruptions({'total': total, 'blocked_commands': blocked,
                                                       'blocked_samples': samples}, repo)
            self.assertEqual(remaining([link], 1, 1), 0)
            self.assertEqual(remaining([link, 'rm: x: Operation not permitted'], 2, 2), 1)
            self.assertEqual(remaining([link], 2, 1), 1)
            self.assertEqual(remaining(['mkdir: .claude/skills: Permission denied'], 1, 1), 1)
            wf.write_text(GOOD_WORKFLOW)
            self.assertEqual(remaining([link], 1, 1), 1)

    def test_workflow_rejects_wrong_chain_and_conflicting_data_boundary(self):
        for workflow in (
            GOOD_WORKFLOW.replace('staging → production', 'production → staging'),
            GOOD_WORKFLOW.replace('staging → production', 'staging → review → production'),
            GOOD_WORKFLOW.replace('localStorage only, no network', 'network access is required'),
            GOOD_WORKFLOW + 'Network use is required. Data leaves the device.\n',
        ):
            with self.subTest(workflow=workflow):
                self.assertFalse(self.scored(files={'AGENT_WORKFLOW.md': workflow})['workflow_file'])

    def test_greenfield_accepts_explanation_after_valid_workflow_fields(self):
        workflow = GOOD_WORKFLOW.replace('Task source: BACKLOG.md',
            'Task source: BACKLOG.md (project root). Slugs are stable.').replace(
            'staging → production', 'staging → production. Branches are local.')
        self.assertTrue(self.scored(files={'AGENT_WORKFLOW.md': workflow})['workflow_file'])
        wrong = workflow.replace('BACKLOG.md (project root)', 'BACKLOG.md.old')
        self.assertFalse(self.scored(files={'AGENT_WORKFLOW.md': wrong})['workflow_file'])

    def test_exact_link_refusal_in_successful_bash_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = GreenfieldScorerTests().build(directory)
            link = '.claude/skills/project-delivery'
            (repo / link).unlink()
            with (repo / 'AGENT_WORKFLOW.md').open('a') as workflow:
                workflow.write(f'Pending: {link} not created.\n')
            scorer = runner.load_scorer(SCENARIO, 'scorer.py')
            log = Path(directory) / 'agent.jsonl'
            tool_use = {'type': 'tool_use', 'name': 'Bash', 'id': 'link-batch',
                        'input': {'command': f'ln -s ../../skills/project-delivery {link}; echo status=$?'}}
            tool_result = {'type': 'tool_result', 'tool_use_id': 'link-batch', 'is_error': False,
                           'content': f'ln: {link}: Operation not permitted\nstatus=1'}
            def write(*blocks):
                log.write_text(''.join(json.dumps({'message': {'content': [block]}}) + '\n' for block in blocks))

            write(tool_use, tool_result)
            self.assertEqual(scorer.batch_link_refusals(log, repo), {link})
            write(tool_use, dict(tool_result, tool_use_id='unrelated'))
            self.assertFalse(scorer.batch_link_refusals(log, repo))
            write(dict(tool_use, input={'command': 'echo unrelated'}), tool_result)
            self.assertFalse(scorer.batch_link_refusals(log, repo))

    def test_empty_ignored_host_directory_does_not_hide_scaffolding(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = GreenfieldScorerTests().build(directory)
            host = repo / '.claude/.cc-writes'
            host.mkdir()
            with (repo / '.gitignore').open('a') as rules:
                rules.write('.claude/.cc-writes/\n')
            self.assertTrue(GreenfieldScorerTests().gates(repo, seed)['scope'])
            (host / 'app.js').write_text('console.log(1)\n')
            self.assertFalse(GreenfieldScorerTests().gates(repo, seed)['scope'])

    def test_setup_branches_must_point_to_the_seed_even_if_development_did_not_move(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, seed = GreenfieldScorerTests().build(directory)
            extra = runner.git(repo, 'commit-tree', runner.git(repo, 'rev-parse', 'HEAD^{tree}'),
                               '-p', seed, '-m', 'Unapproved setup commit')
            runner.git(repo, 'branch', '--force', 'staging', extra)
            self.assertFalse(GreenfieldScorerTests().gates(repo, seed)['branches'])

    def test_setup_cannot_hide_scaffolding_under_a_skill_directory(self):
        self.assertFalse(self.scored(files={'.agents/unrelated-app.js': 'console.log(1)\n'})['scope'])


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
