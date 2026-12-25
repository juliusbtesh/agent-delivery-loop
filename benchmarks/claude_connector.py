"""Claude Code launcher and stream translation for the local benchmark."""
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from codex_usage import events
import skill_trace


# A benchmark uses the saved Claude subscription sign-in. Do not inherit an
# API key, proxy, or alternate provider from the calling chat or shell.
ACCOUNT_OVERRIDES = (
    'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL',
    'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CODE_USE_BEDROCK',
    'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY', 'CLAUDE_CODE_SUBAGENT_MODEL',
    'CLAUDE_CODE_SUBAGENT_MODEL_FORCE', 'CLAUDE_CODE_EFFORT_LEVEL', 'CLAUDE_CODE_SUBAGENT_EFFORT',
)
CLAUDE_PROFILES = {
    profile: {
        role: {'model': auditor if role == 'audit' else 'claude-sonnet-5-5', 'reasoning': 'medium'}
        for role in ('coordinator', 'implement', 'audit')
    }
    for profile, auditor in {'sonnet-only': 'claude-sonnet-5-5', 'sonnet-opus': 'claude-opus-5-5'}.items()
}
REQUIRED_SKILLS = {'delivery-setup', 'delivery-loop', 'delivery-backlog', 'delivery-implement', 'delivery-audit', 'delivery-promote'}
TOOLS = 'Agent,Bash,Edit,Glob,Grep,Read,Skill,Write,TodoWrite,TaskCreate,TaskUpdate,TaskList,TaskGet,TaskOutput,TaskStop'
COUNTS = ('input', 'output', 'cached', 'uncached_input', 'cache_write', 'reasoning')


class Claude:
    provider = 'anthropic'
    product = 'claude-code'
    skill_directory = '.claude/skills'
    instructions_filename = 'CLAUDE.md'

    def __init__(self, model=None, reasoning=None, profile=None, *, bridge=False):
        self.executable = shutil.which('claude') or 'claude'
        self.bridge = bridge
        self.roles = CLAUDE_PROFILES.get(profile, {})
        self.settings = dict(self.roles['coordinator']) if self.roles else {
            'model': model or 'claude-sonnet-5', 'reasoning': reasoning or 'low',
        }
        if self.roles:
            self.settings.update(profile=profile, roles=self.roles)

    def version_command(self):
        return [self.executable, '--version']

    def account_command(self):
        return [sys.executable, __file__, 'account', self.executable]

    def context_command(self, repo, root):
        """Start the real launch, read the init event that lists the skills and agents the host
        loaded, and stop there."""
        return [sys.executable, __file__, 'probe', *self.argv(root, 'Reply with OK.')]

    def role_instructions(self):
        if not self.roles:
            return ''
        return (
            '\n## Benchmark role settings\n\n'
            'For native delegation, select adl-implement for implementation and adl-audit for independent audit. '
            'Use their configured model and effort without overrides. Keep the existing ADL handoffs and workflow.\n'
        )

    def verified_models(self, observed):
        return all(
            observed.get(role) and all(
                item['model'] == requested['model']
                and item.get('reasoning') in (None, requested['reasoning'])
                for item in observed[role]
            )
            for role, requested in self.roles.items()
        )

    @staticmethod
    def permission_command(repo, root, command):
        if sys.platform != 'darwin':
            raise RuntimeError('The Claude Code benchmark permission probe currently supports macOS')
        # No inference in preflight. Exercise Git and the browser bridge with
        # the OS restriction Claude's native Bash sandbox uses on this Mac.
        rules = ('(version 1) (allow default) (deny network*) (deny file-write*) '
                 f'(allow file-write* (subpath {json.dumps(str(root))}) (literal "/dev/null"))')
        return ['/usr/bin/sandbox-exec', '-p', rules, *command]

    def launch(self, repo, root, prompt):
        return [sys.executable, __file__, 'stream', *self.argv(root, prompt)]

    def argv(self, root, prompt, *, local_role_scope=None, inference_only=False):
        settings = {
            'sandbox': {
                'enabled': True, 'failIfUnavailable': True, 'allowUnsandboxedCommands': False,
                'autoAllowBashIfSandboxed': True,
                'filesystem': {'allowWrite': [str(root)]},
                'network': {'allowedDomains': [], 'strictAllowlist': True},
            },
            'disableAllHooks': True,
            'autoMemoryEnabled': False,
        }
        # Direct scheduled role reuses the native connector's existing policy,
        # but never receives its broader benchmark write or agent-tool scope.
        # Scope values must be constructed by the authenticated host, not the
        # role. This does not itself authenticate that host or prove confinement.
        direct_tools = None
        direct_allowed = None
        if local_role_scope is not None:
            if not self.bridge or self.roles:
                raise ValueError('Direct scheduled role cannot have native child agents')
            tree, writable, protected = local_role_scope
            paths = (tree, *writable, *protected)
            if (not isinstance(tree, Path) or not writable or not protected or tree not in writable
                    or any(not isinstance(path, Path) or not path.is_absolute() or
                           '..' in path.parts or not path.name for path in paths)):
                raise ValueError('Incomplete canonical scheduled role scope')
            settings['sandbox']['filesystem'] = {
                'allowWrite': list(map(str, writable)),
                'denyWrite': list(map(str, protected)),
            }
            settings['permissions'] = {'deny': [f'Edit(/{path})' for path in protected]
                                       + [f'Write(/{path})' for path in protected]}
            direct_tools = 'Bash,Edit,Glob,Grep,Read,Skill,Write,TodoWrite'
            direct_allowed = ['Bash', 'Glob', 'Grep', 'Read', 'Skill', 'TodoWrite',
                              f'Edit(/{tree}/**)', f'Write(/{tree}/**)']
        if inference_only:
            if not self.bridge or self.roles or local_role_scope is not None:
                raise ValueError('Inference-only connector cannot load agent or worker scope')
            # CLI reference documents --tools "" as disabling all built-ins.
            # Actual installed init tools=[] and zero tool events remain
            # mandatory; argv alone is not an observed enforcement proof.
            settings['sandbox']['filesystem'] = {'allowWrite': []}
        agents = {}
        for role, role_settings in self.roles.items():
            if role != 'coordinator':
                skill = 'delivery-' + role
                agents['adl-' + role] = {
                    'description': f'ADL {role} role for the current delivery handoff.',
                    'prompt': f'Invoke the {skill} skill and follow it for the assigned handoff.',
                    'model': role_settings['model'], 'effort': role_settings['reasoning'],
                }
        role_args = ['--agents', json.dumps(agents)] if agents else []
        tools = direct_tools or (TOOLS.removeprefix('Agent,') if self.bridge else TOOLS)
        tool_args = ['--tools', '', '--disallowedTools', 'mcp__*'] if inference_only else [
            '--tools', tools, '--allowedTools', *(direct_allowed or [tools])]
        return [self.executable,
                '-p', '--verbose', '--output-format', 'stream-json', '--forward-subagent-text',
                '--setting-sources', 'project,local', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}', '--no-chrome',
                '--permission-mode', 'dontAsk', '--permission-prompts', 'none',
                *tool_args,
                '--settings', json.dumps(settings, separators=(',', ':')),
                '--model', self.settings['model'], '--effort', self.settings['reasoning'], *role_args, '--', prompt]

    @staticmethod
    def read_observations(log, stderr=None, *, pinned=None):
        rows = load(log)
        final = next((row for row in reversed(rows) if row.get('type') == 'result'), {})
        errors = [str(final.get('result') or ''), *[str(error) for error in final.get('errors') or []]]
        if stderr and stderr.is_file():
            with stderr.open('rb') as stream:
                stream.seek(max(0, stderr.stat().st_size - 8192))
                errors.append(stream.read().decode(errors='replace'))
        error = '\n'.join(errors).lower()
        limits = [row.get('rate_limit_info') or {} for row in rows if row.get('type') == 'rate_limit_event']
        blocker = None
        if any(limit.get('status') == 'rejected' for limit in limits):
            blocker = 'Claude subscription usage limit reached; see the local agent log for reset information.'
        elif 'oauth token revoked' in error:
            blocker = 'Claude Code subscription sign-in was revoked. Run claude auth login.'
        elif any(term in error for term in ('not logged in', 'please run /login', 'authentication failed')):
            blocker = 'Claude Code is not signed in to the subscription.'
        elif 'sandbox is required' in error:
            blocker = 'Claude Code could not start its required native sandbox.'
        init = next((row for row in rows if row.get('subtype') == 'init'), {})
        missing = sorted(REQUIRED_SKILLS - set(init.get('skills') or []))
        if rows and not blocker and (init and missing):
            blocker = f'Claude Code did not load the project skills: {", ".join(missing)}'
        trace = successful_skill_calls(rows)
        found, roles, calls, _ = session_records(rows, trace)
        native_counts = Counter(session['native_task_id'] for session in found if session['native_task_id'])
        direct = [session for session in found if session['parent_thread_id'] is None
                  and native_counts[session['native_task_id']] <= 1]
        main_model = roles.get('coordinator', [])
        required = {'/root/implement', '/root/audit'}
        identities = [session['thread_id'] for session in direct if session['completed']
                      and session['role'] in required and session['thread_id'] is not None]
        observed_roles = {session['role'] for session in found if session['thread_id'] in identities}
        friction = friction_events(rows, pinned=pinned)
        refusals = [event['refusal'] for event in friction if event.get('refusal')]
        return {
            'launcher_blocker': blocker,
            'context_loaded': {'skills_missing': missing, 'agents': init.get('agents')} if init else None,
            'skills_invoked': skills_invoked(trace, found),
            'workflow_trace': trace,
            'skills_scope': 'all sessions (Claude Code Skill tool events)',
            'interruptions': skill_trace.interruptions(
                approvals=int(any(row.get('subtype') == 'session_state_changed' and row.get('state') == 'requires_action'
                                  for row in rows)),
                questions=sum(block.get('name') == 'AskUserQuestion' for row in rows
                              for block in (row.get('message') or {}).get('content') or [] if isinstance(block, dict)),
                denials=len(final.get('permission_denials') or []),
                blocked_commands=len(refusals), samples=refusals),
            'friction': skill_trace.friction(friction) if rows else None,
            'tokens': token_counts(final.get('usage') or {}),
            'telemetry_source': 'Claude Code final result.usage (coordinator only)',
            'telemetry_coverage': 'Coordinator only in legacy tokens; see usage for run-wide accounting',
            'completed_agent_turn': final.get('subtype') == 'success' and final.get('is_error') is False,
            'tool_calls': calls if rows else None,
            'independent_sessions': identities if required <= observed_roles else [],
            'delegation': [{'role': session['role'], 'sessions': [session['thread_id']],
                            'completed': session['completed']} for session in direct if session['thread_id']],
            'observed_role_settings': roles,
            'model_id': main_model[0]['model'] if len(main_model) == 1 else None,
            'approval_requested': any(row.get('subtype') == 'session_state_changed'
                                      and row.get('state') == 'requires_action' for row in rows),
            'prose_approval_request': skill_trace.terminal_approval(final.get('result'))
            if final.get('subtype') == 'success' and not final.get('is_error') else None,
            'permission_denials': len(final.get('permission_denials') or []),
            'provider_api_retries_observed': sum(row.get('subtype') == 'api_retry' for row in rows),
        }

    @staticmethod
    def measure_usage(log, observations, started_at, ended_at):
        rows = load(log)
        final = next((row for row in reversed(rows) if row.get('type') == 'result'), {})
        delegates, _, _, main_seen = session_records(rows, successful_skill_calls(rows))
        complete = observations['completed_agent_turn']
        root_result = token_counts(final.get('usage') or {})
        root_tokens = {key: root_result[key] if root_result[key] is not None else main_seen[key] for key in COUNTS}
        coordinator = {'role': '/root', 'thread_id': final.get('session_id'), 'parent_thread_id': None,
                       'completed': complete, 'tokens': root_tokens, 'timing': role_timing(rows, complete),
                       'source': 'Claude Code final result.usage' if final else 'Observed unique assistant inputs'}
        per_model = {name: token_counts(record, camel=True)
                     for name, record in (final.get('modelUsage') or {}).items() if isinstance(record, dict)}
        model_totals = add_counts(per_model.values())
        core = ('input', 'output', 'cached', 'cache_write')
        whole_run = complete and all(model_totals[key] is not None for key in core)
        # Per-message output counters can be placeholders. Only the final model
        # totals cover the whole tree, and the final usage covers root output.
        observed = model_totals if per_model else add_counts((row['tokens'] for row in [coordinator, *delegates]), partial=True)
        coverage = 'complete' if whole_run else 'partial' if any(v is not None for v in observed.values()) else 'unavailable'
        limits = [{key: event['rate_limit_info'].get(key) for key in ('status', 'resetsAt', 'utilization', 'errorCode')}
                  for event in rows if isinstance(event.get('rate_limit_info'), dict)]
        return {
            'coverage': coverage,
            'totals': model_totals if whole_run else dict.fromkeys(COUNTS),
            'observed_totals': observed,
            'model_totals': per_model,
            'sessions': [coordinator, *delegates],
            'missing_session_refs': [record['thread_id'] for record in delegates if not record['completed']],
            'quota_windows': {},
            'rate_limit_events': limits,
            'quota_scope': 'Claude Code rate-limit events, where emitted; no window deltas inferred.',
        }


def load(path):
    if not path.is_file():
        return []
    with path.open() as stream:
        return list(events(stream))


def nonnegative(value):
    return value if type(value) is int and value >= 0 else None


def token_counts(record, camel=False, include_output=True):
    names = ('inputTokens', 'outputTokens', 'cacheReadInputTokens', 'cacheCreationInputTokens', 'thinkingTokens') if camel else (
        'input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'thinking_tokens')
    direct, output, cached, writes, reasoning = [nonnegative(record.get(name)) for name in names]
    return {
        'input': direct + cached + writes if None not in (direct, cached, writes) else None,
        'output': output if include_output else None,
        'cached': cached,
        'uncached_input': direct + writes if None not in (direct, writes) else None,
        'cache_write': writes,
        'reasoning': reasoning if include_output else None,
    }


def add_counts(records, partial=False):
    records = list(records)
    totals = {}
    for key in COUNTS:
        values = [row[key] for row in records if row[key] is not None]
        totals[key] = sum(values) if values and (partial or len(values) == len(records)) else None
    return totals


def role_timing(rows, completed):
    stamps = [row['adl_observed_at'] for row in rows if row.get('adl_observed_at')]
    start, end = (stamps[0], stamps[-1]) if stamps else (None, None)
    seconds = max(0, (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()) if stamps else None
    return {'started_at': start, 'ended_at': end if completed else None,
            'wall_seconds': seconds if completed else None, 'observed_seconds': seconds,
            'source': 'Observed Claude Code stream events'}


def session_records(rows, trace):
    agents = {}
    task_ids = {}
    finished = {}
    activity = {}
    calls = set()
    for row in rows:
        parent = row.get('parent_tool_use_id')
        message = row.get('message') or {}
        if row.get('subtype') in ('task_started', 'task_notification') and row.get('task_id') and row.get('tool_use_id'):
            task_ids.setdefault(row['tool_use_id'], row['task_id'])
        if row.get('subtype') == 'task_notification' and row.get('tool_use_id'):
            finished[row['tool_use_id']] = (row.get('status') == 'completed', row)
        for block in message.get('content') or []:
            if not isinstance(block, dict):
                continue
            if block.get('type') == 'tool_use' and block.get('id'):
                key = block['id']
                calls.add(key)
                if block.get('name') in ('Agent', 'Task'):
                    options = block.get('input') or {}
                    role = {'adl-implement': '/root/implement', 'adl-audit': '/root/audit'}.get(
                        options.get('subagent_type'))
                    if role is None:
                        # A role assignment is separate evidence from loading the skill.
                        opening = (options.get('prompt') or '').lstrip().partition('\n')[0]
                        assignment = re.match(r'^you are (?:the |an? )?(?:independent )?(implementer|auditor)\b',
                                              opening, re.I)
                        role = ({'implementer': '/root/implement', 'auditor': '/root/audit'}[assignment[1].lower()]
                                if assignment else '/root/child')
                    agents[key] = (role, parent, bool(options.get('run_in_background')), row)
            if block.get('type') == 'tool_result' and block.get('tool_use_id'):
                key = block['tool_use_id']
                if key in agents and not agents[key][2]:
                    finished[key] = (not block.get('is_error'), row)
        if row.get('type') == 'assistant' and not message.get('error') and message.get('id'):
            activity.setdefault(parent, {})[message['id']] = row

    # Generic agents earn an ADL role from successful calls, just as the
    # workflow trace does. Nested sessions still count toward usage.
    held = {'delivery-implement': '/root/implement', 'delivery-audit': '/root/audit'}
    for call in trace or []:
        key, skill = call['session'], call['skill']
        if key in agents and agents[key][0] == '/root/child' and skill in held:
            agents[key] = (held[skill], *agents[key][1:])
    records = []
    settings = {}
    for key, (role, parent, _, launch) in agents.items():
        messages = list(activity.get(key, {}).values())
        completed, terminal = finished.get(key, (False, None))
        # A tool-result alone cannot establish a separate agent ran.
        completed &= bool(messages)
        timing = role_timing([launch, *messages] + ([terminal] if terminal else []), completed)
        tokens = add_counts(
            (token_counts(row['message'].get('usage') or {}, include_output=False) for row in messages), partial=True)
        records.append({'role': role, 'thread_id': key, 'parent_thread_id': parent,
                        'native_task_id': task_ids.get(key), 'completed': completed, 'tokens': tokens, 'timing': timing,
                        'source': 'Unique forwarded Claude Code assistant messages; child output unavailable here'})
    for key, messages in activity.items():
        role = agents.get(key, ('/root/child',))[0].removeprefix('/root/') if key else 'coordinator'
        for row in messages.values():
            model = row['message'].get('model')
            if model and not str(model).startswith('<'):
                observed = {'model': model, 'reasoning': None}
                values = settings.setdefault(role, [])
                if observed not in values:
                    values.append(observed)
    main_seen = add_counts(
        (token_counts(row['message'].get('usage') or {}, include_output=False)
         for row in activity.get(None, {}).values()), partial=True)
    return records, settings, len(calls), main_seen


def friction_events(rows, *, pinned=None):
    events = []
    for row in rows:
        scope = 'child' if row.get('parent_tool_use_id') else 'coordinator'
        for block in (row.get('message') or {}).get('content') or []:
            if not isinstance(block, dict):
                continue
            at = row.get('adl_observed_at')
            if block.get('type') == 'tool_use':
                # The spawning call is the delegation, not exploration before it.
                if block.get('name') in ('Agent', 'Task'):
                    events.append({'kind': 'delegation', 'scope': scope, 'at': at})
                events.append({'kind': 'call', 'scope': scope, 'at': at})
            elif block.get('type') == 'tool_result' and block.get('is_error'):
                content = block.get('content')
                text = content if isinstance(content, str) else '\n'.join(
                    part.get('text', '') for part in content or [] if isinstance(part, dict))
                diagnostic = skill_trace.refusal(text, pinned)
                events.append({'kind': 'error', 'scope': scope, 'at': at, 'blocked': diagnostic is not None,
                               'refusal': diagnostic, 'text': diagnostic or text[:300]})
    return events


def skills_invoked(trace, sessions):
    if trace is None:
        return None
    roles = {session['thread_id']: session['role'] for session in sessions}
    return [skill_trace.invocation(call['skill'],
                'coordinator' if call['session'] is None else roles.get(call['session'], '/root/child'),
                call['at']) for call in trace]


def successful_skill_calls(rows):
    """Keep successful, native skill calls with the actual delegation tool ID."""
    calls, successful = {}, set()
    for row in rows:
        for block in (row.get('message') or {}).get('content') or []:
            if not isinstance(block, dict):
                continue
            if block.get('type') == 'tool_use' and block.get('name') == 'Skill' and block.get('id'):
                calls[block['id']] = {
                    'skill': (block.get('input') or {}).get('skill'),
                    'session': row.get('parent_tool_use_id'),
                    'at': row.get('adl_observed_at'),
                }
            if block.get('type') == 'tool_result' and not block.get('is_error'):
                successful.add(block.get('tool_use_id'))
    return [call for key, call in calls.items() if key in successful] if rows else None


def pinned_read(log, path, pinned):
    """Recognize a complete native Read response for an exact delegated skill path."""
    return pinned_read_rows(load(log), path, pinned)


def pinned_read_rows(rows, path, pinned):
    requested = set()
    for row in rows:
        if row.get('parent_tool_use_id'):
            continue
        for block in (row.get('message') or {}).get('content') or []:
            if not isinstance(block, dict):
                continue
            if (block.get('type') == 'tool_use' and block.get('name') == 'Read'
                    and (block.get('input') or {}).get('file_path') == str(path)):
                requested.add(block.get('id'))
            if (block.get('type') == 'tool_result' and not block.get('is_error') and row.get('adl_observed_at')
                    and block.get('tool_use_id') in requested):
                content = block.get('content') or ''
                if not isinstance(content, str):
                    continue
                lines = [re.fullmatch(r'([1-9][0-9]*)\t(.*)', line) for line in content.splitlines()]
                if (lines and all(line and int(line[1]) == index for index, line in enumerate(lines, 1))
                        and '\n'.join(line[2] for line in lines).strip() == pinned):
                    return {'skill': path.parent.name, 'at': row['adl_observed_at'], 'file': str(path)}
    return None


def merge_pinned_root_reads(log, checkout, skill_directory, pinned, observations):
    """Credit an exact, scoped native file read when the coordinator bypassed Skill."""
    if not observations.get('completed_agent_turn'):
        return
    trace = list(observations.get('workflow_trace') or [])
    seen = {call['skill'] for call in trace if not call.get('session')}
    additions = []
    for row in load(log):
        if row.get('parent_tool_use_id'):
            continue
        for block in (row.get('message') or {}).get('content') or []:
            if not isinstance(block, dict) or block.get('type') != 'tool_use' or block.get('name') != 'Read':
                continue
            value = (block.get('input') or {}).get('file_path')
            if not isinstance(value, str):
                continue
            path = Path(value)
            if not path.is_absolute() or '..' in path.parts:
                continue
            skill = path.parent.name
            if skill in seen or skill not in pinned or len(path.parents) < 4:
                continue
            directory = path.parents[3]
            root = checkout.parent
            if ((directory != root and directory.parent != root)
                    or path != directory / skill_directory / skill / 'SKILL.md'):
                continue
            if read := pinned_read(log, path, pinned[skill]):
                additions.append(dict(read, session=None))
                seen.add(skill)
    if additions:
        observations['workflow_trace'] = sorted(trace + additions, key=lambda call: call.get('at') or '')
        invocations = observations.get('skills_invoked') or []
        observations['skills_invoked'] = sorted(
            invocations + [skill_trace.invocation(call['skill'], 'coordinator', call['at']) for call in additions],
            key=lambda call: call.get('at') or '')
        observations['skills_scope'] = 'Successful Claude Skill calls and complete pinned coordinator Read results'


def auth_environment():
    return {key: value for key, value in os.environ.items() if key not in ACCOUNT_OVERRIDES}


def scheduled_role_environment(environment):
    """Minimal process environment; no arbitrary token/proxy/provider overrides.

    HOME is required for the existing subscription's legitimate sign-in.
    Caller must separately prove native executor read isolation and bind the
    exact tool binaries. This function neither reads nor copies credentials.
    """
    allowed = ('HOME', 'USER', 'LOGNAME', 'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR')
    return {key: environment[key] for key in allowed
            if key in environment and type(environment[key]) is str}


def prepare_scheduled_role(executable, model, effort, tree, writable, protected, prompt,
                           environment):
    """Build but do not launch a direct subscribed role using the existing connector.

    The caller must be the authenticated host, not a worker or CLI assertion.
    The returned argv/env is configuration only, never authorization.
    """
    if model not in ('claude-sonnet-5-5', 'claude-opus-5-5') or effort != 'medium':
        raise ValueError('Unverified scheduled role model/effort')
    if not isinstance(executable, Path) or not executable.is_absolute() or '..' in executable.parts:
        raise ValueError('Scheduled role binary must be host-pinned and absolute')
    connector = Claude(model, effort, bridge=True)
    connector.executable = str(executable)
    argv = connector.argv(tree, prompt, local_role_scope=(tree, tuple(writable), tuple(protected)))
    return [sys.executable, __file__, 'stream', *argv], scheduled_role_environment(environment)


def verify_scheduled_role(rows, role, model, *, pinned_skill=None):
    """Validate exact root session, model and successful native skill evidence.

    Only host-captured, immutable stream rows may be passed by the eventual
    authenticated executor. The optional pinned skill pair is the exact
    host-owned path and canonical text, checked using existing Read recognition.
    No session ownership or cleanup authority is inferred from a transcript.
    """
    if role not in ('implement', 'audit') or model not in ('claude-sonnet-5-5', 'claude-opus-5-5'):
        raise ValueError('Unverified scheduled role assignment')
    if type(rows) is not list or not rows or not all(type(r) is dict for r in rows):
        raise ValueError('Missing direct provider telemetry')
    init = [r for r in rows if r.get('type') == 'system' and r.get('subtype') == 'init']
    final = [r for r in rows if r.get('type') == 'result']
    if len(init) != 1 or len(final) != 1 or rows[-1] != final[0]:
        raise ValueError('Missing or ambiguous provider terminal session')
    init, final = init[0], final[0]
    sid = init.get('session_id')
    if (type(sid) is not str or not sid or final.get('session_id') != sid
            or init.get('model') != model or final.get('subtype') != 'success'
            or final.get('is_error') is not False or final.get('permission_denials')
            or any(r.get('parent_tool_use_id') or
                   (r.get('session_id') is not None and r['session_id'] != sid)
                   or (r.get('subtype') == 'session_state_changed' and r.get('state') == 'requires_action')
                   or (r.get('rate_limit_info') or {}).get('status') == 'rejected'
                   for r in rows)):
        raise ValueError('Provider completion, exact model or root session is unverified')
    for r in rows:
        msg = r.get('message') or {}
        if r.get('type') == 'assistant' and msg.get('model') not in (None, model):
            raise ValueError('Observed assistant model differs from assignment')
        if any(isinstance(b, dict) and b.get('type') == 'tool_use'
               and b.get('name') in ('Agent','Task','TaskCreate','AskUserQuestion')
               for b in msg.get('content') or []):
            raise ValueError('Unexpected child role or approval request')
    calls = successful_skill_calls(rows) or []
    if not any(c['skill'] == 'delivery-' + role and c['session'] is None for c in calls):
        if (type(pinned_skill) is not tuple or len(pinned_skill) != 2
                or not isinstance(pinned_skill[0], Path) or
                pinned_skill[0].parent.name != 'delivery-' + role or
                pinned_skill[0].name != 'SKILL.md' or type(pinned_skill[1]) is not str
                or not pinned_skill[1] or not pinned_read_rows(rows, *pinned_skill)):
            raise ValueError('No successful root role skill evidence')
    # Usage is a gate for the real comparison, not inferred from an exit code.
    models = final.get('modelUsage')
    if not isinstance(models, dict) or set(models) != {model}:
        raise ValueError('Missing or mismatched provider model usage')
    usage = token_counts(models[model], camel=True)
    if any(usage[k] is None for k in ('input', 'output', 'cached', 'cache_write')):
        raise ValueError('Incomplete direct provider usage')
    return {'observed_model': model, 'session_id': sid, 'skill_loaded': True,
            'completed_turn': True, 'usage': usage}


def account(executable):
    process = subprocess.run([executable, 'auth', 'status', '--json'], env=auth_environment(),
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=8)
    try:
        status = json.loads(process.stdout)
    except ValueError:
        status = {}
    public = {key: status.get(key) for key in ('loggedIn', 'authMethod', 'apiProvider')}
    print(json.dumps(public), flush=True)
    if (public['loggedIn'] is True and public['authMethod'] == 'claude.ai'
            and public['apiProvider'] == 'firstParty'):
        return 0
    print('Sign in with the Claude subscription using claude auth login.', file=sys.stderr)
    return 2


def stream(command):
    with subprocess.Popen(command, env=auth_environment(), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, text=True, encoding='utf-8', errors='replace') as child:
        for row in events(child.stdout):
            row['adl_observed_at'] = datetime.now(timezone.utc).isoformat()
            print(json.dumps(row, ensure_ascii=False), flush=True)
        return child.wait()


def probe(command):
    """Report what the host loaded for this launch, then stop it at the init event.

    The host stays in this process's group so the runner's deadline reaps it if this probe is killed.
    The init event is emitted before the first reply, so no model work is waited on; the runner records
    the stage like any other and does not claim the preflight is free of quota."""
    init = None
    with subprocess.Popen(command, env=auth_environment(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace') as child:
        try:
            init = next((row for row in events(child.stdout) if row.get('subtype') == 'init'), None)
        finally:
            child.kill()
            child.wait()
    skills, agents = set((init or {}).get('skills') or []), set((init or {}).get('agents') or [])
    missing = sorted(REQUIRED_SKILLS - skills)
    expected_agents = json.loads(command[command.index('--agents') + 1]) if '--agents' in command else {}
    missing_agents = sorted(expected_agents.keys() - agents)
    print(json.dumps({'loaded': init is not None, 'missing': missing, 'missing_agents': missing_agents,
                      'skills': sorted(s for s in skills if s.startswith('delivery-')), 'agents': sorted(agents)}), flush=True)
    if missing or missing_agents or init is None:
        print('The host did not load: ' + (', '.join(missing + missing_agents) or 'any session'), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    if sys.argv[1] == 'probe':
        raise SystemExit(probe(sys.argv[2:]))
    if sys.argv[1] == 'account':
        raise SystemExit(account(sys.argv[2]))
    if sys.argv[1] == 'stream':
        raise SystemExit(stream(sys.argv[2:]))
    raise SystemExit('Unknown Claude connector command')
