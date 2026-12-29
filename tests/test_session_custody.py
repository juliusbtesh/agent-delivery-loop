import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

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
        state = {'launch_id': 'a' * 32, 'tree': self.tree, 'role': 'audit', 'receipt': {}}
        code, output, survivors = delegate.run_session(
            [sys.executable, '-c', child, str(pid_file)], state, 30, self.tree / 'out', self.tree / 'err')
        self.assertEqual((code, survivors), (0, []))
        time.sleep(.3)
        self.assertNotIn(int(pid_file.read_text()), delegate.process_table())

    def test_only_the_final_answer_confirms_a_verdict(self):
        stream = json.dumps({'type': 'result', 'result': '- **Verdict:** `Remediation needed`'})
        message = delegate.final_message('claude', stream)
        delegate.confirm_verdict(message, 'remediation_needed')
        for said in (message, '', 'Verdict: Accepted\nVerdict: Remediation needed'):
            with self.assertRaises(delegate.Blocked):
                delegate.confirm_verdict(said, 'accepted')

    def test_final_answer_of_each_provider(self):
        rows = {'codex': {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'x'}},
                'antigravity': {'event': 'result', 'result': {'response': 'x'}},
                'claude': {'type': 'result', 'result': 'x'}}
        for provider, row in rows.items():
            self.assertEqual(delegate.final_message(provider, 'noise\n' + json.dumps(row)), 'x')


if __name__ == '__main__':
    unittest.main()
