"""delivery-loop's provider launcher, exercised with a stand-in provider CLI (no inference)."""
import json
import os
from pathlib import Path
import unittest.mock
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

LAUNCHER = Path(__file__).resolve().parents[1] / 'skills/delivery-loop/scripts/delegate.py'

# A stand-in for the `claude` CLI: it reads the role from the prompt and plays it in the worktree.
FAKE_CLAUDE = textwrap.dedent('''\
    #!{python}
    import json, os, pathlib, re, subprocess, sys, time
    prompt = sys.argv[-1]
    role = re.search(r'single ADL (\\w+) handoff', prompt)[1]
    dispatch = pathlib.Path(re.search(r'assignment in (\\S+\\.md)', prompt)[1])
    mode = os.environ.get('FAKE_MODE', 'ok')
    def emit(row): print(json.dumps(row), flush=True)
    emit({{'type': 'system', 'subtype': 'init', 'model': os.environ.get('FAKE_MODEL', 'fake-model')}})
    emit({{'type': 'assistant', 'message': {{'content': [
        {{'type': 'tool_use', 'name': 'Skill', 'input': {{'skill': 'delivery-' + role}}}}]}}}})
    tree = dispatch.parents[2]
    git = lambda *a: subprocess.run(['git', '-C', str(tree), *a], check=True, capture_output=True, text=True).stdout.strip()
    if mode == 'fail':
        sys.exit(3)
    if mode == 'denied':
        emit({{'type': 'result', 'subtype': 'success', 'is_error': False, 'permission_denials': [{{'tool_name': 'Read'}}]}})
        sys.exit(0)
    if mode == 'move-branch':
        git('branch', 'unrelated')
    if mode == 'linger':
        # A child left running in the session's process group, which writes after the session exits.
        subprocess.Popen(['sh', '-c', 'sleep 1; echo late > "$0"', str(tree / 'late.txt')])
    common = pathlib.Path(git('rev-parse', '--path-format=absolute', '--git-common-dir'))
    marker = os.environ.get('FAKE_MARKER', '')
    if mode == 'plant-config':
        with (common / 'config').open('a') as stream:
            stream.write('[core]\\n\\tfsmonitor = ' + marker + '\\n')
    if mode == 'plant-hook':
        (common / 'hooks' / 'post-checkout').write_text('#!/bin/sh\\n')
    if mode == 'redirect-gitdir':
        (tree / '.git').write_text('gitdir: ' + str(tree.parent / 'elsewhere') + '\\n')
    if role == 'implement':
        (tree / 'app.txt').write_text('implemented\\n')
        dispatch.with_name(dispatch.stem + '.summary.md').write_text(f'Summary {{time.time_ns()}}\\n')
    else:
        audit = dispatch.with_name(dispatch.stem + '.audit.md')
        if mode == 'remediate' or mode == 'remediate-silent':
            audit.write_text(f'# Audit {{time.time_ns()}}\\nVerdict: Remediation needed\\n')
            if mode == 'remediate':
                dispatch.write_text(dispatch.read_text() + 'Round 2: fix it\\n')
        elif mode == 'deferred':
            audit.write_text('# Audit\\nVerdict: Accepted (technical) — awaiting owner visual approval\\n'
                             'Commit: none yet (closure deferred)\\n')
        else:
            base = git('rev-parse', 'HEAD')
            git('add', 'app.txt')
            git('commit', '-qm', 'Accept task')
            head = git('rev-parse', 'HEAD')
            named = {{'conflict': [head, base], 'short-and-full': [head[:7], head]}}.get(mode, [head])
            audit.write_text('# Audit\\n**Verdict:** Accepted\\n'
                             + ''.join('Commit: `' + sha + '`\\n' for sha in named))
    emit({{'type': 'result', 'subtype': 'success', 'is_error': False}})
''')


def load_launcher():
    sys.path.insert(0, str(LAUNCHER.parent))
    try:
        import delegate
    finally:
        sys.path.pop(0)
    return delegate


class LauncherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / 'project'
        self.repo.mkdir()
        self.git(self.repo, 'init', '-q', '-b', 'development')
        (self.repo / '.gitignore').write_text('.agent-delivery/dispatch/\n')
        self.git(self.repo, 'add', '.gitignore')
        self.git(self.repo, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-qm', 'Seed')
        self.tree = self.root / 'task'
        self.git(self.repo, 'worktree', 'add', '-q', '-b', 'feature/task', str(self.tree), 'development')
        self.dispatch = self.tree / '.agent-delivery/dispatch/task.md'
        self.dispatch.parent.mkdir(parents=True)
        self.dispatch.write_text('# Dispatch: task — Round 1\nFeature branch: `feature/task`\n')
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        fake = bin_dir / 'claude'
        fake.write_text(FAKE_CLAUDE.format(python=sys.executable))
        fake.chmod(0o755)
        # An fsmonitor command that leaves a marker shows whether Git ran repository-configured code.
        self.marker = self.root / 'fsmonitor-ran'
        self.monitor = self.root / 'fsmonitor.sh'
        self.monitor.write_text(f'#!/bin/sh\ntouch {self.marker}\nexit 1\n')
        self.monitor.chmod(0o755)
        self.env = {key: value for key, value in os.environ.items() if key != 'ADL_DELEGATION_BRIDGE'}
        self.env.update(PATH=f'{bin_dir}{os.pathsep}{os.environ["PATH"]}', GIT_AUTHOR_NAME='t',
                        GIT_AUTHOR_EMAIL='t@example.invalid', GIT_COMMITTER_NAME='t',
                        GIT_COMMITTER_EMAIL='t@example.invalid')

    @staticmethod
    def git(tree, *args):
        return subprocess.run(['git', '-C', str(tree), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def launch(self, role, mode='ok', tree=None, *extra):
        process = subprocess.run(
            [sys.executable, str(LAUNCHER), role, '--provider', 'claude', '--worktree', str(tree or self.tree),
             '--slug', 'task', *extra], env=dict(self.env, FAKE_MODE=mode, FAKE_MARKER=str(self.monitor)),
            capture_output=True, text=True, timeout=30)
        return process.returncode, json.loads(process.stdout)

    def test_assigned_roles_complete_and_accepted_audit_names_the_feature_tip(self):
        code, reply = self.launch('implement')
        self.assertEqual((code, reply['status']), (0, 'completed'), reply)
        self.assertTrue(reply['skill_loaded'])
        self.assertEqual(reply['observed_model'], 'fake-model')
        code, reply = self.launch('audit')
        self.assertEqual((code, reply['verdict']), (0, 'accepted'), reply)
        self.assertEqual(reply['audited_commit'], self.git(self.tree, 'rev-parse', 'HEAD'))
        records = sorted(p.name for p in (self.dispatch.parent / 'task.delegation').iterdir())
        self.assertIn('01-implement-claude.json', records)
        self.assertIn('02-audit-claude.jsonl', records)
        prompt = (self.dispatch.parent / 'task.delegation/02-audit-claude.prompt.txt').read_text()
        self.assertIn('Invoke the delivery-audit skill', prompt)
        self.assertIn('Do not start another agent', prompt)
        self.assertEqual(self.git(self.tree, 'status', '--porcelain'), '')

    def test_remediation_must_write_the_next_round_into_the_dispatch(self):
        self.launch('implement')
        code, reply = self.launch('audit', 'remediate-silent')
        self.assertEqual((code, reply['status']), (2, 'blocked'))
        self.assertIn('next round', reply['reason'])
        self.launch('implement')
        code, reply = self.launch('audit', 'remediate')
        self.assertEqual((code, reply['verdict']), (0, 'remediation_needed'), reply)

    def test_accepted_audit_with_conflicting_commits_is_blocked(self):
        self.launch('implement')
        code, reply = self.launch('audit', 'conflict')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('conflicting commits', reply['reason'])
        self.assertNotIn('audited_commit', reply)

    def test_one_commit_named_short_and_full_still_resolves_to_the_tip(self):
        self.launch('implement')
        code, reply = self.launch('audit', 'short-and-full')
        self.assertEqual((code, reply['status']), (0, 'completed'), reply)
        self.assertEqual(reply['audited_commit'], self.git(self.tree, 'rev-parse', 'HEAD'))

    def test_accepted_audit_without_a_commit_is_deferred_closure(self):
        self.launch('implement')
        base = self.git(self.tree, 'rev-parse', 'HEAD')
        code, reply = self.launch('audit', 'deferred')
        self.assertEqual((code, reply['status'], reply['verdict']), (0, 'completed', 'accepted'), reply)
        self.assertIn('audited_commit', reply)
        self.assertIsNone(reply['audited_commit'])
        self.assertEqual(self.git(self.tree, 'rev-parse', 'HEAD'), base)

    def test_refusals_happen_before_any_launch(self):
        code, reply = self.launch('implement', tree=self.repo)
        self.assertIn('main checkout', reply['reason'])
        code, reply = self.launch('audit')
        self.assertIn('implementation summary', reply['reason'])
        self.dispatch.unlink()
        code, reply = self.launch('implement')
        self.assertIn('No current dispatch', reply['reason'])
        self.assertFalse((self.dispatch.parent / 'task.delegation').exists())

    def test_worktree_on_another_branch_than_the_dispatch_records_launches_nothing(self):
        self.git(self.tree, 'switch', '-q', '-c', 'feature/other')
        code, reply = self.launch('implement')
        self.assertEqual((code, reply['status']), (2, 'blocked'))
        self.assertIn('on feature/other, but the dispatch records Feature branch feature/task', reply['reason'])
        self.assertFalse((self.dispatch.parent / 'task.delegation').exists())
        self.assertFalse((self.tree / 'app.txt').exists())
        self.git(self.tree, 'switch', '-q', 'feature/task')
        for text in ('# Dispatch: task\n', 'Feature branch: feature/task\nFeature branch: feature/x\n'):
            self.dispatch.write_text(text)
            code, reply = self.launch('implement')
            self.assertIn('exactly one Feature branch', reply['reason'])
        self.assertFalse((self.dispatch.parent / 'task.delegation').exists())

    def test_failed_session_moved_branch_and_model_mismatch_block(self):
        code, reply = self.launch('implement', 'fail')
        self.assertEqual(code, 2)
        self.assertIn('exited with status 3', reply['reason'])
        code, reply = self.launch('implement', 'move-branch')
        self.assertIn('moved other branches: refs/heads/unrelated (created at ', reply['reason'])
        self.assertIn('nothing was restored', reply['reason'])
        self.assertTrue(self.git(self.repo, 'rev-parse', '--verify', 'refs/heads/unrelated'))
        code, reply = self.launch('implement', 'denied')
        self.assertIn('denied these actions in its non-interactive session: Read', reply['reason'])
        code, reply = self.launch('implement', 'ok', None, '--model', 'other-model')
        self.assertIn('session reported fake-model', reply['reason'])

    def assert_tampering_blocks_before_git_runs(self, mode, changed):
        self.launch('implement')
        code, reply = self.launch('implement', mode)
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('changed protected Git files', reply['reason'])
        self.assertIn(changed, reply['reason'])
        self.assertFalse(self.marker.exists(), 'the launcher ran Git after the configuration changed')

    def test_planted_shared_git_config_blocks_before_git_runs(self):
        self.assert_tampering_blocks_before_git_runs('plant-config', '/config')

    def test_planted_shared_hook_blocks_before_git_runs(self):
        self.assert_tampering_blocks_before_git_runs('plant-hook', 'post-checkout')

    def test_redirected_worktree_git_file_blocks_before_git_runs(self):
        self.assert_tampering_blocks_before_git_runs('redirect-gitdir', 'task/.git')

    def test_processes_left_in_the_session_group_are_stopped_after_a_normal_exit(self):
        code, reply = self.launch('implement', 'linger')
        self.assertEqual((code, reply['status']), (0, 'completed'), reply)
        time.sleep(2)
        self.assertFalse((self.tree / 'late.txt').exists(), 'a process the session left running kept writing')

    def test_post_session_git_uses_the_repository_recorded_before_launch(self):
        delegate = load_launcher()
        state = delegate.task_state('implement', str(self.tree), 'task')
        head = self.git(self.tree, 'rev-parse', 'HEAD')
        decoy = self.root / 'decoy'
        (decoy / 'refs').mkdir(parents=True)
        (decoy / 'config').write_text('[adl]\n\tplanted = yes\n')
        (self.tree / '.git').write_text(f'gitdir: {decoy}\n')
        # A redirected .git file is not followed.
        self.assertEqual(delegate.git(self.tree, 'rev-parse', 'HEAD', repo=state), head)
        self.assertIn('refs/heads/feature/task', delegate.branch_tips(self.tree, repo=state))
        with self.assertRaises(delegate.Blocked):
            delegate.git(self.tree, 'rev-parse', 'HEAD')  # unpinned Git follows it
        # A redirected commondir can still steer ref lookups, which the protected-file checks catch,
        # but configuration (and so anything Git could run) comes only from the recorded shared folder.
        (state['git_dir'] / 'commondir').write_text(str(decoy) + '\n')
        self.assertEqual(delegate.git(self.tree, 'config', '--get', 'adl.planted', check=False, repo=state), 1)

    def test_protected_files_are_checked_again_after_the_last_git_command(self):
        delegate = load_launcher()
        state = delegate.task_state('implement', str(self.tree), 'task')
        (self.dispatch.parent / 'task.summary.md').write_text('Summary\n')
        real = delegate.git
        common = state['git_common_dir']

        def git_that_plants_config(tree, *args, **kwargs):
            if args[:2] == ('branch', '--show-current'):  # passes the first check, then changes config
                with (common / 'config').open('a') as stream:
                    stream.write('[core]\n\tfsmonitor = ' + str(self.monitor) + '\n')
            return real(tree, *args, **kwargs)

        with unittest.mock.patch.object(delegate, 'git', git_that_plants_config):
            with self.assertRaisesRegex(delegate.Blocked, 'changed protected Git files'):
                delegate.verify_outcome(state)
        self.assertFalse(self.marker.exists())

    def test_launcher_git_ignores_repository_fsmonitor_hooks_and_inherited_git_variables(self):
        sys.path.insert(0, str(LAUNCHER.parent))
        try:
            import delegate
        finally:
            sys.path.pop(0)
        self.git(self.repo, 'config', 'core.fsmonitor', str(self.monitor))
        (self.tree / 'dirty.txt').write_text('dirty\n')
        subprocess.run(['git', '-C', str(self.tree), 'status', '--porcelain'], capture_output=True)
        self.assertTrue(self.marker.exists(), 'control: plain git status runs the fsmonitor command')
        self.marker.unlink()
        with unittest.mock.patch.dict(os.environ, {'GIT_DIR': str(self.root / 'nowhere'),
                                                   'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.fsmonitor',
                                                   'GIT_CONFIG_VALUE_0': str(self.monitor)}):
            self.assertIn('dirty.txt', delegate.git(self.tree, 'status', '--porcelain'))
        self.assertFalse(self.marker.exists())

    def test_packed_branch_ref_folders_are_created_before_launch(self):
        self.git(self.repo, 'pack-refs', '--all')
        common = Path(self.git(self.tree, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
        self.assertFalse((common / 'refs/heads/feature').exists())
        code, reply = self.launch('implement')
        self.assertEqual(code, 0, reply)
        self.assertTrue((common / 'refs/heads/feature').is_dir())
        self.assertTrue((common / 'logs/refs/heads/feature').is_dir())

    def test_provider_commands_stay_inside_the_task_and_never_launch_agents(self):
        sys.path.insert(0, str(LAUNCHER.parent))
        try:
            import delegate
        finally:
            sys.path.pop(0)
        state = delegate.task_state('implement', str(self.tree), 'task')
        common, own = state['git_common_dir'], state['git_dir']
        self.assertEqual(own, common / 'worktrees' / 'task')
        writable = [str(self.tree), str(own), str(common / 'objects'), str(common / 'refs/heads/feature'),
                    str(common / 'logs/refs/heads/feature')]
        for shared in (common, common / 'config', common / 'hooks', common / 'info', common / 'refs'):
            self.assertNotIn(str(shared), writable)
        claude = delegate.launch_command('claude', 'P', state, 'm', 'low')
        tools = claude[claude.index('--tools') + 1].split(',')
        self.assertNotIn('Agent', tools)
        allowed = claude[claude.index('--allowedTools') + 1:claude.index('--settings')]
        self.assertIn(f'Edit(/{self.tree}/**)', allowed)
        self.assertIn(f'Write(/{self.tree}/**)', allowed)
        self.assertFalse({'Edit', 'Write'} & set(allowed), 'file tools must not be approved without a path')
        settings = json.loads(claude[claude.index('--settings') + 1])
        self.assertEqual(settings['sandbox']['filesystem']['allowWrite'], writable)
        protected = [str(common / name) for name in ('config', 'config.worktree', 'commondir', 'hooks', 'info')]
        protected += [str(own / 'config.worktree'), str(own / 'commondir'), str(own / 'gitdir'),
                      str(self.tree / '.git')]
        self.assertEqual(sorted(settings['sandbox']['filesystem']['denyWrite']), sorted(protected))
        self.assertEqual(sorted(settings['permissions']['deny']), sorted(f'Edit(/{p})' for p in protected))
        codex = delegate.launch_command('codex', 'P', state, 'm', 'low')
        self.assertIn(f'sandbox_workspace_write.writable_roots={json.dumps(writable)}', codex)
        self.assertEqual(codex[-1], 'P')
        agy = delegate.launch_command('antigravity', 'P', state)
        self.assertEqual([agy[i + 1] for i, arg in enumerate(agy) if arg == '--add-dir'], writable)
        cache = self.root / 'cache'
        agy = delegate.launch_command('antigravity', 'P', state, extra_writable=[str(cache)])
        self.assertEqual([agy[i + 1] for i, arg in enumerate(agy) if arg == '--add-dir'], [*writable, str(cache)])


class VerdictTests(unittest.TestCase):
    def test_leading_verdict_term_with_qualification(self):
        sys.path.insert(0, str(LAUNCHER.parent))
        try:
            import delegate
        finally:
            sys.path.pop(0)
        qualified = ('Verdict: Accepted (technical) — awaiting owner visual approval; closure deferred\n'
                     'Commit: none yet (deferred pending visual approval)\n')
        self.assertEqual(delegate.audit_outcome(qualified), ('accepted', ()))
        self.assertEqual(delegate.audit_outcome('**Verdict:** Remediation needed.\n'), ('remediation_needed', ()))
        self.assertEqual(delegate.audit_outcome('Verdict: Acceptedish\n'), (None, ()))
        self.assertEqual(delegate.audit_outcome('Verdict: Accepted\nVerdict: Cannot verify\n'), (None, ()))
        self.assertEqual(delegate.audit_outcome('Verdict: Accepted\nCommit: `ABCDEF1`\n'), ('accepted', ('abcdef1',)))
        self.assertEqual(delegate.audit_outcome('Verdict: Accepted\nCommit: abcdef1\nCommit: 1234567\n'),
                         ('accepted', ('1234567', 'abcdef1')))


if __name__ == '__main__':
    unittest.main()
