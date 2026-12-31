"""Claude Code provider add-on for delivery-loop's launcher."""
import json
import shutil

from . import shared

# Tools a delegated Claude Code session may use. No Agent: a role never launches another role.
TOOLS = 'Bash,Edit,Glob,Grep,Read,Skill,Write,TodoWrite'
# Pre-approved without a path; Edit and Write are approved only inside the task worktree.
UNSCOPED_TOOLS = ('Bash', 'Glob', 'Grep', 'Read', 'Skill', 'TodoWrite')
SETTINGS_DIRS = ('.claude',)
SANDBOX_NOTE = ''
# A tool started from Claude inherits its variable, so it counts only when no inner tool variable is set.
CHAT_SESSION_ENV = ('CLAUDE_CODE_SESSION_ID', False)


def guarded_paths():
    return ()


def skill_instruction(role):
    return f'Invoke the delivery-{role} skill by name using the Skill tool'


def prepare(state):
    return None


def command(prompt, tree, writable, protected, model=None, effort=None, schema=None, schema_json=None, resume=None,
            context=None):
    # Claude Code also opens a linked worktree's shared Git folder to sandboxed commands; the files that
    # choose the repository and its configuration stay read-only there and inside the writable folders.
    settings = {'sandbox': {'enabled': True, 'failIfUnavailable': True, 'allowUnsandboxedCommands': False,
                            'autoAllowBashIfSandboxed': True,
                            'filesystem': {'allowWrite': writable, 'denyWrite': protected}},
                'permissions': {'deny': [f'Edit(/{path})' for path in protected]}}
    # File tools write only inside the task worktree; everything else in dontAsk mode is refused.
    allowed = [*UNSCOPED_TOOLS, f'Edit(/{tree}/**)', f'Write(/{tree}/**)']
    argv = [shutil.which('claude') or 'claude', '-p', '--verbose', '--output-format', 'stream-json',
            '--permission-mode', 'dontAsk', '--tools', TOOLS, '--allowedTools', *allowed,
            '--settings', json.dumps(settings, separators=(',', ':'))]
    argv += ['--model', model] if model else []
    argv += ['--effort', effort] if effort else []
    argv += ['--json-schema', schema_json] if schema_json else []
    argv += [f'--resume={resume}'] if resume else []
    return argv + ['--', prompt]


def observe(output, role):
    skill = 'delivery-' + role
    session, model, skill_loaded, completed = None, None, shared.skill_read(skill, output), None
    denied, requests, last, structured = [], [], '', None
    for row in shared.rows(output):
        if session is None:
            session = shared.session_id(row.get('session_id'))
        if row.get('type') == 'system' and row.get('subtype') == 'init':
            model = row.get('model') or model
        for item in shared.listed(shared.mapping(row.get('message')).get('content')):
            if (isinstance(item, dict) and item.get('type') == 'tool_use' and item.get('name') == 'Skill'
                    and shared.mapping(item.get('input')).get('skill') == skill):
                skill_loaded = True
        if row.get('type') == 'result':
            completed = row.get('subtype') == 'success' and not row.get('is_error')
            for item in shared.listed(row.get('permission_denials')):
                denied.append(str(shared.mapping(item).get('tool_name') or ''))
                asked = shared.mapping(shared.mapping(item).get('tool_input'))
                requests.append((shared.mapping(item).get('tool_name'),
                                 asked.get('command') or asked.get('file_path') or asked.get('url')))
            text = row.get('result')
            if isinstance(text, str) and text:
                last = text
            if isinstance(row.get('structured_output'), dict):
                structured = row['structured_output']
    return {'session': session, 'observed_model': model, 'skill_loaded': skill_loaded, 'completed_turn': completed,
            'denied_actions': sorted(set(filter(None, denied))),
            'denied_requests': [{'action': shared.one_line(a), 'command': shared.one_line(c)}
                                for a, c in requests][:10],
            'final_message': last, 'final_answer': structured if structured is not None else last}


def finish(context, output):
    return [], None


def cleanup(state):
    pass
