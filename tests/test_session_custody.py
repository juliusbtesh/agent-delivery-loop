import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills' / 'delivery-loop' / 'scripts'))
import delegate  # noqa: E402


class SessionCustodyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tree = Path(temp.name).resolve() / 'tree'
        self.tree.mkdir()
        self.outside = self.tree.parent / 'outside'
        self.outside.write_text('keep\n')

    def test_record_replaces_a_link_instead_of_writing_through_it(self):
        record = self.tree / 'records' / 'a.txt'
        record.parent.mkdir()
        record.symlink_to(self.outside)
        delegate.write_record({'tree': self.tree}, record, 'new')
        self.assertEqual((self.outside.read_text(), record.read_text(), record.is_symlink()), ('keep\n', 'new', False))

    def test_record_folder_that_is_a_link_is_refused(self):
        elsewhere = self.tree.parent / 'elsewhere'
        elsewhere.mkdir()
        (self.tree / 'records').symlink_to(elsewhere)
        with self.assertRaises(delegate.Blocked):
            delegate.write_record({'tree': self.tree}, self.tree / 'records' / 'a.txt', 'new')
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_a_detached_process_is_stopped(self):
        pid_file = self.tree / 'pid'
        child = ('import subprocess,sys,time;p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(120)"],'
                 'start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);'
                 'open(sys.argv[1],"w").write(str(p.pid));time.sleep(1)')
        state = {'launch_id': 'a' * 32, 'tree': self.tree}
        code, output, survivors = delegate.run_session(
            [sys.executable, '-c', child, str(pid_file)], state, 30, self.tree / 'out', self.tree / 'err')
        self.assertEqual((code, survivors), (0, []))
        time.sleep(.3)
        self.assertNotIn(int(pid_file.read_text()), delegate.process_table())

    def test_process_tools_are_found_without_the_system_folders_on_path(self):
        with unittest.mock.patch.dict(os.environ, {'PATH': str(self.tree)}):
            for name in ('ps', 'lsof'):
                if any(os.access(folder + name, os.X_OK) for folder in ('/bin/', '/usr/bin/', '/usr/sbin/')):
                    self.assertTrue(os.path.isabs(delegate.system_tool(name) or ''), name)
            self.assertIn(os.getpid(), delegate.process_table())
            self.assertEqual(delegate.worktree_users(self.tree, time.time()), [])

    def test_the_verdict_is_read_from_the_providers_stream_not_a_file(self):
        answer = {'verdict': 'accepted'}
        for provider, row in (('claude', {'type': 'result', 'result': 'prose', 'structured_output': answer}),
                              ('antigravity', {'event': 'result', 'result': {'structured_output': answer}})):
            self.assertEqual(delegate.final_answer(provider, json.dumps(row)), answer)
        row = {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(answer)}}
        self.assertEqual(delegate.review.parse(delegate.final_answer('codex', json.dumps(row)))[0]['verdict'],
                         'accepted')

    def test_final_answer_of_each_provider(self):
        rows = {'codex': {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'x'}},
                'antigravity': {'event': 'result', 'result': {'response': 'x'}},
                'claude': {'type': 'result', 'result': 'x'}}
        for provider, row in rows.items():
            self.assertEqual(delegate.final_message(provider, 'noise\n' + json.dumps(row)), 'x')


if __name__ == '__main__':
    unittest.main()
