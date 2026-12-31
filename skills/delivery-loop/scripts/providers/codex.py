"""Codex CLI provider add-on for delivery-loop's launcher."""
import json
import shutil

from . import shared

SETTINGS_DIRS = ('.codex',)
SANDBOX_NOTE = ''
CHAT_SESSION_ENV = ('CODEX_THREAD_ID', True)
# Off for the sessions started here, whatever the user's own Codex settings say: a JavaScript runner outside the
# sandbox settings below, memories of other sessions, control of the screen, and the apps connected to the account. A server needs a command even when it
# is off, or Codex refuses to start where it is not set up. Quotes around a plugin's name would make Codex ignore it.
EXTRAS_OFF = ('features.memories=false', 'features.computer_use=false', 'features.apps=false',
              'mcp_servers.node_repl.command="node_repl"', 'mcp_servers.node_repl.enabled=false',
              'mcp_servers.computer-use.command="computer-use"', 'mcp_servers.computer-use.enabled=false',
              'plugins.computer-use@openai-bundled.enabled=false',
              'plugins.unified-computer-use@openai-bundled.enabled=false')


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
    argv += [part for setting in EXTRAS_OFF for part in ('-c', setting)]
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
    skill_loaded = f'{skill}/SKILL.md' in output or shared.skill_read(skill, output)
    return {'session': session, 'observed_model': None, 'skill_loaded': skill_loaded, 'completed_turn': None,
            'denied_actions': sorted(set(filter(None, denied))),
            'denied_requests': [{'action': shared.one_line(a), 'command': shared.one_line(c)}
                                for a, c in requests][:10],
            'final_message': last, 'final_answer': last}


def finish(context, output):
    return [], None


def cleanup(state):
    pass
