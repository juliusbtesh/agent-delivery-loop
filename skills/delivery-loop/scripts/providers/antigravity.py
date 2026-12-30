"""Antigravity CLI provider add-on and sandbox guard for delivery-loop's launcher."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import sys
import tempfile

from . import shared

SETTINGS_DIRS = ('.gemini', '.antigravity', '.antigravitycli')
SANDBOX_NOTE = 'for Antigravity, never set BypassSandbox'
CHAT_SESSION_ENV = ('ANTIGRAVITY_CONVERSATION_ID', True)
Blocked = shared.Blocked

# Antigravity can ask to run a command outside its sandbox, which a non-interactive session cannot answer. It
# is given a config folder of its own holding a hook that refuses the request, so the session carries on. The
# session cannot write that folder, and the hook is the command line itself, so there is no script to replace.
# Only a command that says nothing about the sandbox, or that it stays inside, is let through.
GUARD = ("import json,os,re,sys;c=json.load(sys.stdin).get('toolCall') or {};a=c.get('args') or {};n=c.get('name');"
         "odd=not isinstance(a,dict);a={} if odd else a;"
         "asked=odd or n!='run_command' or a.get('BypassSandbox') not in (None,False,'','false','False') or "
         "any(k!='BypassSandbox' and re.search('(?i)sandbox|permission|privilege|escalat',k) for k in a);"
         "f=os.open(sys.argv[1],os.O_WRONLY|os.O_APPEND|os.O_NOFOLLOW);"
         "os.write(f,(json.dumps({'tool':n,'refused':asked})+chr(10))"
         ".encode());print(json.dumps({'decision':'deny','reason':'Leaving the sandbox or widening permissions is not "
         "available. Say what could not run and carry on.'} if asked else {}))")
GUARDED_TOOLS = ('run_command', 'ask_permission', 'ask_custom_permission')


def guard_base():
    return Path.home() / '.config' / 'adl-agy'  # Antigravity's own sandbox opens ~/.cache


def user_hooks():
    """Where the user's Antigravity hooks really are."""
    return (Path.home() / '.gemini' / 'config' / 'hooks.json').resolve()


def guard_hooks(home):
    """The private folder's hooks.json: the user's own hooks, and the guard."""
    path = Path.home() / '.gemini' / 'config' / 'hooks.json'
    try:  # the user may keep it as a link; only a file that is not there at all counts as no hooks
        hooks = json.loads(path.read_bytes()) if os.path.lexists(path) else {}
        assert isinstance(hooks, dict)
    except (OSError, ValueError, AssertionError) as exc:
        raise Blocked('~/.gemini/config/hooks.json cannot be read, so Antigravity is not launched without your '
                      'hooks') from exc
    command = shlex.join([sys.executable, '-I', '-c', GUARD, str(Path(home) / 'config' / 'seen.jsonl')])
    hook = [{'type': 'command', 'command': command, 'timeout': 20}]
    hooks['adl-sandbox'] = {'PreToolUse': [{'matcher': name, 'hooks': hook} for name in GUARDED_TOOLS]}
    return json.dumps(hooks)


def guard_settings(readable):
    """The private folder's config.json: leave to read the skills, without which Antigravity ends the session at the
    first one, and what the user denies or wants to be asked about. What they allow stays out: it can let a command
    run outside the sandbox."""
    path = Path.home() / '.gemini' / 'config' / 'config.json'
    try:
        config = json.loads(path.read_bytes()) if os.path.lexists(path) else {}
        grants = config.get('userSettings', {}).get('globalPermissionGrants', {})
        kept = {name: grants[name] for name in ('deny', 'ask') if name in grants}
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        raise Blocked('~/.gemini/config/config.json cannot be read, so Antigravity is not launched without what '
                      'you deny there') from exc
    allow = [f'read_file({path})' for path in readable]
    return json.dumps({'userSettings': {'globalPermissionGrants': {**kept, 'allow': allow}}})


def check_folders():
    """The folders the user opened for project checks (~/.config/check-folders), as the checks read that list."""
    home = Path.home().resolve()
    listed = home / '.config' / 'check-folders'
    lines = [line.strip() for line in listed.read_text().splitlines()] if listed.is_file() else []
    folders = {Path(re.sub('^~(?=/)', str(home), line)).resolve() for line in lines if line.startswith(('~/', '/'))}
    return {folder for folder in folders if folder.is_dir() and not home.is_relative_to(folder)}


def make_guard():
    """A new Antigravity config folder holding the guard and links to the user's skills. Not under a temporary folder,
    which sessions write. The user's other settings stay out: they turn on plugins, sidecars and MCP servers, which
    run outside the sandbox."""
    base = guard_base()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    found = base.lstat()
    if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid() or found.st_mode & 0o022:
        raise Blocked(f'{base} must be your own folder that only you can write')
    home = Path(tempfile.mkdtemp(prefix='agy-', dir=base)).resolve()
    try:
        skills = home / 'config' / 'skills'
        skills.mkdir(parents=True)
        for folder in (Path.home() / '.gemini' / 'config' / 'skills', Path.home() / '.agents' / 'skills'):
            for skill in sorted(folder.iterdir()) if folder.is_dir() else []:
                link = skills / skill.name
                # Only a real skill: the session may read all that a link leads to.
                if (skill / 'SKILL.md').is_file() and not link.is_symlink():
                    link.symlink_to(skill)
        # Its sandbox hides the home folder. This opens the checks' tool folders read-only, so a session can run them.
        readable = [skills, *sorted({link.resolve() for link in skills.iterdir()} | check_folders())]
        (home / 'config' / 'config.json').write_text(guard_settings(readable))
        (home / 'config' / 'hooks.json').write_text(guard_hooks(home))
        (home / 'config' / 'seen.jsonl').touch()
    except BaseException:
        shutil.rmtree(home, ignore_errors=True)
        raise
    return home


def guard_report(home, output):
    """(requests the guard refused, why the session cannot be trusted or None)."""
    ran = [(row.get('conversation_id'), step) for row in shared.rows(output)
           for step in [shared.mapping(row.get('step_update'))] if step.get('tool_name') == 'run_command']
    ran = [(step.get('conversation_id') or outer, step.get('step_index')) for outer, step in ran]
    if any(not isinstance(conversation, str) or type(index) is not int for conversation, index in ran):
        return [], 'Antigravity reported a command in a form that cannot be checked against the sandbox guard'
    steps = set(ran)
    hooks, log = Path(home) / 'config' / 'hooks.json', Path(home) / 'config' / 'seen.jsonl'
    try:
        bad = hooks.is_symlink() or log.is_symlink() or log.stat().st_nlink != 1
        if bad or hooks.read_text() != guard_hooks(home):
            return [], 'The session changed the sandbox guard'
        seen = [shared.mapping(json.loads(line)) for line in log.read_text().splitlines()]
    except (OSError, ValueError):
        return [], 'The sandbox guard cannot be read back'
    if sum(row.get('tool') == 'run_command' for row in seen) < len(steps):
        return [], ('Antigravity ran commands without the sandbox guard, so it cannot be stopped from asking to '
                    'leave its sandbox; do not use it unattended with this version of agy')
    # Without the command, which may hold a secret and is in the session's own log.
    return [{'action': str(row.get('tool'))}
            for row in seen if row.get('refused')][:10], None


def guarded_paths():
    return (guard_base().resolve(), user_hooks())


def skill_instruction(role):
    return f'Load and follow the delivery-{role} skill'


def prepare(state):
    """One private config folder for the whole role, so a session can be resumed."""
    if user_hooks().is_relative_to(state['tree']):
        raise Blocked('~/.gemini/config/hooks.json points into the task worktree, which the session writes')
    guard = state.get('agy_home') or make_guard()
    state['agy_home'] = guard
    (guard / 'config' / 'seen.jsonl').write_text('')
    return guard


def command(prompt, tree, writable, protected, model=None, effort=None, schema=None, schema_json=None, resume=None,
            context=None):
    settings = {'toolPermission': 'proceed-in-sandbox', 'allowNonWorkspaceAccess': False}
    argv = [shutil.which('agy') or 'agy', '--sandbox', '--mode', 'accept-edits',
            *[arg for path in writable for arg in ('--add-dir', path)],
            '--settings', json.dumps(settings), '--print', prompt, '--output-format', 'stream-json']
    argv += ['--model', model] if model else []
    argv += ['--effort', effort] if effort else []
    argv += ['--json-schema', schema_json] if schema_json else []
    argv += ['--conversation', resume] if resume else []
    argv[1:1] = ['--gemini_dir', str(context)] if context else []
    return argv


def observe(output, role):
    skill = 'delivery-' + role
    session, model, completed = None, None, None
    denied, requests, last, structured = [], [], '', None
    for row in shared.rows(output):
        if session is None:
            session = shared.session_id(row.get('conversation_id'))
        step = shared.mapping(row.get('step_update'))
        if step.get('state') == 'ERROR':
            message = str(shared.mapping(shared.mapping(step.get('tool_info')).get('error')).get('message') or '')
            asked = re.match(r'permission check failed for (\w+) "(.*?)": user denied', message, re.S)
            if asked:
                requests.append(asked.groups())
        if row.get('event') == 'init':
            model = shared.mapping(row.get('init')).get('model') or model
        if row.get('event') == 'result':
            result = shared.mapping(row.get('result'))
            completed = result.get('status') in ('SUCCESS', 'OK')
            denied += [str(shared.mapping(item).get('action') or '')
                       for item in shared.listed(result.get('denied_actions'))]
            text = result.get('response')
            if isinstance(text, str) and text:
                last = text
            if isinstance(result.get('structured_output'), dict):
                structured = result['structured_output']
    skill_loaded = bool(re.search(rf'{skill}/SKILL\.md', '\n'.join(output.splitlines())))
    return {'session': session, 'observed_model': model, 'skill_loaded': skill_loaded, 'completed_turn': completed,
            'denied_actions': sorted(set(filter(None, denied))),
            'denied_requests': [{'action': shared.one_line(a), 'command': shared.one_line(c)}
                                for a, c in requests][:10],
            'final_message': last, 'final_answer': structured if structured is not None else last}


def finish(context, output):
    return guard_report(context, output) if context else ([], None)


def cleanup(state):
    if state.get('agy_home'):
        shutil.rmtree(state['agy_home'], ignore_errors=True)  # the launcher's own folder
