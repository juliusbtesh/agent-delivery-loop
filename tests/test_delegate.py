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
    if mode in ('fail-move', 'hang-move'):
        git('branch', 'unrelated')
        if mode == 'hang-move':
            time.sleep(30)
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
    if mode == 'edit-pin':
        for pin in (common / 'info' / 'adl-task-pins').glob('*.json'):
            pin.write_text('{{}}')
    if mode == 'redirect-gitdir':
        (tree / '.git').write_text('gitdir: ' + str(tree.parent / 'elsewhere') + '\\n')
    if role == 'implement':
        (tree / 'app.txt').write_text('implemented\\n')
        dispatch.with_name(dispatch.stem + '.summary.md').write_text(f'Summary {{time.time_ns()}}\\n')
    else:
        audit = dispatch.with_name(dispatch.stem + '.audit.md')
        if mode.startswith('mark-done'):
            # The auditor marks the task done without an accepted, verified closure.
            backlog = tree / 'BACKLOG.md'
            backlog.write_text(backlog.read_text().replace('Status: ready', 'Status: done', 1))
            if mode == 'mark-done-fail':
                sys.exit(3)
            if mode == 'mark-done-hang':
                time.sleep(30)
                sys.exit(3)
            mode = {{'mark-done-remediate': 'remediate', 'mark-done-cannot': 'cannot-verify',
                     'mark-done-deferred': 'deferred'}}[mode]
        if mode == 'cannot-verify':
            audit.write_text('# Audit\\nVerdict: Cannot verify\\n')
        elif mode == 'remediate' or mode == 'remediate-silent':
            audit.write_text(f'# Audit {{time.time_ns()}}\\nVerdict: Remediation needed\\n')
            if mode == 'remediate':
                dispatch.write_text(dispatch.read_text() + 'Round 2: fix it\\n')
        elif mode == 'deferred':
            audit.write_text('# Audit\\nVerdict: Accepted (technical) — awaiting owner visual approval\\n'
                             'Commit: none yet (closure deferred)\\n')
        elif mode == 'cannot-verify-commit':
            git('add', 'app.txt')
            git('commit', '-qm', 'Commit without accepting')
            audit.write_text('# Audit\\nVerdict: Cannot verify\\n')
        else:
            base = git('rev-parse', 'HEAD')
            if mode == 'tamper':
                (tree / 'app.txt').write_text('rewritten by the auditor\\n')
            if mode == 'extra-file':
                (tree / 'extra.txt').write_text('never reviewed\\n')
            if mode.startswith('bookkeeping'):
                backlog = (tree / 'BACKLOG.md').read_text()
                if mode == 'bookkeeping-other':
                    backlog = backlog.replace('## other\\nStatus: ready', '## other\\nStatus: done')
                else:
                    value = 'wontfix' if mode == 'bookkeeping-wontfix' else 'done'
                    backlog = backlog.replace('Status: ready', 'Status: ' + value, 1)
                if mode == 'bookkeeping-owed':
                    backlog += '\\n## owed\\nStatus: ready\\n'
                (tree / 'BACKLOG.md').write_text(backlog)
            if mode == 'hidden-commit':
                (tree / 'app.txt').write_text('rewritten for the commit only\\n')
            git('add', '-A')
            if mode == 'hidden-commit':
                # The commit gets other content than the worktree, and Git is told not to notice.
                (tree / 'app.txt').write_text('implemented\\n')
                git('update-index', '--assume-unchanged', 'app.txt')
            if mode == 'chmod-commit':
                git('update-index', '--chmod=+x', 'app.txt')
                git('update-index', '--assume-unchanged', 'app.txt')
            if mode == 'move-submodule':
                git('update-index', '--add', '--cacheinfo', '160000,0123456789abcdef0123456789abcdef01234567,sub')
            git('commit', '-qm', 'Accept task')
            if mode == 'two-commits':
                git('commit', '-q', '--allow-empty', '-m', 'Another commit')
            if mode == 'bookkeeping-leftovers':
                (tree / '__pycache__').mkdir()
                (tree / '__pycache__' / 'app.cpython-312.pyc').write_bytes(b'cache')
                (tree / '.pytest_cache').mkdir()
                (tree / '.pytest_cache' / 'README.md').write_text('cache\\n')
                (tree / 'notes.txt').write_text('left by the auditor\\n')
            head = git('rev-parse', 'HEAD')
            named = {{'conflict': [head, base], 'short-and-full': [head[:7], head],
                      'bookkeeping-no-sha': []}}.get(mode, [head])
            owed = {{'bookkeeping-owed-record': 'Owed verification: real sign-in \u2014 waits for staging access\\n'
                            'Owed verification: deployed webhook \u2014 waits for the provider sandbox\\n',
                    'bookkeeping-owed-none': 'Owed verification: None\\n'}}.get(mode, '')
            audit.write_text('# Audit\\n**Verdict:** Accepted\\n'
                             + ''.join('Commit: `' + sha + '`\\n' for sha in named) + owed)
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

    BACKLOG = '## task\nStatus: ready\n\n## other\nStatus: ready\n'

    def implemented_with_backlog(self):
        (self.tree / 'BACKLOG.md').write_text(self.BACKLOG)
        self.git(self.tree, 'add', 'BACKLOG.md')
        self.git(self.tree, 'commit', '-qm', 'Backlog')
        self.dispatch.write_text(self.dispatch.read_text() + 'Task source: `BACKLOG.md#task`\n')
        self.launch('implement')
        return self.git(self.tree, 'rev-parse', 'HEAD')

    def pin(self):
        process = subprocess.run([sys.executable, str(LAUNCHER), 'pin', '--worktree', str(self.tree),
                                  '--slug', 'task'], env=self.env, capture_output=True, text=True, timeout=30)
        return process.returncode, json.loads(process.stdout)

    def test_closure_commit_may_mark_only_the_pinned_entry_done(self):
        reviewed = self.implemented_with_backlog()
        code, reply = self.launch('audit', 'bookkeeping')
        head = self.git(self.tree, 'rev-parse', 'HEAD')
        self.assertEqual((code, reply['status'], reply['audited_commit']), (0, 'completed', head), reply)
        self.assertEqual(self.git(self.tree, 'rev-parse', 'HEAD~1'), reviewed)
        self.assertEqual(self.git(self.tree, 'show', 'HEAD:BACKLOG.md'),
                         self.BACKLOG.replace('Status: ready', 'Status: done', 1).strip())

    def test_verified_closure_commit_is_credited_when_the_record_omits_its_sha(self):
        self.implemented_with_backlog()
        code, reply = self.launch('audit', 'bookkeeping-no-sha')
        self.assertEqual((code, reply['audited_commit']), (0, self.git(self.tree, 'rev-parse', 'HEAD')), reply)

    def test_owed_verification_is_reported_from_the_record_not_written_by_the_auditor(self):
        for mode, owed in (('bookkeeping-owed-record', ['real sign-in \u2014 waits for staging access',
                                                        'deployed webhook \u2014 waits for the provider sandbox']),
                           ('bookkeeping-owed-none', []), ('bookkeeping', None)):
            with self.subTest(mode=mode):
                self.setUp()
                self.implemented_with_backlog()
                code, reply = self.launch('audit', mode)
                self.assertEqual((code, reply['status']), (0, 'completed'), reply)
                self.assertEqual(reply['owed_verification'], owed)
                self.assertEqual(reply['audited_commit'], self.git(self.tree, 'rev-parse', 'HEAD'))
                self.assertNotIn('owed', self.git(self.tree, 'show', 'HEAD:BACKLOG.md').lower())

    def test_closure_may_not_change_another_entry_add_tasks_or_set_another_status(self):
        for mode in ('bookkeeping-other', 'bookkeeping-owed', 'bookkeeping-wontfix'):
            with self.subTest(mode=mode):
                self.setUp()
                self.implemented_with_backlog()
                code, reply = self.launch('audit', mode)
                self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
                self.assertIn('BACKLOG.md', reply['reason'])
                self.assertNotIn('audited_commit', reply)

    def test_audit_that_changes_the_reviewed_implementation_is_not_credited(self):
        self.launch('implement')
        code, reply = self.launch('audit', 'tamper')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('changed the implementation it reviewed: app.txt', reply['reason'])
        self.assertNotIn('audited_commit', reply)

    def test_closure_commit_with_unreviewed_files_is_not_credited(self):
        self.launch('implement')
        code, reply = self.launch('audit', 'extra-file')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('differs from the reviewed candidate: extra.txt', reply['reason'])

    def test_commit_content_hidden_from_the_worktree_is_not_credited(self):
        self.launch('implement')
        code, reply = self.launch('audit', 'hidden-commit')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('differs from the reviewed candidate: app.txt', reply['reason'])
        self.assertEqual(self.git(self.tree, 'status', '--porcelain'), '', 'control: Git reports a clean tree')

    def test_commit_mode_change_hidden_from_the_worktree_is_not_credited(self):
        self.launch('implement')
        code, reply = self.launch('audit', 'chmod-commit')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('differs from the reviewed candidate: app.txt', reply['reason'])
        self.assertIn('100755', self.git(self.tree, 'ls-tree', 'HEAD', 'app.txt'))

    def test_moved_submodule_pointer_is_not_credited(self):
        base = self.git(self.tree, 'rev-parse', 'HEAD')
        self.git(self.tree, 'update-index', '--add', '--cacheinfo', f'160000,{base},sub')
        self.launch('implement')
        delegate = load_launcher()
        self.assertEqual(delegate.candidate_tree(delegate.task_state('implement', str(self.tree), 'task'))['sub'],
                         ('160000', base))
        code, reply = self.launch('audit', 'move-submodule')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('differs from the reviewed candidate: sub', reply['reason'])

    def test_more_than_one_closure_commit_is_not_credited(self):
        self.launch('implement')
        code, reply = self.launch('audit', 'two-commits')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('not a single closure commit', reply['reason'])

    def test_unaccepted_audit_may_not_commit(self):
        self.launch('implement')
        code, reply = self.launch('audit', 'cannot-verify-commit')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('cannot verify audit moved the feature branch', reply['reason'])

    def test_task_source_is_pinned_before_implementation_and_dispatch_edits_are_ignored(self):
        self.implemented_with_backlog()
        code, pinned = self.pin()
        self.assertEqual((code, pinned['task_source'], pinned['entry']), (0, 'BACKLOG.md', 'task'), pinned)
        # A later dispatch edit, by any session, does not widen what closure may change.
        self.dispatch.write_text(self.dispatch.read_text().replace('BACKLOG.md#task', 'app.txt#task'))
        code, again = self.pin()
        self.assertEqual((again['task_source'], again['dispatch_sha256']),
                         ('BACKLOG.md', pinned['dispatch_sha256']))
        code, reply = self.launch('audit', 'bookkeeping')
        self.assertEqual((code, reply['status']), (0, 'completed'), reply)

    def test_audit_without_a_pin_is_refused_before_launch(self):
        (self.dispatch.parent / 'task.summary.md').write_text('Summary from a native implementer\n')
        code, reply = self.launch('audit')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('No task-source pin for this task', reply['reason'])
        self.assertFalse((self.dispatch.parent / 'task.delegation').exists())
        code, pinned = self.pin()
        self.assertEqual((code, pinned['status'], pinned['task_source']), (0, 'pinned', None), pinned)
        self.assertIn('no single Task source', pinned['reason'])

    def test_pin_refuses_files_that_are_not_tracked_regular_task_files(self):
        delegate = load_launcher()
        (self.tree / 'notes.md').write_text('## task\nStatus: ready\n')  # untracked, despite .md
        for source in ('notes.md#task', '.gitignore#task', '../outside.md#task', '.agent-delivery/x.md'):
            with self.subTest(source=source):
                self.dispatch.write_text(f'# Dispatch\nFeature branch: `feature/task`\nTask source: {source}\n')
                state = delegate.task_state('pin', str(self.tree), 'task')
                self.assertIsNone(state['pin']['task_source'])
                delegate.pin_location(state).unlink()

    def test_a_session_cannot_rewrite_the_pin(self):
        self.implemented_with_backlog()
        code, reply = self.launch('implement', 'edit-pin')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertIn('changed protected Git files', reply['reason'])
        self.assertIn('adl-task-pins', reply['reason'])

    def test_status_change_rule(self):
        delegate = load_launcher()
        before = b'# Backlog\n\n## task\n\n**Status:** ready\nBody\n\n## other\nStatus: ready\n'
        ok = before.replace(b'**Status:** ready', b'**Status:** done')
        self.assertTrue(delegate.status_change_only(before, ok, 'task'))
        self.assertTrue(delegate.status_change_only(before, before.replace(b'ready\nBody', b'Accepted\nBody'), 'task'))
        self.assertFalse(delegate.status_change_only(before, ok, 'other'))
        self.assertFalse(delegate.status_change_only(before, ok.replace(b'Body', b'Changed'), 'task'))
        self.assertFalse(delegate.status_change_only(before, ok.replace(b'**Status:**', b'Status:'), 'task'))
        self.assertFalse(delegate.status_change_only(before, ok.replace(b'\n', b'\r\n', 3), 'task'))

    def assert_backlog_left_done(self):
        self.assertIn('Status: done', (self.tree / 'BACKLOG.md').read_text(), 'the launcher restored a file')

    def test_unsuccessful_verdicts_must_leave_the_task_source_unchanged(self):
        for mode, outcome in (('mark-done-remediate', 'A remediation needed audit'),
                              ('mark-done-cannot', 'A cannot verify audit'),
                              ('mark-done-deferred', 'An accepted audit with deferred closure')):
            with self.subTest(mode=mode):
                self.setUp()
                reviewed = self.implemented_with_backlog()
                code, reply = self.launch('audit', mode)
                self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
                self.assertIn(f'{outcome} changed the pinned task source BACKLOG.md', reply['reason'])
                self.assertIn('byte-for-byte unchanged', reply['reason'])
                self.assertNotIn('audited_commit', reply)
                self.assertEqual(self.git(self.tree, 'rev-parse', 'HEAD'), reviewed)
                self.assert_backlog_left_done()

    def test_failed_or_timed_out_audit_reports_a_changed_task_source_after_its_own_failure(self):
        for mode, extra, first in (('mark-done-fail', (), 'The claude session exited with status 3'),
                                   ('mark-done-hang', ('--timeout', '3'), 'The claude session timed out after 3 seconds')):
            with self.subTest(mode=mode):
                self.setUp()
                self.implemented_with_backlog()
                code, reply = self.launch('audit', mode, None, *extra)
                self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
                self.assertTrue(reply['reason'].startswith(first), reply['reason'])
                self.assertIn('integrity check after the session also found: The pinned task source BACKLOG.md '
                              'changed although the session did not complete', reply['reason'])
                self.assert_backlog_left_done()

    def test_unsuccessful_verdicts_with_an_unchanged_task_source_still_complete(self):
        self.implemented_with_backlog()
        code, reply = self.launch('audit', 'cannot-verify')
        self.assertEqual((code, reply['verdict'], reply['unexpected_files']), (0, 'cannot_verify', []), reply)
        self.launch('implement')
        code, reply = self.launch('audit', 'deferred')
        self.assertEqual((code, reply['verdict'], reply['audited_commit']), (0, 'accepted', None), reply)

    def test_valid_closure_is_credited_and_new_files_are_reported_without_blocking(self):
        reviewed = self.implemented_with_backlog()
        code, reply = self.launch('audit', 'bookkeeping-leftovers')
        head = self.git(self.tree, 'rev-parse', 'HEAD')
        self.assertEqual((code, reply['status'], reply['audited_commit']), (0, 'completed', head), reply)
        self.assertEqual(self.git(self.tree, 'rev-parse', 'HEAD~1'), reviewed)
        # Ordinary test caches are left out; anything else new is reported on its own.
        self.assertEqual(reply['unexpected_files'], ['notes.txt'])
        self.assertTrue((self.tree / 'notes.txt').exists())
        self.assertNotIn('notes.txt', self.git(self.tree, 'show', '--name-only', '--format=', 'HEAD'))

    def test_ordinary_cache_paths(self):
        delegate = load_launcher()
        for path in ('__pycache__/a.pyc', 'pkg/__pycache__/b.cpython-312.pyc', 'x.pyc', '.coverage',
                     '.coverage.host.1', '.pytest_cache/v/cache/nodeids', 'web/.next/build.json', 'a.tsbuildinfo'):
            self.assertTrue(delegate.ordinary_cache(path), path)
        for path in ('notes.txt', 'src/cache.py', 'coverage.md', 'pycache.txt'):
            self.assertFalse(delegate.ordinary_cache(path), path)

    def test_failed_session_still_gets_integrity_checks_and_keeps_its_reason(self):
        code, reply = self.launch('implement', 'fail-move')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertTrue(reply['reason'].startswith('The claude session exited with status 3'), reply['reason'])
        self.assertIn('integrity check after the session also found: The delegated session moved other '
                      'branches: refs/heads/unrelated', reply['reason'])

    def test_timed_out_session_still_gets_integrity_checks_and_keeps_its_reason(self):
        code, reply = self.launch('implement', 'hang-move', None, '--timeout', '3')
        self.assertEqual((code, reply['status']), (2, 'blocked'), reply)
        self.assertTrue(reply['reason'].startswith('The claude session timed out after 3 seconds'), reply['reason'])
        self.assertIn('moved other branches: refs/heads/unrelated', reply['reason'])

    def test_failed_session_with_clean_git_reports_only_its_own_failure(self):
        code, reply = self.launch('implement', 'fail')
        self.assertEqual(reply['reason'], reply['reason'].split('. The integrity check')[0])
        self.assertNotIn('integrity check', reply['reason'])

    def test_failed_session_that_planted_config_reports_both_without_running_git(self):
        self.launch('implement')
        delegate = load_launcher()
        state = delegate.task_state('implement', str(self.tree), 'task')
        with (state['git_common_dir'] / 'config').open('a') as stream:
            stream.write('[core]\n\tfsmonitor = ' + str(self.monitor) + '\n')
        with self.assertRaises(delegate.Blocked) as caught:
            delegate.verify_outcome(state, 'The codex session timed out after 90 seconds')
        self.assertTrue(str(caught.exception).startswith('The codex session timed out after 90 seconds. '))
        self.assertIn('changed protected Git files', str(caught.exception))
        self.assertFalse(self.marker.exists())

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


class ObservedSessionTests(unittest.TestCase):
    def test_codex_model_stays_unknown_without_cli_evidence(self):
        delegate = load_launcher()
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'audit.jsonl'
            # The shape of a real `codex exec --json` stream, which names no model; agent prose
            # mentioning a model is not evidence of the one in use.
            rows = [{'type': 'thread.started', 'thread_id': 't'}, {'type': 'turn.started'},
                    {'type': 'item.completed', 'item': {'type': 'agent_message',
                                                        'text': 'model: gpt-x reads delivery-audit/SKILL.md'}},
                    {'type': 'turn.completed', 'usage': {'input_tokens': 1}}]
            log.write_text(''.join(json.dumps(row) + '\n' for row in rows))
            observed = delegate.observed_session('codex', log, 'audit')
        self.assertIsNone(observed['observed_model'])
        self.assertTrue(observed['skill_loaded'])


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
