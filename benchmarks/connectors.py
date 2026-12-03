"""Product launch and telemetry boundaries. No scenario logic belongs here."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
from urllib.parse import unquote, urlsplit

import codex_usage
import skill_trace


CODEX_PROFILES = {
    'sol-astra': {
        'coordinator': {'model': 'gpt-6.2-sol', 'reasoning': 'medium'},
        'implement': {'model': 'gpt-6.2-sol', 'reasoning': 'low'},
        'audit': {'model': 'gpt-6.2-astra', 'reasoning': 'low'},
    },
}


def rollout_workflow_evidence(path, thread, start, end):
    """Read skill and merge evidence from completed commands in this session."""
    reads, worktrees, merges = [], {}, []
    lifecycle = (None, None)
    with path.open() as stream:
        for event in codex_usage.events(stream):
            if event.get('type') != 'event_msg':
                continue
            try:
                at = codex_usage.timestamp(event['timestamp'])
            except (KeyError, TypeError, ValueError):
                continue
            if not start <= at <= end:
                continue
            payload = event['payload']
            kind = payload.get('type')
            if kind in ('task_started', 'task_complete', 'turn_aborted'):
                if not payload.get('root_turn_id') or payload.get('turn_id') != payload['root_turn_id']:
                    lifecycle = (kind, at)
            if kind != 'item_completed' or payload.get('thread_id') != thread:
                continue
            item = payload.get('item') or {}
            if item.get('type') != 'CommandExecution' or item.get('exit_code') != 0:
                continue
            command = item.get('command') or ''
            command = ' '.join(command) if isinstance(command, list) else command
            output = item.get('aggregated_output') or ''
            # A path mention or a search result alone does not show that the
            # command returned the instructions. Require their YAML frontmatter.
            headers = re.findall(r'^---\r?\nname: (delivery-[a-z]+)\r?\n(?=description:)', output, re.M)
            paths = set(skill_trace.SKILL_FILE.findall(command))
            reads.extend((at, name) for name in headers if name in paths)
            cwd = Path(unquote(urlsplit(item.get('cwd') or '').path))
            if not cwd.is_absolute():
                continue
            cwd = cwd.resolve()
            body = (item['command'][-1] if isinstance(item['command'], list) else command).strip()
            for checkout in re.finditer(r'^\s*git worktree add ([^\s]+) ([^\s]+)\s*$', body, re.M):
                location, branch = checkout.groups()
                if f"Preparing worktree (checking out '{branch}')" in output:
                    worktrees[(cwd / location).resolve()] = branch
            merge = re.match(r'^git merge --no-ff ([^\s]+)(?:\s|$)', body)
            if merge and cwd in worktrees and 'Merge made by' in output:
                merges.append((at, merge[1], worktrees[cwd]))
    kind, at = lifecycle
    return reads, at if kind == 'task_complete' else None, merges


def recorded_workflow(log, started_at, ended_at, sessions_root=None, promotion_chain=()):
    """Normalize persisted Codex events without reading unrelated session bodies."""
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
    trace, delegation, audit_completed, root_merges = [], [], [], []
    for thread, (path, parent, _) in index.items():
        if thread != root_id and parent != root_id:
            continue
        try:
            reads, completed_at, merges = rollout_workflow_evidence(path, thread, start, end)
        except OSError:
            continue
        if thread == root_id:
            session, role = None, 'coordinator'
            root_merges = merges
        else:
            session = thread
            role = next(({'delivery-implement': '/root/implement', 'delivery-audit': '/root/audit'}[name]
                         for _, name in reads if name in ('delivery-implement', 'delivery-audit')), '/root/child')
            delegation.append({'role': role, 'sessions': [session], 'completed': completed_at is not None})
            if role == '/root/audit' and completed_at:
                audit_completed.append(completed_at)
        trace.extend((at, name, session, role) for at, name in reads)
    trace.sort(key=lambda read: read[0])
    if not trace:
        return {}
    workflow = [(at, {'skill': name, 'session': session}) for at, name, session, _ in trace]
    # Codex can read the reference early. Successful native merge commands in
    # the intended target worktrees show when it applied that reference.
    hops = list(zip(promotion_chain, promotion_chain[1:]))
    if hops and [(source, target) for _, source, target in root_merges] == hops:
        first_at = root_merges[0][0]
        read_before_merge = any(name == 'delivery-promote' and session is None and at <= first_at
                                for at, name, session, _ in trace)
        if read_before_merge and any(at <= first_at for at in audit_completed):
            workflow.append((first_at, {'skill': 'delivery-promote', 'session': None,
                                        'source': 'successful post-audit promotion merges after skill read'}))
    workflow.sort(key=lambda event: event[0])
    return {
        'workflow_trace': [event for _, event in workflow],
        'skills_invoked': [skill_trace.invocation(name, role, at.isoformat()) for at, name, _, role in trace],
        'skills_scope': 'Coordinator and direct children (successful SKILL.md reads in Codex rollouts)',
        'workflow_delegation': delegation,
    }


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
    def read_observations(log, stderr=None):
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
        messages = [item.get('text', '') for item in items if item.get('type') == 'agent_message']
        approval = any(event.get('type') in ('approval.requested', 'approval_required') or
                       'requestapproval' in str(event.get('method', '')).lower() for event in events)
        if messages:
            approval = approval or bool(re.search(
                r'\b(?:awaiting|waiting for|need(?:s)?|requires?) (?:your |human |owner |explicit )?approval\b'
                r'|\b(?:please approve|may i proceed|should i proceed)\b',
                messages[-1], re.I))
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
            'skills_invoked': skill_trace.from_commands(
                [item.get('command', '') for item in items if item.get('type') == 'command_execution']) if items else None,
            'skills_scope': 'coordinator only (SKILL.md reads in Codex exec events)',
            'interruptions': skill_trace.interruptions(
                approvals=int(approval),
                blocked_commands=sum(skill_trace.blocked(item.get('aggregated_output')) for item in items
                                     if item.get('type') == 'command_execution' and item.get('exit_code') not in (0, None)),
                samples=[item.get('aggregated_output') for item in items
                         if item.get('type') == 'command_execution' and item.get('exit_code') not in (0, None)
                         and skill_trace.blocked(item.get('aggregated_output'))]),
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
