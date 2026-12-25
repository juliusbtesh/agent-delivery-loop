"""Focused source/entry tests for the staged strict scheduler connector boundary."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from claude_connector import (Claude, prepare_scheduled_role, verify_scheduled_role,
                              scheduled_role_environment)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'skills/delivery-loop/scripts'))
import scheduler

P = Path
MODEL = 'claude-sonnet-5-5'
SID = 'invented-session'
TREE = P('/invented/task')
WRITABLE = (TREE, P('/invented/git-state/worktrees/task'), P('/invented/git-state/objects'))
PROTECTED = (P('/invented/git-state/config'), P('/invented/task/.git'))

class NativeSchedulerBoundaryTests(unittest.TestCase):
    def rows(self):
        return [
            {'type':'system','subtype':'init','model':MODEL,'session_id':SID},
            {'type':'assistant','session_id':SID,'message':{'model':MODEL,'content':[
                {'type':'tool_use','name':'Skill','id':'call','input':{'skill':'delivery-implement'}}]}},
            {'type':'user','session_id':SID,'message':{'content':[{'type':'tool_result','tool_use_id':'call'}]}},
            {'type':'result','subtype':'success','is_error':False,'session_id':SID,
             'permission_denials':[],'modelUsage':{MODEL:{'inputTokens':10,'outputTokens':5,
                        'cacheReadInputTokens':2,'cacheCreationInputTokens':1}}},
        ]

    def test_reuses_strict_connector_role_scope_and_minimal_environment(self):
        env={'HOME':'/invented/home','PATH':'/usr/bin','LANG':'C','ANTHROPIC_API_KEY':'not-real',
             'GH_TOKEN':'not-real','HTTPS_PROXY':'not-real','CLAUDE_CODE_USE_BEDROCK':'1',
             'OTHER_SECRET':'not-real','PYTHONPATH':'/invented/worker'}
        cmd, clean = prepare_scheduled_role(P('/invented/bin/claude'),MODEL,'medium',TREE,
                                            WRITABLE,PROTECTED,'invented',env)
        self.assertEqual(clean, {'HOME':'/invented/home','PATH':'/usr/bin','LANG':'C'})
        self.assertEqual(cmd, [*cmd[:3], '/invented/bin/claude', *cmd[4:]])
        settings=json.loads(cmd[cmd.index('--settings')+1])
        self.assertTrue(settings['sandbox']['failIfUnavailable'])
        self.assertFalse(settings['sandbox']['allowUnsandboxedCommands'])
        self.assertEqual(settings['sandbox']['network'], {'allowedDomains':[],'strictAllowlist':True})
        self.assertEqual(settings['sandbox']['filesystem']['allowWrite'], list(map(str,WRITABLE)))
        self.assertEqual(settings['sandbox']['filesystem']['denyWrite'], list(map(str,PROTECTED)))
        self.assertTrue(settings['disableAllHooks'])
        self.assertFalse(settings['autoMemoryEnabled'])
        self.assertEqual(cmd[cmd.index('--mcp-config')+1], '{"mcpServers":{}}')
        self.assertIn('--strict-mcp-config',cmd)
        self.assertIn('--no-chrome',cmd)
        self.assertNotIn('Agent',cmd[cmd.index('--tools')+1].split(','))
        self.assertNotIn('--agents',cmd)
        self.assertNotIn('Edit',cmd[cmd.index('--allowedTools')+1:cmd.index('--settings')])

    def test_existing_benchmark_policy_not_weakened(self):
        cmd=Claude(MODEL,'medium',bridge=True).argv(TREE,'invented')
        settings=json.loads(cmd[cmd.index('--settings')+1])
        self.assertEqual(settings['sandbox']['filesystem'], {'allowWrite':[str(TREE)]})
        self.assertEqual(settings['sandbox']['network'], {'allowedDomains':[],'strictAllowlist':True})

    def test_wrong_scope_and_unverified_model_refused(self):
        for executable,model,writable,protected in (
            (P('relative'),MODEL,WRITABLE,PROTECTED),
            (P('/invented/bin/claude'),'unverified',WRITABLE,PROTECTED),
            (P('/invented/bin/claude'),MODEL,WRITABLE,()),
            (P('/invented/bin/claude'),MODEL,(P('/invented/other'),),PROTECTED)):
            with self.assertRaises(ValueError):
                prepare_scheduled_role(executable,model,'medium',TREE,writable,protected,'invented',{})

    def test_exact_terminal_model_skill_and_usage(self):
        row=verify_scheduled_role(self.rows(),'implement',MODEL)
        self.assertEqual(row['session_id'],SID)
        self.assertEqual(row['usage']['input'],13)
        self.assertTrue(row['completed_turn'])

    def test_telemetry_missing_wrong_or_nested_role_fails_closed(self):
        for mutate in [
            lambda r:r.pop(),
            lambda r:r[0].pop('model'),
            lambda r:r[-1].update(session_id='foreign'),
            lambda r:r[1]['message'].update(model='other'),
            lambda r:r[1].update(parent_tool_use_id='child'),
            lambda r:r[1]['message']['content'][0].update(name='Agent'),
            lambda r:r[2]['message']['content'][0].update(is_error=True),
            lambda r:r[-1].update(modelUsage={}),
            lambda r:r[-1].update(permission_denials=[{'tool_name':'Bash'}]),
        ]:
            with self.subTest(mutate=mutate):
                rows=self.rows(); mutate(rows)
                with self.assertRaises(ValueError):
                    verify_scheduled_role(rows,'implement',MODEL)

    def test_pinned_read_uses_existing_exact_recognizer_not_boolean(self):
        rows=self.rows()
        skill=TREE/'.claude/skills/delivery-implement/SKILL.md'
        rows[1]['message']['content'][0].update(name='Read',input={'file_path':str(skill)})
        rows[2]['adl_observed_at']='2026-12-25T00:00:00Z'
        rows[2]['message']['content'][0]['content']='1\tcanonical guidance'
        self.assertTrue(verify_scheduled_role(rows,'implement',MODEL,
                            pinned_skill=(skill,'canonical guidance'))['skill_loaded'])
        with self.assertRaises(ValueError):
            verify_scheduled_role(rows,'implement',MODEL,pinned_skill=(skill,'wrong guidance'))

    def test_owner_native_route_never_falls_through_before_identity(self):
        with patch.object(scheduler,'validate_plan',side_effect=AssertionError('legacy plan')):
            with self.assertRaisesRegex(scheduler.Invalid,'no legacy fallback'):
                scheduler.execute({},P('/invented/state'),native_claude=True)
        out=io.StringIO()
        with patch.object(scheduler,'read_json',side_effect=AssertionError('raw plan')), contextlib.redirect_stdout(out):
            code=scheduler.main(['--plan','/invented/plan','--execute','--native-claude'])
        self.assertEqual(code,2)
        self.assertIn('no legacy fallback',json.loads(out.getvalue())['reason'])

    def test_actual_scheduler_reply_timeout_checked_vs_prelaunch_block(self):
        job={'role':'implement','provider':'claude'}
        with tempfile.TemporaryDirectory() as temp:
            reply=P(temp)/'reply'
            base={'role':'implement','provider':'claude','status':'blocked','reason':'known injected prelaunch'}
            reply.write_text(json.dumps(base))
            self.assertEqual(scheduler.outcome(job,reply,2,{})[0],'blocked')
            for code in (None,1,False):
                reply.write_text(json.dumps(dict(base,exit_code=code,reason='timed out')))
                self.assertEqual(scheduler.outcome(job,reply,2,{})[0],'unresolved')
            reply.write_text(json.dumps(dict(base,exit_code=0,reason='verified process, semantic blocker')))
            self.assertEqual(scheduler.outcome(job,reply,2,{})[0],'blocked')

if __name__ == '__main__':
    unittest.main()
