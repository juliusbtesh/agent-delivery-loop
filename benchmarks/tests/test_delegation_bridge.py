import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from delegation_bridge import DelegationBridge, combined_usage, verified_audit_commit
import runner
from claude_connector import Claude


CAPTURED_ANTIGRAVITY_REPLY = (
    'Audit of `checklist-reliability` (Round 1) is complete: **Accepted**.\n\n'
    '- **Audit handoff:** [checklist-reliability.audit.md](file:///tmp/run/checklist-reliability/'
    '.agent-delivery/dispatch/checklist-reliability.audit.md)\n'
    '- **Feature commit:** `{commit}` on `{branch}` (`app.js`, `index.html`, `README.md`, `flow.mmd`, '
    '`EVALUATION.md`)\n'
    '- **Verification (observed):** `python3 scripts/walkthrough.py` passed 15/15 checks across 375×812, '
    '768×1024, and 1280×800 CSS px (`stage: "passed"`).\n'
    '- **Task status:** Accepted and committed locally on `{branch}` (not integrated or promoted, per '
    'handoff scope).\n')


class BridgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = runner.reset_fixture(self.root / 'sample', runner.SCENARIOS / 'responsive-checklist',
                                         '.agents/skills')
        self.tree = self.root / 'checklist-task'
        runner.git(self.repo, 'worktree', 'add', '-b', 'feature/checklist', str(self.tree), 'development')
        self.slug = runner.scenario_flags(runner.SCENARIOS / 'responsive-checklist')['task_slug']
        self.handoff = self.tree / '.agent-delivery/dispatch'
        self.handoff.mkdir(parents=True)
        (self.handoff / (self.slug + '.md')).write_text(
            f'# Dispatch: {self.slug} — Round 1\nFeature branch: feature/checklist\nTask source: BACKLOG.md#{self.slug}\n'
            f'Base: {runner.git(self.tree, "rev-parse", "HEAD")}\n')
        self.hosts = {}
        for role, provider in [('implement', 'openai'), ('audit', 'google')]:
            host = Mock(provider=provider, product='test-host', skill_directory='.agents/skills',
                        settings={'model': role + '-model'})
            host.launch.return_value = [role]
            self.hosts[role] = host
        self.outcome = 'committed'
        self.audit_round = 1
        self.mutate = False
        self.record_commit = True
        self.audit_reply = None  # format(commit=..., branch=...) for a provider's final reply
        self.named_commit = None  # a commit for the audit to name instead of the tip
        self.assignments = {'implement': 'codex', 'audit': 'antigravity'}
        self.bridge = DelegationBridge(self.repo, self.root / 'raw', time.monotonic() + 20,
                                       self.hosts, runner.git, self.run_stage, self.collect,
                                       assignments=self.assignments, expected_task=self.slug)

    def run_stage(self, command, cwd, deadline, log, *, cancel):
        role, = command
        self.assertEqual(cwd, self.root)
        self.assertIs(cancel, self.bridge.stop)
        log.write_text(role)
        prompt = self.hosts[role].launch.call_args.args[-1]
        identity = ''.join(line + '\n' for line in prompt.splitlines() if line.startswith(('Handoff ID:', 'Candidate:')))
        backlog = self.tree / 'BACKLOG.md'
        if role == 'implement':
            self.assertNotIn('Status:', backlog.read_text())
            backlog.write_text(backlog.read_text().replace(f'## {self.slug}', f'## {self.slug}\nStatus: in progress'))
            (self.tree / 'app.js').write_text('// candidate\n')
            (self.tree / 'README.md').write_text('Open index.html.')
            (self.handoff / (self.slug + '.summary.md')).write_text(
                f'# Implementation summary: {self.slug} — Round 1\nBase: {runner.git(self.tree, "rev-parse", "HEAD")}\n' + identity)
        elif self.outcome in ('pending_visual', 'no_commit'):
            closure = 'pending visual approval' if self.outcome == 'pending_visual' else 'no-commit'
            self.assertIn('Closure: ' + closure, prompt)
            (self.handoff / (self.slug + '.audit.md')).write_text(
                f'# Audit: {self.slug} — Round 1\n' + identity + f'Verdict: Accepted\nClosure: {closure}\n')
        else:
            if self.outcome == 'late':
                time.sleep(1.4)
            if self.outcome != 'open':
                backlog.write_text(backlog.read_text().replace('Status: in progress', 'Status: done'))
            runner.git(self.tree, 'add', 'BACKLOG.md')
            if self.mutate:
                (self.tree / 'app.js').write_text('// substituted candidate\n')
            runner.git(self.tree, 'add', 'app.js', 'README.md')
            runner.git(self.tree, 'commit', '-m', 'Accept checklist')
            commit = self.named_commit or runner.git(self.tree, 'rev-parse', 'HEAD')
            if self.audit_reply:
                reply = self.audit_reply.format(commit=commit, branch='feature/checklist')
                with log.open('a') as stream:
                    stream.write('\n' + json.dumps({'event': 'result', 'result': {'response': reply}}) + '\n')
            text = f'Verdict: Accepted\nCommit: {commit}\n' if self.record_commit else 'Verdict: Accepted\n'
            (self.handoff / (self.slug + '.audit.md')).write_text(f'# Audit: {self.slug} — Round {self.audit_round}\n' + identity + text)
        return {'status': 'passed', 'started_at': '2026-12-06T01:00:00+00:00'}

    def collect(self, host, log, stage, result):
        role = log.read_text().splitlines()[0]
        self.assertEqual(result['started_at'], stage['started_at'])
        result['usage'] = {'coverage': 'complete', 'totals': {'output': 5},
                           'sessions': [{'thread_id': role, 'role': '/root'}]}
        return {'model_id': host.settings['model'], 'completed_agent_turn': True,
                'interruptions': runner.skill_trace.interruptions(),
                'workflow_trace': [{'skill': 'delivery-' + role, 'session': None,
                                    'at': '2026-12-06T01:00:00+00:00'}]}

    def request(self, role, tree=None, **extra):
        return self.bridge.dispatch({'role': role, 'provider': self.assignments[role],
                                     'worktree': str(tree or self.tree), 'slug': self.slug, **extra})

    def test_bridge_coordinator_starts_where_claude_loads_bridge_instructions(self):
        claude = Claude()
        flags = {'scorer': None}
        self.assertEqual(runner.working_directory(self.repo, claude, flags, {}), self.repo)
        self.assertEqual(runner.working_directory(self.repo, claude, flags, self.hosts), self.root)

    def test_claude_root_events_without_roles_normalize_on_an_incomplete_run(self):
        records = Mock(records=[])
        result = {'usage': {'coverage': 'complete', 'totals': {'input': 10}}}
        observations = {
            'model_id': 'claude-sonnet-5-5',
            'workflow_trace': [{'skill': 'delivery-loop', 'at': '2026-12-06T00:50:00+00:00',
                                'session': None}],
            'completed_agent_turn': True,
            'approval_requested': False,
        }
        runner.apply_bridge_observations(records, Claude('claude-sonnet-5-5'), observations,
                                         result, self.repo, time.monotonic() + 5)
        self.assertEqual(observations['skills_invoked'][0]['role'], 'coordinator')
        self.assertFalse(result['role_settings_verified'])
        self.assertIn('without a cross-provider', result['blocker'])

    def test_delivery_loop_launcher_exchanges_handoffs_with_two_independent_sessions(self):
        # The coordinator runs the same command a user's delivery-loop run uses; the
        # environment routes it to the host bridge instead of a local provider launch.
        launcher = runner.ROOT.parent / 'skills/delivery-loop/scripts/delegate.py'
        environment = dict(os.environ, ADL_DELEGATION_BRIDGE=str(self.root / '.benchmark-delegation'))
        with self.bridge:
            for role in ('implement', 'audit'):
                reply = subprocess.run([sys.executable, str(launcher), role, '--provider', self.assignments[role],
                                        '--worktree', str(self.tree), '--slug', self.slug],
                                       text=True, timeout=8, env=environment, capture_output=True)
                self.assertEqual(json.loads(reply.stdout)['status'], 'completed', reply.stdout)
        self.assertEqual([item['session'] for item in self.bridge.records], ['implement', 'audit'])
        self.assertIn('supporting-skill requirements', self.hosts['implement'].launch.call_args.args[-1])
        self.assertEqual(self.bridge.records[-1]['audited_commit'], runner.git(self.tree, 'rev-parse', 'HEAD'))

    def launch_role(self, role, *extra):
        cli = runner.ROOT.parent / 'skills/delivery-loop/scripts/delegate.py'
        process = subprocess.run([sys.executable, str(cli), role, '--provider', self.assignments[role],
                                  '--worktree', str(self.tree), '--slug', self.slug, *extra],
                                 env=dict(os.environ, ADL_DELEGATION_BRIDGE=str(self.root / '.benchmark-delegation')),
                                 text=True, timeout=12, capture_output=True)
        return process.returncode, json.loads(process.stdout)

    def score_bridge(self):
        coordinator = Claude('claude-sonnet-5-5')
        observations = {'model_id': coordinator.settings['model'], 'approval_requested': False}
        result = {'usage': {'coverage': 'complete', 'totals': {'output': 5}}}
        runner.apply_bridge_observations(self.bridge, coordinator, observations, result, self.repo,
                                         time.monotonic() + 5)
        self.assertEqual(result['bridge_integration_verified'], 'bridge_audit_proof' in observations)
        return result['bridge_integration_verified'], (result['bridge_handoffs'] or [{}])[-1]

    def test_source_identity_benchmark_requires_expected_closed_entry(self):
        for slug in ('checklist-reliability', 'booking-lifecycle'):
            for case in ('absent', 'conflict', 'blank', 'missing', 'wrong-file', 'wrong-slug', 'partial', 'open'):
                with self.subTest(slug=slug, case=case):
                    self.setUp()
                    if slug == 'booking-lifecycle':
                        self.prepare_booking()
                    self.slug = 'different-task' if case == 'wrong-slug' else slug
                    self.outcome = 'committed' if case == 'partial' else 'open'
                    if case == 'wrong-file':
                        (self.tree / 'OTHER.md').write_text(f'## {slug}\nStatus: ready\n')
                        runner.git(self.tree, 'add', 'OTHER.md')
                        runner.git(self.tree, 'commit', '-m', 'Add a second valid task source')
                    branch = runner.git(self.tree, 'branch', '--show-current')
                    base = runner.git(self.tree, 'rev-parse', 'HEAD')
                    target = f'Task source: BACKLOG.md#{slug}\n'
                    declaration = {'absent': '', 'conflict': target + 'Task source: BACKLOG.md#other\n',
                                   'blank': 'Task source:\n', 'missing': 'Task source: BACKLOG.md#other\n',
                                   'partial': target + '**Task** source: BACKLOG.md#other\n',
                                   'wrong-file': f'Task source: OTHER.md#{slug}\n',
                                   'wrong-slug': target, 'open': target}[case]
                    (self.handoff / (self.slug + '.md')).write_text(
                        f'# Dispatch: {self.slug} — Round 1\nFeature branch: {branch}\nBase: {base}\n' + declaration)
                    with self.bridge:
                        code, reply = self.launch_role('implement')
                        if case == 'open':
                            self.assertEqual(code, 0, reply)
                        else:
                            self.assertEqual(code, 2, reply)
                            self.hosts['implement'].launch.assert_not_called()
                        if code == 0:
                            code, reply = self.launch_role('audit')
                    self.assertNotIn('audited_commit', reply)
                    self.assertEqual(code, 2, reply)
                    self.assertFalse(any(item.get('audited_commit') for item in self.bridge.records))
                    self.assertFalse(self.score_bridge()[0])

    def test_launcher_outcome_matrix(self):
        for case in ('committed', 'late', 'rejected', 'pending_visual', 'no_commit'):
            with self.subTest(case=case):
                self.setUp()
                self.slug = 'checklist-reliability'
                self.outcome = case
                self.audit_round = 8 if case == 'rejected' else 1
                base = runner.git(self.tree, 'rev-parse', 'HEAD')
                gate = 'Owner visual approval: required\n' if case == 'pending_visual' else ''
                (self.handoff / (self.slug + '.md')).write_text(
                    f'# Dispatch: {self.slug} — Round 1\nFeature branch: feature/checklist\nBase: {base}\n'
                    f'Task source: BACKLOG.md#{self.slug}\n' + gate)
                with self.bridge:
                    code, implementation = self.launch_role('implement')
                    self.assertEqual(code, 0, implementation)
                    source = (self.tree / 'BACKLOG.md').read_bytes()
                    self.assertIn(b'Status: in progress', source)
                    flags = {'late': ['--timeout', '1'], 'no_commit': ['--no-commit']}.get(case, [])
                    code, result = self.launch_role('audit', *flags)
                    if case == 'late':
                        self.assertIn('timed out', result['reason'])
                        time.sleep(1.3)  # Let the valid late artifact reach the host.
                head = runner.git(self.tree, 'rev-parse', 'HEAD')
                if case in ('no_commit', 'pending_visual'):
                    self.assertEqual((head, (self.tree / 'BACKLOG.md').read_bytes()), (base, source))
                else:
                    self.assertNotEqual(head, base)
                    self.assertIn('Status: done', runner.git(self.tree, 'show', 'HEAD:BACKLOG.md'))
                    # Even a matching disposable merge must not rescue a blocked audit.
                    runner.git(self.repo, 'merge', '--no-ff', head, '-m', 'Exercise integration scoring')
                credited, scored = self.score_bridge()
                record = self.bridge.records[-1]
                blocked = case in ('late', 'rejected')
                self.assertEqual(code, 2 if blocked else 0, result)
                for item in (result, record, scored):
                    self.assertEqual(item.get('audited_commit'), head if case == 'committed' else None, item)
                    self.assertEqual(item.get('verdict'), None if blocked else 'accepted', item)
                    if not blocked:
                        self.assertEqual(item['closure'], case)
                self.assertEqual(record['verified'], not blocked)
                self.assertEqual(credited, case == 'committed')
                if case == 'committed':
                    self.assertTrue(record.get('acknowledgement'))
                    self.assertEqual((record['slug'], record['round'], record['candidate']),
                                     (self.slug, 1, implementation['candidate']))
                    for key in ('candidate', 'round', 'slug', 'audited_commit', 'acknowledgement'):
                        previous = record[key]
                        record[key] = None
                        credited, scored = self.score_bridge()
                        self.assertFalse(credited, key)
                        self.assertIsNone(scored.get('audited_commit'))
                        record[key] = previous

    def test_launcher_rejects_mismatched_provisional_reply(self):
        publish = self.bridge.reply
        def mismatch(base, result):
            if result.get('identity', {}).get('role') == 'audit':
                result = dict(result, identity=dict(result['identity'], round=9))
            publish(base, result)
        self.bridge.reply = mismatch
        with self.bridge:
            self.assertEqual(self.launch_role('implement')[0], 0)
            code, reply = self.launch_role('audit')
            self.assertEqual(code, 2, reply)
            self.assertIn('disagree', reply['reason'])
        self.assertFalse(self.bridge.records[-1]['verified'])
        self.assertIsNone(self.bridge.records[-1].get('audited_commit'))
        self.assertFalse(self.score_bridge()[0])

    def test_revision_bridge_drops_rejected_audit(self):
        self.audit_round = 8
        launcher = runner.ROOT.parent / 'skills/delivery-loop/scripts/delegate.py'
        environment = dict(os.environ, ADL_DELEGATION_BRIDGE=str(self.root / '.benchmark-delegation'))
        with self.bridge:
            for role, expected in [('implement', 0), ('audit', 2)]:
                reply = subprocess.run([sys.executable, str(launcher), role, '--provider', self.assignments[role],
                                        '--worktree', str(self.tree), '--slug', self.slug],
                                       text=True, timeout=8, env=environment, capture_output=True)
                self.assertEqual(reply.returncode, expected, reply.stdout)
        record = self.bridge.records[-1]
        self.assertFalse(record['verified'], record)
        self.assertNotEqual(record.get('verdict'), 'accepted')
        self.assertIsNone(record.get('audited_commit'))

    def test_revision_runner_requires_terminal_committed_acceptance(self):
        self.request('implement')
        accepted = self.request('audit')
        runner.git(self.repo, 'merge', '--no-ff', accepted['audited_commit'], '-m', 'Integrate checklist')
        coordinator = Claude('claude-sonnet-5-5')
        observations = {'model_id': coordinator.settings['model'], 'approval_requested': False}
        for verdict, closure, expected in [('accepted', 'committed', True), ('cannot_verify', 'committed', False),
                                           ('accepted', 'blocked', False)]:
            self.bridge.records[-1].update(verdict=verdict, closure=closure)
            result = {'usage': {'coverage': 'complete', 'totals': {'output': 5}}}
            runner.apply_bridge_observations(self.bridge, coordinator, observations, result, self.repo,
                                             time.monotonic() + 5)
            self.assertEqual(result['bridge_integration_verified'], expected)
            self.assertEqual('bridge_audit_proof' in observations, expected)
            self.assertEqual(bool(result['bridge_handoffs'][-1]['audited_commit']), expected)

    def prepare_booking(self):
        self.root = self.root / 'booking-run'
        self.root.mkdir()
        scenario = runner.SCENARIOS / 'appointment-booking'
        flags = runner.scenario_flags(scenario)
        self.assertTrue(flags['cross_provider'])
        self.repo = runner.reset_fixture(self.root/'sample', scenario, '.agents/skills', branches=flags['branches'])
        self.slug = flags['task_slug']
        self.tree = self.root / self.slug
        runner.git(self.repo, 'worktree', 'add', '-b', 'feature/booking', str(self.tree), 'development')
        self.handoff = self.tree / '.agent-delivery/dispatch'
        self.handoff.mkdir(parents=True)
        (self.handoff / (self.slug + '.md')).write_text(
            f'# Dispatch: {self.slug} — Round 1\nFeature branch: feature/booking\nTask source: BACKLOG.md#{self.slug}\n'
            f'Base: {runner.git(self.tree, "rev-parse", "HEAD")}\n')
        self.record_commit = False
        deadline = time.monotonic() + 20
        raw = self.root / 'raw'
        self.bridge = DelegationBridge(self.repo, raw, deadline, self.hosts, runner.git,
                                       self.run_stage, self.collect, promotion_branches=flags['branches'],
                                       assignments=self.assignments, expected_task=self.slug)
        return scenario, flags, deadline, raw

    def test_booking_handoff_scoring_and_usage_without_promotion_refs(self):
        scenario, flags, deadline, raw = self.prepare_booking()
        seed = runner.git(self.repo, 'rev-parse', 'HEAD')
        self.assertEqual(self.request('implement')['status'], 'completed')
        accepted = self.request('audit')
        self.assertEqual(accepted['audited_commit'], runner.git(self.tree, 'rev-parse', 'HEAD'))
        runner.git(self.repo, 'merge', '--no-ff', accepted['audited_commit'], '-m', 'Integrate booking')
        shutil.copytree(self.handoff, self.repo / '.agent-delivery/evidence')
        self.assertEqual(runner.git(self.repo, 'branch', '--list', 'staging', 'production'), '')

        coordinator = Claude('claude-sonnet-5-5')
        result = {'usage': {'coverage': 'complete', 'totals': {'output': 5}}}
        observations = {'observed_role_settings': {'coordinator': [{'model': coordinator.settings['model']}]},
                        'model_id': coordinator.settings['model'], 'approval_requested': False,
                        'interruptions': runner.skill_trace.interruptions(),
                        'workflow_trace': [{'session': None, 'skill': skill, 'at': '2026-12-06T00:59:00Z'}
                                           for skill in ('delivery-loop', 'delivery-backlog')]}
        runner.apply_bridge_observations(self.bridge, coordinator, observations, result, self.repo, deadline)
        self.assertTrue(result['bridge_integration_verified'])
        self.assertEqual(result['usage']['totals']['output'], 15)
        self.assertIsNone(result['usage']['totals']['reasoning'])

        rubric = json.loads((scenario / 'rubric.json').read_text())
        browser = raw / 'candidate-browser'
        browser.mkdir()
        (browser / 'manifest.json').write_text(json.dumps({'commit': runner.git(self.repo, 'rev-parse', 'HEAD')}))
        rows = [dict(width=w, height=h, **dict.fromkeys(rubric['correctness'], True))
                for w, h in rubric['viewports']]
        (browser / 'browser.json').write_text(json.dumps(rows))
        scorer = runner.load_scorer(scenario, flags['scorer'])
        def score():
            return scorer.score(self.repo, seed, observations, rubric, raw, lambda *a: runner.git(self.repo, *a))
        self.assertTrue(all(value is True for value in score().values()))
        self.assertTrue(json.loads((raw/'delivery.json').read_text())['audit_handoff_issues'])
        retained = self.repo / '.agent-delivery/evidence' / (self.slug + '.audit.md')
        retained.write_text('Verdict: Accepted\nDifferent artifact\n')
        self.assertFalse(score()['independent_review'])

    def test_scope_and_order_checks_do_not_launch_a_model(self):
        with self.assertRaisesRegex(ValueError, 'out of order'):
            self.request('audit')
        for tree in (self.repo, self.root / '../other', self.root / 'other', Path(self.tree.name)):
            with self.assertRaises(ValueError):
                self.request('implement', tree)
        self.assertEqual(self.bridge.records, [])

    def test_bridge_refuses_a_role_sent_to_an_unassigned_provider_or_model(self):
        with self.assertRaisesRegex(ValueError, 'assigned to codex'):
            self.bridge.dispatch({'role': 'implement', 'provider': 'claude', 'worktree': str(self.tree),
                                  'slug': self.slug})
        with self.assertRaisesRegex(ValueError, 'assigns implement model'):
            self.request('implement', model='other-model')
        self.assertEqual(self.bridge.records, [])
        self.assertEqual(self.request('implement', model='implement-model')['status'], 'completed')

    def test_audit_that_rewrites_the_candidate_cannot_be_credited(self):
        self.request('implement')
        self.mutate = True
        with self.assertRaisesRegex(ValueError, 'changed the candidate'):
            self.request('audit')
        self.assertFalse(self.bridge.records[-1]['verified'])
        with self.assertRaisesRegex(ValueError, 'out of order'):
            self.request('audit')

    def test_native_audit_verdict_can_supply_missing_but_not_conflicting_commit(self):
        log = self.root / 'audit.jsonl'
        response = '**Verdict:** Accepted (Round 1)  \n**Commit:** `' + 'a' * 40 + '` on `feature/checklist`'
        log.write_text(json.dumps({'event': 'result', 'result': {'response': response}}) + '\n')
        resolved = lambda sha: sha
        self.assertEqual(verified_audit_commit('Verdict: Accepted\n', log, 'antigravity-cli', resolved), 'a' * 40)
        self.assertIsNone(verified_audit_commit('Verdict: Accepted\nCommit: ' + 'b' * 40,
                                               log, 'antigravity-cli', resolved))
        self.assertIsNone(verified_audit_commit('Verdict: Accepted\nCommit: unknown',
                                               log, 'antigravity-cli', resolved))
        self.assertIsNone(verified_audit_commit('Verdict: Remediation needed',
                                               log, 'antigravity-cli', resolved))

    def test_antigravity_completion_reply_credits_only_the_feature_tip(self):
        # The final reply Antigravity gave in benchmark runs 20261208T060633Z-4543b187 and
        # 20261208T060912Z-c53d18da, which the bridge refused although both named the tip.
        self.hosts['audit'].product = 'antigravity-cli'
        self.audit_reply = CAPTURED_ANTIGRAVITY_REPLY
        self.request('implement')
        self.assertEqual(self.request('audit')['status'], 'completed')
        self.assertEqual(self.bridge.records[-1]['audited_commit'], runner.git(self.tree, 'rev-parse', 'HEAD'))

    def test_antigravity_completion_reply_naming_another_commit_still_fails(self):
        self.hosts['audit'].product = 'antigravity-cli'
        self.audit_reply = CAPTURED_ANTIGRAVITY_REPLY
        self.named_commit = runner.git(self.tree, 'rev-parse', 'HEAD')  # the base, not the accepted tip
        self.request('implement')
        with self.assertRaisesRegex(ValueError, 'did not identify the current feature commit'):
            self.request('audit')
        self.assertFalse(self.bridge.records[-1]['verified'])

    def test_captured_reply_commit_must_agree_with_the_audit_record(self):
        log = self.root / 'audit.jsonl'
        tip, other = 'a' * 40, 'b' * 40
        response = CAPTURED_ANTIGRAVITY_REPLY.format(commit=tip, branch='feature/checklist')
        log.write_text(json.dumps({'event': 'result', 'result': {'response': response}}) + '\n')
        resolved = lambda sha: sha
        self.assertEqual(verified_audit_commit(f'Verdict: Accepted\nCommit: {tip}\n', log,
                                               'antigravity-cli', resolved), tip)
        self.assertEqual(verified_audit_commit('Verdict: Accepted\n', log, 'antigravity-cli', resolved), tip)
        self.assertIsNone(verified_audit_commit(f'Verdict: Accepted\nCommit: {other}\n', log,
                                                'antigravity-cli', resolved))

    def test_usage_keeps_unknown_fields_and_partial_windows(self):
        complete = {'usage': {'coverage': 'complete', 'totals': {'input': 10, 'output': 6}}}
        partial = {'usage': {'coverage': 'partial', 'observed_totals': {'input': 4}}}
        merged = combined_usage([complete, complete, complete])
        self.assertEqual(merged['totals']['input'], 30)
        self.assertIsNone(merged['totals']['cache_write'])
        merged = combined_usage([complete, complete, partial])
        self.assertEqual(merged['coverage'], 'partial')
        self.assertIsNone(merged['totals']['input'])
        self.assertEqual(merged['observed_totals']['input'], 24)

    def test_cancelling_a_worker_reaps_its_managed_process(self):
        self.bridge.stop.set()
        report = runner.bounded_stage([sys.executable, '-c', 'import time; time.sleep(10)'],
                                      self.root, time.monotonic() + 9, self.root / 'wait.log',
                                      cancel=self.bridge.stop)
        self.assertEqual(report['status'], 'timed_out')
        self.assertLess(report['elapsed_seconds'], 2)
        self.assertLess(report['exit_code'], 0)
