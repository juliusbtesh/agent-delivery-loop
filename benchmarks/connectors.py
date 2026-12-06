"""Product launch and telemetry boundaries. No scenario logic belongs here."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from urllib.parse import unquote, urlsplit

import codex_usage
import skill_trace
from audit_history import audit_candidate


CODEX_PROFILES = {
    profile: {
        'coordinator': {'model': 'gpt-6.2-sol', 'reasoning': 'medium'},
        'implement': {'model': 'gpt-6.2-sol', 'reasoning': 'low'},
        'audit': {'model': auditor, 'reasoning': 'low'},
    }
    for profile, auditor in {
        'sol-only': 'gpt-6.2-sol',
        'sol-astra': 'gpt-6.2-astra',
        'sol-terra': 'gpt-6.1-terra',
    }.items()
}


def codex_role(path):
    parts = set(re.findall(r'[a-z]+', (path or '').rsplit('/', 1)[-1].lower()))
    if parts & {'implement', 'implementer'}:
        return '/root/implement'
    if parts & {'audit', 'auditor', 'review', 'reviewer'}:
        return '/root/audit'
    return path or '/root/child'


def git_inspection(args, cwd, run):
    if args[:1] == ['-C']:
        if len(args) < 3 or not Path(os.path.abspath(cwd / args[1])).is_relative_to(run):
            return False
        args = args[2:]
    if args[:1] == ['status']:
        return all(re.fullmatch(
            r'-[sb]{1,2}|--short|--branch|--porcelain(?:=v[12])?|'
            r'--untracked-files(?:=(?:no|normal|all))?|-u(?:no|normal|all)?',
            flag) for flag in args[1:])
    if args[:1] == ['branch']:
        return all(re.fullmatch(r'-[alrv]+|--all|--list|--remotes|--show-current|--verbose', flag)
                   for flag in args[1:])
    return args in (
        ['worktree', 'list'], ['worktree', 'list', '--porcelain'],
        ['diff'], ['diff', '--stat'], ['diff', '--name-only'], ['diff', '--check'],
    )


def shell_read_arguments(body, cwd, run):
    # Batches share one output buffer. Only recognize reads and inspections
    # whose output can be considered alongside the pinned skill text.
    lexer = shlex.shlex(body, posix=True, punctuation_chars=';&|<>\n')
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    segment, arguments = [], []
    for token in [*lexer, ';']:
        if token and all(char in ';&|\n' for char in token):
            if '|' in token or ('&' in token and token.strip() != '&&'):
                return []
            if segment and segment[0] in ('cat', 'head', 'sed'):
                if any(set(word) & {'<', '>'} for word in segment):
                    return []
                command, *paths = segment
                if command == 'sed':
                    if len(paths) < 3 or paths[0] != '-n' or not re.fullmatch(
                            r'[1-9][0-9]*(?:,(?:[1-9][0-9]*|[$]))?p', paths[1]):
                        return []
                    paths = paths[2:]
                elif command == 'head' and paths[:1] in (['-n'], ['--lines']):
                    if len(paths) < 3 or not paths[1].isascii() or not paths[1].isdigit():
                        return []
                    paths = paths[2:]
                arguments.extend(Path(os.path.abspath(cwd / word)) for word in paths if not word.startswith('-'))
            elif segment[:1] == ['cd']:
                # A native command can enter the task worktree before reading.
                # Bind subsequent paths to this directory only on a success chain.
                if (token.strip() != '&&' or len(segment) != 2 or segment[1].startswith('-')
                        or not re.fullmatch(r'[a-zA-Z0-9_./ -]+', segment[1])):
                    return []
                target = Path(os.path.abspath(cwd / segment[1]))
                if target != run and target.parent != run:
                    return []
                cwd = target
            elif segment[:2] == ['rg', '--files']:
                flags = {'-g', '--glob', '--iglob', '--hidden', '--no-ignore', '--no-config'}
                if any(word.startswith('-') and word not in flags for word in segment[2:]):
                    return []
            elif segment[:1] == ['git']:
                if not git_inspection(segment[1:], cwd, run):
                    return []
            elif segment and segment[0] not in ('ls', 'pwd'):
                return []
            segment = []
        elif token and set(token) <= {'<', '>'}:
            return []
        else:
            segment.append(token)
    return arguments


def skill_or_companion(path, run):
    if not path.is_relative_to(run):
        return False
    if path.parent == run and path.name in ('AGENTS.md', 'BENCHMARK.md'):
        return True
    relative = path.relative_to(run)
    # The first component is the disposable checkout for relative project files.
    parts = relative.parts[1:]
    if parts in (('AGENTS.md',), ('AGENT_WORKFLOW.md',), ('PRD.md',), ('BACKLOG.md',),
                 ('README.md',), ('EVALUATION.md',), ('skills', 'project-delivery', 'SKILL.md'),
                 ('.agents', 'skills', 'project-delivery', 'SKILL.md')):
        return True
    if len(parts) == 3 and parts[:2] == ('.agent-delivery', 'dispatch') and path.suffix == '.md':
        return True
    return bool(skill_trace.SKILL_FILE.search(str(path)))


def verified_skill_reads(item, checkout, pinned):
    """Require a scoped path and the full instructions from the pinned snapshot."""
    cwd = Path(unquote(urlsplit(item.get('cwd') or '').path))
    if not cwd.is_absolute() or not cwd.is_relative_to(checkout.parent):
        return []
    command = item.get('command') or []
    body = command[-1] if isinstance(command, list) and command else command
    if not isinstance(body, str):
        return []
    try:
        words = shell_read_arguments(body, cwd, checkout.parent)
    except ValueError:
        return []
    output = item.get('aggregated_output') or ''
    if item.get('exit_code') != 0:
        # An optional directory listing can fail after a verified skill read.
        # Keep the pinned path and complete-output requirements below.
        missing_listing = re.search(r'^ls: .+: No such file or directory$', output, re.M)
        if item.get('exit_code') != 1 or not missing_listing or skill_trace.refusal(output, pinned):
            return []
    paths = words
    if any(not skill_or_companion(path, checkout.parent) for path in paths):
        return []
    found = []
    for path in paths:
        # Absolute and relative skill file paths may begin at the run root or a
        # disposable task worktree. Use lexical paths since worktrees are cleaned up.
        if path.name != 'SKILL.md':
            continue
        directory = path.parents[3] if len(path.parents) > 3 else None
        skill = path.parent.name
        if (directory and (directory == checkout.parent or directory.parent == checkout.parent)
                and path == directory / '.agents/skills' / skill / 'SKILL.md'
                and skill in pinned and pinned[skill] in output
                and not any(line.startswith(('cat:', 'head:', 'sed:')) and 'SKILL.md' in line
                            for line in output.splitlines())):
            found.append((skill, str(path), str(directory)))
    return found


def rollout_workflow_evidence(path, thread, start, end, checkout, pinned):
    """Bind file reads and interruptions to observed CLI turns."""
    reads, terminals, interruptions = [], {}, []
    with path.open() as stream:
        for event in codex_usage.events(stream):
            try:
                at = codex_usage.timestamp(event['timestamp'])
            except (KeyError, TypeError, ValueError):
                continue
            if not start <= at <= end:
                continue
            payload = event.get('payload') or {}
            kind, turn = payload.get('type'), payload.get('turn_id')
            if kind in ('task_complete', 'turn_aborted') and turn:
                message = payload.get('last_agent_message') or ''
                candidate = audit_candidate(message)
                terminals[turn] = (kind, at, candidate is not None, candidate)
            if kind in ('exec_approval_request', 'apply_patch_approval_request', 'approval_requested'):
                interruptions.append(('approval', kind))
            if (event.get('type') == 'response_item' and kind == 'function_call'
                    and payload.get('name') in ('request_user_input', 'ask_user_question')):
                interruptions.append(('question', payload['name']))
            if kind != 'item_completed' or payload.get('thread_id') != thread or not turn:
                continue
            item = payload.get('item') or {}
            if item.get('type') != 'CommandExecution':
                continue
            output = item.get('aggregated_output') or ''
            reads.extend((at, turn, *read) for read in verified_skill_reads(item, checkout, pinned))
            if item.get('exit_code') not in (0, None):
                if diagnostic := skill_trace.refusal(output, pinned):
                    interruptions.append(('blocked', diagnostic))
    return [(at, turn, skill, file, worktree, *terminals[turn][1:])
            for at, turn, skill, file, worktree in reads if turn in terminals
            and terminals[turn][0] == 'task_complete' and at <= terminals[turn][1]], interruptions


def promotion_records(read_git, chain, start, end):
    """Join target ref updates to the actual merge parents, independent of Git messages."""
    records = []
    for source, target in zip(chain, chain[1:]):
        source_commit = read_git('rev-parse', f'refs/heads/{source}')
        ref = f'refs/heads/{target}'
        entry = read_git('reflog', 'show', '-1', '--date=unix', '--format=%H%x09%gD', ref)
        match = re.fullmatch(rf'([0-9a-f]+)\t{re.escape(ref)}@\{{([0-9]+)\}}', entry)
        if not match:
            return []
        commit, epoch = match.groups()
        parents = read_git('rev-list', '--parents', '-n', '1', ref).split()
        if len(parents) != 3 or parents[0] != commit or parents[2] != source_commit:
            return []
        at = dt.datetime.fromtimestamp(int(epoch), dt.timezone.utc)
        if not start.replace(microsecond=0) <= at <= end or (records and at < records[-1][0]):
            return []
        records.append((at, {'source': source, 'target': target, 'commit': commit, 'at': at.isoformat()}))
    return records


def recorded_workflow(log, started_at, ended_at, *, checkout, pinned, sessions_root=None,
                      promotion_chain=(), read_git=None):
    """Normalize timed, scoped session evidence for one Codex run."""
    with log.open() as stream:
        root_id = next((row.get('thread_id') for row in codex_usage.events(stream)
                        if row.get('type') == 'thread.started'), None)
    if not isinstance(root_id, str) or not re.fullmatch(r'[a-f0-9-]{36}', root_id):
        return {}
    start, end = map(codex_usage.timestamp, (started_at, ended_at))
    sessions_root = sessions_root or Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')) / 'sessions'
    index = codex_usage.session_index(sessions_root, start, end)
    if root_id not in index:
        return {}
    checkout = checkout.resolve()
    trace, delegation, child_events, checked = [], [], [], set()
    descendants = {root_id}
    while True:
        children = {thread for thread, (_, parent, _) in index.items() if parent in descendants}
        if children <= descendants:
            break
        descendants.update(children)
    for thread in descendants:
        path, parent, native_role = index[thread]
        try:
            reads, interruptions = rollout_workflow_evidence(path, thread, start, end, checkout, pinned)
        except OSError:
            continue
        if thread != root_id:
            child_events.extend(interruptions)
        checked.update((thread, native_role))
        if thread != root_id and parent != root_id:
            continue
        session = None if thread == root_id else thread
        role = 'coordinator' if session is None else codex_role(native_role)
        delegation.append({'role': role, 'sessions': [session], 'completed': bool(reads)})
        trace.extend((at, {'skill': name, 'session': session, 'turn': turn,
                           'file': file, 'worktree': worktree, 'at': at.isoformat(),
                           'completed_at': completed_at.isoformat(), 'role': role,
                           'native_role': native_role, 'accepted': accepted, 'candidate': candidate})
                     for at, turn, name, file, worktree, completed_at, accepted, candidate in reads)
    trace.sort(key=lambda event: event[0])
    outcome = {
        'skills_invoked': [skill_trace.invocation(read['skill'], read['role'] or '/root/child', at.isoformat())
                           for at, read in trace],
        'skills_scope': 'Successful pinned skill reads in completed Codex turns',
        'workflow_delegation': delegation,
        'workflow_checked_sessions': sorted(key for key in checked if key),
        'child_interruptions': child_events,
    }
    workflow = [(at, read) for at, read in trace if read['skill'] != 'delivery-promote' or not promotion_chain]
    if promotion_chain and read_git:
        try:
            refs = promotion_records(read_git, promotion_chain, start, end)
            integration = read_git('rev-list', '--parents', '-n', '1', f'refs/heads/{promotion_chain[0]}').split() if refs else []

        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            refs = []
            outcome['workflow_evidence_error'] = type(exc).__name__
        if refs:
            first = refs[0][0]
            audits = [(at, read) for at, read in trace if read['role'] == '/root/audit'
                      and read['skill'] == 'delivery-audit']
            promotes = [(at, read) for at, read in trace if read['session'] is None
                        and read['skill'] == 'delivery-promote' and at < first]
            if audits and promotes:
                audit_at, audit = max(audits, key=lambda pair: pair[1]['completed_at'])
                same_task = any(read['role'] == '/root/implement' and read['skill'] == 'delivery-implement'
                                and read['worktree'] == audit['worktree']
                                and codex_usage.timestamp(read['completed_at']) <= audit_at for _, read in trace)
                candidate = audit['candidate']
                # Resolve an abbreviated commit without trusting an ambiguous prefix.
                try:
                    audited_commit = read_git('rev-parse', '--verify', candidate + '^{commit}') if candidate else None
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    audited_commit = None
                candidate_verified = len(integration) == 3 and audited_commit == integration[2]
                if (same_task and audit['accepted'] and candidate_verified and Path(audit['worktree']) not in (checkout, checkout.parent)
                        and codex_usage.timestamp(audit['completed_at']) < first):
                    workflow.append((first, dict(promotes[-1][1], applied_at=first.isoformat(),
                                                audit_session=audit['session'], audit_turn=audit['turn'],
                                                audit_completed_at=audit['completed_at'], audited_commit=audited_commit,
                                                worktree=audit['worktree'],
                                                promotions=[ref for _, ref in refs])))
                    # Only the audit linked to these promotions may satisfy the audit phase.
                    workflow = [(at, read) for at, read in workflow if read['skill'] != 'delivery-audit'
                                or read['role'] != '/root/audit' or read == audit]
    workflow.sort(key=lambda event: event[0])
    outcome['workflow_trace'] = [read for _, read in workflow] if trace else None
    return outcome


class Codex:
    provider = 'openai'
    product = 'codex-cli'
    skill_directory = '.agents/skills'

    def __init__(self, model, reasoning, profile=None):
        self.executable = shutil.which('codex')
        self.roles = CODEX_PROFILES.get(profile, {})
        self.settings = dict(self.roles['coordinator']) if self.roles else {'model': model, 'reasoning': reasoning}
        if self.roles:
            self.settings.update(profile=profile, roles=self.roles)

    def role_instructions(self):
        if not self.roles:
            return ''
        lines = ['\n## Benchmark role settings\n',
                 'For native delegation, set the following explicit spawn parameters. '
                 'Use these task names for the corresponding ADL roles. Keep the existing ADL handoffs and workflow.\n']
        for task in ('implement', 'audit'):
            config = self.roles[task]
            lines.append(f'- {task}: task_name={task}, model={config["model"]}, reasoning_effort={config["reasoning"]}.')
        return '\n'.join(lines) + '\n'

    def version_command(self):
        return [self.executable or 'codex', '--version']

    @staticmethod
    def sandbox_settings(root):
        return ['-c', 'sandbox_mode="workspace-write"',
                '-c', f'sandbox_workspace_write.writable_roots=[{json.dumps(str(root))}]',
                '-c', 'sandbox_workspace_write.network_access=false']

    def permission_command(self, repo, root, command):
        return [self.executable or 'codex', 'sandbox',
                *self.sandbox_settings(root), '--', *command]

    def launch(self, repo, root, prompt):
        return [self.executable or 'codex', '-a', 'never', 'exec', '--json',
                # A fresh exec gets its own session. Codex's delegate launcher
                # needs the persisted parent rollout to construct child context.
                '--ignore-user-config', '--ignore-rules',
                '--enable', 'multi_agent_v2', '--skip-git-repo-check', '-C', str(root),
                *self.sandbox_settings(root),
                '-m', self.settings['model'],
                '-c', f'model_reasoning_effort={json.dumps(self.settings["reasoning"])}', prompt]

    @staticmethod
    def recorded_delegation(thread_id, sessions_root=None):
        # multi_agent_v2 may omit spawn from exec JSONL. Read only the persisted
        # rollout corresponding to this run, and export only successful task IDs.
        if not isinstance(thread_id, str) or not re.fullmatch(r'[a-f0-9-]{36}', thread_id):
            return []
        sessions = sessions_root or Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')) / 'sessions'
        today = dt.date.today()
        for day in (today, today - dt.timedelta(days=1)):
            directory = sessions / day.strftime('%Y/%m/%d')
            for path in directory.glob(f'rollout-*-{thread_id}.jsonl'):
                calls = set()
                spawned = []
                with path.open() as stream:
                    for line in stream:
                        try:
                            event = json.loads(line)
                            if event.get('type') != 'response_item':
                                continue
                            item = event.get('payload', {})
                            if item.get('type') == 'function_call' and item.get('name') == 'spawn_agent':
                                calls.add(item.get('call_id'))
                            if item.get('type') == 'function_call_output' and item.get('call_id') in calls:
                                output = json.loads(item['output'])
                                task = output.get('task_name') if isinstance(output, dict) else None
                                if isinstance(task, str) and task.startswith('/root/'):
                                    spawned.append({'sessions': [task], 'source': 'Codex parent rollout'})
                        except (KeyError, ValueError, TypeError):
                            continue
                return spawned
        return []

    @staticmethod
    def recorded_roles(thread_id, sessions_root=None):
        if not isinstance(thread_id, str) or not re.fullmatch(r'[a-f0-9-]{36}', thread_id):
            return {}
        sessions = sessions_root or Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')) / 'sessions'
        today = dt.date.today()
        roles = {}
        for day in (today, today - dt.timedelta(days=1)):
            for path in (sessions / day.strftime('%Y/%m/%d')).glob('rollout-*.jsonl'):
                try:
                    with path.open() as stream:
                        meta = json.loads(stream.readline()).get('payload', {})
                        source = meta.get('source')
                        spawn = source.get('subagent', {}).get('thread_spawn', {}) if isinstance(source, dict) else {}
                        if meta.get('id') == thread_id:
                            role = 'coordinator'
                        elif spawn.get('parent_thread_id') == thread_id:
                            role = str(spawn.get('agent_path', '')).removeprefix('/root/')
                        else:
                            continue
                        settings = []
                        for line in stream:
                            event = json.loads(line)
                            if event.get('type') != 'turn_context':
                                continue
                            payload = event['payload']
                            observed = {'model': payload.get('model'), 'reasoning': payload.get('effort')}
                            if observed not in settings:
                                settings.append(observed)
                    if settings:
                        roles.setdefault(role, []).extend(settings)
                except (OSError, KeyError, ValueError, TypeError):
                    continue
        return roles

    def verify_roles(self, log):
        if not self.roles:
            return {}
        with log.open() as stream:
            thread_id = next((json.loads(line).get('thread_id') for line in stream if 'thread.started' in line), None)
        return self.recorded_roles(thread_id)

    @staticmethod
    def measure_usage(log, observations, started_at, ended_at):
        return codex_usage.collect(log, observations['tokens'], observations['independent_sessions'],
                                   started_at, ended_at, observations['completed_agent_turn'])

    @staticmethod
    def read_observations(log, stderr=None, *, pinned=None):
        events = []
        invalid_lines = 0
        if log.is_file():
            for line in log.read_text(errors='replace').splitlines():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    invalid_lines += 1
                    continue
                if isinstance(event, dict):
                    events.append(event)
        turns = [event for event in events if event.get('type') == 'turn.completed']
        fields = {'input': 'input_tokens', 'output': 'output_tokens',
                  'cached': 'cached_input_tokens', 'reasoning': 'reasoning_output_tokens'}
        # One root turn per exec. A final event covers that turn, not a separately
        # metered transcript of every delegated session.
        usage = turns[-1].get('usage', {}) if len(turns) == 1 else {}
        items = [event.get('item', {}) for event in events if event.get('type') == 'item.completed']
        delegates = set()
        delegation = []
        for item in items:
            if item.get('type') in ('collab_tool_call', 'collab_agent_tool_call'):
                receivers = item.get('receiver_thread_ids', [])
                if item.get('tool') in ('spawn_agent', 'spawn'):
                    delegates.update(receivers)
                    delegation.append({'sessions': receivers, 'prompt': item.get('prompt')})
        if not delegates:
            thread_id = next((event.get('thread_id') for event in events
                              if event.get('type') == 'thread.started'), None)
            try:
                recorded = Codex.recorded_delegation(thread_id)
            except OSError:
                recorded = []
            delegation.extend(recorded)
            for launch in recorded:
                delegates.update(launch['sessions'])
        failed_commands = (item for item in items if item.get('type') == 'command_execution'
                           and item.get('exit_code') not in (0, None))
        refusals = [diagnostic for item in failed_commands
                    if (diagnostic := skill_trace.refusal(item.get('aggregated_output'), pinned))]
        messages = [item.get('text', '') for item in items if item.get('type') == 'agent_message']
        approval = any(event.get('type') in ('approval.requested', 'approval_required') or
                       'requestapproval' in str(event.get('method', '')).lower() for event in events)
        failure_messages = [
            str(event.get('message') or (event.get('error') or {}).get('message', ''))
            for event in events if event.get('type') in ('error', 'turn.failed')
        ]
        error = None
        if any('hit your usage limit' in message.lower() for message in failure_messages):
            error = 'Codex account usage limit reached; see the agent log for the reset time.'
        if not error and stderr and stderr.is_file():
            with stderr.open('rb') as stream:
                stream.seek(max(0, stderr.stat().st_size - 65536))
                tail = stream.read().decode(errors='replace')
            if 'collab spawn failed' in tail and 'no rollout found for thread id' in tail:
                error = 'Codex delegation failed because the thread store had no parent rollout.'
        return {
            'launcher_blocker': error,
            'tokens': {key: usage.get(field) for key, field in fields.items()},
            'telemetry_source': 'Codex CLI stdout JSONL, root turn.completed usage',
            'telemetry_coverage': 'root turn only; see usage for run-wide totals and completeness',
            'telemetry_unparsed_lines': invalid_lines,
            'completed_agent_turn': len(turns) == 1,
            'tool_calls': sum(item.get('type') in ('command_execution', 'mcp_tool_call',
                              'collab_tool_call', 'collab_agent_tool_call', 'web_search',
                              'file_change', 'dynamic_tool_call') for item in items) if items else None,
            'independent_sessions': sorted(delegates),
            'delegation': delegation,
            'approval_requested': approval,
            'prose_approval_request': skill_trace.terminal_approval(messages[-1]) if messages and turns else None,
            'skills_invoked': skill_trace.from_commands(
                [item.get('command', '') for item in items if item.get('type') == 'command_execution']) if items else None,
            'skills_scope': 'coordinator only (SKILL.md reads in Codex exec events)',
            'interruptions': skill_trace.interruptions(
                approvals=int(approval),
                blocked_commands=len(refusals), samples=refusals),
            'friction': skill_trace.friction(Codex.friction_events(items)) if items else None,
        }

    @staticmethod
    def friction_events(items):
        events = []
        for item in items:
            kind = item.get('type')
            if kind in ('collab_tool_call', 'collab_agent_tool_call') and item.get('tool') in ('spawn_agent', 'spawn'):
                events.append({'kind': 'delegation', 'scope': 'coordinator', 'at': None})
            if kind in ('command_execution', 'mcp_tool_call', 'file_change', 'web_search', 'dynamic_tool_call',
                        'collab_tool_call', 'collab_agent_tool_call'):
                events.append({'kind': 'call', 'scope': 'coordinator', 'at': None})
            if kind == 'command_execution' and item.get('exit_code') not in (0, None):
                events.append({'kind': 'error', 'scope': 'coordinator', 'at': None})
        return events
