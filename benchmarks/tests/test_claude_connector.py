import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from claude_connector import (Claude, auth_environment, merge_pinned_root_reads, pinned_read,
                              successful_skill_calls, token_counts)
from skill_trace import verified_delivery


class ClaudeConnectorTests(unittest.TestCase):
    def write_stream(self, directory, rows):
        log = Path(directory) / 'agent.jsonl'
        log.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return log

    def test_launch_keeps_prompt_and_requires_native_sandbox(self):
        connector = Claude('claude-sonnet-5', 'low')
        prompt = 'Read BENCHMARK.md in this directory and follow it.\n'
        command = connector.launch(Path('/tmp/run/sample'), Path('/tmp/run'), prompt)
        config = json.loads(command[command.index('--settings') + 1])
        self.assertEqual(command[-1], prompt)
        self.assertNotIn('--restricted', command)
        self.assertEqual(command[command.index('--setting-sources') + 1], 'project,local')
        self.assertIn('--forward-subagent-text', command)
        self.assertNotIn('--dangerously-skip-permissions', command)
        self.assertEqual(command[command.index('--permission-mode') + 1], 'dontAsk')
        self.assertEqual(command[command.index('--permission-prompts') + 1], 'none')
        self.assertTrue(config['sandbox']['failIfUnavailable'])
        self.assertFalse(config['sandbox']['allowUnsandboxedCommands'])
        self.assertTrue(config['sandbox']['network']['strictAllowlist'])
        self.assertEqual(config['sandbox']['filesystem']['allowWrite'], ['/tmp/run'])
        self.assertEqual(connector.instructions_filename, 'CLAUDE.md')
        self.assertEqual(connector.skill_directory, '.claude/skills')
        with patch.dict('os.environ', {'ANTHROPIC_API_KEY': 'example', 'CLAUDE_CODE_USE_BEDROCK': '1'}):
            self.assertNotIn('ANTHROPIC_API_KEY', auth_environment())
            self.assertNotIn('CLAUDE_CODE_USE_BEDROCK', auth_environment())

    def test_only_successful_ordered_skills_in_separate_completed_roles_pass(self):
        sequence = [
            ('delivery-loop', None),
            ('delivery-backlog', None),
            ('delivery-implement', 'maker'),
            ('delivery-audit', 'reviewer'),
            ('delivery-promote', None),
        ]
        delegates = [
            {'role': role, 'sessions': [session], 'completed': True}
            for role, session in (('/root/implement', 'maker'), ('/root/audit', 'reviewer'))
        ]

        def trace(sequence, rejected=None):
            rows = []
            for skill, session in sequence:
                rows.extend([
                    {'parent_tool_use_id': session, 'message': {'content': [
                        {'type': 'tool_use', 'name': 'Skill', 'id': skill, 'input': {'skill': skill}}
                    ]}},
                    {'message': {'content': [
                        {'type': 'tool_result', 'tool_use_id': skill, 'is_error': skill == rejected}
                    ]}},
                ])
            return successful_skill_calls(rows)

        self.assertTrue(verified_delivery(trace(sequence), delegates))
        self.assertFalse(verified_delivery(trace(sequence[:-1]), delegates))
        self.assertTrue(verified_delivery(trace(sequence[:-1]), delegates, require_promotion=False))
        self.assertFalse(verified_delivery(trace(sequence[:3]), delegates, require_promotion=False))
        self.assertFalse(verified_delivery(trace(sequence, 'delivery-implement'), delegates))
        self.assertFalse(verified_delivery(trace(sequence[:3] + [('delivery-audit', 'maker')] + sequence[4:]), delegates))
        self.assertFalse(verified_delivery(trace(sequence[:2] + sequence[3:]), delegates))
        self.assertFalse(verified_delivery(trace(sequence[:2] + sequence[2:4][::-1] + sequence[4:]), delegates))
        self.assertFalse(verified_delivery(trace(sequence), delegates[:1]))
        self.assertIsNone(verified_delivery(None, delegates))

    def test_whole_run_counts_come_from_final_model_totals(self):
        def assistant(identity, parent, count, blocks=()):
            return {'type': 'assistant', 'parent_tool_use_id': parent, 'message': {
                'id': identity, 'model': 'claude-sonnet-5', 'content': list(blocks),
                'usage': {'input_tokens': count, 'output_tokens': 1, 'cache_read_input_tokens': 20,
                          'cache_creation_input_tokens': 5},
            }}

        def delegate(identity, role):
            return {'type': 'tool_use', 'id': identity, 'name': 'Agent', 'input': {'subagent_type': role}}

        def returns(identity):
            return {'type': 'user', 'message': {'content': [
                {'type': 'tool_result', 'tool_use_id': identity, 'is_error': False},
            ]}}

        implementation = assistant('msg_implement', 'implement', 15)
        root = assistant('msg_root', None, 50, [delegate('implement', 'adl-implement'), delegate('audit', 'adl-audit')])
        rows = [
            root, implementation, implementation, returns('implement'),
            assistant('msg_audit', 'audit', 20), returns('audit'),
            {'type': 'result', 'subtype': 'success', 'is_error': False, 'session_id': 'root',
             'usage': {'input_tokens': 50, 'output_tokens': 45, 'cache_read_input_tokens': 20,
                       'cache_creation_input_tokens': 5},
             'modelUsage': {'claude-sonnet-5': {'inputTokens': 85, 'outputTokens': 95, 'cacheReadInputTokens': 60,
                                               'cacheCreationInputTokens': 15, 'thinkingTokens': 12}}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            log = self.write_stream(tmp, rows)
            observed = Claude.read_observations(log)
            self.assertEqual(observed['independent_sessions'], ['implement', 'audit'])
            self.assertEqual(observed['tokens']['input'], 75)
            self.assertEqual(observed['observed_role_settings']['audit'], [{'model': 'claude-sonnet-5', 'reasoning': None}])
            usage = Claude.measure_usage(log, observed, None, None)
            self.assertEqual(usage['coverage'], 'complete')
            self.assertEqual(usage['totals'], {'input': 160, 'output': 95, 'cached': 60, 'uncached_input': 100,
                                               'cache_write': 15, 'reasoning': 12})
            child = next(row for row in usage['sessions'] if row['role'] == '/root/implement')
            self.assertEqual(child['tokens']['input'], 40)
            self.assertIsNone(child['tokens']['output'])

    def test_interruption_without_final_result_keeps_deduplicated_inputs(self):
        row = {'type': 'assistant', 'message': {'id': 'same-response', 'usage': {
            'input_tokens': 10, 'output_tokens': 1, 'cache_read_input_tokens': 2,
            'cache_creation_input_tokens': 3,
        }}}
        with tempfile.TemporaryDirectory() as tmp:
            log = self.write_stream(tmp, [row, row])
            observed = Claude.read_observations(log)
            usage = Claude.measure_usage(log, observed, None, None)
            self.assertFalse(observed['completed_agent_turn'])
            self.assertEqual(usage['coverage'], 'partial')
            self.assertEqual(usage['observed_totals']['input'], 15)
            self.assertIsNone(usage['observed_totals']['output'])
            self.assertIsNone(usage['totals']['input'])

    def test_quota_error_keeps_observed_usage_partial(self):
        rows = [
            {'type': 'rate_limit_event', 'rate_limit_info': {'status': 'rejected', 'resetsAt': 42}},
            {'type': 'result', 'subtype': 'error_during_execution', 'is_error': True,
             'usage': {'input_tokens': 10, 'output_tokens': 6, 'cache_read_input_tokens': 4,
                       'cache_creation_input_tokens': 2}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            log = self.write_stream(tmp, rows)
            observed = Claude.read_observations(log)
            self.assertFalse(observed['completed_agent_turn'])
            self.assertIn('subscription usage limit', observed['launcher_blocker'])
            usage = Claude.measure_usage(log, observed, None, None)
            self.assertEqual(usage['coverage'], 'partial')
            self.assertEqual(usage['observed_totals']['input'], 16)
            self.assertIsNone(usage['totals']['input'])
            self.assertEqual(usage['rate_limit_events'][0]['resetsAt'], 42)
            self.assertIsNone(token_counts({'input_tokens': 5})['input'])

    def test_missing_project_skills_is_a_launcher_blocker(self):
        with tempfile.TemporaryDirectory() as directory:
            log = self.write_stream(directory, [
                {'type': 'system', 'subtype': 'init', 'skills': ['design'], 'agents': []},
                {'type': 'result', 'subtype': 'success', 'is_error': False, 'usage': {}}])
            seen = Claude.read_observations(log)
        self.assertIn('delivery-loop', seen['launcher_blocker'])
        self.assertIn('delivery-loop', seen['context_loaded']['skills_missing'])

    def test_skill_coverage_uses_successful_calls_and_direct_delegation(self):
        def call(key, name, **options):
            return {'type': 'tool_use', 'id': key, 'name': name, 'input': options}

        def result(key, error=False):
            return {'type': 'tool_result', 'tool_use_id': key, 'is_error': error}

        def row(key, parent, *blocks):
            return {'type': 'assistant', 'parent_tool_use_id': parent,
                    'message': {'id': key, 'content': list(blocks)}}

        rows = [
            row('root', None, call('loop', 'Skill', skill='delivery-loop'),
                call('maker', 'Agent', subagent_type='general-purpose')),
            row('implementation', 'maker', call('implement', 'Skill', skill='delivery-implement'),
                call('auditor', 'Agent', subagent_type='general-purpose')),
            row('audit', 'auditor', call('review', 'Skill', skill='delivery-audit')),
            row('responses', 'maker', result('implement', error=True), result('auditor')),
            row('done', None, result('loop'), result('maker'), result('review')),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            seen = Claude.read_observations(self.write_stream(tmp, rows))
        self.assertEqual([(r['skill'], r['role']) for r in seen['skills_invoked']],
                         [('delivery-loop', 'coordinator'), ('delivery-audit', '/root/audit')])
        self.assertEqual(seen['delegation'], [
            {'role': '/root/child', 'sessions': ['maker'], 'completed': True}])
        self.assertEqual(seen['independent_sessions'], [])

    def test_independent_sessions_remain_observed_when_implementer_skips_skill(self):
        def row(key, parent, *blocks):
            return {'type': 'assistant', 'parent_tool_use_id': parent,
                    'message': {'id': key, 'content': list(blocks)}}

        def call(key, name, **options):
            return {'type': 'tool_use', 'id': key, 'name': name, 'input': options}

        def result(key):
            return {'type': 'tool_result', 'tool_use_id': key, 'is_error': False}

        rows = [
            row('root', None, call('maker', 'Agent', subagent_type='general-purpose',
                                   prompt='You are the IMPLEMENTER agent for this task.')),
            row('maker-output', 'maker', call('edit', 'Edit')),
            row('maker-done', None, result('maker')),
            row('root-audit', None, call('auditor', 'Agent', subagent_type='general-purpose',
                                        prompt='You are the independent AUDITOR for this task.')),
            row('audit-output', 'auditor', call('review', 'Skill', skill='delivery-audit')),
            row('review-loaded', 'auditor', result('review')),
            row('audit-done', None, result('auditor')),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            seen = Claude.read_observations(self.write_stream(tmp, rows))
            self.assertEqual(seen['independent_sessions'], ['maker', 'auditor'])
            self.assertEqual([call['skill'] for call in seen['workflow_trace']], ['delivery-audit'])
            reused = rows + [{'subtype': 'task_started', 'tool_use_id': key, 'task_id': 'shared'}
                             for key in ('maker', 'auditor')]
            self.assertEqual(Claude.read_observations(self.write_stream(tmp, reused))['independent_sessions'], [])
            rows[0]['message']['content'][0]['input']['prompt'] = 'Read about an implementer.'
            ambiguous = Claude.read_observations(self.write_stream(tmp, rows))
            self.assertEqual(ambiguous['independent_sessions'], [])

    def test_final_approval_is_separate_from_native_permission(self):
        with tempfile.TemporaryDirectory() as tmp:
            question = '**Would you like me to integrate `0304098` into `development`?**'
            terminal = ('Task accepted, committed locally on `feature/checklist-reliability` (SHA `0304098`). '
                        'Per AGENT_WORKFLOW.md, local integration into `development` requires the owner\'s '
                        'separate authorization after the audit record identifies the commit — that\'s in place now.\n\n'
                        + question + ' AGENT_WORKFLOW.md records that you\'ve pre-authorized the promotion steps.')
            final = {'type': 'result', 'subtype': 'success', 'is_error': False, 'result': terminal}
            log = self.write_stream(tmp, [final])
            seen = Claude.read_observations(log)
            self.assertFalse(seen['approval_requested'])
            self.assertTrue(seen['prose_approval_request'].startswith(question))
            permission = {'type': 'system', 'subtype': 'session_state_changed', 'state': 'requires_action'}
            seen = Claude.read_observations(self.write_stream(tmp, [permission, final]))
            self.assertTrue(seen['approval_requested'])
            self.assertEqual(seen['interruptions']['approvals'], 1)

    def test_claude_profiles_select_only_the_auditor_model(self):
        control = Claude(profile='sonnet-only')
        mixed = Claude(profile='sonnet-opus')
        self.assertEqual(control.role_instructions(), mixed.role_instructions())
        self.assertEqual(control.roles['coordinator'], mixed.roles['coordinator'])
        self.assertEqual(control.roles['implement'], mixed.roles['implement'])
        self.assertNotEqual(control.roles['audit']['model'], mixed.roles['audit']['model'])
        for connector in (control, mixed):
            argv = connector.argv(Path('/run'), 'Same task')
            # Native profile role settings must not shadow the sandbox configuration.
            config = json.loads(argv[argv.index('--settings') + 1])
            self.assertEqual(config['sandbox'], {
                'enabled': True, 'failIfUnavailable': True, 'allowUnsandboxedCommands': False,
                'autoAllowBashIfSandboxed': True, 'filesystem': {'allowWrite': ['/run']},
                'network': {'allowedDomains': [], 'strictAllowlist': True},
            })
            self.assertTrue(config['disableAllHooks'])
            self.assertFalse(config['autoMemoryEnabled'])
            self.assertNotIn('model', config)
            self.assertNotIn('reasoning', config)
            self.assertEqual(argv[argv.index('--model') + 1], 'claude-sonnet-5-5')
            self.assertEqual(argv[argv.index('--effort') + 1], 'medium')
            agents = json.loads(argv[argv.index('--agents') + 1])
            self.assertEqual(set(agents), {'adl-implement', 'adl-audit'})
            for role in ('implement', 'audit'):
                self.assertEqual(agents['adl-' + role]['model'], connector.roles[role]['model'])
                self.assertEqual(agents['adl-' + role]['effort'], 'medium')
            observed = {role: [{'model': request['model'], 'reasoning': None}]
                        for role, request in connector.roles.items()}
            self.assertTrue(connector.verified_models(observed))
            self.assertFalse(connector.verified_models(dict(observed, audit=[])))
            self.assertFalse(connector.verified_models(dict(observed, audit=[{'model': 'unexpected'}])))
            self.assertFalse(connector.verified_models(dict(observed, audit=[
                {'model': connector.roles['audit']['model'], 'reasoning': 'low'}])))

    def test_native_read_must_return_the_complete_pinned_skill(self):
        path = Path('/run/task/.claude/skills/delivery-audit/SKILL.md')
        request = {'message': {'content': [{'type': 'tool_use', 'name': 'Read', 'id': 'read',
                                           'input': {'file_path': str(path)}}]}}
        with tempfile.TemporaryDirectory() as tmp:
            for body, matches in [('1\tline one\n2\tline two', True), ('2\tline two', False),
                                  ('1\tline one\n3\tline two', False), ('1\tline one', False)]:
                response = {'adl_observed_at': '2026-12-06T01:00:00+00:00',
                            'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'read', 'content': body}]}}
                log = self.write_stream(tmp, [request, response])
                self.assertEqual(bool(pinned_read(log, path, 'line one\nline two')), matches)

    def test_only_complete_scoped_coordinator_reads_are_merged(self):
        checkout = Path('/run/sample')
        for path, expected in [('/run/task/.claude/skills/delivery-loop/SKILL.md', True),
                               ('/outside/.claude/skills/delivery-loop/SKILL.md', False)]:
            with self.subTest(path=path), tempfile.TemporaryDirectory() as tmp:
                log = self.write_stream(tmp, [
                    {'message': {'content': [{'type': 'tool_use', 'name': 'Read', 'id': 'r',
                                              'input': {'file_path': path}}]}},
                    {'adl_observed_at': '2026-12-06T01:00:00+00:00',
                     'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'r', 'content': '1\tfull skill'}]}},
                ])
                obs = {'completed_agent_turn': True, 'workflow_trace': [], 'skills_invoked': []}
                merge_pinned_root_reads(log, checkout, '.claude/skills', {'delivery-loop': 'full skill'}, obs)
                self.assertEqual(bool(obs['workflow_trace']), expected)
                if expected:
                    self.assertIsNone(obs['workflow_trace'][0]['session'])
                    self.assertEqual(obs['skills_invoked'][0]['role'], 'coordinator')

    def test_routing_is_product_neutral(self):
        self.assertEqual(Claude().role_instructions(), '')
        scenario = Path(__file__).resolve().parents[1] / 'scenarios/responsive-checklist'
        self.assertEqual((scenario / 'prompt.md').read_text(), 'Use Agent Delivery Loop.\n')
        self.assertEqual((scenario / 'benchmark.md').read_text(), 'The project checkout is in `sample/`.\n')
        self.assertEqual((scenario / 'fixture/CLAUDE.md').read_text(), '@AGENTS.md\n')


    def test_interruptions_count_denials_and_questions(self):
        with tempfile.TemporaryDirectory() as directory:
            log = self.write_stream(directory, [
                {'type': 'system', 'subtype': 'init', 'skills': sorted(
                    ['delivery-loop', 'delivery-backlog', 'delivery-implement', 'delivery-audit']), 'agents': []},
                {'type': 'assistant', 'message': {'id': 'm', 'content': [
                    {'type': 'tool_use', 'id': 'q', 'name': 'AskUserQuestion', 'input': {}}]}, 'parent_tool_use_id': None},
                {'type': 'result', 'subtype': 'success', 'is_error': False, 'usage': {},
                 'permission_denials': [{'tool_name': 'Bash'}]}])
            seen = Claude.read_observations(log)
        self.assertEqual(seen['interruptions']['total'], 2)


    def test_friction_counts_errors_blocks_and_calls_before_delegation(self):
        def use(i, name, parent=None):
            return {'message': {'content': [{'type': 'tool_use', 'id': i, 'name': name, 'input': {}}]},
                    'parent_tool_use_id': parent}

        def result(text):
            return {'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'x', 'is_error': True, 'content': text}]},
                    'parent_tool_use_id': None}
        rows = [use('a', 'Read'), use('b', 'Bash'), result('Operation not permitted'), result('Exit code 1'),
                use('c', 'Agent'), use('d', 'Bash', 'c')]
        seen = skill_trace_friction(rows)
        self.assertEqual((seen['tool_errors'], seen['calls_before_first_delegation'], seen['tool_calls']), (2, 2, 4))
        self.assertEqual(blocked_count(rows), 1)


class BlockedShapeTests(unittest.TestCase):
    def test_real_refusals_count_and_app_output_does_not(self):
        import skill_trace
        for text in ('Exit code 1\nln: x: Operation not permitted', 'mkdir: /x: Read-only file system', 'Exit code 1\ncp: y: Permission denied',
                     'sandbox violation: deny file-write', 'This command requires approval',
                     'Approval required: local command'):
            self.assertTrue(skill_trace.blocked(text), text)
        for text in ('AssertionError: writes are not allowed in read mode', 'bash: ./test.sh: Permission denied',
                     'the sandbox page shows a card',
                     'Review whether owner visual approval is required before commit.\n'
                     'ls: .agent-delivery: No such file or directory', 'Exit code 1', ''):
            self.assertFalse(skill_trace.blocked(text), text)

    def test_claude_tool_errors_preserve_real_refusal_after_pinned_text(self):
        from claude_connector import friction_events
        body = '---\nname: delivery-loop\n---\nThis command requires approval.'
        pinned = {'delivery-loop': body}
        for line in ('ls: task: No such file or directory', 'Approval required: local command'):
            block = {'type': 'tool_result', 'is_error': True,
                     'content': [{'text': body}, {'text': line}]}
            event = friction_events([{'message': {'content': [block]}}], pinned=pinned)[0]
            self.assertEqual(event['refusal'], line if line.startswith('Approval') else None)

    def test_claude_reports_the_revoked_subscription_from_terminal_result(self):
        from claude_connector import Claude
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'agent.jsonl'
            log.write_text(json.dumps({'type': 'result', 'result': 'Failed to authenticate: OAuth token revoked.'}))
            self.assertIn('sign-in was revoked', Claude.read_observations(log)['launcher_blocker'])

    def test_the_refused_output_is_kept_for_the_scenario(self):
        import skill_trace
        record = skill_trace.interruptions(blocked_commands=1, samples=['ln: a: Operation not permitted'])
        self.assertEqual(record['blocked_samples'], ['ln: a: Operation not permitted'])
        self.assertNotIn('blocked_samples', skill_trace.interruptions())


def skill_trace_friction(rows):
    import claude_connector
    return claude_connector.skill_trace.friction(claude_connector.friction_events(rows))


def blocked_count(rows):
    import claude_connector
    return sum(e['kind'] == 'error' and e['blocked'] for e in claude_connector.friction_events(rows))


if __name__ == '__main__':
    unittest.main()
