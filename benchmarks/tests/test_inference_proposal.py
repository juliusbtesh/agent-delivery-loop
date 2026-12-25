"""Actual immutable fixture bytes + literal stream parser tests, no provider or apply."""
import dataclasses
import copy
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import inference_proposal as p
import test_role_snapshot_adapter as fixture

MODEL='claude-sonnet-5-5'
AUDITOR='claude-opus-5-5'

def skill(role):
    return (Path(p.__file__).resolve().parent.parent/'skills'/('delivery-'+role)/'SKILL.md').read_bytes()

def stream(ctx,proposal,init_extra=None):
    """Literal synthetic parser input; never asserted as real provider evidence."""
    result=json.dumps(proposal)
    init={'type':'system','subtype':'init','session_id':'synthetic-session',
          'tools':[],'mcp_servers':[],'model':ctx.model}
    init.update(init_extra or {})
    rows=[init,{'type':'assistant','session_id':'synthetic-session','message':{
        'model':ctx.model,'content':[{'type':'text','text':result}]}},
        {'type':'result','subtype':'success','is_error':False,'session_id':'synthetic-session',
         'permission_denials':[],'result':result,'modelUsage':{ctx.model:{
             'inputTokens':10,'outputTokens':5,'cacheReadInputTokens':0,'cacheCreationInputTokens':0}}}]
    return b'\n'.join(p.canon(r) for r in rows)+b'\n'

def common(ctx):
    return {'protocol':p.PROTOCOL,'binding_sha256':p.sha(ctx.binding_bytes),
            'launch':ctx.snapshot.launch,'candidate':ctx.snapshot.candidate_id}

class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.PhaseTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        policy=(self.f.task/'ADL_POLICY.json').read_bytes()
        spec={'version':1,'risk':'R0','policy_sha256':p.sha(policy),'cases':[{
            'id':'scope','kind':'diff','scenario':'fixture scope','expected':'ordinary change','check':'inspect fixed scope'}]}
        self.f.write(self.f.dispatch/(fixture.SLUG+'.quality.json'),p.canon(spec))

    def context(self,audit=False,evidence=()):
        view=self.f.before_audit() if audit else self.f.adapter.capture()
        role='audit' if audit else 'implement'
        return p.prepare(view,role,AUDITOR if audit else MODEL,(p.FileRef('app','app.txt',not audit),),
                         ('scope',),brief='Invented isolated task only.',skill=skill(role),evidence=evidence)

    def edit(self,ctx,**kwargs):
        return dict(common(ctx),edits=[{'id':'app','before_sha256':ctx.binding()['files'][0]['sha256'],
                                       'new_text':'new invented bytes\n'}],summary='Propose a text change.',**kwargs)

    def test_real_snapshot_plan_seal_and_no_apply(self):
        ctx=self.context()
        original=(self.f.task/'app.txt').read_bytes()
        sealed=p.seal_plan(ctx,stream(ctx,self.edit(ctx)))
        plan=p.verify_plan(ctx,sealed)
        self.assertEqual(plan['kind'],'proposal-plan-only')
        self.assertTrue(all(plan[k] is False for k in ('authority','applied','checks_executed','audit_credit')))
        self.assertEqual(plan['plan'][0]['before_sha256'],p.sha(original))
        self.assertEqual((self.f.task/'app.txt').read_bytes(),original)
        self.assertNotIn(str(self.f.task).encode(),ctx.payload)
        self.assertNotIn(b'inspect fixed scope',ctx.payload)
        blob=ctx.snapshot._store.get(plan['plan'][0]['new_blob'],plan['plan'][0]['size'])
        self.assertEqual(blob,b'new invented bytes\n')

    def test_scope_and_stale_base_or_foreign_candidate_rejected(self):
        ctx=self.context()
        for update in ({'id':'unknown'},{'before_sha256':'0'*64},{'path':'/etc/passwd'},
                       {'new_text':(self.f.task/'app.txt').read_text()}):
            proposal=self.edit(ctx);proposal['edits'][0].update(update)
            with self.assertRaises(ValueError):p.seal_plan(ctx,stream(ctx,proposal))
        proposal=self.edit(ctx);proposal['candidate']='0'*64
        with self.assertRaises(ValueError):p.seal_plan(ctx,stream(ctx,proposal))
        for name in ('../app.txt','/etc/passwd','.git/config','ADL_POLICY.json','BACKLOG.md'):
            with self.assertRaises(ValueError):p.FileRef('app',name,True)

    def test_native_tool_and_session_or_duplicate_json_rejected(self):
        ctx=self.context()
        raw=stream(ctx,self.edit(ctx))
        for update in ({'tools':['Bash']},{'mcp_servers':['external']},{'model':'foreign'}):
            with self.assertRaises(ValueError):p.observed_stream(stream(ctx,self.edit(ctx),update),MODEL)
        with self.assertRaises(ValueError):p.observed_stream(raw.replace(b'"tools":[]',b'"tools":[],"tools":[]'),MODEL)
        rows=[json.loads(s) for s in raw.splitlines()]
        rows[1]['message']['content'].append({'type':'tool_use','name':'Bash','id':'attempt'})
        with self.assertRaises(ValueError):p.observed_stream(b'\n'.join(p.canon(r) for r in rows),MODEL)
        rows=[json.loads(s) for s in raw.splitlines()]
        rows.insert(-1,{'type':'unknown-tool-call','session_id':'synthetic-session'})
        with self.assertRaises(ValueError):p.observed_stream(b'\n'.join(p.canon(r) for r in rows),MODEL)
        rows=[json.loads(s) for s in raw.splitlines()]
        rows[-1]['session_id']='foreign'
        with self.assertRaises(ValueError):p.observed_stream(b'\n'.join(p.canon(r) for r in rows),MODEL)

    def test_audit_proposal_needs_exact_evidence_and_has_no_credit(self):
        raw=b'Invented failing observation, test shape only.'
        key=self.f.adapter.broker.store.put(raw)
        ctx=self.context(audit=True,evidence=(p.EvidenceRef('obs','scope',key,len(raw)),))
        proposal=dict(common(ctx),verdict='remediation_needed',findings=[{
            'case':'scope','evidence_id':'obs','detail':'Candidate differs from expected scope.'}],requested_checks=[])
        plan=p.verify_plan(ctx,p.seal_plan(ctx,stream(ctx,proposal)))
        self.assertEqual(plan['plan']['verdict'],'remediation_needed')
        self.assertFalse(plan['audit_credit'])
        proposal['findings'][0]['evidence_id']='foreign'
        with self.assertRaises(ValueError):p.seal_plan(ctx,stream(ctx,proposal))
        proposal=dict(common(ctx),verdict='request_checks',findings=[],requested_checks=['scope'])
        self.assertEqual(p.verify_plan(ctx,p.seal_plan(ctx,stream(ctx,proposal)))['plan']['requested_checks'],['scope'])
        proposal['requested_checks']=['arbitrary-command']
        with self.assertRaises(ValueError):p.seal_plan(ctx,stream(ctx,proposal))

    def test_sealed_host_bytes_tamper_and_stale_context_refused(self):
        ctx=self.context();sealed=p.seal_plan(ctx,stream(ctx,self.edit(ctx)))
        data=p.verify_plan(ctx,sealed)
        with self.assertRaises(ValueError):p.verify_plan(dataclasses.replace(ctx,payload=b'changed'),sealed)
        other=self.context(audit=True)
        with self.assertRaises(ValueError):p.verify_plan(other,sealed)
        path=ctx.snapshot._store.path/data['plan'][0]['new_blob']
        path.unlink()
        os.link(self.f.task/'app.txt',path)
        with self.assertRaises(ValueError):p.verify_plan(ctx,sealed)

    def reseal(self,ctx,value):
        raw=p.canon(value)
        return p.SealedProposal(ctx.snapshot._store.put(raw),len(raw),p.sha(ctx.binding_bytes))

    def test_derived_plan_rejects_new_content_addressed_mutants(self):
        ctx=self.context();sealed=p.seal_plan(ctx,stream(ctx,self.edit(ctx)))
        original=p.verify_plan(ctx,sealed)
        different=b'different invented bytes'
        key=ctx.snapshot._store.put(different)
        for mutate in (
            lambda v:v['plan'][0].update(name='foreign.txt'),
            lambda v:v['plan'][0].update(id='other'),
            lambda v:v['plan'][0].update(before_sha256='0'*64),
            lambda v:v['plan'][0].update(new_sha256=key,new_blob=key,size=len(different)),
            lambda v:v['plan'][0].update(unknown='unapproved'),
            lambda v:v.update(unknown='unapproved'),
            lambda v:v.pop('usage'),
            lambda v:v.update(authority=0),
            lambda v:v['binding'].update(round=True),
        ):
            value=copy.deepcopy(original);mutate(value)
            forged=self.reseal(ctx,value)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                p.verify_plan(ctx,forged)
        # The actual consumer must not write or re-seal its observation.
        with patch.object(type(ctx.snapshot._store),'put',side_effect=AssertionError('consumer wrote')):
            self.assertEqual(p.verify_plan(ctx,sealed),original)

    def test_audit_verdict_finding_and_check_mutants_rejected(self):
        raw=b'Invented failing observation, test shape only.'
        key=self.f.adapter.broker.store.put(raw)
        ctx=self.context(audit=True,evidence=(p.EvidenceRef('obs','scope',key,len(raw)),))
        proposal=dict(common(ctx),verdict='remediation_needed',findings=[{
            'case':'scope','evidence_id':'obs','detail':'Observed failure.'}],requested_checks=[])
        original=p.verify_plan(ctx,p.seal_plan(ctx,stream(ctx,proposal)))
        for mutate in (
            lambda v:v['plan'].update(verdict='accepted',findings=[]),
            lambda v:v['plan']['findings'][0].update(detail='Different finding'),
            lambda v:v['plan'].update(verdict='request_checks',findings=[],requested_checks=['scope']),
            lambda v:v['plan'].update(extra='unexpected'),
        ):
            value=copy.deepcopy(original);mutate(value)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                p.verify_plan(ctx,self.reseal(ctx,value))

    def test_native_command_strict_empty_tools_and_no_worker_scope(self):
        ctx=self.context()
        cwd=self.f.root/'inference';cwd.mkdir(mode=0o700)
        cmd,env=p.prepare_command(ctx,Path('/invented/bin/claude'),cwd,{'HOME':'/invented/home','GH_TOKEN':'fake'})
        self.assertEqual(cmd[cmd.index('--tools')+1],'')
        self.assertEqual(cmd[cmd.index('--disallowedTools')+1],'mcp__*')
        self.assertNotIn('--allowedTools',cmd)
        self.assertNotIn('--agents',cmd)
        self.assertEqual(env,{'HOME':'/invented/home'})
        self.assertEqual(json.loads(cmd[cmd.index('--settings')+1])['sandbox']['filesystem']['allowWrite'],[])
        self.assertEqual(cmd[-1].encode(),ctx.payload)
        with self.assertRaises(ValueError):p.prepare_command(ctx,Path('/invented/bin/claude'),self.f.task,{})
        (cwd/'unexpected').write_text('invented')
        with self.assertRaises(ValueError):p.prepare_command(ctx,Path('/invented/bin/claude'),cwd,{})
