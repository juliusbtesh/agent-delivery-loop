"""Antigravity CLI launch and evidence from its native conversation records."""
import json
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

from audit_history import VERDICT, metadata_values, named_audit_commit
from claude_connector import Claude
from codex_usage import events
from connectors import promotion_records, codex_role
import skill_trace

MODEL = 'gemini-4-hydrogen-low'
COUNTS = {'input': 'input_tokens', 'output': 'output_tokens', 'cached': 'cache_read_tokens'}
SESSION = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')


def json_lines(path):
    if not path.is_file():
        return []
    with path.open(errors='replace') as stream:
        return list(events(stream))


def provider_children(rows):
    """Identify sessions by native spawn results, never by the model's summary."""
    children = {}
    for row in rows:
        for child in (row.get('step_update', {}).get('subagent_info') or {}).get('subagents', []):
            ident = child.get('conversation_id') or ''
            if SESSION.fullmatch(ident):
                children[ident] = child.get('role')
        text = row.get('content') or ''
        if row.get('status') != 'DONE' or row.get('type') != 'GENERIC' or 'Created the following subagent:' not in text:
            continue
        try:
            value, _ = json.JSONDecoder().raw_decode(text.split('Created the following subagent:', 1)[1].lstrip())
        except ValueError:
            continue
        ident = value.get('conversationId', '') if isinstance(value, dict) else ''
        if SESSION.fullmatch(ident):
            children.setdefault(ident, value.get('role'))
    return children


def transcript_usage(rows):
    invocations = [row for row in rows if row.get('type') == 'PLANNER_RESPONSE']
    if not invocations or not all(type(row.get(k)) is int and row[k] >= 0 for row in invocations for k in COUNTS.values()):
        return None
    totals = {k: sum(row[field] for row in invocations) for k, field in COUNTS.items()}
    # Native Hydrogen transcript input excludes the separately reported cache reads.
    uncached = totals['input']
    totals['input'] += totals['cached']
    return dict(totals, uncached_input=uncached, reasoning=None, cache_write=None)


def tool_results(rows):
    for index, row in enumerate(rows):
        calls = row.get('tool_calls') or []
        outputs = rows[index + 1:index + 1 + len(calls)]
        if len(outputs) == len(calls) and all(out.get('type') == 'GENERIC' for out in outputs):
            yield from zip(calls, outputs)


def file_call_path(call, checkout):
    if call['name'] not in ('read_file', 'view_file'):
        return None
    args = call.get('args') or {}
    value = args.get('Path') or args.get('AbsolutePath')
    if not isinstance(value, str):
        return None
    if value.startswith('"'):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    path = Path(unquote(urlsplit(value).path))
    path = checkout / path if not path.is_absolute() else path
    return path if path.is_relative_to(checkout.parent) and '..' not in path.parts else None


def observed_skills(rows, checkout, pinned, contains_full_result=None):
    for call, result in tool_results(rows):
        path = file_call_path(call, checkout)
        if path is None or result.get('status') != 'DONE' or not result.get('created_at'):
            continue
        name = path.parent.name
        directory = path.parents[3] if len(path.parents) > 3 else None
        if name not in pinned or directory is None or path != directory / '.agents/skills' / name / 'SKILL.md':
            continue
        text = result.get('content') or ''
        body = '\n'.join(match[1] for line in text.splitlines()
                         if (match := re.fullmatch(r'\d+: ?(.*)', line)))
        if body.strip() != pinned[name]:
            lines = pinned[name].splitlines()
            if (not contains_full_result or 'content' not in (result.get('truncated_fields') or [])
                    or f'Showing lines 1-{len(lines)} of {len(lines)}' not in text):
                continue
            numbered = '\n'.join(f'{number}: {line}' for number, line in enumerate(lines, 1))
            if not contains_full_result(result['step_index'], numbered.encode()):
                continue
        yield {'skill': name, 'at': result['created_at'], 'file': str(path), 'worktree': str(directory)}


def observed_task_worktree(rows, checkout):
    worktrees = set()
    for call, result in tool_results(rows):
        path = file_call_path(call, checkout)
        if (path is not None and result.get('status') == 'DONE' and path.suffix == '.md'
                and path.parent.name == 'dispatch' and path.parent.parent.name == '.agent-delivery'):
            tree = path.parents[2]
            if tree != checkout and tree.parent == checkout.parent:
                worktrees.add(tree)
    return str(worktrees.pop()) if len(worktrees) == 1 else None


def read_skill_records(state, ident, rows, checkout, pinned):
    native = state / 'conversations' / f'{ident}.db'
    if native.is_file():
        for query in ('?mode=ro', '?mode=ro&immutable=1'):
            try:
                with sqlite3.connect(native.as_uri()+query, uri=True) as db:
                    def contains(step, value):
                        return bool(db.execute('SELECT 1 FROM steps WHERE idx = ? AND instr(step_payload, ?) > 0',
                                               (step, value)).fetchone())
                    reads = list(observed_skills(rows, checkout, pinned, contains))
                    if reads:
                        return reads
            except sqlite3.Error:
                continue
    return list(observed_skills(rows, checkout, pinned))


def audit_candidate(message):
    """Read closure metadata from the completed audit turn, including inline verdicts."""
    clean = re.sub(r'`|\*\*|__', '', message).strip()
    opening = clean.splitlines()[0].lstrip('# *-') if clean else ''
    reported = re.findall(r'\b(?:verdict|outcome|result):\s*'
                          r'(accepted|rejected|remediation needed|cannot verify)\b', clean, re.I)
    if reported and any(verdict.lower() != 'accepted' for verdict in reported):
        return None
    leading = VERDICT.match(opening)
    round_acceptance = re.match(r'^audit round \d+ complete:\s*accepted\b', opening, re.I)
    if not reported and not round_acceptance and not (leading and leading[1].lower() == 'accepted'):
        return None
    explicit = named_audit_commit(message)
    if explicit is None and metadata_values(message, 'commit', 'accepted commit', 'feature commit'):
        return None
    inline = re.search(r'\baccepted\s*(?:\(\s*|,\s*committed as\s+|commit\s+)'
                       r'([0-9a-f]{7,64})\b', clean, re.I)
    inline_commit = inline[1].lower() if inline else None
    if explicit and inline_commit:
        longer, shorter = sorted((explicit, inline_commit), key=len, reverse=True)
        return longer if longer.startswith(shorter) else None
    return explicit or inline_commit


def read_sessions(root, parent, known):
    """Read only the recorded descendants of the identified run."""
    store = root / 'conversation_summaries.db'
    sessions = {}
    pending = {parent: None}
    if not store.is_file():
        return sessions
    with sqlite3.connect(store.as_uri() + '?mode=ro', uri=True) as db:
        while pending:
            ident, role = pending.popitem()
            if ident in sessions:
                continue
            snapshot = db.execute(
                'SELECT status, not_fully_idle, killed, parent_conversation_id '
                'FROM conversation_summaries WHERE conversation_id = ?', (ident,)).fetchone()
            rows = json_lines(root / 'brain' / ident / '.system_generated/logs/transcript.jsonl')
            children = provider_children(rows)
            if ident == parent:
                children.update(known)
            children.update({child: children.get(child) for (child,) in db.execute(
                'SELECT conversation_id FROM conversation_summaries WHERE parent_conversation_id = ?', (ident,))
                             if SESSION.fullmatch(child)})
            pending.update(children)
            actual_parent = snapshot[3] if snapshot else None
            complete = bool(snapshot and snapshot[:3] == ('CASCADE_RUN_STATUS_IDLE', 0, 0) and rows)
            role = codex_role(role)
            if role not in ('/root/implement', '/root/audit'):
                role = next((codex_role(word) for word in re.findall(r'[a-z]+', role.lower())
                             if codex_role(word) in ('/root/implement', '/root/audit')), role)
            sessions[ident] = (rows, complete, role, actual_parent)
    return sessions


class Antigravity:
    provider = 'google'
    product = 'antigravity-cli'
    skill_directory = '.agents/skills'

    def __init__(self, model=None, reasoning=None):
        self.executable = shutil.which('agy') or 'agy'
        self.settings = {'model': model or MODEL, 'reasoning': reasoning or 'low'}
        self.state = Path.home() / '.gemini/antigravity-cli'

    def version_command(self):
        return [self.executable, '--version']

    def account_command(self):
        return [sys.executable, __file__, 'models', self.executable, self.settings['model']]

    permission_command = staticmethod(Claude.permission_command)

    def launch(self, repo, root, prompt):
        settings = {'toolPermission': 'proceed-in-sandbox', 'allowNonWorkspaceAccess': False}
        return [self.executable, '--sandbox', '--mode', 'accept-edits', '--add-dir', str(root),
                '--settings', json.dumps(settings), '--print', prompt, '--output-format', 'stream-json',
                '--model', self.settings['model'], '--effort', self.settings['reasoning']]

    def read_observations(self, log, stderr=None):
        rows = json_lines(log)
        result = next((row.get('result') or {} for row in reversed(rows) if row.get('event') == 'result'), {})
        init = next((row for row in rows if row.get('event') == 'init'), {})
        parent = init.get('conversation_id') or result.get('conversation_id')
        tools = [row['step_update'] for row in rows if row.get('event') == 'step_update'
                 and (row.get('step_update') or {}).get('state') == 'DONE'
                 and row['step_update'].get('step_type') == 'tool']
        completed = result.get('status') in ('SUCCESS', 'OK')
        error = None if completed else result.get('error')
        settings = init.get('init') or {}
        return {
            'conversation_id': parent, 'launcher_blocker': error, 'completed_agent_turn': completed,
            'tool_calls': len(tools) if rows else None, 'approval_requested': False, 'interruptions': None,
            'independent_sessions': [], 'model_id': settings.get('model'),
            'tokens': {key: (result.get('usage') or {}).get(field) for key, field in COUNTS.items()},
            'telemetry_source': 'Antigravity terminal result; aggregation from individual transcripts',
        }

    def measure_usage(self, log, observations, started_at, ended_at):
        return None  # Session totals are collected with the scoped workflow evidence below.

    def workflow(self, log, checkout, pinned, chain, started_at, ended_at, read_git, original):
        from codex_usage import timestamp

        parent = original['conversation_id']
        if not isinstance(parent, str) or not SESSION.fullmatch(parent):
            return {}
        native = json_lines(log)
        known = provider_children(native)
        try:
            sessions = read_sessions(self.state, parent, known)
        except (OSError, sqlite3.Error):
            return {'workflow_evidence_error': 'Native Antigravity session records unavailable'}
        start, end = map(timestamp, (started_at, ended_at))
        trace, delegation, usage = [], [], []
        interruptions = {'approval': 0, 'question': 0, 'blocked': 0}
        for ident, (rows, completed, role, owner) in sessions.items():
            root = ident == parent
            completed = original['completed_agent_turn'] if root else completed
            role = 'coordinator' if root else role
            session = None if root else ident
            totals = transcript_usage(rows)
            usage.append({'role': role, 'thread_id': ident, 'parent_thread_id': owner, 'completed': completed,
                          'tokens': totals or dict.fromkeys((*COUNTS, 'uncached_input', 'reasoning', 'cache_write')),
                          'source': 'Antigravity conversation transcript'})
            for row in rows:
                for tool in row.get('tool_calls', []):
                    name = tool.get('name')
                    interruptions['approval'] += name == 'ask_permission'
                    interruptions['question'] += name in ('ask_user', 'notify_user') and (tool.get('args') or {}).get('BlockedOnUser') in (True, 'true')
                if row.get('error') and skill_trace.blocked(str(row['error'])):
                    interruptions['blocked'] += 1
            if not completed or (not root and owner != parent):
                continue
            reads = read_skill_records(self.state, ident, rows, checkout, pinned)
            worktree = observed_task_worktree(rows, checkout) if not root else None
            if not root and role not in ('/root/implement', '/root/audit'):
                roles = {'delivery-implement': '/root/implement', 'delivery-audit': '/root/audit'}
                found = {roles[read['skill']] for read in reads if read['skill'] in roles}
                role = found.pop() if len(found) == 1 else role
            if not root:
                delegation.append({'role': role, 'sessions': [ident], 'completed': completed})
            terminal = next((row for row in reversed(rows) if row.get('type') == 'PLANNER_RESPONSE'), {})
            for read in reads:
                at = timestamp(read['at'])
                if start <= at <= end:
                    trace.append((at, dict(read, session=session, role=role, task_worktree=worktree,
                                           completed_at=terminal.get('created_at')), terminal))
        trace.sort(key=lambda item: item[0])
        workflow = [(at, read) for at, read, _ in trace if read['skill'] != 'delivery-promote']
        try:
            refs = promotion_records(read_git, chain, start, end)
            integration = read_git('rev-list', '--parents', '-n', '1', f'refs/heads/{chain[0]}').split() if refs else []
        except (OSError, RuntimeError, subprocess.SubprocessError):
            refs, integration = [], []
        if refs and len(integration) == 3:
            audits = [(at, read, terminal) for at, read, terminal in trace if
                      read['role'] == '/root/audit' and read['skill'] == 'delivery-audit']
            promotes = [read for at, read, _ in trace if at < refs[0][0] and
                        read['session'] is None and read['skill'] == 'delivery-promote']
            if audits and promotes:
                audit_at, audit, terminal = audits[-1]
                candidate = audit_candidate(terminal.get('content') or '')
                task = audit['task_worktree']
                same_worktree = task and any(read['role'] == '/root/implement' and read['skill'] == 'delivery-implement'
                                             and read['task_worktree'] == task and read['completed_at']
                                             and timestamp(read['completed_at']) <= audit_at for _, read, _ in trace)
                if (candidate and same_worktree and audit['completed_at']
                        and timestamp(audit['completed_at']) < refs[0][0]):
                    try:
                        reviewed = read_git('rev-parse', '--verify', candidate + '^{commit}')
                    except (OSError, RuntimeError, subprocess.SubprocessError):
                        reviewed = None
                    if reviewed == integration[2]:
                        workflow = [(at, read) for at, read in workflow if
                                    read['role'] != '/root/audit' or read['skill'] != 'delivery-audit' or read == audit]
                        workflow.append((refs[0][0], dict(promotes[-1], audited_commit=reviewed,
                                         worktree=task, audit_session=audit['session'],
                                         audit_completed_at=audit['completed_at'], promotions=[ref for _, ref in refs])))
        coordinator = next((item['tokens'] for item in usage if item['thread_id'] == parent), {})
        terminal_tokens = original['tokens']
        root_agrees = coordinator and all(
            terminal_tokens.get(key) is not None and terminal_tokens[key] == coordinator[total_key]
            for key, total_key in (('input', 'uncached_input'), ('cached', 'cached'), ('output', 'output')))
        fully_observed = bool(root_agrees) and set(known) <= set(sessions) and all(
            item['completed'] and item['tokens']['input'] is not None for item in usage)
        keys = (*COUNTS, 'uncached_input', 'reasoning', 'cache_write')
        totals = {key: sum(item['tokens'][key] for item in usage) if fully_observed
                  and all(item['tokens'][key] is not None for item in usage) else None for key in keys}
        record = skill_trace.interruptions(approvals=interruptions['approval'],
                    questions=interruptions['question'], blocked_commands=interruptions['blocked'])
        return {
            'workflow_trace': [read for _, read in workflow] if trace else None,
            'workflow_delegation': delegation,
            'independent_sessions': [ident for entry in delegation for ident in entry['sessions']],
            'skills_invoked': [skill_trace.invocation(read['skill'], read['role'], read['at'])
                               for _, read, _ in trace],
            'skills_scope': 'Pinned complete file reads and promotion refs tied to Antigravity sessions',
            'interruptions': record if fully_observed or record['total'] else None,
            'approval_requested': bool(record['approvals']),
            'usage': {'coverage': 'complete' if fully_observed else 'partial' if usage else 'unavailable',
                      'totals': totals, 'sessions': usage},
        }


if __name__ == '__main__':
    _, action, executable, model = sys.argv
    if action != 'models':
        raise SystemExit('Unknown Antigravity preflight command')
    output = subprocess.run([executable, 'models'], capture_output=True, text=True, timeout=25)
    if output.returncode or model not in {line.split('\t', 1)[0] for line in output.stdout.splitlines()}:
        print('Antigravity CLI did not list the configured model.', file=sys.stderr)
        raise SystemExit(2)
    print(json.dumps({'model_available': model}))
