import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from antigravity_connector import (Antigravity, audit_candidate, observed_audit_handoffs, observed_dispatch_handoffs, observed_skills,
                                   provider_children, read_sessions, transcript_usage)
from codex_usage import timestamp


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

    def test_terminal_approval_is_distinct_from_native_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp)/'agent.jsonl'
            question = 'May I merge the accepted feature?'
            finale = {'event': 'result', 'result': {'status': 'SUCCESS', 'response': question}}
            native = {'event': 'step_update', 'step_update': {'tool_name': 'ask_permission'}}
            log.write_text(json.dumps(finale))
            observation = Antigravity().read_observations(log)
            self.assertEqual(observation['prose_approval_request'], question)
            self.assertFalse(observation['approval_requested'])
            log.write_text(json.dumps(native) + '\n' + json.dumps(finale))
            observation = Antigravity().read_observations(log)
            self.assertEqual(observation['prose_approval_request'], question)
            self.assertTrue(observation['approval_requested'])
            self.assertEqual(observation['interruptions']['approvals'], 1)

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
            self.assertEqual(transcript_usage(records[CHILD][0])['uncached_input'], 20)
            self.assertIsNone(transcript_usage([{'type': 'PLANNER_RESPONSE', 'input_tokens': 20}]))

    def test_delegated_handoff_must_reach_coordinator_and_match_native_launch(self):
        checkout = Path('/run/sample')
        worker = '30000000-0000-0000-0000-000000000000'
        dispatch = '/run/task/.agent-delivery/dispatch/booking-lifecycle.md'
        sent_at = '2026-12-06T10:00:02Z'
        launched_at = '2026-12-06T10:00:04Z'
        send = {'name': 'send_message', 'args': {'Recipient': json.dumps(PARENT),
                                                 'Message': json.dumps(f'Use `{dispatch}`.')}}
        launch = {'name': 'invoke_subagent', 'args': {'Prompt': f'Use ({dispatch}).'}}

        def records(call, content, at):
            return [{'tool_calls': [call]},
                    {'type': 'GENERIC', 'status': 'DONE', 'created_at': at, 'content': content}]

        native_spawn = 'Created the following subagent: ' + json.dumps({'conversationId': worker})
        sessions = {
            PARENT: (records(launch, native_spawn, launched_at), True, 'coordinator', ''),
            CHILD: (records(send, 'Message delivered', sent_at), True, 'Dispatcher', PARENT),
            worker: ([], True, '/root/implement', PARENT),
        }

        def observe():
            return observed_dispatch_handoffs(sessions, PARENT, checkout, timestamp('2026-12-06T10:00:01Z'),
                                              timestamp('2026-12-06T10:00:08Z'), {worker})

        self.assertEqual([handoff['path'] for handoff in observe()], [dispatch])
        launch['args']['Prompt'] = f'/elsewhere{dispatch}'
        self.assertEqual(observe(), [])
        launch['args']['Prompt'] = dispatch
        send['args']['Recipient'] = json.dumps(worker)
        self.assertEqual(observe(), [])
        send['args']['Recipient'] = json.dumps(PARENT)
        sessions[CHILD] = (records(send, 'Message delivered', '2026-12-06T10:00:05Z'), True, 'Dispatcher', PARENT)
        self.assertEqual(observe(), [])

    def test_audit_commit_handoff_requires_native_send_to_coordinator(self):
        checkout = Path('/run/sample')
        path = '/run/task/.agent-delivery/dispatch/booking-lifecycle.audit.md'
        message = f'**Verdict**: Accepted\n**Commit SHA**: `abcdef1`\nAudit record: `{path}`'
        args = {'Recipient': json.dumps(PARENT), 'Message': json.dumps(message)}
        audit = {'session': CHILD, 'task_worktree': '/run/task'}
        result = {'type': 'GENERIC', 'status': 'DONE', 'created_at': '2026-12-06T10:00:02Z'}
        rows = [{'tool_calls': [{'name': 'send_message', 'args': args}]}, result]

        def observe():
            return list(observed_audit_handoffs(rows, PARENT, checkout, audit,
                        timestamp('2026-12-06T10:00:01Z'), timestamp('2026-12-06T10:00:03Z')))

        self.assertEqual([(item['path'], item['commit']) for item in observe()], [(path, 'abcdef1')])
        args['Recipient'] = json.dumps(CHILD)
        self.assertEqual(observe(), [])
        args['Recipient'] = json.dumps(PARENT)
        args['Message'] = json.dumps(message.replace('Accepted', 'Rejected'))
        self.assertEqual(observe(), [])
        args['Message'] = json.dumps(message)
        result['status'] = 'ERROR'
        self.assertEqual(observe(), [])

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
        rows[1]['status'] = 'DONE'
        rows[0]['tool_calls'][0]['args']['Path'] = str(checkout/'nested'/file.relative_to(checkout))
        self.assertEqual(list(observed_skills(rows, checkout, pinned)), [])

    def test_truncated_native_result_requires_the_full_output_for_the_same_step(self):
        checkout = Path('/run/sample')
        file = checkout/'.agents/skills/delivery-loop/SKILL.md'
        raw = '---\nname: delivery-loop\n---\nInstruction.'
        rows = [
            {'tool_calls': [{'name': 'read_file', 'args': {'Path': str(file)}}]},
            {'type': 'GENERIC', 'status': 'DONE', 'step_index': 5,
             'created_at': '2026-12-03T21:00:00Z', 'truncated_fields': ['content'],
             'content': 'Showing lines 1-4 of 4\n1: ---\n2: name: delivery-loop'},
        ]
        pinned = {'delivery-loop': raw}
        self.assertFalse(list(observed_skills(rows, checkout, pinned, lambda step, text: step == 6)))
        self.assertTrue(list(observed_skills(
            rows, checkout, pinned, lambda step, text: step == 5 and b'4: Instruction.' in text)))

    def test_native_audit_terminal_can_name_the_accepted_commit_inline(self):
        self.assertEqual(audit_candidate('Audit Round 1 complete: **Accepted** (`cfaeb67`).'), 'cfaeb67')
        self.assertIsNone(audit_candidate('Audit Round 1 complete: **Rejected** (`cfaeb67`).'))
        self.assertEqual(audit_candidate('Audit Round 1 complete: **Accepted**, committed as `e66e4a9`.'), 'e66e4a9')
        self.assertEqual(audit_candidate(
            'Audit complete and reported. Verdict: **Accepted** (`4fa3659` on `feature/task`).'), '4fa3659')
        self.assertIsNone(audit_candidate('Audit complete. Verdict: Accepted. Reviewed diff against 4fa3659.'))
        self.assertIsNone(audit_candidate('Verdict: Rejected\nCommit: 4fa3659'))
        self.assertIsNone(audit_candidate('Accepted.\nVerdict: Needs remediation\nCommit: 4fa3659'))
        self.assertIsNone(audit_candidate('Verdict: Accepted (`4fa3659`)\nCommit: e66e4a9'))
        self.assertIsNone(audit_candidate('Verdict: Accepted (`4fa3659`)\nCommit: pending'))


if __name__ == '__main__':
    unittest.main()
