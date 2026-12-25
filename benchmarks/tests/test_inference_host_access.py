"""Actual invented access rule data fixture and host deterministic checks; no provider."""
import dataclasses,json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import inference_host_access as h
import inference_proposal as p
from test_inference_proposal import stream,common,skill

I='1'*32;A='2'*32;C='3'*32;F='4'*32

class AccessFixtureTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='adl-access-fixture-',dir='/private/tmp')
        self.addCleanup(temp.cleanup);self.root=Path(temp.name).resolve()
        self.adapter,self.journal,self.base=h.create_fixture(self.root,I)
        self.tree=self.adapter.broker.tree;self.store=self.adapter.broker.store

    def load(self,seal):
        with self.journal.lock() as fd:return self.journal.load(fd,self.store,seal)

    def begin_review(self,prior,launch=A):
        self.adapter.use_profile(dataclasses.replace(self.adapter.profile,phase='before_audit',launch=launch))
        ctx=p.prepare(self.adapter.capture(),'audit','claude-opus-5-5',(p.FileRef('rules',h.RULES),),
                      h.CASE_IDS,brief='Invented feature-access rule data.',skill=skill('audit'),
                      evidence=h.evidence_refs(self.load(prior)))
        return ctx

    def proposal(self,ctx,verdict,findings=(),checks=()):
        value=dict(common(ctx),verdict=verdict,findings=list(findings),requested_checks=list(checks))
        return p.seal_plan(ctx,stream(ctx,value))

    def rejected(self):
        seed=h.owner_seed_defect(self.adapter,self.journal,self.base)
        ctx=self.begin_review(seed)
        finding={'case':'security','evidence_id':'obs-security','detail':'Observed cross tenant editor permitted.'}
        seal=self.proposal(ctx,'remediation_needed',[finding])
        return seed,h.review_proposal(ctx,seal,self.adapter,self.journal,seed)

    def test_real_seed_reject_comparison_bounded_correction_and_final_audit(self):
        self.assertEqual((self.tree/h.RULES).read_bytes(),h.GOOD)
        seed,rejection=self.rejected()
        self.assertEqual((self.tree/h.RULES).read_bytes(),h.SEED)
        sr=self.load(seed);rr=self.load(rejection)
        self.assertFalse(sr['provider_implementation'])
        self.assertFalse(rr['host_observed']['security'])
        self.assertEqual(rr['status'],'consistent_reject_proposal')
        self.assertFalse(rr['audit_credit'])
        comparison=h.compare_and_select(self.adapter,self.journal,rejection,self.base)
        comp=self.load(comparison)
        self.assertEqual(set(o['id'] for o in comp['comparison']['options']),{'repair','alternative'})
        self.assertTrue(all(v['result']=='pass' for o in comp['comparison']['options'] for v in o['case_results'].values()))
        self.assertEqual(comp['selected'],'repair')
        self.assertEqual(comp['eligible'],['repair'])
        with self.assertRaises(ValueError):h.compare_and_select(self.adapter,self.journal,rejection,self.base)
        ready=h.prepare_correction(self.adapter,self.journal,rejection,comparison,C)
        ctx=p.prepare(self.adapter.capture(),'implement','claude-sonnet-5-5',(p.FileRef('rules',h.RULES,True),),
                      h.CASE_IDS,brief='Invented exact selected data correction.',skill=skill('implement'))
        value=dict(common(ctx),edits=[{'id':'rules','before_sha256':p.sha(h.SEED),'new_text':h.GOOD.decode()}],
                   summary='Correct only selected rule data.')
        seal=p.seal_plan(ctx,stream(ctx,value))
        result=h.consume_correction(ctx,seal,self.adapter,self.journal,rejection,comparison,ready)
        self.assertEqual((self.tree/h.RULES).read_bytes(),h.GOOD)
        self.assertTrue(all(r['observed_pass'] for r in self.load(result)['facts']))
        self.assertFalse(self.load(result)['audit_credit'])
        ctx=self.begin_review(result,F)
        seal=self.proposal(ctx,'accepted')
        final=h.review_proposal(ctx,seal,self.adapter,self.journal,result)
        self.assertEqual(self.load(final)['status'],'consistent_pass_proposal')
        self.assertFalse(self.load(final)['audit_credit'])
        self.assertFalse(self.load(final)['closure'])
        self.assertEqual(self.adapter.profile.phase,'after_audit_unverified')
        self.assertEqual(self.adapter.capture().refs,self.base.refs)

    def test_request_checks_does_not_consume_audit_or_create_fake_verdict(self):
        seed=h.owner_seed_defect(self.adapter,self.journal,self.base)
        ctx=self.begin_review(seed)
        journal_before=tuple(sorted(x.name for x in self.journal.path.iterdir()))
        seal=self.proposal(ctx,'request_checks',checks=['security'])
        result=h.review_proposal(ctx,seal,self.adapter,self.journal,seed)
        self.assertEqual(result['kind'],'typed-request-required')
        self.assertFalse(result['authority'])
        self.assertEqual(result['requested_checks'],('security',))
        self.assertEqual(tuple(sorted(x.name for x in self.journal.path.iterdir())),journal_before)
        self.assertEqual(self.adapter.profile.phase,'before_audit')
        self.assertEqual(self.adapter.capture().manifest_id,ctx.snapshot.manifest_id)

    def test_model_accept_cannot_override_cross_tenant_failure(self):
        seed=h.owner_seed_defect(self.adapter,self.journal,self.base)
        ctx=self.begin_review(seed)
        result=h.review_proposal(ctx,self.proposal(ctx,'accepted'),self.adapter,self.journal,seed)
        facts=self.load(result)
        self.assertEqual(facts['status'],'blocked_disagreement')
        self.assertFalse(facts['host_observed']['security'])
        self.assertFalse(facts['closure'])
        with self.assertRaises(ValueError):h.compare_and_select(self.adapter,self.journal,result,self.base)

    def test_fixed_access_oracle_negative_and_alternative(self):
        self.assertEqual(h.evaluate(h.GOOD,h.request(requested='south'))[0],False)
        self.assertEqual(h.evaluate(h.SEED,h.request(requested='south'))[0],True)
        self.assertEqual(h.evaluate(h.ALTERNATIVE,h.request(requested='south'))[0],False)
        self.assertFalse(h.evaluate(h.GOOD,h.request(expires=100))[0])
        self.assertFalse(h.evaluate(h.GOOD,h.request(role='admin'))[0])
        self.assertFalse(h.evaluate(h.GOOD,h.request(membership=None))[0])
        self.assertTrue(all(h._observed(h.GOOD).values()))
        self.assertTrue(all(h._observed(h.ALTERNATIVE).values()))
        self.assertFalse(h._observed(h.SEED)['security'])

    def test_unknown_seed_interruption_preserves_quarantine(self):
        with patch.object(h,'_facts',side_effect=RuntimeError('invented interruption')):
            with self.assertRaises(RuntimeError):h.owner_seed_defect(self.adapter,self.journal,self.base)
        self.assertTrue((self.journal.path/'active').exists())
        self.assertEqual((self.tree/h.RULES).read_bytes(),h.SEED)
        with self.assertRaises(ValueError):h.owner_seed_defect(self.adapter,self.journal,self.base)

    def test_foreign_good_base_does_not_bind_original_seed(self):
        _,rejection=self.rejected()
        other=tempfile.TemporaryDirectory(prefix='adl-access-fixture-',dir='/private/tmp')
        self.addCleanup(other.cleanup)
        _,_,foreign=h.create_fixture(Path(other.name).resolve(),'9'*32)
        self.assertEqual(foreign.lookup('product',h.RULES),h.GOOD)
        before=tuple(sorted(x.name for x in self.journal.path.iterdir()))
        with self.assertRaisesRegex(ValueError,'original owner-seed committed base'):
            h.compare_and_select(self.adapter,self.journal,rejection,foreign)
        self.assertEqual(tuple(sorted(x.name for x in self.journal.path.iterdir())),before)
        self.assertFalse((self.journal.path/'active').exists())

    def test_ignored_prior_audit_drift_after_comparison_blocks_ready(self):
        _,rejection=self.rejected()
        comparison=h.compare_and_select(self.adapter,self.journal,rejection,self.base)
        view=self.adapter.capture()
        audit=self.tree/'.agent-delivery'/'dispatch'/(h.SLUG+'.audit.md')
        original=audit.read_bytes()
        audit.write_bytes(original+b'ignored-protocol drift\n')
        changed=self.adapter.capture()
        self.assertEqual(changed.candidate_id,view.candidate_id)  # prior bypass
        self.assertNotEqual(changed.semantic_id,view.semantic_id)
        before=tuple(sorted(x.name for x in self.journal.path.iterdir()))
        with self.assertRaisesRegex(ValueError,'foreign correction-ready phase'):
            h.prepare_correction(self.adapter,self.journal,rejection,comparison,C)
        self.assertEqual(tuple(sorted(x.name for x in self.journal.path.iterdir())),before)
        self.assertFalse((self.journal.path/'active').exists())
        self.assertEqual(self.adapter.profile.phase,'after_audit_rejected')
        self.assertEqual((self.tree/h.RULES).read_bytes(),h.SEED)
        self.assertEqual((self.tree/'.agent-delivery'/'dispatch'/(h.SLUG+'.md')).read_bytes(),h.DISPATCH)

    def test_bad_base_or_linked_rule_refused_before_mutation(self):
        file=self.tree/h.RULES
        external=self.root/'invented-control';external.write_bytes(h.GOOD)
        file.unlink();os.link(external,file)
        with self.assertRaises(ValueError):h.owner_seed_defect(self.adapter,self.journal,self.base)
        self.assertFalse((self.journal.path/'active').exists())
        self.assertEqual(external.read_bytes(),h.GOOD)
