"""Codex CLI provider add-on for delivery-loop's launcher."""
import json
import re
import shutil

SESSION_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,79}')


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _one_line(value):
    return ' '.join(str(value or '').split())[:500]


def _rows(output):
    for line in output.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def settings_dirs():
    return ('.codex',)


def guarded_paths():
    return ()


def sandbox_note():
    return ''


def chat_session_env():
    return ('CODEX_THREAD_ID', True)


def skill_instruction(role):
    return f'Load and follow the delivery-{role} skill'


def prepare(state):
    return None


def command(prompt, tree, writable, protected, model=None, effort=None, schema=None, schema_json=None, resume=None,
            context=None):
    argv = [shutil.which('codex') or 'codex', '-a', 'never', 'exec', *(['resume'] if resume else []), '--json',
            *([] if resume else ['-C', str(tree)]), '-c', 'sandbox_mode="workspace-write"',
            '-c', f'sandbox_workspace_write.writable_roots={json.dumps(writable)}']
    argv += ['-m', model] if model else []
    argv += ['-c', f'model_reasoning_effort={json.dumps(effort)}'] if effort else []
    argv += ['--output-schema', str(schema)] if schema else []
    return argv + ([resume] if resume else []) + [prompt]


def observe(output, role):
    skill = 'delivery-' + role
    session, denied, requests, last = None, [], [], ''
    for row in _rows(output):
        if session is None:
            found = row.get('thread_id')
            if isinstance(found, str) and SESSION_ID.fullmatch(found):
                session = found
        item = _mapping(row.get('item'))
        if item.get('status') == 'declined':
            denied.append(str(item.get('type') or ''))
            requests.append((item.get('type'), item.get('command')))
        if item.get('type') == 'agent_message':
            text = item.get('text')
            if isinstance(text, str) and text:
                last = text
    skill_loaded = bool(re.search(rf'{skill}/SKILL\.md', '\n'.join(output.splitlines())))
    return {'session': session, 'observed_model': None, 'skill_loaded': skill_loaded, 'completed_turn': None,
            'denied_actions': sorted(set(filter(None, denied))),
            'denied_requests': [{'action': _one_line(a), 'command': _one_line(c)} for a, c in requests][:10],
            'final_message': last, 'final_answer': last}


def finish(context, output):
    return [], None


def cleanup(state):
    pass
