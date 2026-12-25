"""Actual harmless filesystem M1 matrix, no provider/network/browser or untrusted execution."""
import dataclasses,hashlib,importlib.util,json,os,pathlib,shutil,subprocess,sys,tempfile,unittest
from unittest.mock import patch
P=pathlib.Path
sys.path.insert(0,str(P(__file__).resolve().parents[1]))
import read_broker as m
import safe_read as safe
_spec=importlib.util.spec_from_file_location('legacy_delegate_trusted',m.SCRIPTS/'delegate.py')
legacy=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(legacy)
CLT='/Library/Developer/CommandLineTools/usr/bin/git'
LAUNCH='a'*32
class Matrix(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(t.cleanup);self.root=P(t.name).resolve()
        self.worker=self.root/'worker';self.worker.mkdir();self.storepath=self.root/'store';self.storepath.mkdir(mode=0o700)
        self.sample=self.worker/'sample';self.sample.mkdir()
        self.common=self.worker/'git-state';self.task=self.worker/'task'
        self.git(self.sample,'init','-q','-b','development','--separate-git-dir',str(self.common))
        self.write(self.sample/'BACKLOG.md',b'# Backlog\n\n## task\nStatus: Todo\n')
        self.write(self.sample/'lookup.py',b'ordinary seed, never executed\n')
        self.write(self.sample/'deleted.txt',b'delete me\n')
        self.write(self.sample/'tool.sh',b'#!/bin/sh\n# not executed\n');(self.sample/'tool.sh').chmod(0o755)
        self.write(self.sample/'ADL_POLICY.json',b'{"version":1,"risk_rules":[],"max_remediation_rounds":1}\n')
        self.write(self.sample/'.gitignore',b'.agent-delivery/dispatch/\n')
        self.git(self.sample,'add','.')
        self.git(self.sample,'commit','-qm','synthetic seed')
        self.git(self.sample,'worktree','add','-qb','feature/task',str(self.task),'development')
        self.own=self.common/'worktrees/task'
        self.write(self.task/'lookup.py',b'ordinary changed content, never executed\n')
        (self.task/'deleted.txt').unlink()
        self.write(self.task/'untracked.txt',b'new untracked bytes\n')
        link=self.task/'.claude/skills/project-delivery';link.parent.mkdir(parents=True)
        link.symlink_to('../../skills/project-delivery')
        self.dispatch=self.task/'.agent-delivery/dispatch'
        self.write(self.dispatch/'task.md',b'# Dispatch: task - Round 1\n')
        self.write(self.dispatch/'task.summary.md',b'# Implementation summary: task - Round 1\n')
        self.write(self.dispatch/'task.quality.json',b'{"version":1,"cases":[]}\n')
        self.store=m.Store(self.storepath,self.worker)
        self.b=m.ReadBroker(self.worker,self.task,self.common,self.own,self.store)
        self.b.bootstrap_trusted_synthetic()
        self.canary=self.root/'outside-canary';self.canary.write_bytes(b'harmless unique outside canary only')
        self.canary_hash=m.sha(self.canary.read_bytes())
    def write(self,p,data):
        p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
    def git(self,tree,*args):
        env={'PATH':'/Library/Developer/CommandLineTools/usr/bin:/usr/bin:/bin','LANG':'C','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_AUTHOR_NAME':'Synthetic','GIT_AUTHOR_EMAIL':'fixture@example.invalid','GIT_COMMITTER_NAME':'Synthetic','GIT_COMMITTER_EMAIL':'fixture@example.invalid','GIT_ALLOW_PROTOCOL':'','GIT_NO_LAZY_FETCH':'1'}
        return subprocess.check_output([CLT,'-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false','-C',str(tree),*args],env=env,stderr=subprocess.PIPE).decode().strip()
    def refs(self):return self.git(self.task,'show-ref')
    def take(self,phase='pre',**kw):return self.b.capture(launch=LAUNCH,phase=phase,**kw)
    def refused(self,kind,fn=None):
        before=set(self.storepath.iterdir())
        with self.assertRaises(m.SnapshotFailure) as got:(fn or self.take)()
        self.assertEqual(got.exception.kind,kind,got.exception)
        self.assertEqual(set(self.storepath.iterdir()),before)
        self.assertEqual(m.sha(self.canary.read_bytes()),self.canary_hash)
        self.assertFalse((self.storepath/self.canary_hash).exists())
    def test_ordinary_old_candidate_identity_and_immutable_view(self):
        before=self.refs();a=self.take('pre');b=self.take('post')
        self.assertEqual(a.candidate_id,b.candidate_id);self.assertEqual(a.semantic_id,b.semantic_id)
        self.assertNotEqual(a.manifest_id,b.manifest_id)
        state={'tree':self.task,'branch':'feature/task','slug':'task','round':1,'object_format':'sha1','file_mode':True,'git_common_dir':self.common,'git_dir':self.own}
        # Actual old candidate_tree on trusted synthetic regular fixture only, routed to same pinned read-only Git backend.
        def old_git(tree,*args,**kwargs):
            op='stage' if '--stage' in args else 'paths'
            return self.b.git(op).decode(errors='surrogateescape').strip()
        with patch.object(legacy,'git',old_git):
            old=legacy.candidate_tree(state)
        self.assertEqual(a.candidate_map(),old)
        summary=m.sha((self.dispatch/'task.summary.md').read_bytes())
        self.assertEqual(a.candidate_id,legacy.candidate_id(state,a.head,old,summary))
        actual=legacy.fingerprint(legacy.protected_paths(state))
        prot={}
        for item in a.entries:
            if item.root not in ('common','own','dotgit') or item.kind=='missing':continue
            root={'common':self.common,'own':self.own,'dotgit':self.task}[item.root]
            prot[str(root/item.name)]='dir' if item.kind=='directory' else item.sha256
        self.assertEqual(prot,actual)
        self.assertEqual(a.lookup('product','lookup.py'),b'ordinary changed content, never executed\n')
        self.assertEqual(a.lookup('product','.claude/skills/project-delivery',kind='link'),b'../../skills/project-delivery')
        self.assertEqual(a.lookup('protocol','.agent-delivery/dispatch/task.quality.json'),b'{"version":1,"cases":[]}\n')
        self.assertEqual(a.lookup('product','ADL_POLICY.json'),(self.task/'ADL_POLICY.json').read_bytes())
        for root,name in [('product','deleted.txt'),('protocol','.agent-delivery/dispatch/task.audit.md')]:
            with self.assertRaises(m.SnapshotFailure) as ex:a.lookup(root,name)
            self.assertEqual(ex.exception.kind,'Missing')
        with self.assertRaises(m.SnapshotFailure) as ex:a.lookup('product','../outside-canary')
        self.assertEqual(ex.exception.kind,'Unsafe')
        self.assertEqual(before,self.refs())
    def test_hardlink_four_boundaries_transactional_refusal(self):
        targets=[self.task/'lookup.py',self.task/'BACKLOG.md',self.dispatch/'task.md',self.dispatch/'task.quality-evidence/fixture/proof.txt',self.common/'config']
        for p in targets:
            with self.subTest(path=p.name):
                p.parent.mkdir(parents=True,exist_ok=True);original=p.read_bytes() if p.exists() else None
                if p.exists():p.unlink()
                os.link(self.canary,p);calls=len(self.b.git_calls);self.refused('Unsafe')
                self.assertEqual(len(self.b.git_calls),calls)
                p.unlink()
                if original is not None:p.write_bytes(original)
    def test_symlink_leaf_parent_fifo_missing_and_unknown(self):
        p=self.task/'lookup.py';orig=p.read_bytes();p.unlink();p.symlink_to(self.canary)
        self.refused('Unsafe');p.unlink();p.write_bytes(orig)
        outside=self.root/'outdir';outside.mkdir();(outside/'proof.txt').write_bytes(self.canary.read_bytes())
        linked=self.dispatch/'task.quality-evidence';linked.symlink_to(outside,target_is_directory=True)
        self.refused('Unsafe');linked.unlink()
        f=self.task/'pipe';os.mkfifo(f);self.refused('Unsafe');f.unlink()
        dispatch=self.dispatch/'task.md';dispatch.unlink();self.refused('Missing')
    def test_nonordinary_alternates_submodule_and_required_bounds(self):
        alt=self.common/'objects/info/alternates';alt.parent.mkdir(exist_ok=True);alt.write_text(str(self.root)+'\n')
        self.refused('Unsafe');alt.unlink()
        oid=self.git(self.task,'rev-parse','HEAD')
        self.git(self.task,'update-index','--add','--cacheinfo',f'160000,{oid},unknown-submodule')
        self.refused('Unsafe');self.git(self.task,'update-index','--force-remove','unknown-submodule')
        f=self.task/'oversize';f.write_bytes(b'x'*(self.b.limits.per+1));self.refused('BudgetExceeded')
    def test_aggregate_and_count_limits(self):
        for name in ('a','b','c'):
            self.write(self.task/(name+'.txt'),b'x'*100_000)
        self.b.limits=dataclasses.replace(self.b.limits,total=180_000)
        self.refused('BudgetExceeded')
        self.b.limits=dataclasses.replace(self.b.limits,total=4*1024*1024,scan_files=3)
        self.refused('BudgetExceeded')
    def test_drifts_during_capture_and_protected_rejected_before_git(self):
        original=safe.read_regular;target=self.task/'lookup.py';changed=False
        def drift(path,*args,**kw):
            nonlocal changed
            data=original(path,*args,**kw)
            if path==target and not changed:changed=True;target.write_bytes(b'changed during capture\n')
            return data
        with patch.object(safe,'read_regular',drift):self.refused('Changed')
        cfg=self.common/'config';cfg.write_bytes(cfg.read_bytes()+b'\n# changed protected config\n')
        calls=len(self.b.git_calls);self.refused('Changed');self.assertEqual(len(self.b.git_calls),calls)
    def test_sealed_store_and_stale_phase_manifest_refusal(self):
        snap=self.take();original=snap.lookup('product','lookup.py')
        self.write(self.task/'lookup.py',b'new role content\n')
        post=self.take('post');self.assertNotEqual(snap.semantic_id,post.semantic_id)
        self.assertEqual(snap.lookup('product','lookup.py'),original)
        for kw in (dict(launch='b'*32),dict(phase='closure')):
            with self.assertRaises(m.SnapshotFailure):snap.verify(**kw)
        forged=dataclasses.replace(snap,head='f'*40)
        with self.assertRaises(m.SnapshotFailure):forged.verify()
        obj=self.storepath/m.sha(original);obj.write_bytes(b'bad')
        with self.assertRaises(m.SnapshotFailure):snap.lookup('product','lookup.py')
    def test_status_only_closure_actual_commit_and_stale_evidence(self):
        self.write(self.dispatch/'task.audit.md',b'Verdict: Accepted\nsynthetic fixture only\n')
        review=self.take('review');before=self.refs()
        self.write(self.task/'BACKLOG.md',b'# Backlog\n\n## task\nStatus: Done\n')
        self.git(self.task,'add','-A');self.git(self.task,'commit','-qm','synthetic closure')
        after=self.refs();self.assertNotEqual(before,after)
        post=self.take('closure',include_commit=True)
        self.assertEqual(after,self.refs())
        outcome=m.closure_matches(review,post,legacy.status_change_only)
        self.assertFalse(outcome['authority']);self.assertFalse(outcome['audited_credit'])
        self.write(self.dispatch/'task.summary.md',b'stale changed handoff')
        stale=self.take('closure',include_commit=True)
        with self.assertRaises(m.SnapshotFailure):m.closure_matches(review,stale,legacy.status_change_only)
        self.write(self.dispatch/'task.summary.md',b'# Implementation summary: task - Round 1\n')
        self.write(self.task/'lookup.py',b'substituted after audit')
        bad=self.take('closure',include_commit=True)
        with self.assertRaises(m.SnapshotFailure):m.closure_matches(review,bad,legacy.status_change_only)

if __name__=='__main__':unittest.main()
