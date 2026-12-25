"""Actual invented CSV mutation/check/phase journal; literal response parser inputs only."""
import dataclasses
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import inference_host_csv as h
import inference_proposal as p
import read_broker as broker
from role_snapshot_adapter import RoleProfile,StagedRoleAdapter
from test_inference_proposal import stream,common,skill

I='1'*32
A='2'*32
CLT='/Library/Developer/CommandLineTools/usr/bin/git'
MODEL='claude-sonnet-5-5'
AUDITOR='claude-opus-5-5'
WRONG=h.BAD.replace(b'alpha,2,3,4',b'alpha,2,3,3')

class HostCsvTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='adl-proposal-fixture-',dir='/private/tmp')
        self.addCleanup(temp.cleanup);self.root=Path(temp.name).resolve()
        self.adapter,self.journal=h.create_fixture(self.root,I)
        self.worker=self.root/'worker';self.sample=self.worker/'sample'
        self.tree=self.worker/'task';self.gitstate=self.worker/'git-state'
        self.dispatch=self.tree/'.agent-delivery'/'dispatch'
        self.store=self.adapter.broker.store

    def git(self,tree,*args):
        env={'PATH':'/Library/Developer/CommandLineTools/usr/bin:/usr/bin:/bin','LANG':'C',
             'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_AUTHOR_NAME':'Synthetic',
             'GIT_AUTHOR_EMAIL':'fixture@example.invalid','GIT_COMMITTER_NAME':'Synthetic',
             'GIT_COMMITTER_EMAIL':'fixture@example.invalid','GIT_ALLOW_PROTOCOL':'','GIT_NO_LAZY_FETCH':'1'}
        return subprocess.check_output([CLT,'-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false',
                                        '-C',str(tree),*args],env=env,stderr=subprocess.PIPE).decode().strip()

    def impl(self,data):
        snap=self.adapter.capture()
        ctx=p.prepare(snap,'implement',MODEL,(p.FileRef('numbers',h.PRODUCT,True),),h.CASE_IDS,
                      brief='Invented arithmetic CSV data only.',skill=skill('implement'))
        proposal=dict(common(ctx),summary='Propose exact replacement',edits=[{
            'id':'numbers','before_sha256':ctx.binding()['files'][0]['sha256'],'new_text':data.decode()}])
        return ctx,p.seal_plan(ctx,stream(ctx,proposal))

    def load(self,seal):
        with self.journal.lock() as fd:return self.journal.load(fd,self.store,seal)

    def audit(self,impl,verdict,findings):
        result=self.load(impl)
        self.adapter.use_profile(dataclasses.replace(self.adapter.profile,phase='before_audit',launch=A))
        ctx=p.prepare(self.adapter.capture(),'audit',AUDITOR,(p.FileRef('numbers',h.PRODUCT),),h.CASE_IDS,
                      brief='Invented arithmetic CSV data only.',skill=skill('audit'),evidence=h.evidence_refs(result))
        proposal=dict(common(ctx),verdict=verdict,findings=findings,requested_checks=[])
        return ctx,p.seal_plan(ctx,stream(ctx,proposal))

    def test_wrong_actual_data_and_independent_semantic_reject_proposal(self):
        ctx,plan=self.impl(WRONG)
        before=self.git(self.tree,'show-ref')
        result=h.consume_implementation(ctx,plan,self.adapter,self.journal)
        observed=self.load(result)
        self.assertEqual((self.tree/h.PRODUCT).read_bytes(),WRONG)
        self.assertEqual(self.git(self.tree,'show-ref'),before)
        self.assertFalse(next(f['observed_pass'] for f in observed['facts'] if f['case']=='sum'))
        finding={'case':'sum','evidence_id':'obs-sum','detail':'Actual fixed arithmetic observation failed.'}
        audit,plan=self.audit(result,'remediation_needed',[finding])
        audited=self.load(h.consume_audit(audit,plan,self.adapter,self.journal,result))
        self.assertEqual(audited['status'],'consistent_reject_proposal')
        self.assertEqual(audited['model_verdict'],'remediation_needed')
        self.assertFalse(audited['host_observed']['sum'])
        self.assertFalse(audited['audit_credit'])
        self.assertEqual(self.adapter.profile.phase,'after_audit_unverified')
        self.assertEqual(self.git(self.tree,'show-ref'),before)

    def test_valid_actual_data_and_consistent_pass_no_closure(self):
        ctx,plan=self.impl(h.GOOD)
        result=h.consume_implementation(ctx,plan,self.adapter,self.journal)
        self.assertEqual((self.tree/h.PRODUCT).read_bytes(),h.GOOD)
        self.assertTrue(all(f['observed_pass'] for f in self.load(result)['facts']))
        audit,plan=self.audit(result,'accepted',[])
        observed=self.load(h.consume_audit(audit,plan,self.adapter,self.journal,result))
        self.assertEqual(observed['status'],'consistent_pass_proposal')
        self.assertTrue(all(observed['host_observed'].values()))
        self.assertFalse(observed['closure'])
        self.assertFalse(observed['provider_authority'])
        self.assertFalse(observed['audit_credit'])
        self.assertIn('Status: Todo',(self.tree/'BACKLOG.md').read_text())

    def test_model_accept_cannot_override_observed_failed_case(self):
        ctx,plan=self.impl(WRONG)
        result=h.consume_implementation(ctx,plan,self.adapter,self.journal)
        audit,plan=self.audit(result,'accepted',[])
        observed=self.load(h.consume_audit(audit,plan,self.adapter,self.journal,result))
        self.assertEqual(observed['status'],'blocked_disagreement')
        self.assertFalse(observed['host_observed']['sum'])
        self.assertFalse(observed['audit_credit'])

    def test_replayed_or_drifted_proposal_never_mutates_again(self):
        ctx,plan=self.impl(h.GOOD)
        h.consume_implementation(ctx,plan,self.adapter,self.journal)
        before=(self.tree/h.PRODUCT).read_bytes()
        with self.assertRaises(ValueError):h.consume_implementation(ctx,plan,self.adapter,self.journal)
        self.assertEqual((self.tree/h.PRODUCT).read_bytes(),before)
        self.assertFalse((self.journal.path/'active').exists())
        # A new launch cannot consume the same phase, even if a fresh valid
        # snapshot was contrived by resetting a host profile: journal owns phase.
        with self.journal.lock() as fd:
            with self.assertRaises(ValueError):self.journal.reserve(fd,ctx)

    def test_current_ref_drift_or_linked_product_refused_before_reservation(self):
        ctx,plan=self.impl(h.GOOD)
        self.git(self.tree,'branch','unexpected')
        with self.assertRaises(ValueError):h.consume_implementation(ctx,plan,self.adapter,self.journal)
        self.assertEqual((self.tree/h.PRODUCT).read_bytes(),h.BAD)
        self.assertFalse((self.journal.path/'active').exists())
        self.git(self.tree,'branch','-D','unexpected')
        self.git(self.tree,'tag','unexpected-tag')
        with self.assertRaisesRegex(ValueError,'all-ref'):
            h.consume_implementation(ctx,plan,self.adapter,self.journal)
        self.assertEqual((self.tree/h.PRODUCT).read_bytes(),h.BAD)
        self.assertFalse((self.journal.path/'active').exists())
        self.git(self.tree,'tag','-d','unexpected-tag')
        file=self.tree/h.PRODUCT
        external=self.root/'sensitive-synthetic';external.write_bytes(h.BAD)
        file.unlink();os.link(external,file)
        with self.assertRaises(ValueError):h.consume_implementation(ctx,plan,self.adapter,self.journal)
        self.assertEqual(external.read_bytes(),h.BAD)
        self.assertFalse((self.journal.path/'active').exists())

    def test_unknown_after_atomic_apply_keeps_durable_quarantine(self):
        ctx,plan=self.impl(h.GOOD)
        with patch.object(h,'_evidence',side_effect=RuntimeError('synthetic interruption after apply')):
            with self.assertRaises(RuntimeError):h.consume_implementation(ctx,plan,self.adapter,self.journal)
        self.assertEqual((self.tree/h.PRODUCT).read_bytes(),h.GOOD)
        self.assertTrue((self.journal.path/'active').exists())
        self.assertFalse(any(p.name.startswith('result-') for p in self.journal.path.iterdir()))
        with self.assertRaisesRegex(ValueError,'unresolved previous fixture transition'):
            h.consume_implementation(ctx,plan,self.adapter,self.journal)
        self.assertEqual((self.tree/h.PRODUCT).read_bytes(),h.GOOD)
