"""Staged phase/generation adapter synthetic tests, not actual launcher/bridge migration."""
import dataclasses,hashlib,importlib.util,json,os,pathlib,subprocess,sys,tempfile,unittest
P=pathlib.Path
sys.path.insert(0,str(P(__file__).resolve().parents[1]))
import read_broker as m
import role_snapshot_adapter as a
_spec=importlib.util.spec_from_file_location('legacy_delegate_shape',m.SCRIPTS/'delegate.py')
legacy=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(legacy)
CLT='/Library/Developer/CommandLineTools/usr/bin/git'
SLUG='phase-task';BRANCH='feature/phase-task';I='1'*32;A='2'*32;J='3'*32
class PhaseTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(temp.cleanup);self.root=P(temp.name).resolve()
        self.worker=self.root/'worker';self.worker.mkdir();self.host=self.root/'host';self.host.mkdir(mode=0o700)
        self.sample=self.worker/'sample';self.sample.mkdir();self.common=self.worker/'git-state';self.task=self.worker/'task'
        self.git(self.sample,'init','-q','-b','development','--separate-git-dir',str(self.common))
        self.write(self.sample/'BACKLOG.md',b'# Backlog\n\n## phase-task\nStatus: Todo\n')
        self.write(self.sample/'app.txt',b'fixture seed, never executed\n')
        self.write(self.sample/'.gitignore',b'.agent-delivery/dispatch/\n')
        self.write(self.sample/'ADL_POLICY.json',b'{"version":1,"risk_rules":[],"max_remediation_rounds":1}\n')
        self.git(self.sample,'add','.')
        self.git(self.sample,'commit','-qm','seed')
        self.git(self.sample,'worktree','add','-qb',BRANCH,str(self.task),'development')
        self.own=self.common/'worktrees/task'
        self.dispatch=self.task/'.agent-delivery/dispatch'
        self.write(self.dispatch/(SLUG+'.md'),b'# Dispatch: phase-task - Round 1\n')
        self.write(self.dispatch/(SLUG+'.quality.json'),b'{"version":1,"cases":[]}\n')
        self.adapter=a.StagedRoleAdapter(self.worker,self.task,self.common,self.own,m.Store(self.host,self.worker),self.profile('before_implement',I))
    def write(self,p,data):p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
    def git(self,tree,*args):
        env={'PATH':'/Library/Developer/CommandLineTools/usr/bin:/usr/bin:/bin','LANG':'C','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_AUTHOR_NAME':'Synthetic','GIT_AUTHOR_EMAIL':'fixture@example.invalid','GIT_COMMITTER_NAME':'Synthetic','GIT_COMMITTER_EMAIL':'fixture@example.invalid','GIT_ALLOW_PROTOCOL':'','GIT_NO_LAZY_FETCH':'1'}
        return subprocess.check_output([CLT,'-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false','-C',str(tree),*args],env=env,stderr=subprocess.PIPE).decode().strip()
    def profile(self,phase,launch,round=1,**kw):
        return a.RoleProfile(SLUG,BRANCH,launch,phase,round,True,**kw)
    def refused(self,kind,fn):
        with self.assertRaises(m.SnapshotFailure) as ex:fn()
        self.assertEqual(ex.exception.kind,kind,str(ex.exception))
    def implementation(self):
        self.adapter.use_profile(self.profile('after_implement',I))
        self.write(self.task/'app.txt',b'fixture change, never executed\n')
        self.write(self.dispatch/(SLUG+'.summary.md'),b'# Implementation summary: phase-task - Round 1\n')
        return self.adapter.capture()
    def before_audit(self):
        self.implementation()
        self.adapter.use_profile(self.profile('before_audit',A))
        return self.adapter.capture()
    def test_phase_absence_required_and_pure_legacy_ack_shape(self):
        pre=self.adapter.capture()
        self.assertIsNone(self.adapter.legacy_projection(pre)['candidate'])
        self.refused('Missing',lambda:pre.lookup('protocol','.agent-delivery/dispatch/'+SLUG+'.summary.md'))
        self.adapter.use_profile(self.profile('after_implement',I))
        self.refused('Missing',self.adapter.capture)
        self.write(self.task/'app.txt',b'fixture change, never executed\n')
        summary=b'# Implementation summary: phase-task - Round 1\n'
        self.write(self.dispatch/(SLUG+'.summary.md'),summary)
        implemented=self.adapter.capture()
        state={'tree':self.task,'branch':BRANCH,'slug':SLUG,'round':1}
        self.assertEqual(implemented.candidate_id,legacy.candidate_id(state,implemented.head,implemented.candidate_map(),m.sha(summary)))
        self.refused('Changed',lambda:self.adapter.use_profile(self.profile('before_audit',I)))
        self.adapter.use_profile(self.profile('before_audit',A))
        review=self.adapter.capture()
        self.assertEqual(implemented.candidate_id,review.candidate_id)
        self.adapter.use_profile(self.profile('after_audit_accepted',A))
        self.write(self.dispatch/(SLUG+'.audit.md'),b'Verdict: Accepted (synthetic shape only; no authority)\n')
        self.refused('Missing',self.adapter.capture) # receipts required
        self.write(self.dispatch/(SLUG+'.quality-evidence')/A/'receipts.json',b'{"synthetic":true}\n')
        # Captures bytes, not validation or actual acceptance.
        post=self.adapter.capture()
        self.assertFalse(self.adapter.legacy_projection(post)['authority'])
        ack_state=dict(state,launch_id=A,role='audit',candidate_id=review.candidate_id,
                       outcome=post.lookup('protocol','.agent-delivery/dispatch/'+SLUG+'.audit.md'))
        ack=legacy.bridge_acknowledgement(ack_state,{'verdict':'accepted','closure':None,'audited_commit':None})
        self.assertEqual(ack['candidate'],review.candidate_id)
        self.assertEqual(ack['handoff_sha256'],m.sha(ack_state['outcome']))
        self.assertEqual(ack['launch_id'],A)
        self.assertIsNone(ack['audited_commit'])
    def test_declared_generation_exact_and_unauthorized_config(self):
        pre=self.adapter.capture();generation=self.adapter.generation_id
        pin=self.common/'info/adl-task-pins'/f'task--{SLUG}.json'
        self.write(pin,b'{"synthetic_pin":true}\n')
        self.refused('Changed',self.adapter.capture)
        d=a.GenerationDelta(str(pin.relative_to(self.common)),None,m.sha(pin.read_bytes()))
        new=self.adapter.advance_declared_generation((d,),previous_generation=generation)
        self.assertNotEqual(new,generation)
        post=self.adapter.capture()
        self.assertEqual(post.generation,new);self.assertEqual(pre.generation,generation)
        self.refused('Changed',lambda:self.adapter.advance_declared_generation((d,),previous_generation=generation))
        cfg=self.common/'config';cfg.write_bytes(cfg.read_bytes()+b'\n# undeclared metadata change\n')
        self.refused('Changed',lambda:self.adapter.advance_declared_generation((),previous_generation=new))
    def test_verified_rejection_missing_summary_and_stale_quality_refs(self):
        before=self.before_audit()
        self.write(self.dispatch/(SLUG+'.audit.md'),b'Verdict: Remediation needed (synthetic)\n')
        (self.dispatch/(SLUG+'.summary.md')).unlink()
        self.adapter.use_profile(self.profile('after_audit_rejected',A,summary_deletion_verified=True))
        rejected=self.adapter.capture()
        self.assertFalse(self.adapter.compare_rejected_audit(before,rejected)['authority'])
        self.write(self.dispatch/(SLUG+'.quality.json'),b'{"version":1,"cases":["changed"]}\n')
        bad=self.adapter.capture()
        self.refused('Changed',lambda:self.adapter.compare_rejected_audit(before,bad))
        self.write(self.dispatch/(SLUG+'.quality.json'),b'{"version":1,"cases":[]}\n')
        self.git(self.task,'branch','unexpected-ref')
        refchanged=self.adapter.capture()
        self.refused('Changed',lambda:self.adapter.compare_rejected_audit(before,refchanged))
        self.git(self.task,'branch','-D','unexpected-ref')
        self.refused('Changed',lambda:self.adapter.use_profile(self.profile('before_implement',J,round=2)))
        self.adapter.use_profile(self.profile('before_implement',J,round=2,summary_deletion_verified=True))
        self.assertIsNone(self.adapter.legacy_projection(self.adapter.capture())['candidate'])
    def test_store_path_same_mode_different_inode_refused(self):
        view=self.adapter.capture()
        renamed=self.root/'old-store';self.host.rename(renamed)
        self.host.mkdir(mode=0o700)
        self.refused('Changed',lambda:view.lookup('product','app.txt'))
    def test_link_fifo_config_include_alternate_before_role(self):
        outside=self.root/'outside';outside.mkdir();(outside/'canary').write_bytes(b'harmless fixture')
        p=self.task/'app.txt';original=p.read_bytes();p.unlink();os.link(outside/'canary',p)
        self.refused('Unsafe',self.adapter.capture);p.unlink();p.write_bytes(original)
        linked=self.dispatch/'foreign-parent';linked.symlink_to(outside,target_is_directory=True)
        self.refused('Unsafe',self.adapter.capture);linked.unlink()
        pipe=self.task/'pipe';os.mkfifo(pipe);self.refused('Unsafe',self.adapter.capture);pipe.unlink()
        cfg=self.common/'config';original_cfg=cfg.read_bytes();cfg.write_bytes(original_cfg+b'\n[include]\npath = /private/tmp/never-read\n')
        calls=len(self.adapter.broker.git_calls);self.refused('Unsafe',self.adapter.capture);self.assertEqual(len(self.adapter.broker.git_calls),calls);cfg.write_bytes(original_cfg)
        alt=self.common/'objects/info/alternates';alt.parent.mkdir(exist_ok=True);alt.write_text(str(outside)+'\n')
        self.refused('Unsafe',self.adapter.capture)
if __name__=='__main__':unittest.main()
