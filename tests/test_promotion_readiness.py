"""delivery-promote's read-only check: what may move to the next branch."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'skills/delivery-promote/scripts/readiness.py'
CHECKS = json.dumps({'checks': [{'name': 'tests', 'run': 'true'}]})


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name).resolve()
        self.env = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.invalid',
                        GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.invalid')
        self.git('init', '-q', '-b', 'development')
        self.commit('ADL_CHECKS.json', CHECKS)
        self.git('branch', 'staging')

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], check=True, capture_output=True,
                              text=True, env=self.env).stdout.strip()

    def commit(self, name, text):
        (self.repo / name).write_text(text)
        self.git('add', name)
        self.git('commit', '-qm', 'Change ' + name)
        return self.git('rev-parse', 'HEAD')

    def task(self, name='feature', checks='passed', verdict='accepted', content='work\n'):
        """A feature branch, the launcher's result for it, and the merge into development."""
        base = self.git('rev-parse', 'development')
        self.git('switch', '-q', '-c', 'feature/' + name, base)
        commit = self.commit(name + '.txt', content)
        folder = self.repo / '.git/info/adl-results'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f'{name}--{commit[:16]}.json').write_text(json.dumps(
            {'format': 1, 'task': name, 'verdict': verdict, 'commit': commit, 'base': base, 'checks': checks,
             'task_source': 'BACKLOG.md'}))
        self.git('switch', '-q', 'development')
        self.git('merge', '-q', '--no-ff', 'feature/' + name, '-m', 'Integrate ' + name)
        return commit

    def check(self, source='development', target='staging'):
        process = subprocess.run([sys.executable, str(SCRIPT), '--repo', str(self.repo), '--source-ref',
                                  'refs/heads/' + source, '--target-ref', 'refs/heads/' + target],
                                 capture_output=True, text=True, timeout=30)
        report = json.loads(process.stdout)
        self.assertEqual(report['authorization'], 'not_granted')
        self.assertEqual(process.returncode == 0,
                         report['status'] in ('ready_for_authorized_step', 'nothing_to_promote'), report)
        return report

    def test_reviewed_work_with_passed_checks_is_ready_step_after_step(self):
        self.task('one')
        report = self.check()
        self.assertEqual((report['status'], report['tasks']), ('ready_for_authorized_step', ['one']))
        self.git('switch', '-q', 'staging')
        self.git('merge', '-q', '--no-ff', 'development', '-m', 'Promote')
        self.git('switch', '-q', 'development')
        self.assertEqual(self.check()['status'], 'nothing_to_promote')
        # The merge commit that stayed on staging does not block the next step.
        self.task('two')
        self.assertEqual(self.check()['status'], 'ready_for_authorized_step')

    def test_without_listed_checks_work_stays_on_its_branch(self):
        for text in (None, '{"checks": []}'):
            with self.subTest(text=text):
                self.setUp()
                if text is None:
                    self.git('rm', '-q', 'ADL_CHECKS.json')
                    self.git('commit', '-qm', 'Remove checks')
                else:
                    self.commit('ADL_CHECKS.json', text)
                self.task()
                self.assertEqual(self.check()['status'], 'keep_on_feature_branch')

    def test_an_unreadable_list_is_not_an_empty_one(self):
        self.commit('ADL_CHECKS.json', '{')
        self.assertEqual(self.check()['status'], 'blocked')

    def test_anything_without_an_accepted_passing_review_is_named(self):
        for options in ({'checks': 'failed'}, {'checks': 'none'}, {'verdict': 'rejected'}):
            with self.subTest(**options):
                self.setUp()
                commit = self.task(**options)
                report = self.check()
                self.assertEqual((report['status'], report['unreviewed']), ('needs_review', [commit]))
        self.setUp()
        self.task()
        direct = self.commit('hotfix.txt', 'unreviewed\n')
        self.assertEqual(self.check()['unreviewed'], [direct])

    def test_a_merge_that_adds_its_own_content_is_named(self):
        self.task()
        self.git('reset', '-q', '--hard', 'HEAD~1')
        self.git('merge', '-q', '--no-ff', '--no-commit', 'feature/feature')
        (self.repo / 'extra.txt').write_text('added in the merge\n')
        self.git('add', 'extra.txt')
        self.git('commit', '-qm', 'Integrate')
        self.assertEqual(self.check()['unreviewed'], [self.git('rev-parse', 'HEAD')])

    def test_recording_tasks_in_the_backlog_is_bookkeeping(self):
        self.commit('BACKLOG.md', '## one\nStatus: ready\n')
        self.git('branch', '-f', 'staging')
        self.task()
        noted = self.commit('BACKLOG.md', '## one\nStatus: done\n\n## owed\nStatus: ready\n')
        report = self.check()
        self.assertEqual((report['status'], report['bookkeeping']), ('ready_for_authorized_step', [noted]))

    def test_a_backlog_commit_that_does_more_than_add_or_set_a_status_needs_review(self):
        for change in ('rewrite', 'delete', 'mode', 'code'):
            with self.subTest(change=change):
                self.setUp()
                self.commit('BACKLOG.md', '## owed\nStatus: ready\nMust stay offline.\n')
                self.git('branch', '-f', 'staging')
                self.task()
                if change == 'rewrite':
                    self.commit('BACKLOG.md', '## owed\nStatus: done\nMay use the network.\n')
                elif change == 'delete':
                    self.git('rm', '-q', 'BACKLOG.md')
                    self.git('commit', '-qm', 'Delete the backlog')
                elif change == 'mode':
                    self.git('update-index', '--chmod=+x', 'BACKLOG.md')
                    self.git('commit', '-qm', 'Make it executable')
                else:
                    self.commit('other.md', 'not a backlog\n')
                head = self.git('rev-parse', 'HEAD')
                self.assertEqual(self.check()['unreviewed'], [head])

    def test_what_a_merge_brought_into_a_task_is_not_credited_to_it(self):
        base = self.git('rev-parse', 'development')
        self.git('switch', '-q', '-c', 'side')
        side = self.commit('side.txt', 'never reviewed\n')
        self.git('switch', '-q', 'development')
        commit = self.task('one')
        self.git('reset', '-q', '--hard', base)
        self.git('switch', '-q', 'feature/one')
        self.git('merge', '-q', '--no-ff', 'side', '-m', 'Bring in side')
        tip = self.git('rev-parse', 'HEAD')
        folder = self.repo / '.git/info/adl-results'
        (folder / f'one--{commit[:16]}.json').write_text(json.dumps(
            {'format': 1, 'task': 'one', 'verdict': 'accepted', 'commit': tip, 'base': base, 'checks': 'passed'}))
        self.git('switch', '-q', 'development')
        self.git('merge', '-q', '--no-ff', 'feature/one', '-m', 'Integrate one')
        self.assertEqual(self.check()['unreviewed'], [side])

    def test_a_base_reached_only_through_a_merge_credits_nothing(self):
        base = self.git('rev-parse', 'development')
        self.git('switch', '-q', '-c', 'side')
        side = self.commit('side.txt', 'never reviewed\n')
        self.git('switch', '-q', '-c', 'reviewed', base)
        reviewed = self.commit('reviewed.txt', 'reviewed\n')
        self.git('switch', '-q', 'side')
        self.git('merge', '-q', '--no-ff', 'reviewed', '-m', 'Reversed parents')
        tip = self.git('rev-parse', 'HEAD')
        folder = self.repo / '.git/info/adl-results'
        folder.mkdir(parents=True)
        (folder / 'r.json').write_text(json.dumps(
            {'format': 1, 'task': 'r', 'verdict': 'accepted', 'commit': tip, 'base': reviewed, 'checks': 'passed'}))
        self.git('switch', '-q', 'development')
        self.git('merge', '-q', '--no-ff', 'side', '-m', 'Integrate')
        self.assertIn(side, self.check()['unreviewed'])

    def test_a_moved_submodule_is_not_hidden_from_the_backlog_exemption(self):
        self.commit('BACKLOG.md', '## one\n')
        self.git('update-index', '--add', '--cacheinfo', '160000,' + self.git('rev-parse', 'HEAD') + ',sub')
        self.git('commit', '-qm', 'Add a submodule')
        self.git('branch', '-f', 'staging')
        self.task()
        self.git('config', 'diff.ignoreSubmodules', 'all')
        (self.repo / 'BACKLOG.md').write_text('## one\n## two\n')
        self.git('add', 'BACKLOG.md')
        self.git('update-index', '--cacheinfo', '160000,' + self.git('rev-parse', 'HEAD') + ',sub')
        self.git('commit', '-qm', 'Note a task')
        head = self.git('rev-parse', 'HEAD')
        self.assertEqual(self.check()['unreviewed'], [head])

    def test_it_never_moves_a_ref(self):
        self.task()
        before = self.git('for-each-ref')
        self.check()
        self.assertEqual(self.git('for-each-ref'), before)


if __name__ == '__main__':
    unittest.main()
