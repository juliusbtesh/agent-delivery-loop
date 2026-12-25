"""Focused audit prompt contract and portable contradictory-verdict regression."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import inference_proposal as p
import test_inference_proposal as fixture

class AuditContractTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ProposalTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        raw=b'Invented observed case bytes, parser exercise only.'
        key=self.f.f.adapter.broker.store.put(raw)
        self.ctx=self.f.context(audit=True,evidence=(p.EvidenceRef('obs','scope',key,len(raw)),))

    def test_prompt_contains_exact_accepted_shape_and_all_verdict_constraints(self):
        public=p.parse(self.ctx.payload);contract=public['audit_contract']
        self.assertEqual(contract['accepted']['findings_exact'],[])
        self.assertEqual(contract['accepted']['requested_checks_exact'],[])
        self.assertEqual(contract['remediation_needed']['findings_minimum'],1)
        self.assertEqual(contract['request_checks']['unique_exact_check_ids'],['scope'])
        self.assertEqual(contract['cannot_verify']['requested_checks_exact'],[])
        self.assertIn('never passing checks',public['response_schema'])
        example=contract['accepted_example']
        self.assertEqual(example['binding_sha256'],p.sha(self.ctx.binding_bytes))
        derived,_=p.derive_plan(self.ctx,p.canon(example))
        self.assertEqual(derived,{'verdict':'accepted','findings':[],'requested_checks':[]})

    def test_existing_validator_keeps_positive_findings_rejected_and_other_shapes(self):
        base=fixture.common(self.ctx)
        finding={'case':'scope','evidence_id':'obs','detail':'Evidence-bound blocking violation.'}
        examples=[
            ({'verdict':'accepted','findings':[finding],'requested_checks':[]},False),
            ({'verdict':'accepted','findings':[],'requested_checks':['scope']},False),
            ({'verdict':'remediation_needed','findings':[finding],'requested_checks':[]},True),
            ({'verdict':'remediation_needed','findings':[],'requested_checks':[]},False),
            ({'verdict':'request_checks','findings':[],'requested_checks':['scope']},True),
            ({'verdict':'request_checks','findings':[],'requested_checks':['foreign']},False),
            ({'verdict':'cannot_verify','findings':[],'requested_checks':[]},True),
            ({'verdict':'cannot_verify','findings':[],'requested_checks':['scope']},False),
        ]
        for sample,valid in examples:
            with self.subTest(verdict=sample['verdict'],valid=valid):
                raw=p.canon(dict(base,**sample))
                if valid:p.derive_plan(self.ctx,raw)
                else:
                    with self.assertRaises(ValueError):p.derive_plan(self.ctx,raw)

class SyntheticAuditRejection(unittest.TestCase):
    def test_accepted_with_six_evidence_bound_findings_remains_rejected(self):
        # Invented content, not a provider receipt. Preserve the genuine
        # contradiction shape (accepted with six bound findings), so the
        # validator rejects it even though every finding's reference is valid.
        f=fixture.ProposalTests();f.setUp();self.addCleanup(f.doCleanups)
        cases=tuple(f'case-{i}' for i in range(6))
        policy=(f.f.task/'ADL_POLICY.json').read_bytes()
        spec={'version':1,'risk':'R0','policy_sha256':p.sha(policy),'cases':[
            {'id':case,'kind':'diff','scenario':'invented scope','expected':'ordinary change',
             'check':'inspect fixed scope'} for case in cases]}
        f.f.write(f.f.dispatch/(fixture.fixture.SLUG+'.quality.json'),p.canon(spec))
        evidence=[]
        for case in cases:
            raw=f'Invented failing observation for {case}.'.encode()
            key=f.f.adapter.broker.store.put(raw)
            evidence.append(p.EvidenceRef('obs-'+case,case,key,len(raw)))
        view=f.f.before_audit()
        ctx=p.prepare(view,'audit',fixture.AUDITOR,(p.FileRef('app','app.txt',False),),
                      cases,brief='Invented isolated audit contradiction.',skill=fixture.skill('audit'),
                      evidence=tuple(evidence))
        ctx.verify()
        findings=[{'case':case,'evidence_id':'obs-'+case,
                   'detail':f'Invented blocking violation for {case}.'} for case in cases]
        proposal=dict(fixture.common(ctx),verdict='accepted',findings=findings,requested_checks=[])
        observed=p.observed_stream(fixture.stream(ctx,proposal),ctx.model)
        parsed=p.parse(observed.response)
        self.assertEqual(parsed['verdict'],'accepted')
        self.assertEqual(len(parsed['findings']),6)
        with self.assertRaisesRegex(ValueError,'inconsistent or incompletely evidenced audit proposal'):
            p.derive_plan(ctx,observed.response)
        # Same findings are individually valid and admitted only as remediation.
        proposal['verdict']='remediation_needed'
        derived,_=p.derive_plan(ctx,p.canon(proposal))
        self.assertEqual(derived['findings'],findings)
