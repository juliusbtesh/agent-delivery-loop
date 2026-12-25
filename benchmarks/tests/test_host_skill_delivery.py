"""Focused host-pinned evidence protocol tests; no provider calls."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import skill_delivery as hd
import runner
import test_delegation_bridge as old_bridge

STAGE={'status':'passed','exit_code':0,'started_at':'2026-12-24T00:00:00Z','ended_at':'2026-12-24T00:01:00Z'}
OBS={'completed_agent_turn':True,'approval_requested':False}
def usage(session):
    return {'sessions':[{'thread_id':session,'parent_thread_id':None}]}
def receipt(role,session,binding):
    files={name:('---\nExact instructions:'+name+'\n').encode() for name in hd.ROLE_SKILLS[role]}
    full,m=hd.build_prompt('Task prompt unchanged',files,role=role,binding=binding)
    return hd.finish(m,['codex','exec',full],full,STAGE,OBS,usage(session))

class HostDeliveryTests(unittest.TestCase):
    def test_exact_launch_payload(self):
        text=b'first\nlast\n'
        prompt,m=hd.build_prompt('assignment',{'delivery-implement':text},role='implement',binding={'launch_id':'l'})
        self.assertIn(text.decode(),prompt)
        self.assertEqual(m['skills'][0]['sha256'],hashlib.sha256(text).hexdigest())
        self.assertEqual(m['status'],'prepared_not_delivered')
        hd.assert_actual_command(['codex','exec',prompt],prompt,m)
        for bad in (['codex','exec','truncated'],['codex',prompt,'other'],['codex',prompt,prompt],['codex',prompt.replace('last','forged')]):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):hd.assert_actual_command(bad,prompt,m)
    def test_exact_snapshot_and_canonical_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            for d in ('snapshot','canonical'):
                f=root/d/'delivery-implement'/'SKILL.md';f.parent.mkdir(parents=True);f.write_bytes(b'pinned\n')
            self.assertEqual(hd.canonical_skill_bytes(root/'snapshot',root/'canonical','delivery-implement'),b'pinned\n')
            snapshot=root/'snapshot'/'delivery-implement'/'SKILL.md'
            snapshot.write_bytes(b'changed')
            with self.assertRaises(ValueError):hd.canonical_skill_bytes(root/'snapshot',root/'canonical','delivery-implement')
            snapshot.unlink();snapshot.symlink_to(root/'canonical'/'delivery-implement'/'SKILL.md')
            with self.assertRaises(ValueError):hd.canonical_skill_bytes(root/'snapshot',root/'canonical','delivery-implement')
    def test_bounds_and_role_exact(self):
        for files in ({}, {'delivery-audit':b'wrong'}, {'delivery-implement':b''}, {'delivery-implement':b'x'*(hd.MAX_SKILL+1)}, {'delivery-implement':b'\x00'}):
            with self.subTest(files=list(files)):
                with self.assertRaises(ValueError):hd.build_prompt('task',files,role='implement',binding={})
    def test_actual_argv_budget_includes_task_prompt(self):
        with self.assertRaises(ValueError):
            hd.build_prompt('x'*hd.MAX_TOTAL,{'delivery-implement':b'pinned'},
                            role='implement',binding={})
    def test_completed_turn_required_no_inference_from_preread(self):
        prompt,m=hd.build_prompt('task',{'delivery-audit':b'pinned'},role='audit',binding={'launch_id':'l'})
        for st,obs,u in (
            (dict(STAGE,exit_code=2),OBS,usage('a')),
            (STAGE,dict(OBS,completed_agent_turn=False),usage('a')),
            (STAGE,dict(OBS,approval_requested=True),usage('a')),
            (STAGE,dict(OBS,launcher_blocker='quota'),usage('a')),
            (STAGE,OBS,None),
            (STAGE,OBS,{'sessions':[{'thread_id':'a','parent_thread_id':'p'}]}),
            (STAGE,OBS,{'sessions':[{'thread_id':'a'},{'thread_id':'b'}]}),
        ):
            self.assertFalse(hd.receipt_agrees(hd.finish(m,['codex',prompt],prompt,st,obs,u),'audit','a'))
        r=hd.finish(m,['codex',prompt],prompt,STAGE,OBS,usage('a'))
        self.assertTrue(hd.receipt_agrees(r,'audit','a',{'launch_id':'l'}))
        self.assertFalse(hd.receipt_agrees(r,'audit','other'))
        self.assertFalse(hd.receipt_agrees(r,'audit','a',{'launch_id':'foreign'}))
        self.assertIn('not skill obedience',r['evidence_kind'])
    def test_flow_needs_actual_verified_behavior_not_prompt_only(self):
        coord=receipt('coordinator','root',{'run_id':'run'})
        b=lambda launch,candidate: {'launch_id':launch,'slug':'slug','candidate':candidate}
        i=dict(role='implement',session='i',verified=True,acknowledged=True,launch_id='L1',slug='slug',
               host_skill_delivery=receipt('implement','i',b('L1',None)))
        a=dict(role='audit',session='a',verified=True,acknowledged=True,launch_id='L2',slug='slug',
               candidate='candidate',verdict='accepted',closure='committed',audited_commit='commit',
               host_skill_delivery=receipt('audit','a',b('L2','candidate')))
        check=lambda rows,ok=True,c=coord: hd.verified_flow(c,rows,coordinator_session='root',run_id='run',bridge_verified=ok)
        self.assertTrue(check([i,a]))
        for rows,ok in (([],True),([i],True),([i,a],False),([dict(i,verified=False),a],True),
                        ([i,dict(a,acknowledged=False)],True),([i,dict(a,candidate='substituted')],True),
                        ([i,dict(a,session='i')],True),([i,dict(a,verdict='remediation_needed')],True),
                        ([i,dict(a,closure='pending_visual')],True),([i,dict(a,host_skill_delivery=None)],True)):
            self.assertFalse(check(rows,ok))
        self.assertFalse(check([i,a],c=dict(coord,status='prepared_not_delivered')))
        self.assertFalse(check([i,a],c=dict(coord,binding={'run_id':'other'})))


class SyntheticBridgeHostMode(unittest.TestCase):
    def setUp(self):
        self.fixture=old_bridge.BridgeTests('test_delivery_loop_launcher_exchanges_handoffs_with_two_independent_sessions')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        f=self.fixture;f.bridge.host_skill_delivery=True
        f.assignments['audit']='codex'
        f.bridge.assignments=f.assignments
        for role,host in f.hosts.items():
            host.product='codex-cli';host.provider='openai'
            host.launch.side_effect=lambda repo,root,prompt,role=role:[role,prompt]
            host.recorded_roles.return_value={'coordinator':[host.settings]}
        def stage(command,*args,**kwargs):
            role,prompt=command
            self.assertIn('<ADL_HOST_PIN skill="delivery-'+role+'"',prompt)
            base=f.run_stage([role],*args,**kwargs)
            return dict(base,exit_code=0,ended_at='2026-12-06T01:00:04+00:00')
        def collect(host,log,stage,result):
            got=f.collect(host,log,stage,result)
            # No skill-read provenance in observed commands; host supplies it
            # in actual fake argv. Behavioral host checks still run.
            return dict(got,workflow_trace=[])
        f.bridge.run_stage=stage;f.bridge.collect=collect
    def test_host_content_with_actual_separate_handoffs_not_fake_read(self):
        f=self.fixture
        with f.bridge:
            self.assertEqual(f.launch_role('implement')[0],0)
            self.assertEqual(f.launch_role('audit')[0],0)
        for row in f.bridge.records:
            self.assertEqual(row['calls'],[])
            self.assertTrue(row['verified'])
            self.assertEqual(row['host_skill_delivery']['status'],'content_delivered_completed_turn')
            fields=('launch_id','role','slug','round','worktree','branch','candidate','handoff_sha256',
                    'verdict','closure','audited_commit')
            self.assertEqual(row['acknowledgement'], {key:row.get(key) for key in fields})
        self.assertEqual(f.bridge.records[-1]['audited_commit'],runner.git(f.tree,'rev-parse','HEAD'))
    def test_mismatched_prompt_cannot_launch(self):
        f=self.fixture
        f.hosts['implement'].launch.side_effect=lambda repo,root,prompt:['implement','not actual prompt']
        with f.bridge:
            code,reply=f.launch_role('implement')
        self.assertEqual(code,2)
        self.assertFalse(f.bridge.records[-1]['verified'])
        self.assertIn('prompt',f.bridge.records[-1]['blocker'])
        self.assertFalse((f.handoff/(f.slug+'.summary.md')).exists())
