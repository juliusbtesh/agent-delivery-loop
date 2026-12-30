"""Codex CLI provider add-on for delivery-loop's launcher."""
import json
import re
import shutil

from . import shared

SETTINGS_DIRS = ('.codex',)
SANDBOX_NOTE = ''
CHAT_SESSION_ENV = ('CODEX_THREAD_ID', True)


def guarded_paths():
    return ()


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
    for row in shared.rows(output):
        if session is None:
            session = shared.session_id(row.get('thread_id'))
        item = shared.mapping(row.get('item'))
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
            'denied_requests': [{'action': shared.one_line(a), 'command': shared.one_line(c)}
                                for a, c in requests][:10],
            'final_message': last, 'final_answer': last}


def finish(context, output):
    return [], None


def cleanup(state):
    pass
