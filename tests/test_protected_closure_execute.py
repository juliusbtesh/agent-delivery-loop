"""One invented actual linked Git fixture; no native or release claims."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"skills/delivery-loop/scripts"),str(ROOT/"tests")]
import protected_closure_execute as execute
import protected_closure as closure
import test_protected_closure as fixture


class ActualLocalClosure(unittest.TestCase):
    def test_exact_local_commit_and_stale_cas_with_one_fixture(self):
        f=fixture.ClosureTests()
        f.setUp();self.addCleanup(f.doCleanups)
        txn=closure.prepare(**f.kw)
        p=closure.parse(txn.raw)
        root=f.f.root/"writer"
        root.mkdir(mode=0o700)
        lease=execute.WriterLease(root,f.f.adapter)
        timestamp=1700000000
        approval=execute.execution_approval(txn,lease,f.closure,timestamp)
        # Invalid approval does not create any active marker or Git mutation.
        with self.assertRaises(ValueError):
            execute.execute(txn,lease=lease,closure_journal=f.closure,execution_raw=approval,
                            execution_pin="0"*64,timestamp=timestamp,**f.kw)
        self.assertFalse((root/lease.active).exists())
        before=f.f.git(f.f.task,"show-ref")
        owner_parent=p["parents"][0]
        receipt=execute.execute(txn,lease=lease,closure_journal=f.closure,execution_raw=approval,
                                execution_pin=closure.sha(approval),timestamp=timestamp,**f.kw)
        self.assertEqual(receipt["status"],"local-closure-verified")
        self.assertTrue(receipt["local_closure_verified"])
        self.assertFalse(receipt["audit_credit"] or receipt["promotion"] or receipt["release"])
        self.assertEqual(f.f.git(f.f.task,"rev-parse","HEAD"),receipt["new_head"])
        self.assertEqual(f.f.git(f.f.task,"rev-parse","HEAD^"),owner_parent)
        self.assertEqual(f.f.git(f.f.task,"rev-parse","HEAD^{tree}"),p["closure_tree"])
        self.assertEqual((f.f.task/"BACKLOG.md").read_bytes(),txn.backlog_after)
        self.assertEqual(f.f.git(f.f.task,"status","--porcelain"),"")
        actual=dict(row.split(" ",1)[::-1] for row in f.f.git(f.f.task,"show-ref").splitlines())
        expected=dict(p["expected_refs"]);expected[p["feature_ref"]]=receipt["new_head"]
        self.assertEqual(actual,expected)
        self.assertFalse((root/lease.active).exists())
        self.assertTrue((root/("completed-"+receipt["phase_key"])).is_file())
        self.assertNotEqual(before,f.f.git(f.f.task,"show-ref"))
        # Negative CAS: known old feature ref no longer current. No new commit,
        # index or ref changes. Verify exact unchanged full refs.
        git=execute._Git(f.f.adapter,execute.time.monotonic()+10)
        with self.assertRaisesRegex(execute.Hold,"Stale full ref"):
            git.cas(p["expected_refs"],p["feature_ref"],receipt["new_head"])
        self.assertEqual(git.refs(),expected)
        # Simulate stale pre-observation only; the actual direct Git ref
        # transaction still receives a wrong old object and must reject it.
        # No real concurrent writer, no ref changes, no provider.
        with patch.object(git,"refs",return_value=p["expected_refs"]), \
             patch.object(git,"head",return_value=(p["feature_ref"],owner_parent)):
            with self.assertRaisesRegex(execute.Hold,"Git operation refused"):
                git.cas(p["expected_refs"],p["feature_ref"],receipt["new_head"])
        self.assertEqual(git.refs(),expected)
        # Same consumed transaction cannot run again, and an unresolved
        # marker also blocks new generations using the same repository lease.
        with self.assertRaises(ValueError):
            execute.execute(txn,lease=lease,closure_journal=f.closure,execution_raw=approval,
                            execution_pin=closure.sha(approval),timestamp=timestamp,**f.kw)
        self.assertEqual(git.refs(),expected)
        with lease.acquire(f.f.adapter) as fd:
            execute._new(fd,lease.active,b'{"invented_interrupted_control":true}')
        with self.assertRaisesRegex(execute.Hold,"Unresolved repository"):
            with lease.acquire(f.f.adapter):self.fail("unresolved lease reused")


if __name__=="__main__":unittest.main()
