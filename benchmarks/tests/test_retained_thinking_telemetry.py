"""Portable synthetic regression for the observed numeric telemetry frame shape."""
import copy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import inference_proposal as p
# A literal invented parser fixture matching the observed frame order and
# numeric progress relationship. This is not a provider invocation or usage
# receipt. Private raw native evidence is deliberately not bundled.
MODEL='claude-sonnet-5-5'
SESSION='invented-telemetry-session'

def synthetic_rows():
    response=p.canon({'protocol':p.PROTOCOL,'summary':'Invented fixture response.'}).decode()
    def progress(estimate,delta,index):
        return {'type':'system','subtype':'thinking_tokens','estimated_tokens':estimate,
                'estimated_tokens_delta':delta,'session_id':SESSION,
                'uuid':f'00000000-0000-4000-8000-{index:012d}'}
    return [
        {'type':'system','subtype':'init','session_id':SESSION,'tools':[],
         'mcp_servers':[],'model':MODEL},
        progress(50,50,1),
        progress(237,187,2),
        {'type':'assistant','session_id':SESSION,'parent_tool_use_id':None,
         'message':{'model':MODEL,'content':[{'type':'thinking','thinking':'[invented placeholder]'}]}},
        {'type':'assistant','session_id':SESSION,'parent_tool_use_id':None,
         'message':{'model':MODEL,'content':[{'type':'text','text':response}]}},
        {'type':'rate_limit_event','session_id':SESSION,'rate_limit_info':{'status':'allowed'}},
        {'type':'result','subtype':'success','session_id':SESSION,'is_error':False,
         'permission_denials':[],'result':response,'modelUsage':{MODEL:{
             'inputTokens':10,'outputTokens':467,'cacheReadInputTokens':0,
             'cacheCreationInputTokens':0,'thinkingTokens':131}}},
    ]

class SyntheticTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.rows=synthetic_rows()
        self.raw=b'\n'.join(p.canon(row) for row in self.rows)+b'\n'
        self.assertEqual([i for i,r in enumerate(self.rows) if r.get('subtype')=='thinking_tokens'],[1,2])

    def test_synthetic_native_stream_shape_recognized(self):
        observed=p.observed_stream(self.raw,MODEL)
        self.assertEqual(observed.stream_sha256,p.sha(self.raw))
        self.assertEqual(dict(observed.usage)['output'],467)
        self.assertEqual(dict(observed.usage)['reasoning'],131)
        # Estimate 237 is distinct from actual thinking token field 131.
        self.assertEqual(self.rows[2]['estimated_tokens'],237)
        self.assertEqual(p.parse(observed.response)['protocol'],p.PROTOCOL)

    def test_exact_thinking_frame_mutants_rejected(self):
        for mutate in (
            lambda r:r[1].update(session_id='foreign'),
            lambda r:r[1].update(estimated_tokens=True),
            lambda r:r[1].update(estimated_tokens_delta=-1),
            lambda r:r[2].update(estimated_tokens=238),
            lambda r:r[2].update(estimated_tokens_delta=188),
            lambda r:r[1].update(estimated_tokens=128001,estimated_tokens_delta=128001),
            lambda r:r[2].update(uuid=r[1]['uuid']),
            lambda r:r[1].update(uuid='not-canonical'),
            lambda r:r[1].update(unknown='extra'),
            lambda r:r[1].update(tool_use_id='attempt'),
            lambda r:r[1].update(subtype='unknown'),
            lambda r:r.insert(4,r.pop(1)),
            lambda r:r[-1]['modelUsage'][MODEL].pop('thinkingTokens'),
            lambda r:r[-1]['modelUsage'][MODEL].update(thinkingTokens=True),
        ):
            rows=copy.deepcopy(self.rows);mutate(rows)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                p.observed_stream(b'\n'.join(p.canon(r) for r in rows),MODEL)

    def test_prior_tool_protections_unchanged(self):
        for mutate in (
            lambda r:r[0].update(tools=['Bash']),
            lambda r:r[0].update(mcp_servers=['external']),
            lambda r:r[3]['message']['content'].append({'type':'tool_use','id':'a','name':'Bash'}),
            lambda r:r[-1].update(session_id='foreign'),
        ):
            rows=copy.deepcopy(self.rows);mutate(rows)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                p.observed_stream(b'\n'.join(p.canon(r) for r in rows),MODEL)
