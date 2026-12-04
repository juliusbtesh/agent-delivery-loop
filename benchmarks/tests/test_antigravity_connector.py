import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from antigravity_connector import Antigravity, observed_skills, provider_children, read_sessions, transcript_usage


PARENT = '10000000-0000-0000-0000-000000000000'
CHILD = '20000000-0000-0000-0000-000000000000'


class AntigravityTests(unittest.TestCase):
    def test_launch_preserves_short_prompt_and_workspace_restrictions(self):
        antigravity = Antigravity()
        prompt = 'Use Agent Delivery Loop.\n'
        args = antigravity.launch(Path('/tmp/run/sample'), Path('/tmp/run'), prompt)
        self.assertEqual(args[args.index('--print')+1], prompt)
        self.assertEqual(args[args.index('--add-dir')+1], '/tmp/run')
        self.assertIn('--sandbox', args)
        self.assertNotIn('--dangerously-skip-permissions', args)
        self.assertEqual(args[args.index('--model')+1], 'gemini-4-hydrogen-low')

    def test_native_child_records_observe_identity_and_completion(self):
        stream = [{'step_update': {'subagent_info': {'subagents': [
            {'conversation_id': CHILD, 'role': 'independent auditor', 'log_uri': '/ignored'}]}}}]
        self.assertEqual(provider_children(stream), {CHILD: 'independent auditor'})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with sqlite3.connect(root/'conversation_summaries.db') as db:
                db.execute('CREATE TABLE conversation_summaries (conversation_id, status, not_fully_idle, killed, parent_conversation_id)')
                db.executemany('INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)', [
                    (PARENT, 'CASCADE_RUN_STATUS_IDLE', 0, 0, ''),
                    (CHILD, 'CASCADE_RUN_STATUS_IDLE', 0, 1, PARENT)])
            for ident in (PARENT, CHILD):
                path = root/'brain'/ident/'.system_generated/logs/transcript.jsonl'
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({'type': 'PLANNER_RESPONSE', 'input_tokens': 20,
                                           'output_tokens': 4, 'cache_read_tokens': 12})+'\n')
            records = read_sessions(root, PARENT, provider_children(stream))
            self.assertTrue(records[PARENT][1])
            self.assertFalse(records[CHILD][1])
            self.assertEqual(records[CHILD][2:], ('/root/audit', PARENT))
            self.assertEqual(transcript_usage(records[CHILD][0])['uncached_input'], 8)
            self.assertIsNone(transcript_usage([{'type': 'PLANNER_RESPONSE', 'input_tokens': 20}]))

    def test_successful_exact_pinned_read_must_come_from_scoped_result(self):
        checkout = Path('/run/sample')
        name = 'delivery-audit'
        file = checkout/'.agents/skills'/name/'SKILL.md'
        text = '---\nname: delivery-audit\n---\nFull instructions.'
        pinned = {name: text}
        rows = [
            {'type': 'PLANNER_RESPONSE', 'tool_calls': [
                {'name': 'read_file', 'args': {'Path': json.dumps(str(file))}},
                {'name': 'read_file', 'args': {'Path': '/external/SKILL.md'}},
            ]},
            {'type': 'GENERIC', 'status': 'DONE', 'created_at': '2026-12-03T21:00:00+00:00', 'content': 'not the pinned text'},
            {'type': 'GENERIC', 'status': 'DONE', 'created_at': '2026-12-03T21:00:01+00:00',
             'content': '\n'.join(f'{n}: {line}' for n, line in enumerate(text.splitlines(), 1))},
        ]
        self.assertEqual(list(observed_skills(rows, checkout, pinned)), [])
        rows[1]['content'] = rows[2]['content']
        self.assertEqual([row['skill'] for row in observed_skills(rows, checkout, pinned)], [name])
        rows[1]['status'] = 'ERROR'
        self.assertEqual(list(observed_skills(rows, checkout, pinned)), [])


if __name__ == '__main__':
    unittest.main()
