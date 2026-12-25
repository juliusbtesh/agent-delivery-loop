"""Actual owner fixture facts plus one typed continuation; literal role parser input only."""
import dataclasses
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import inference_host_access as h
import inference_proposal as p
import check_request as q
import test_inference_host_access as f
from test_inference_proposal import stream,common,skill

class AccessTypedGlueTests(unittest.TestCase):
    def test_exact_registered_delivery_preserves_original_facts_in_final_reject(self):
        fixture=f.AccessFixtureTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        adapter=fixture.adapter;journal=fixture.journal;store=fixture.store
        seed=h.owner_seed_defect(adapter,journal,fixture.base)
        original=fixture.begin_review(seed)
        prior=fixture.load(seed)
        root=fixture.root/'check-journal';root.mkdir(mode=0o700);typed_journal=q.Journal(root)
        registry=q.Registry.create(store,tuple(q.RegisteredCheck(case['id'],p.sha(p.canon(case)),
            'fixed-host-access',p.sha(Path(h.__file__).read_bytes())) for case in p.parse(h.SPEC)['cases']))
        binding=q.capture(adapter,registry,q.Ref(seed.sha256,seed.size))
        prebound=q.prebind_inference(original,binding)
        link=h.TypedAuditLink(typed_journal,binding,binding,prebound)
        request=fixture.proposal(original,'request_checks',checks=['security'])
        pending=h.review_proposal(original,request,adapter,journal,seed,typed_link=link)
        self.assertEqual(pending['kind'],'typed-request-required')
        raw=q.from_inference_plan(original,request,binding,prebound)
        fact=next(x for x in prior['facts'] if x['case']=='security')
        obs=q.seal(store,q.observation_value(binding,'security',q.Ref(fact['sha256'],fact['size']),
                  fact['observed_pass'],p.sha(p.canon([seed.sha256,'security',fact['sha256']]))))
        typed_journal.register_observed(adapter,binding,'security',obs)
        delivery,value=typed_journal.resolve(adapter,binding,raw)
        self.assertEqual(value['status'],'delivered_continuation_required')
        fresh,rows=typed_journal.continue_audit(adapter,binding,delivery)
        marker=h.delivery_brief_link(binding,fresh,delivery,rows)
        brief='Invented actual original host facts, typed delivery follows. '+marker
        ctx=p.prepare(adapter.capture(),'audit','claude-opus-5-5',(p.FileRef('rules',h.RULES),),h.CASE_IDS,
                      brief=brief,skill=skill('audit'),evidence=h.evidence_refs(prior))
        fresh_link=q.prebind_inference(ctx,fresh)
        link=h.TypedAuditLink(typed_journal,binding,fresh,fresh_link,delivery)
        finding={'case':'security','evidence_id':'obs-security','detail':'Cross-tenant actual fixture failure.'}
        reject=fixture.proposal(ctx,'remediation_needed',findings=[finding])
        with self.assertRaisesRegex(ValueError,'typed audit journal requires'):
            h.review_proposal(ctx,reject,adapter,journal,seed)
        with self.assertRaises(ValueError):
            h.review_proposal(ctx,reject,adapter,journal,seed,
                typed_link=dataclasses.replace(link,prebound=prebound))
        result=h.review_proposal(ctx,reject,adapter,journal,seed,typed_link=link)
        receipt=fixture.load(result)
        self.assertEqual(receipt['status'],'consistent_reject_proposal')
        self.assertEqual(receipt['typed_linkage']['delivery'],delivery.value())
        self.assertEqual(receipt['typed_linkage']['checks'][0]['artifact'],{'sha256':fact['sha256'],'size':fact['size']})
        self.assertEqual(receipt['prior_sha256'],seed.sha256)
        self.assertFalse(receipt['audit_credit'])
        self.assertFalse(receipt['provider_authority'])
        self.assertEqual(ctx.evidence,h.evidence_refs(prior))
