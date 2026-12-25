"""Actual common wrapper read boundary, no provider/browser or candidate execution."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_history import AuditHistory, read_handoff
from delegation_bridge import product_snapshot, bounded_file
from safe_read import read_regular, UnsafeRead, HANDOFF_CAP


class Boundary(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.tree = self.root / 'work'
        self.tree.mkdir()
        self.other = self.root / 'outside'
        self.other.mkdir()
        self.git(self.tree, 'init', '-q', '-b', 'development')
        (self.tree / 'lookup.py').write_bytes(b'ordinary content\n')
        self.git(self.tree, 'add', 'lookup.py')
        self.git(self.tree, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-qm', 'seed')
    @staticmethod
    def git(tree, *args, binary=False):
        data = subprocess.check_output(['git','-C',str(tree),*args])
        return data if binary else data.decode().strip()
    def test_product_regular_mode_and_missing_parity(self):
        path = self.tree / 'lookup.py'
        self.assertEqual(product_snapshot(self.tree, self.git),
                         {'lookup.py':hashlib.sha256(b'file\0'+path.read_bytes()).hexdigest()})
        path.chmod(0o755)
        self.assertEqual(product_snapshot(self.tree, self.git),
                         {'lookup.py':hashlib.sha256(b'executable\0'+path.read_bytes()).hexdigest()})
        path.unlink()
        self.assertEqual(product_snapshot(self.tree,self.git),{})
    def test_product_hardlink_and_symlink_block_before_bytes(self):
        path = self.tree/'lookup.py'
        outer = self.other/'private-test.txt'
        outer.write_bytes(b'harmless outside content')
        path.unlink();os.link(outer,path)
        with self.assertRaises((OSError,UnsafeRead)):
            product_snapshot(self.tree,self.git)
        path.unlink();path.symlink_to(outer)
        with self.assertRaises((OSError,UnsafeRead)):
            product_snapshot(self.tree,self.git)
    def test_product_linked_parent_refused(self):
        inner = self.tree/'dir';inner.mkdir()
        (inner/'x').write_bytes(b'ordinary')
        self.git(self.tree,'add','dir/x')
        (self.other/'x').write_bytes(b'outside')
        (inner/'x').unlink();inner.rmdir();inner.symlink_to(self.other,target_is_directory=True)
        with self.assertRaises((OSError,UnsafeRead)):
            product_snapshot(self.tree,self.git)
    def test_expected_skill_link_metadata_only(self):
        p=self.tree/'.agents/skills/project-delivery';p.parent.mkdir(parents=True)
        p.symlink_to('../../skills/project-delivery')
        self.assertEqual(product_snapshot(self.tree,self.git)['.agents/skills/project-delivery'],
                         hashlib.sha256(b'link\0../../skills/project-delivery').hexdigest())
        p.unlink();p.symlink_to(self.other,target_is_directory=True)
        with self.assertRaises((OSError,UnsafeRead)):product_snapshot(self.tree,self.git)
    def test_handoff_ordinary_and_linked_files(self):
        p=self.tree/'audit.md';p.write_bytes(b'Verdict: Accepted\n')
        self.assertEqual(read_handoff(p,root=self.tree),b'Verdict: Accepted\n')
        self.assertEqual(bounded_file(p,self.tree),read_handoff(p))
        outside=self.other/'audit.md';outside.write_bytes(p.read_bytes())
        p.unlink();os.link(outside,p)
        self.assertIsNone(read_handoff(p));self.assertIsNone(bounded_file(p,self.tree))
        p.unlink();p.symlink_to(outside)
        self.assertIsNone(read_handoff(p,root=self.tree))
        linked=self.tree/'linked';linked.symlink_to(self.other,target_is_directory=True)
        self.assertIsNone(read_handoff(linked/'audit.md',root=self.tree))
        self.assertIsNone(bounded_file(outside,self.tree))
    def test_handoff_size_fifo_and_executable(self):
        p=self.tree/'audit.md';p.write_bytes(b'x'*(HANDOFF_CAP+1))
        self.assertIsNone(read_handoff(p))
        p.unlink();os.mkfifo(p)
        self.assertIsNone(read_handoff(p))
        p.unlink();p.write_text('ordinary');p.chmod(0o755)
        self.assertIsNone(read_handoff(p))
    def test_history_observes_replacement_ignores_linked_content(self):
        area=self.tree/'.agent-delivery/dispatch';area.mkdir(parents=True)
        p=area/'task.audit.md';p.write_text('# Audit — Round 1\nVerdict: Remediation needed\n')
        hist=AuditHistory(self.root,self.root/'snapshots')
        hist.capture();self.assertEqual(len(hist.records),1)
        hist.capture();self.assertEqual(len(hist.records),1)
        p.write_text('# Audit — Round 2\nVerdict: Accepted\n')
        hist.capture();self.assertEqual(len(hist.records),2)
        self.assertEqual(hist.summarize()['tasks']['task']['completed_remediation_count'],1)
        original=self.other/'private.md';original.write_text('Verdict: Accepted\n')
        os.link(original,area/'linked.audit.md');hist.capture()
        self.assertEqual(len(hist.records),2);self.assertIn('UnsafeRead',hist.capture_errors)
        linked=self.tree/'.agent-delivery/evidence';linked.symlink_to(self.other,target_is_directory=True)
        (self.other/'other.audit.md').write_text('Verdict: Accepted\n')
        hist.capture();self.assertEqual(len(hist.records),2)
    def test_snapshot_reparse_refuses_linked_snapshot(self):
        area=self.tree/'.agent-delivery/dispatch';area.mkdir(parents=True)
        (area/'task.audit.md').write_text('Verdict: Accepted\n')
        hist=AuditHistory(self.root,self.root/'snapshots');hist.capture()
        snapshot=self.root/hist.records[0]['snapshot']
        outer=self.other/'same.md';outer.write_bytes(snapshot.read_bytes())
        snapshot.unlink();os.link(outer,snapshot)
        self.assertNotIn('task',hist.summarize()['tasks'])
    def test_fingerprint_unchanged_skips_without_bytes_and_changed_reads(self):
        p=self.tree/'audit.md';p.write_bytes(b'x')
        data,identity,mode=read_regular(p,root=self.tree,cap=65536)
        self.assertEqual((data,mode),(b'x','100644'))
        self.assertIsNone(read_regular(p,root=self.tree,cap=65536,previous=identity)[0])
        p.write_bytes(b'y')
        self.assertEqual(read_regular(p,root=self.tree,cap=65536,previous=identity)[0],b'y')

if __name__=='__main__':unittest.main()
