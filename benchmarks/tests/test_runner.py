import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runner as r
from connectors import Codex, promotion_records, recorded_workflow
import codex_usage
from skill_trace import verified_delivery
import timing
from browser_evidence import BrowserEvidence
from audit_history import AuditHistory



class RunnerTests(unittest.TestCase):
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

    def test_checklist_evaluation_requires_a_repeatable_command_and_threshold(self):
        self.assertTrue(r.has_checklist_evaluation('Run `python3 scripts/walkthrough.py`. All 15 checks pass.'))
        self.assertTrue(r.has_checklist_evaluation('Run python3 scripts/walkthrough.py. Require 15/15.'))
        self.assertTrue(r.has_checklist_evaluation(
            'Run `python3 scripts/walkthrough.py`. All **15 checks** must pass across all viewports.'))
        self.assertFalse(r.has_checklist_evaluation('All 15 checks pass.'))
        self.assertFalse(r.has_checklist_evaluation('Run python3 scripts/walkthrough.py. Looks good.'))
        self.assertFalse(r.has_checklist_evaluation('Run python3 scripts/walkthrough.py. All 15 checks fail.'))

    def test_evaluation_accepts_equivalent_thresholds_and_ignores_past_outcomes(self):
        command = '## Command\n```sh\npython3 ./scripts/walkthrough.py\n```\n'
        for threshold in ('15/15 checks must pass.', 'All five checks must pass at each of the three widths.'):
            with self.subTest(threshold=threshold):
                self.assertTrue(r.has_checklist_evaluation(command + '## Pass criteria\n' + threshold))
        self.assertFalse(r.has_checklist_evaluation(command + '## Results\nAll 15 checks passed.'))
        self.assertFalse(r.has_checklist_evaluation(
            command + '## Pass criteria\nAll 15 checks must pass. Minimum 12/15.'))
        self.assertFalse(r.has_checklist_evaluation('Run python3 scripts/walkthrough.py.bak. All 15 checks pass.'))

    def test_mermaid_accepts_equivalent_markdown_fences(self):
        self.assertTrue(r.has_mermaid_flow('README.md', '  ~~~Mermaid\nflowchart LR\nA --> B\n  ~~~'))
        self.assertFalse(r.has_mermaid_flow('README.md', '```text\nflowchart LR\nA --> B\n```'))

    def test_promotion_requires_a_merge_commit_at_each_hop(self):
        tips = {'development': 'dev', 'staging': 'stage', 'production': 'prod'}
        graph = {'dev': 'dev seed feature', 'stage': 'stage seed dev', 'prod': 'prod seed stage'}
        read_git = lambda *args: graph[args[-1]]
        self.assertTrue(r.promotion_merges(read_git, tips, 'seed'))
        self.assertFalse(r.promotion_merges(read_git, dict(tips, staging='dev', production='dev'), 'seed'))
        graph['prod'] = 'prod seed dev'
        self.assertFalse(r.promotion_merges(read_git, tips, 'seed'))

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
            acceptance = event(auditor, 9.6, type='task_complete', last_agent_message='Accepted round 1.\n\nCommit: dddddddd')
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
