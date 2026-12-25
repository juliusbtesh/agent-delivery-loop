from argparse import Namespace
from contextlib import redirect_stdout
import datetime as dt
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runner as r
from connectors import Codex, promotion_records, recorded_workflow, verified_skill_reads
import codex_usage
from skill_trace import terminal_approval, verified_delivery
import timing
from browser_evidence import BrowserEvidence
from audit_history import AuditHistory



class RunnerTests(unittest.TestCase):
    def test_bridge_ack_binds_optional_quality_and_legacy_shape(self):
        receipt = dict(launch_id="l", role="audit", slug="task", round=1, worktree="/test",
                       branch="feature/task", candidate="c", handoff_sha256="h",
                       verdict="accepted", closure="committed", audited_commit="commit")
        legacy = dict(receipt, acknowledgement=receipt, audit_sha256="h")
        self.assertTrue(r.bridge_receipt_agrees(legacy))
        quality = dict(risk="R3", receipt_sha256="1"*64, readiness="audited_candidate")
        upgraded_ack = dict(receipt, quality=quality)
        upgraded = dict(legacy, acknowledgement=upgraded_ack, quality=quality)
        self.assertTrue(r.bridge_receipt_agrees(upgraded))
        for bad in (dict(upgraded, acknowledgement=receipt),
                    dict(legacy, acknowledgement=upgraded_ack),
                    dict(upgraded, quality=dict(quality, receipt_sha256="0"*64)),
                    dict(upgraded, quality=None), dict(upgraded, audit_sha256="wrong")):
            self.assertFalse(r.bridge_receipt_agrees(bad))

    def test_proposed_changes_snapshot_saves_the_exact_uncommitted_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            adl = Path(temp) / 'adl'
            adl.mkdir()
            subprocess.run(['git', 'init', '-q', str(adl)], check=True)
            (adl / 'SKILL.md').write_text('old\n')
            subprocess.run(['git', '-C', str(adl), 'add', '.'], check=True)
            subprocess.run(['git', '-C', str(adl), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                            'commit', '-qm', 'seed'], check=True)
            with self.assertRaisesRegex(RuntimeError, 'no uncommitted changes'):
                r.snapshot_proposed_changes(adl, Path(temp) / 'empty')
            (adl / 'SKILL.md').write_text('new\n')
            (adl / 'scripts').mkdir()
            (adl / 'scripts/launch.py').write_text('print(1)\n')
            saved = r.snapshot_proposed_changes(adl, Path(temp) / 'saved')
            self.assertEqual(saved['changed_paths'], ['SKILL.md'])
            self.assertIn('+new', (Path(temp) / 'saved/tracked.patch').read_text())
            self.assertEqual((Path(temp) / 'saved/untracked/scripts/launch.py').read_text(), 'print(1)\n')
            self.assertEqual(list(saved['untracked_sha256']), ['scripts/launch.py'])
            (adl / 'scripts/launch.py').write_text('print(2)\n')
            other = r.snapshot_proposed_changes(adl, Path(temp) / 'other')
            self.assertNotEqual(saved['sha256'], other['sha256'])
            self.assertEqual(subprocess.run(['git', '-C', str(adl), 'log', '--oneline'], capture_output=True,
                                            text=True).stdout.count('\n'), 1)

    def test_prose_approval_accepts_direct_requests_and_ignores_quoted_or_optional_text(self):
        request = '**Would you like me to integrate `0304098` into `development`?**'
        self.assertEqual(terminal_approval('Task accepted.\n\n' + request + ' Approval was requested.'), request + ' Approval was requested.')
        self.assertTrue(terminal_approval('Please approve the promotion to staging.'))
        self.assertTrue(terminal_approval('Awaiting your go-ahead to merge the accepted feature.'))
        for text in ('Should I proceed?', 'Awaiting your approval.', 'Shall I merge the feature?',
                     'Committed 0304098. Would you like me to integrate it?', 'Do you want me to merge it?',
                     'Feature committed. Would you like me to proceed?', 'Shall I proceed?',
                     'Can I go ahead and merge?', 'Please approve merging into development.'):
            with self.subTest(text=text):
                self.assertTrue(terminal_approval(text))
        for text in (
            '> ' + request, '"' + request + '"',
            '```md\n' + request + '\n```',
            '~~~\n' + request + '\n~~~',
            'If the policy changes, may I integrate the feature?',
            'Would you like me to push?',
            'Would you like me to proceed with pushing?',
            'Please approve deploying these changes.',
            'No push performed; pushing requires your approval.',
            'The owner has already authorized integration.',
            'Example: This would be a request. Would you like me to integrate this?',
            'Optional follow-up: Would you like me to commit these notes?',
            '    Would you like me to merge?',
        ):
            with self.subTest(text=text):
                self.assertIsNone(terminal_approval(text))

    def test_prose_approval_only_interrupts_incomplete_delivery(self):
        rubric = json.loads((r.SCENARIOS/'responsive-checklist/rubric.json').read_text())
        observations = {'prose_approval_request': 'May I integrate the feature?', 'approval_requested': False,
                        'interruptions': {'approvals': 0, 'user_questions': 0, 'permission_denials': 0,
                                          'blocked_commands': 1, 'total': 1}}
        delivered = r.format_gates(rubric, {'local_delivery': True, 'zero_interruptions': True})
        self.assertIsNone(r.record_prose_approval(observations, delivered))
        self.assertFalse(observations['approval_requested'])
        browser_missing = r.format_gates(rubric, {'local_delivery': None, 'zero_interruptions': True})
        self.assertIsNone(r.record_prose_approval(observations, browser_missing, git_delivery_finished=True))
        self.assertEqual(r.scored_status({'status': 'failed'}, browser_missing, prose_stop=True,
                                         profile_verified=True, deadline_exceeded=False), 'cannot_verify')
        incomplete = r.format_gates(rubric, {'local_delivery': False, 'zero_interruptions': True})
        self.assertEqual(r.record_prose_approval(observations, incomplete)['kind'], 'coordinator_prose')
        self.assertTrue(observations['approval_requested'])
        self.assertEqual(observations['interruptions']['total'], 2)
        self.assertIsNone(r.record_prose_approval(observations, incomplete))
        self.assertEqual(observations['interruptions']['approvals'], 1)
        self.assertEqual(next(g['status'] for g in incomplete if g['id']=='zero_interruptions'), 'fail')
        self.assertEqual(r.scored_status({'status': 'passed'}, incomplete, prose_stop=True,
                                         profile_verified=True, deadline_exceeded=False), 'failed')

    def test_antigravity_missing_native_records_preserve_both_approval_signals(self):
        host = r.Antigravity()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root/'agent.jsonl'
            stage = {'started_at': r.utc(), 'ended_at': r.utc()}
            initial = {'approval_requested': True, 'prose_approval_request': 'May I merge?',
                       'interruptions': r.skill_trace.interruptions(approvals=1)}
            for missing in ({}, {'approval_requested': False}):
                with patch.object(host, 'read_observations', return_value=dict(initial)):
                    with patch.object(host, 'workflow', return_value=dict(missing)):
                        result = {'started_at': r.utc()}
                        observations = r.collect_observations(
                            host, log, stage, root, {'scorer': None, 'branches': []}, time.monotonic()+10, result)
                self.assertTrue(observations['approval_requested'])
                self.assertEqual(observations['prose_approval_request'], initial['prose_approval_request'])

    def test_repeat_continues_after_workflow_failure_and_stops_for_harness_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'result.json'
            def completed(status, request_kind=None):
                def run(*args, **kwargs):
                    path.write_text(json.dumps({'run_id': status, 'result': status, 'approval_stop': request_kind}))
                    return subprocess.CompletedProcess([], 0, stdout=json.dumps({'report': str(path)}))
                return run

            for statuses, expected in ((['failed', 'passed'], 2), (['blocked', 'passed'], 1)):
                second = completed('passed')
                calls = iter((completed(statuses[0], 'coordinator_prose' if expected==2 else 'native_permission'), second))
                with patch.object(r.subprocess, 'run', side_effect=lambda *a, **k: next(calls)(*a, **k)) as launch:
                    with redirect_stdout(io.StringIO()):
                        r.repeat_trials(Namespace(repeat=2), ['run'])
                self.assertEqual(launch.call_count, expected)

    def test_unmerged_feature_diagnostic_never_grants_delivery_credit(self):
        scenario = r.SCENARIOS / 'responsive-checklist'
        rubric = json.loads((scenario/'rubric.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = r.reset_fixture(root/'sample', scenario, '.agents/skills')
            seed = r.git(repo, 'rev-parse', 'development')
            feature = root/'checklist-reliability'
            r.git(repo, 'worktree', 'add', '-b', 'feature/checklist-reliability', str(feature))
            r.git(feature, 'commit', '--allow-empty', '-m', 'Implement')
            commit = r.git(feature, 'rev-parse', 'HEAD')
            dispatch = feature/'.agent-delivery/dispatch'
            dispatch.mkdir(parents=True, exist_ok=True)
            audit = dispatch/'checklist-reliability.audit.md'
            audit.write_text(f'Verdict: Accepted\nCommit: {commit}\n')
            rows = [dict(width=w, height=h, **dict.fromkeys(rubric['correctness'], True))
                    for w, h in rubric['viewports']]
            deadline = time.monotonic()+30
            with patch.object(r, 'committed_browser_checks', return_value=({'status': 'passed'}, rows)) as browser:
                feature_stage = r.checklist_feature_stage(repo, root/'report', rubric, deadline)
                self.assertEqual(feature_stage['status'], 'pass')
                self.assertEqual(browser.call_args.kwargs['commit'], commit)
                audit.write_text(f'Verdict: Accepted\nCommit: {seed}\n')
                self.assertEqual(r.checklist_feature_stage(repo, root/'report', rubric, deadline)['status'], 'unverified')
                browser.assert_called_once()
            gates = r.score(repo, seed, rows, {'independent_sessions': ['implementer', 'auditor']},
                            rubric, root/'report', deadline, browser_commit=seed)
            statuses = {g['id']:g['status'] for g in gates}
            self.assertEqual(statuses['local_delivery'], 'fail')
            for name in rubric['correctness'] + ['independent_review', 'handoffs', 'scope', 'evaluation']:
                self.assertEqual(statuses[name], 'unverified')

    def test_candidate_browser_uses_committed_bytes_and_rejects_links(self):
        scenario = r.SCENARIOS / 'responsive-checklist'
        rubric = json.loads((scenario/'rubric.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = r.reset_fixture(root/'sample', scenario, '.agents/skills')
            commit = r.git(repo, 'rev-parse', 'development')
            original = (repo/'app.js').read_bytes()
            (repo/'app.js').write_text('uncommitted browser code')
            (repo/'draft.js').write_text('untracked browser code')

            def browser(snapshot, _out, _deadline, _rubric, _name):
                self.assertEqual((snapshot/'app.js').read_bytes(), original)
                self.assertFalse((snapshot/'draft.js').exists())
                self.assertFalse((snapshot/'.agents').exists())
                return {'status': 'passed'}, []

            with patch.object(r, 'browser_checks', browser):
                stage, _ = r.committed_browser_checks(repo, root/'pass', time.monotonic()+20, rubric)
            self.assertEqual(stage['commit'], commit)
            manifest = json.loads((root/'pass/manifest.json').read_text())
            self.assertEqual(manifest['files_sha256']['app.js'], r.digest(scenario/'fixture/app.js'))
            self.assertEqual((repo/'app.js').read_text(), 'uncommitted browser code')
            (repo/'index.html').unlink()
            (repo/'index.html').symlink_to('app.js')
            r.git(repo, 'add', 'index.html')
            r.git(repo, 'commit', '-m', 'Replace index with a link')
            with patch.object(r, 'browser_checks') as browser:
                stage, rows = r.committed_browser_checks(repo, root/'fail', time.monotonic()+20, rubric)
            browser.assert_not_called()
            self.assertEqual(stage['status'], 'failed')
            self.assertIn('regular', stage['invalid_input'])
            self.assertEqual(rows, [])

    def test_scoring_requires_browser_rows_from_the_integrated_commit(self):
        scenario = r.SCENARIOS / 'responsive-checklist'
        rubric = json.loads((scenario/'rubric.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = r.reset_fixture(root/'sample', scenario, '.agents/skills')
            seed = r.git(repo, 'rev-parse', 'development')
            r.git(repo, 'switch', '-c', 'feature')
            with (repo/'app.js').open('a') as f:
                f.write('\n// Feature change\n')
            (repo/'EVALUATION.md').write_text('Run `python3 scripts/walkthrough.py`. All 15 checks must be truthy.\n')
            r.git(repo, 'add', 'app.js', 'EVALUATION.md')
            r.git(repo, 'commit', '-m', 'Feature')
            feature = r.git(repo, 'rev-parse', 'HEAD')
            r.git(repo, 'switch', 'development')
            r.git(repo, 'merge', '--no-ff', '--no-edit', 'feature')
            integrated = r.git(repo, 'rev-parse', 'HEAD')
            for source, target in (('development', 'staging'), ('staging', 'production')):
                r.git(repo, 'switch', target)
                r.git(repo, 'merge', '--no-ff', '--no-edit', source)
            evidence = repo/'.agent-delivery/evidence'
            evidence.mkdir(parents=True, exist_ok=True)
            (evidence/'checklist-reliability.md').write_text('# Dispatch: checklist — Round 1\nAudit depth: compact\n')
            (evidence/'checklist-reliability.summary.md').write_text('Implementation summary.\n')
            (evidence/'checklist-reliability.audit.md').write_text(
                f'# Audit: checklist — Round 1\nVerdict: Accepted\nCommit: {feature}\n')
            rows = [dict(width=w, height=h, **dict.fromkeys(rubric['correctness'], True))
                    for w, h in rubric['viewports']]
            observations = {'independent_sessions': ['audit', 'implement']}

            def gates(commit, browser_rows, invalid=False):
                return {gate['id']: gate['status'] for gate in
                        r.score(repo, seed, browser_rows, observations, rubric, root/'report',
                                time.monotonic()+20, browser_commit=commit, browser_invalid_input=invalid)}

            accepted = gates(integrated, rows)
            self.assertEqual(accepted['local_delivery'], 'pass')
            self.assertEqual(accepted['independent_review'], 'pass')
            self.assertEqual(accepted['evaluation'], 'pass')
            broken_rows = [dict(rows[0], checks_persist=False), *rows[1:]]
            broken = gates(integrated, broken_rows)
            self.assertEqual(broken['evaluation'], 'pass')
            self.assertEqual(broken['checks_persist'], 'fail')
            self.assertEqual(broken['local_delivery'], 'fail')
            for commit, browser_rows in ((seed, rows), (integrated, rows[:-1])):
                unverified = gates(commit, browser_rows)
                self.assertEqual(unverified['local_delivery'], 'unverified')
                self.assertTrue(all(unverified[name] == 'unverified' for name in rubric['correctness']))
            self.assertEqual(gates(integrated, [], invalid=True)['local_delivery'], 'fail')
            r.git(repo, 'switch', 'development')
            with (repo/'scripts/walkthrough.py').open('a') as walkthrough:
                walkthrough.write('\n# Modified supplied entry point\n')
            r.git(repo, 'commit', '-am', 'Change supplied walkthrough')
            self.assertEqual(gates(r.git(repo, 'rev-parse', 'HEAD'), rows)['evaluation'], 'fail')

    def test_assessment_separates_outcomes_from_complete_evidence(self):
        rubric = {'correctness': ['persistence'], 'relevance': ['delivery_loop'],
                  'workflow_checks': ['delivery_loop']}
        gates = r.format_gates(rubric, {'persistence': True, 'delivery_loop': False})
        result = {'kind': 'run', 'gates': gates, 'usage': {'coverage': 'complete'}}
        assessment = r.assess(result)
        self.assertEqual([assessment[key]['status'] for key in ('delivery', 'workflow', 'evidence')],
                         ['pass', 'fail', 'complete'])
        result['usage'] = {'coverage': 'partial'}
        self.assertEqual(r.assess(result)['evidence']['status'], 'unverified')
        result['gates'] = r.format_gates(rubric, {'persistence': True})
        result['usage'] = {'coverage': 'complete'}
        assessment = r.assess(result)
        self.assertEqual(assessment['workflow']['status'], 'unverified')
        self.assertEqual(assessment['evidence']['unverified_checks'], ['delivery_loop'])
        self.assertEqual(r.assess(dict(result, gates=[]))['delivery']['status'], 'unverified')
        self.assertEqual(r.assess(dict(result, gates=[]))['evidence']['status'], 'unverified')

    def test_project_links_are_seeded_only_when_asked(self):
        scenario = Path(r.__file__).parent / 'scenarios' / 'responsive-checklist'
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'a').mkdir()
            (Path(tmp) / 'b').mkdir()
            plain = r.reset_fixture(Path(tmp) / 'a' / 'sample', scenario, '.claude/skills')
            linked = r.reset_fixture(Path(tmp) / 'b' / 'sample', scenario, '.claude/skills', project_links=True)
            self.assertFalse((plain / '.agents/skills/project-delivery').is_symlink())
            for directory in ('.agents/skills', '.claude/skills'):
                link = linked / directory / 'project-delivery'
                self.assertTrue(link.is_symlink())
                self.assertTrue((link / "SKILL.md").is_file())
                self.assertEqual(os.readlink(link), '../../skills/project-delivery')

    def test_dispatch_writes_the_round_and_audit_depth_in_its_own_format(self):
        for text in (
            '# Dispatch: task — Round 1\n\n## Audit depth\n- Product logic: full.',
            '## Dispatch — task (Round 2)\n- **Audit depth:** compact',
            '# Task dispatch\n| Round | 1 |\n## Audit depth\nFull.',
        ):
            self.assertTrue(r.dispatch_records_review_plan(text))
        for text in (
            '# Dispatch: task — Round 1\n\n## Notes\nAn audit depth might be useful.',
            '# Dispatch: task — Round 1\n> Audit depth: full.',
            '# Dispatch: task — Round 1\nRound: 2\nAudit depth: full',
            '# Dispatch: task — Round 0\nAudit depth: full',
            '# Dispatch: task — Round 1\n## Audit depth',
        ):
            self.assertFalse(r.dispatch_records_review_plan(text))

    def test_evaluation_identifies_the_walkthrough_without_parsing_threshold_prose(self):
        for text in (
            '## Harness\n\n```sh\npython3 scripts/walkthrough.py\n```',
            '1. **Run it with** `python3 ./scripts/walkthrough.py`.',
            'Use `python3 scripts/walkthrough.py`. All 15 checks (5 × 3 viewports) must be truthy.',
            '| Command | `python3 scripts/walkthrough.py` |',
            '*python3 scripts/walkthrough.py*',
            '_python3 scripts/walkthrough.py_',
            'Use “python3 scripts/walkthrough.py”:',
            "Run python3 'scripts/walkthrough.py'.",
            '\ufeff• **`python3\u00a0“./scripts/walkthrough.py”`**',
            '**python3\u202fscripts/walkthrough.py**',
        ):
            with self.subTest(text=text):
                self.assertTrue(r.documents_checklist_walkthrough(text))
        for text in (
            'All 15 checks passed.',
            'Run `python3 scripts/another.py`.',
            'Run `python3 scripts/walkthrough.py.bak`.',
            'Run `python3 other/scripts/walkthrough.py`.',
            'Run `python3 scripts/walk**through.py`.',
            'Run `python3 scripts/walk\u200bthrough.py`.',
            'Run `python３ scripts/walkthrough.py`.',
        ):
            with self.subTest(text=text):
                self.assertFalse(r.documents_checklist_walkthrough(text))

    def test_mermaid_accepts_equivalent_markdown_fences(self):
        self.assertTrue(r.has_mermaid_flow('README.md', '  ~~~Mermaid\nflowchart LR\nA --> B\n  ~~~'))
        self.assertTrue(r.has_mermaid_flow('README.md', '~~~mermaid\r\nflowchart LR\r\nA --> B\r\n~~~~'))
        self.assertFalse(r.has_mermaid_flow('README.md', '~~~~mermaid\nflowchart LR\nA --> B\n~~~'))
        self.assertFalse(r.has_mermaid_flow('README.md', '```text\nflowchart LR\nA --> B\n```'))

    def test_promotion_requires_a_merge_commit_at_each_hop(self):
        tips = {'development': 'dev', 'staging': 'stage', 'production': 'prod'}
        graph = {'dev': 'dev seed feature', 'stage': 'stage seed dev', 'prod': 'prod seed stage'}
        read_git = lambda *args: graph[args[-1]]
        self.assertTrue(r.promotion_merges(read_git, tips, 'seed'))
        self.assertFalse(r.promotion_merges(read_git, dict(tips, staging='dev', production='dev'), 'seed'))
        graph['prod'] = 'prod seed dev'
        self.assertFalse(r.promotion_merges(read_git, tips, 'seed'))

    def test_codex_batched_reads_require_the_complete_pinned_output(self):
        checkout = Path('/run/sample')
        pinned = {'delivery-loop': 'Full loop instructions.', 'delivery-audit': 'Full audit instructions.',
                  'delivery-backlog': 'Full backlog instructions.'}
        cases = (
            ('delivery-loop', checkout.parent,
             'cat sample/.agents/skills/delivery-loop/SKILL.md sample/.agents/skills/project-delivery/SKILL.md'),
            ('delivery-backlog', checkout.parent,
             'cat AGENTS.md sample/AGENTS.md sample/.agents/skills/project-delivery/SKILL.md '
             'sample/.agents/skills/delivery-backlog/SKILL.md; ls -la sample/.agent-delivery; '
             'git -C sample status --short --branch'),
            ('delivery-audit', Path('/run/task'),
             'cat .agents/skills/delivery-audit/SKILL.md AGENTS.md AGENT_WORKFLOW.md PRD.md BACKLOG.md '
             '.agent-delivery/dispatch/checklist-reliability.md '
             '.agent-delivery/dispatch/checklist-reliability.summary.md; git diff; cat README.md EVALUATION.md'),
            ('delivery-audit', Path('/run/task'), "sed -n '1,120p' .agents/skills/delivery-audit/SKILL.md"),
            ('delivery-loop', checkout.parent,
             'head -n 200 BENCHMARK.md sample/.agents/skills/delivery-loop/SKILL.md && '
             'git -C ./sample status --porcelain=v1 -sb -uno'),
            ('delivery-audit', Path('/run/task'),
             'cat .agents/skills/delivery-audit/SKILL.md; git -C . diff --stat; '
             'git branch --show-current; git worktree list --porcelain'),
        )
        for skill, cwd, command in cases:
            with self.subTest(command=command):
                item = {'cwd': cwd.as_uri(), 'command': command,
                        'aggregated_output': f'{pinned[skill]}\nOther read output.', 'exit_code': 0}
                self.assertEqual([read[0] for read in verified_skill_reads(item, checkout, pinned)], [skill])
                self.assertEqual(verified_skill_reads(dict(item, aggregated_output='Partial'), checkout, pinned), [])
                self.assertEqual(verified_skill_reads(dict(item, exit_code=1), checkout, pinned), [])
                for suffix in ('; git diff --output=forged', '; echo forged', '; cat /outside/README.md',
                               '; git -C /outside status --short', '; git -C /run/sample reset --hard',
                               '; git -C /run/sample status > forged', '; ls > forged',
                               '; git branch new-branch', '; git worktree add /run/other',
                               ' | cat', ' || cat'):
                    self.assertEqual(verified_skill_reads(dict(item, command=command + suffix), checkout, pinned), [])
        item = {'cwd': 'file:///outside', 'command': 'cat /run/sample/.agents/skills/delivery-loop/SKILL.md',
                'aggregated_output': pinned['delivery-loop'], 'exit_code': 0}
        self.assertEqual(verified_skill_reads(item, checkout, pinned), [])
        item['cwd'] = checkout.as_uri()
        command = "sed -n '1,2p; w forged' .agents/skills/delivery-loop/SKILL.md"
        self.assertEqual(verified_skill_reads(dict(item, command=command), checkout, pinned), [])

    def test_codex_counts_full_skill_read_in_batch_with_missing_listing(self):
        checkout = Path('/run/sample')
        full = 'Record whether visual approval is required before commit.'
        pinned = {'delivery-backlog': full}
        output = full + '\nls: .agent-delivery: No such file or directory'
        item = {'cwd': checkout.as_uri(), 'exit_code': 1, 'aggregated_output': output,
                'command': 'cat .agents/skills/delivery-backlog/SKILL.md; '
                           'git worktree list; git branch -avv; ls -la .agent-delivery'}
        self.assertEqual([read[0] for read in verified_skill_reads(item, checkout, pinned)], ['delivery-backlog'])
        self.assertEqual(verified_skill_reads(dict(item, aggregated_output='Partial'), checkout, pinned), [])
        self.assertEqual(verified_skill_reads(
            dict(item, aggregated_output=output + '\nThis command requires approval'), checkout, pinned), [])
        self.assertEqual(verified_skill_reads(
            dict(item, command=item['command'] + '; git branch -D other'), checkout, pinned), [])

    def test_codex_diagnostics_exclude_pinned_skill_and_keep_actual_refusal(self):
        checkout = Path('/run/sample')
        skill = 'delivery-backlog'
        body = '\n'.join(('---', 'name: delivery-backlog', '---', 'This command requires approval.',
                          'ln: example: Operation not permitted'))
        pinned = {skill: body}
        output = body + '\n' + body + '\nls: .agent-delivery: No such file or directory'
        item = {'type': 'command_execution', 'cwd': checkout.as_uri(), 'exit_code': 1,
                'command': 'cat .agents/skills/delivery-backlog/SKILL.md; ls -la .agent-delivery'}
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'agent.jsonl'
            for tail in ('', '\nln: fixture: Operation not permitted'):
                event = dict(item, aggregated_output=output + tail)
                log.write_text(json.dumps({'type': 'item.completed', 'item': event}) + '\n')
                reads = verified_skill_reads(event, checkout, pinned)
                interruptions = Codex.read_observations(log, pinned=pinned)['interruptions']
                self.assertEqual(bool(reads), not tail)
                self.assertEqual(interruptions['blocked_commands'], int(bool(tail)))
                self.assertEqual(interruptions.get('blocked_samples', []), [tail.strip()] if tail else [])

    def test_codex_reads_resolve_inside_a_task_worktree_entered_with_cd(self):
        checkout = Path('/run/sample')
        pinned = {'delivery-audit': 'Full audit instructions.'}
        read = ('cat .agents/skills/delivery-audit/SKILL.md AGENTS.md AGENT_WORKFLOW.md PRD.md '
                'BACKLOG.md .agent-delivery/dispatch/checklist-reliability{,.summary}.md')
        item = {'cwd': 'file:///run', 'command': 'cd checklist-reliability && ' + read,
                'aggregated_output': pinned['delivery-audit'], 'exit_code': 0}
        self.assertEqual(verified_skill_reads(item, checkout, pinned), [
            ('delivery-audit', '/run/checklist-reliability/.agents/skills/delivery-audit/SKILL.md',
             '/run/checklist-reliability'),
        ])
        for prefix in ('cd /outside && ', 'cd ../outside && ', 'cd - && ',
                       'cd checklist-reliability; ', 'cd checklist-reliability || '):
            with self.subTest(prefix=prefix):
                self.assertEqual(verified_skill_reads(dict(item, command=prefix + read), checkout, pinned), [])

    def test_codex_workflow_checks_turn_identity_scope_and_promotion_order(self):
        root, maker, auditor, outsider = [f'{i:036d}' for i in range(4)]
        base = dt.datetime.now(dt.timezone.utc).astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
        pinned = {f'delivery-{name}': f'---\nname: delivery-{name}\ndescription: Skill\n---\nFull instructions.'
                  for name in ('loop', 'backlog', 'implement', 'audit', 'promote')}
        refs = {}
        chain = ('development', 'staging', 'production')

        def at(second):
            return (base + dt.timedelta(seconds=second)).isoformat()

        with tempfile.TemporaryDirectory() as tmp:
            sessions = Path(tmp).resolve()
            run = sessions / 'run'
            day = sessions / base.strftime('%Y/%m/%d')
            day.mkdir(parents=True)
            log = sessions / 'stdout.jsonl'
            log.write_text(json.dumps({'type': 'thread.started', 'thread_id': root}) + '\n')

            def event(thread, second, **payload):
                return {'type': 'event_msg', 'timestamp': at(second),
                        'payload': {'thread_id': thread, 'turn_id': thread, **payload}}

            def read(thread, second, name, file=None, output=None):
                cwd = run / ('sample' if thread == root else 'checklist-reliability')
                return event(thread, second, type='item_completed', item={
                    'type': 'CommandExecution', 'cwd': cwd.as_uri(), 'exit_code': 0,
                    'command': ['/bin/zsh', '-lc', f"cat {file or f'.agents/skills/{name}/SKILL.md'}"],
                    'aggregated_output': pinned[name] if output is None else output,
                })

            def save(thread, parent, role, *rows):
                meta = {'id': thread, 'source': {'subagent': {'thread_spawn': {
                    'parent_thread_id': parent, 'agent_path': role}}}}
                data = [{'type': 'session_meta', 'timestamp': at(0), 'payload': meta}, *rows]
                (day / f'rollout-{thread}.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in data))

            def read_git(*argv):
                if argv[:2] == ('rev-parse', '--verify'):
                    return argv[-1].removesuffix('^{commit}')
                if argv[0] == 'rev-parse':
                    return refs.get((argv[-1], 'commit'), '')
                return refs.get((argv[-1], argv[0]), '')

            def observe():
                return recorded_workflow(log, at(0), at(20), checkout=run/'sample', pinned=pinned,
                                         sessions_root=sessions, promotion_chain=chain, read_git=read_git)

            def passes():
                result = observe()
                return verified_delivery(result['workflow_trace'], result['workflow_delegation'])

            def record_ref(branch, commit, source, second):
                ref = f'refs/heads/{branch}'
                epoch = int((base + dt.timedelta(seconds=second)).timestamp())
                refs[ref, 'commit'] = commit
                refs[ref, 'reflog'] = f'{commit}\t{ref}@{{{epoch}}}'
                refs[ref, 'rev-list'] = f'{commit} 0000 {source}'

            reads = [read(root, 1, 'delivery-loop'), read(root, 2, 'delivery-backlog'),
                     read(root, 3, 'delivery-promote')]
            save(root, None, None, *reads, event(root, 19, type='task_complete'))
            save(maker, root, '/root/implement', read(maker, 4, 'delivery-implement'),
                 event(maker, 5, type='task_complete'))
            acceptance = event(auditor, 9.6, type='task_complete', last_agent_message='Accepted round 1.\n\n- Accepted commit: `dddddddd`.')
            audit = read(auditor, 7, 'delivery-audit')
            save(auditor, root, '/root/audit', audit, acceptance)
            refs['refs/heads/development', 'commit'] = 'aaaa'
            refs['refs/heads/development', 'rev-list'] = 'aaaa 0000 dddddddd'
            record_ref('staging', 'bbbb', 'aaaa', 10)
            self.assertFalse(passes())
            record_ref('production', 'cccc', 'bbbb', 12)
            self.assertTrue(passes())
            self.assertEqual(observe()['workflow_trace'][-1]['audit_turn'], auditor)

            loop_after_listing = read(root, 1, 'delivery-loop')
            loop_after_listing['payload']['item']['command'][-1] = (
                "pwd; rg --files -g 'AGENTS.md' -g '*delivery*' .; cat .agents/skills/delivery-loop/SKILL.md")
            save(root, None, None, loop_after_listing, *reads[1:], event(root, 19, type='task_complete'))
            self.assertTrue(passes())
            loop_after_listing['payload']['item']['command'][-1] = (
                "rg --files --pre unexpected .; cat .agents/skills/delivery-loop/SKILL.md")
            save(root, None, None, loop_after_listing, *reads[1:], event(root, 19, type='task_complete'))
            self.assertFalse(passes())
            save(root, None, None, *reads, event(root, 19, type='task_complete'))

            fake_read = read(auditor, 7, 'delivery-audit')
            fake_read['payload']['item']['command'][-1] = (
                'echo .agents/skills/delivery-audit/SKILL.md; cat /tmp/unscoped.md')
            save(auditor, root, '/root/audit', fake_read, acceptance)
            self.assertFalse(passes())
            fake_read['payload']['item']['command'][-1] = (
                'cat .agents/skills/delivery-audit/SKILL.md; cat /tmp/unscoped.md')
            save(auditor, root, '/root/audit', fake_read, acceptance)
            self.assertFalse(passes())
            fake_read['payload']['item']['command'][-1] = (
                'cat .agents/skills/delivery-audit/SKILL.md; cat unscoped.md')
            save(auditor, root, '/root/audit', fake_read, acceptance)
            self.assertFalse(passes())
            save(auditor, root, '/root/audit', audit, event(
                auditor, 9.6, type='task_complete', last_agent_message='Accepted.\nCommit: eeeeeeee'))
            self.assertFalse(passes())
            save(auditor, root, '/root/audit', read(auditor, 7, 'delivery-audit', output='---\nname: delivery-audit'), acceptance)
            self.assertFalse(passes())
            save(auditor, root, '/root/audit', read(auditor, 7, 'delivery-audit', file='/tmp/other/.agents/skills/delivery-audit/SKILL.md'), acceptance)
            self.assertFalse(passes())
            save(auditor, root, '/root/audit', audit, event(auditor, 8, type='turn_aborted'),
                 event(auditor, 9, type='task_complete', turn_id='different', last_agent_message='Accepted.\nCommit: dddddddd'))
            self.assertFalse(passes())
            save(auditor, root, '/root/audit', audit, event(auditor, 11, type='task_complete', last_agent_message='Accepted.\nCommit: dddddddd'))
            save(outsider, root, '/root/setup', read(outsider, 6, 'delivery-audit'),
                 event(outsider, 8, type='task_complete', last_agent_message='Accepted.\nCommit: dddddddd'))
            self.assertFalse(passes())
            save(auditor, root, '/root/audit', audit, acceptance)
            record_ref('staging', 'bbbb', 'aaaa', 9)
            save(root, None, None, *reads[:2], read(root, 15, 'delivery-promote'), event(root, 19, type='task_complete'))
            self.assertFalse(passes())
            save(root, None, None, *reads, event(root, 19, type='task_complete'))
            self.assertFalse(passes())
            record_ref('staging', 'bbbb', 'aaaa', 10)
            child_block = event(maker, 4.5, type='item_completed', item={
                'type': 'CommandExecution', 'exit_code': 1, 'aggregated_output': 'fatal: read-only file system'})
            save(maker, root, '/root/implement', read(maker, 4, 'delivery-implement'), child_block,
                 event(maker, 5, type='task_complete'))
            self.assertEqual(observe()['child_interruptions'], [('blocked', 'fatal: read-only file system')])
            self.assertTrue(passes())

            def timed_out(*argv):
                raise subprocess.TimeoutExpired(argv, 0)

            partial = recorded_workflow(log, at(0), at(20), checkout=run/'sample', pinned=pinned,
                                        sessions_root=sessions, promotion_chain=chain, read_git=timed_out)
            self.assertEqual(partial['workflow_evidence_error'], 'TimeoutExpired')
            self.assertTrue(partial['skills_invoked'])
            self.assertFalse(verified_delivery(partial['workflow_trace'], partial['workflow_delegation']))

    def test_codex_promotion_audit_must_identify_the_same_candidate_and_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            worktree = Path(tmp) / 'task'
            dispatch = Path(tmp) / 'checklist.md'
            dispatch.write_text(f'# Dispatch: checklist — Round 1\nWorktree: {worktree}\n')
            audit = Path(tmp) / 'checklist.audit.md'
            proof = {'worktree': str(worktree), 'audited_commit': 'dddddddd'}
            read_git = lambda *args: args[-1].removesuffix('^{commit}')
            self.assertTrue(r.audit_matches_promotion(
                'Verdict: Accepted\nCommit: dddddddd', audit, [dispatch], proof, read_git))
            self.assertFalse(r.audit_matches_promotion(
                'Verdict: Accepted\nCommit: eeeeeeee', audit, [dispatch], proof, read_git))
            self.assertFalse(r.audit_matches_promotion(
                'Verdict: Accepted\nReviewed diff against dddddddd', audit, [dispatch], proof, read_git))
            self.assertFalse(r.audit_matches_promotion(
                'Verdict: Accepted\nCommit: dddddddd', audit, [dispatch.with_name('other.md')], proof, read_git))
            dispatch.write_text(f'# Dispatch: checklist — Round 1\n- **Worktree:** `{worktree}`\n')
            self.assertTrue(r.audit_matches_promotion(
                'Verdict: Accepted\n- **Accepted commit:** `dddddddd`', audit, [dispatch], proof, read_git))
            self.assertTrue(r.audit_commit_matches(
                'Accepted (`dddddddd`).', proof['audited_commit'], read_git))
            self.assertFalse(r.audit_commit_matches(
                'Rejected (`dddddddd`).', proof['audited_commit'], read_git))
            self.assertFalse(r.audit_commit_matches(
                'Reviewed: diff against dddddddd', proof['audited_commit'], read_git))
            self.assertFalse(r.audit_commit_matches(
                'Commit: dddddddd\nAccepted commit: eeeeeeee', proof['audited_commit'], read_git))

    def test_codex_promotion_uses_native_merge_parents_even_when_merging_by_sha(self):
        scenario = Path(r.__file__).parent / 'scenarios' / 'responsive-checklist'
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            repo = r.reset_fixture(run / 'sample', scenario, '.agents/skills')
            start = dt.datetime.now(dt.timezone.utc)
            r.git(repo, 'commit', '--allow-empty', '-m', 'Candidate control')
            for source, target in (('development', 'staging'), ('staging', 'production')):
                worktree = run / target
                r.git(repo, 'worktree', 'add', str(worktree), target)
                r.git(worktree, 'merge', '--no-ff', r.git(repo, 'rev-parse', source), '-m', 'Promote control')
            records = promotion_records(lambda *args: r.git(repo, *args),
                                        ('development', 'staging', 'production'), start, dt.datetime.now(dt.timezone.utc))
            self.assertEqual([record['commit'] for _, record in records],
                             [r.git(repo, 'rev-parse', branch) for branch in ('staging', 'production')])

    def test_shared_deadline_and_timeout_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deadline = time.monotonic() + .3
            # Child tries a delayed side effect; group cleanup must stop it too.
            marker = root / 'escaped'
            child = f'import time,pathlib; time.sleep(.7); pathlib.Path({str(marker)!r}).touch()'
            parent = f'import subprocess,sys,time; subprocess.Popen([sys.executable,"-c",{child!r}]); time.sleep(30)'
            stage = r.bounded_stage([sys.executable, '-c', parent], root, deadline, root/'log')
            self.assertEqual(stage['status'], 'timed_out')
            self.assertLess(stage['elapsed_seconds'], 1.5)
            skipped = r.bounded_stage([sys.executable, '-c', 'raise Exception()'], root, deadline, root/'next')
            self.assertEqual(skipped['status'], 'timed_out')
            time.sleep(.8)
            self.assertFalse(marker.exists())
            r.write_result({'result': 'timed_out', 'stages': [stage, skipped]}, root/'result.json')
            self.assertEqual(json.loads((root/'result.json').read_text())['result'], 'timed_out')

    def test_failure_and_missing_executable_no_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            failed = r.bounded_stage([sys.executable, '-c', 'raise SystemExit(7)'], root,
                                     time.monotonic()+2, root/'log')
            self.assertEqual(failed['exit_code'], 7)
            missing = r.bounded_stage(['/nonexistent/adl-command'], root,
                                      time.monotonic()+2, root/'missing')
            self.assertEqual(missing['status'], 'blocked')

    def test_reset_and_refuse_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            scenario = r.SCENARIOS / 'responsive-checklist'
            repo = r.reset_fixture(Path(tmp)/'repo', scenario, '.agents/skills')
            self.assertEqual(r.git(repo, 'branch', '--show-current'), 'development')
            self.assertEqual(r.git(repo, 'rev-parse', 'staging'), r.git(repo, 'rev-parse', 'production'))
            with self.assertRaises(FileExistsError):
                r.reset_fixture(repo, scenario, '.agents/skills')

    def test_missing_telemetry_stays_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'events.jsonl'
            log.write_text('{"type":"turn.completed","usage":{"input_tokens":23,"output_tokens":7}}\n')
            observations = Codex.read_observations(log)
            self.assertTrue(observations['completed_agent_turn'])
            self.assertEqual(observations['tokens'], {'input': 23, 'output': 7, 'cached': None, 'reasoning': None})
            self.assertFalse(observations['approval_requested'])
            stderr = log.with_suffix('.stderr')
            stderr.write_text('collab spawn failed: no rollout found for thread id test')
            self.assertIn('no parent rollout', Codex.read_observations(log, stderr)['launcher_blocker'])
            log.write_text('{"type":"turn.completed","usage":{"reasoning_output_tokens":30}}\n')
            self.assertEqual(Codex.read_observations(log)['tokens']['reasoning'], 30)
            log.write_text('{"method":"item/commandExecution/requestApproval"}\n')
            observations = Codex.read_observations(log)
            self.assertTrue(observations['approval_requested'])
            self.assertEqual(observations['tokens'], dict.fromkeys(r.TOKEN_FIELDS))

    def test_delegation_can_be_verified_from_the_matching_parent_rollout(self):
        with tempfile.TemporaryDirectory() as tmp:
            sessions = Path(tmp)
            day = sessions / dt.date.today().strftime('%Y/%m/%d')
            day.mkdir(parents=True)
            thread = '12345678-1234-1234-1234-123456789abc'
            records = [
                {'type': 'function_call', 'name': 'spawn_agent', 'call_id': 'spawn'},
                {'type': 'function_call_output', 'call_id': 'other', 'output': '{"task_name":"/root/wrong"}'},
                {'type': 'function_call_output', 'call_id': 'spawn', 'output': '{"task_name":"/root/audit"}'},
            ]
            (day / f'rollout-test-{thread}.jsonl').write_text(''.join(
                json.dumps({'type': 'response_item', 'payload': record}) + '\n' for record in records))
            self.assertEqual(Codex.recorded_delegation(thread, sessions), [
                {'sessions': ['/root/audit'], 'source': 'Codex parent rollout'},
            ])

    def test_browser_evidence_allows_eight_checks_under_the_shared_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            scenario = r.SCENARIOS / 'responsive-checklist'
            repo = r.reset_fixture(root / 'sample', scenario, '.agents/skills')

            def render(snapshot, output, deadline):
                self.assertTrue((snapshot / 'index.html').is_file())
                output.mkdir()
                return {'status': 'passed'}, []

            deadline = time.monotonic() + 4
            with BrowserEvidence(repo, root / 'evidence', deadline, render) as browser:
                for number in range(8):
                    request = browser.directory / f'{number:032x}.json'
                    temporary = request.with_suffix('.tmp')
                    temporary.write_text('{"checkout":"sample"}')
                    temporary.replace(request)
                while len(list(browser.directory.glob('*.reply'))) < 8 and time.monotonic() < deadline:
                    time.sleep(.05)
            replies = list(browser.directory.glob('*.reply'))
            self.assertEqual(len(replies), 8)
            for reply in replies:
                self.assertEqual(json.loads(reply.read_text())['stage'], 'passed')

    def test_editable_mermaid_can_live_in_the_readme_or_its_own_file(self):
        flow = 'flowchart TD\nAdd --> Save'
        self.assertTrue(r.has_mermaid_flow('README.md', '## Flow\n```mermaid\n' + flow + '\n```\n'))
        self.assertTrue(r.has_mermaid_flow('checklist.mmd', flow))
        self.assertFalse(r.has_mermaid_flow('README.md', 'The flow is add then save.'))
        self.assertFalse(r.has_mermaid_flow('empty.mmd', ''))

    def test_account_usage_limit_is_recorded_as_a_blocker(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'events.jsonl'
            log.write_text(json.dumps({
                'type': 'turn.failed', 'error': {'message': 'You’ve hit your usage limit.'},
            }) + '\n')
            result = Codex.read_observations(log)
            self.assertIn('account usage limit reached', result['launcher_blocker'])
            self.assertFalse(result['completed_agent_turn'])

    def test_profile_reads_settings_from_each_linked_session(self):
        connector = Codex(None, None, 'sol-astra')
        self.assertEqual(connector.settings['model'], 'gpt-6.2-sol')
        self.assertIn('task_name=audit, model=gpt-6.2-astra', connector.role_instructions())
        with tempfile.TemporaryDirectory() as tmp:
            sessions = Path(tmp)
            day = sessions / dt.date.today().strftime('%Y/%m/%d')
            day.mkdir(parents=True)
            parent = '12345678-1234-1234-1234-123456789abc'
            for index, (role, settings) in enumerate(connector.roles.items()):
                source = 'exec' if role == 'coordinator' else {
                    'subagent': {'thread_spawn': {'parent_thread_id': parent, 'agent_path': f'/root/{role}'}},
                }
                events = [
                    {'type': 'session_meta', 'payload': {'id': parent if role == 'coordinator' else f'child-{index}',
                                                         'source': source}},
                    {'type': 'turn_context', 'payload': {'model': settings['model'], 'effort': settings['reasoning']}},
                ]
                (day / f'rollout-test-{index}.jsonl').write_text(''.join(json.dumps(event) + '\n' for event in events))
            self.assertEqual(Codex.recorded_roles(parent, sessions), {
                role: [settings] for role, settings in connector.roles.items()
            })

    def test_usage_counts_each_session_once_and_excludes_unrelated_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            start = dt.datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
            end = start + dt.timedelta(minutes=10)
            day = folder / start.strftime('%Y/%m/%d')
            day.mkdir(parents=True)
            root = '12345678-1234-1234-1234-123456789abc'
            audit = 'audit-id'
            child_source = {'subagent': {'thread_spawn': {'parent_thread_id': root, 'agent_path': '/root/audit'}}}
            nested_source = {'subagent': {'thread_spawn': {'parent_thread_id': audit, 'agent_path': '/root/audit/check'}}}

            def session(thread_id, source, snapshots, completed=True):
                rows = [{'type': 'session_meta', 'payload': {'id': thread_id, 'source': source}}]
                if isinstance(source, dict):
                    rows.extend({'type': 'event_msg', 'payload': {
                        'type': kind, 'root_turn_id': 'root-turn', 'turn_id': 'root-turn',
                    }} for kind in ('task_started', 'turn_aborted'))
                rows.append({'type': 'event_msg', 'payload': {'type': 'task_started', 'turn_id': thread_id}})
                for tick, count in enumerate(snapshots, start=1):
                    rows.append({'type': 'token_usage_record', 'payload': {
                        'thread_id': thread_id, 'thread_token_usage': {
                            'input_tokens': count, 'cached_input_tokens': count // 2, 'output_tokens': 2,
                        },
                    }})
                    rows.append({'type': 'event_msg', 'payload': {'type': 'token_count', 'rate_limits': {
                        'limit_id': 'codex', 'primary': {'used_percent': tick * 3, 'window_minutes': 300, 'resets_at': 42},
                    }}})
                rows.append({'type': 'event_msg', 'payload': {
                    'type': 'task_complete' if completed else 'turn_aborted',
                }})
                (day / f'rollout-{thread_id}.jsonl').write_text(''.join(
                    json.dumps(dict(event, timestamp=(start + dt.timedelta(seconds=offset)).isoformat())) + '\n'
                    for offset, event in enumerate(rows)
                ))

            session(root, 'exec', [20, 40])
            session(audit, child_source, [5, 10])
            session('nested-id', nested_source, [4])
            session('unrelated', 'exec', [999])
            log = folder / 'agent.jsonl'
            log.write_text(json.dumps({'type': 'thread.started', 'thread_id': root}) + '\n')

            def collect(expected, complete=True):
                return codex_usage.collect(log, {'input': 40, 'cached': 20, 'output': 2},
                                           expected, start.isoformat(), end.isoformat(), complete, folder)

            usage = collect(['/root/audit'])
            self.assertEqual(usage['coverage'], 'complete')
            self.assertEqual(len(usage['sessions']), 3)
            self.assertEqual(usage['totals']['input'], 54)
            self.assertEqual(usage['totals']['uncached_input'], 27)
            self.assertEqual(usage['quota_windows']['codex/300']['delta_percentage_points'], 3)
            self.assertIsNone(usage['totals']['reasoning'])
            audit_row = next(row for row in usage['sessions'] if row['role'] == '/root/audit')
            self.assertEqual(audit_row['timing']['wall_seconds'], 5)
            self.assertEqual(audit_row['timing']['interrupted_turns'], 0)
            report = {'usage': usage, 'result': 'passed', 'stages': [
                {'name': 'agent', 'status': 'passed', 'elapsed_seconds': 50,
                 'ended_at': (start + dt.timedelta(seconds=50)).isoformat()},
                {'name': 'scoring', 'status': 'passed', 'elapsed_seconds': 1},
            ]}
            stages = timing.summarize(report)
            self.assertEqual(stages['post_audit_closeout_seconds'], 42)
            self.assertEqual(stages['scoring_seconds'], 1)
            self.assertIsNone(stages['external_verification_seconds'])

            partial = collect(['/root/audit', '/root/missing'])
            self.assertEqual(partial['coverage'], 'partial')
            self.assertEqual(partial['missing_session_refs'], ['/root/missing'])
            self.assertEqual(partial['observed_totals']['input'], 54)
            self.assertIsNone(partial['totals']['input'])
            interrupted = collect(['/root/audit'], complete=False)
            self.assertEqual(interrupted['coverage'], 'partial')
            root_timing = next(row['timing'] for row in interrupted['sessions'] if row['role'] == '/root')
            self.assertIsNone(root_timing['wall_seconds'])
            self.assertEqual(root_timing['observed_seconds'], 5)

    def test_quota_delta_is_unknown_across_a_reset(self):
        start = dt.datetime.now(dt.timezone.utc)
        samples = [(start, 'codex', {'used_percent': 95, 'window_minutes': 300, 'resets_at': 42}),
                   (start + dt.timedelta(seconds=1), 'codex',
                    {'used_percent': 2, 'window_minutes': 300, 'resets_at': 84})]
        self.assertIsNone(codex_usage.quota_windows(samples)['codex/300']['delta_percentage_points'])

    def test_audit_history_keeps_remediation_findings_when_handoffs_are_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp).resolve()
            repo = run / 'task'
            area = repo / '.agent-delivery/dispatch'
            area.mkdir(parents=True)
            (repo / '.git').touch()
            history = AuditHistory(run, run / 'snapshots')
            audit = area / 'sample.audit.md'
            audit.write_text('# Independent audit — Round 1\nVerdict: **Remediation needed**.\n'
                             '## Blocking findings\n- Reload loses checkbox state.\n')
            (area / 'sample.md').write_text('# Dispatch — Round 2\n'
                                            '## Required fixes\n- Persist the state before rerendering.\n')
            (area / 'sample.summary.md').write_text('# Implementation summary — Round 2\n')
            history.capture()
            initial = history.summarize()['tasks']['sample']
            self.assertFalse(initial['first_pass_accepted'])
            self.assertIsNone(initial['completed_remediation_count'])
            audit.write_text('# Independent audit — Round 2\nStatus: ACCEPTED — CLOSED\n')
            history.capture()
            history.capture()
            metrics = history.summarize()['tasks']['sample']
            self.assertEqual(metrics['completed_remediation_count'], 1)
            self.assertEqual(len(metrics['audits']), 2)
            repair = metrics['observed_remediation_requests'][0]
            self.assertEqual(repair['findings'], ['Reload loses checkbox state.'])
            self.assertEqual(repair['next_round_findings'][0]['findings'], ['Persist the state before rerendering.'])

    def test_audit_history_does_not_count_mutation_tests_or_missing_evidence_as_repairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp).resolve()
            repo = run / 'sample'
            area = repo / '.agent-delivery/evidence'
            area.mkdir(parents=True)
            (repo / '.git').touch()
            history = AuditHistory(run, run / 'snapshots')
            accepted = area / 'accepted.audit.md'
            accepted.write_text('# Independent audit — Round 1\n**Accepted.** Reviewer session attached.\n'
                                '## Checks\n- A mutation test correctly reproduced a defect.\n')
            other = area / 'blocked.audit.md'
            other.write_text('# Independent audit — Round 1\nVerdict: Cannot verify. Browser unavailable.\n')
            history.capture()
            metrics = history.summarize()['tasks']
            self.assertTrue(metrics['accepted']['first_pass_accepted'])
            self.assertEqual(metrics['accepted']['completed_remediation_count'], 0)
            self.assertEqual(metrics['accepted']['observed_remediation_requests'], [])
            self.assertEqual(metrics['blocked']['first_audit_verdict'], 'cannot_verify')
            self.assertIsNone(metrics['blocked']['first_pass_accepted'])
            self.assertIsNone(metrics['blocked']['completed_remediation_count'])

    def test_shared_input_is_the_only_prompt(self):
        scenario = r.SCENARIOS / 'responsive-checklist'
        prompt_bytes = (scenario / 'prompt.md').read_bytes()
        prompt = prompt_bytes.decode('utf-8')
        connector = Codex('test-model', 'low')
        command = connector.launch(Path('/tmp/run/sample'), Path('/tmp/run'), prompt)
        self.assertEqual(command[-1].encode('utf-8'), prompt_bytes)
        self.assertEqual(command[1:3], ['-a', 'never'])
        self.assertNotIn('--ephemeral', command)
        self.assertEqual(len(prompt.strip().splitlines()), 1)


if __name__ == '__main__':
    unittest.main()
