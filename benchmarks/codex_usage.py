"""Token and quota evidence from the Codex rollouts belonging to one run."""
import datetime as dt
import json
import os
from pathlib import Path
import re


FIELDS = {
    'input': 'input_tokens',
    'cached': 'cached_input_tokens',
    'cache_write': 'cache_write_input_tokens',
    'output': 'output_tokens',
    'reasoning': 'reasoning_output_tokens',
}
REQUIRED = ('input', 'cached', 'output')


def timestamp(value):
    return dt.datetime.fromisoformat(value.replace('Z', '+00:00'))


def events(stream):
    for line in stream:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def session_index(root, start, end):
    sessions = {}
    day = start.astimezone().date()
    last = end.astimezone().date()
    while day <= last:
        for path in (root / day.strftime('%Y/%m/%d')).glob('rollout-*.jsonl'):
            try:
                with path.open() as stream:
                    first = next(events(stream), {})
                if first.get('type') != 'session_meta':
                    continue
                meta = first['payload']
                created = first.get('timestamp') or meta.get('timestamp')
                if created and not start <= timestamp(created) <= end:
                    continue
                source = meta.get('source')
                spawn = source.get('subagent', {}).get('thread_spawn', {}) if isinstance(source, dict) else {}
                sessions[meta['id']] = (path, spawn.get('parent_thread_id'), spawn.get('agent_path'))
            except (OSError, KeyError, ValueError, TypeError, AttributeError):
                continue
        day += dt.timedelta(days=1)
    return sessions


def session_usage(path, thread, start, end, is_child):
    explicit = None
    fallback = None
    quota = []
    completed = False
    spawn_calls = set()
    children = set()
    first_start = None
    last_seen = None
    last_terminal = None
    completed_turns = 0
    interrupted_turns = 0
    with path.open() as stream:
        for event in events(stream):
            try:
                at = timestamp(event['timestamp'])
            except (KeyError, TypeError, ValueError):
                continue
            if not start <= at <= end:
                continue
            last_seen = at
            payload = event.get('payload', {})
            if not isinstance(payload, dict):
                continue
            kind = payload.get('type')
            if event.get('type') == 'token_usage_record' and payload.get('thread_id') == thread:
                if isinstance(payload.get('thread_token_usage'), dict):
                    explicit = (at, payload['thread_token_usage'], 'thread_token_usage')
            elif event.get('type') == 'event_msg':
                if kind == 'token_count':
                    info = payload.get('info') or {}
                    if isinstance(info.get('total_token_usage'), dict):
                        fallback = (at, info['total_token_usage'], 'total_token_usage')
                    limits = payload.get('rate_limits') or {}
                    for name in ('primary', 'secondary'):
                        limit = limits.get(name) or {}
                        if all(isinstance(limit.get(key), (int, float)) for key in
                               ('used_percent', 'window_minutes', 'resets_at')):
                            quota.append((at, str(limits.get('limit_id') or 'unknown'), limit))
                elif kind in ('task_started', 'turn_aborted', 'task_complete'):
                    # Children may copy the parent's initial turn and then abort
                    # that copy. It is not work performed by this child.
                    if is_child and payload.get('root_turn_id') and payload.get('turn_id') == payload['root_turn_id']:
                        continue
                    completed = kind == 'task_complete'
                    if kind == 'task_started' and first_start is None:
                        first_start = at
                    elif kind == 'task_complete':
                        last_terminal = at
                        completed_turns += 1
                    elif kind == 'turn_aborted':
                        interrupted_turns += 1
            elif event.get('type') == 'response_item':
                if kind == 'function_call' and payload.get('name') == 'spawn_agent':
                    spawn_calls.add(payload.get('call_id'))
                elif kind == 'function_call_output' and payload.get('call_id') in spawn_calls:
                    try:
                        output = json.loads(payload.get('output', ''))
                    except (ValueError, TypeError):
                        continue
                    if isinstance(output, dict):
                        child = output.get('task_name') or output.get('agent_id')
                        if isinstance(child, str):
                            children.add(child)
    # A typed record is scoped to this thread. The event stream is a fallback
    # for releases that only emit cumulative token_count snapshots.
    latest = explicit or fallback
    terminal = last_terminal if completed and first_start and last_terminal and last_terminal >= first_start else None
    observed = terminal or last_seen
    timing = {
        'started_at': first_start.isoformat() if first_start else None,
        'ended_at': terminal.isoformat() if terminal else None,
        'wall_seconds': round((terminal - first_start).total_seconds(), 6) if terminal else None,
        'observed_seconds': round((observed - first_start).total_seconds(), 6) if first_start and observed else None,
        'completed_turns': completed_turns,
        'interrupted_turns': interrupted_turns,
        'source': 'Codex session lifecycle events',
    }
    return latest, completed, children, quota, timing


def quota_windows(samples):
    windows = {}
    for at, limit_id, limit in sorted(samples, key=lambda row: row[0]):
        key = f'{limit_id}/{limit["window_minutes"]}'
        current = {'observed_at': at.isoformat(), 'used_percent': limit['used_percent'],
                   'resets_at': limit['resets_at']}
        window = windows.setdefault(key, {'first': current})
        window['last'] = current
    for window in windows.values():
        first, last = window['first'], window['last']
        window['delta_percentage_points'] = (
            round(last['used_percent'] - first['used_percent'], 6)
            if first['observed_at'] != last['observed_at']
            and first['resets_at'] == last['resets_at']
            and last['used_percent'] >= first['used_percent'] else None
        )
    return windows


def normalized(usage):
    return {
        name: value if type(value := usage.get(field)) is int and value >= 0 else None
        for name, field in FIELDS.items()
    }


def collect(log, root_tokens, expected, started_at, ended_at, completed_root, sessions_root=None):
    thread_id = None
    if log.is_file():
        with log.open() as stream:
            thread_id = next((event.get('thread_id') for event in events(stream)
                              if event.get('type') == 'thread.started'), None)
    start, end = timestamp(started_at), timestamp(ended_at)
    root = sessions_root or Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')) / 'sessions'
    index = session_index(root, start, end) if isinstance(thread_id, str) and re.fullmatch(r'[a-f0-9-]{36}', thread_id) else {}
    pending = [thread_id]
    found = {}
    samples = []
    expected = set(expected)
    while pending:
        thread = pending.pop()
        if thread in found:
            continue
        path, parent, role = index.get(thread, (None, None, None))
        if thread == thread_id:
            role = '/root'
        latest, completed, timing = None, False, None
        if path:
            try:
                latest, completed, spawned, quota, timing = session_usage(path, thread, start, end, thread != thread_id)
            except OSError:
                pass
            else:
                expected.update(spawned)
                samples.extend(quota)
        tokens = normalized(latest[1]) if latest else dict.fromkeys(FIELDS)
        source = latest[2] if latest else None
        if thread == thread_id:
            # A local task_complete can also close a failed CLI turn.
            completed = completed_root
            if timing and not completed:
                timing.update(ended_at=None, wall_seconds=None)
            if completed and root_tokens and any(root_tokens.get(key) is not None for key in REQUIRED):
                for key in ('input', 'cached', 'output', 'reasoning'):
                    if root_tokens.get(key) is not None:
                        tokens[key] = root_tokens[key]
                source = 'root turn.completed, supplemented by local rollout' if latest else 'root turn.completed'
        found[thread] = {'role': role, 'thread_id': thread, 'parent_thread_id': parent,
                         'completed': completed, 'tokens': tokens, 'source': source, 'timing': timing,
                         'observed_at': latest[0].isoformat() if latest else None}
        if thread is not None:
            pending.extend(child for child, (_, owner, _) in index.items() if owner == thread)

    sessions = sorted(found.values(), key=lambda session: (session['role'] or '', session['thread_id'] or ''))
    known = {item for record in sessions for item in (record['thread_id'], record['role'])}
    missing = sorted(expected - known)
    observed = {}
    for key in FIELDS:
        values = [session['tokens'][key] for session in sessions if session['tokens'][key] is not None]
        observed[key] = sum(values) if values else None
    uncached = [
        row['tokens']['input'] - row['tokens']['cached'] for row in sessions
        if row['tokens']['input'] is not None and row['tokens']['cached'] is not None
        and row['tokens']['cached'] <= row['tokens']['input']
    ]
    observed['uncached_input'] = sum(uncached) if uncached else None

    complete = not missing and all(
        row['completed'] and all(row['tokens'][key] is not None for key in REQUIRED)
        and row['tokens']['cached'] <= row['tokens']['input'] for row in sessions
    )
    coverage = 'complete' if complete else 'partial' if any(value is not None for value in observed.values()) else 'unavailable'
    totals = {key: observed[key] if complete and all(row['tokens'][key] is not None for row in sessions) else None
              for key in FIELDS}
    totals['uncached_input'] = observed['uncached_input'] if complete else None
    return {'coverage': coverage, 'totals': totals, 'observed_totals': observed, 'sessions': sessions,
            'missing_session_refs': missing, 'quota_windows': quota_windows(samples),
            'quota_scope': 'Account-wide snapshots during the measured run; other activity may contribute.'}
