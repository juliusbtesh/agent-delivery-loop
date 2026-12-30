"""The project's own checks: what ADL_CHECKS.json lists, run by ADL, with the real output saved.

    {"checks": [{"name": "tests", "run": "npm test", "timeout": 900, "network": false}]}

The list is read from the task's base commit, so the work under review cannot change what it must pass. The
commands run that work's code, so they are confined like an agent session: they write to the task worktree
and temporary folders, never to the repository's Git data or agent settings, and reach only this machine's
own network unless the committed entry says "network": true."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

FILE = 'ADL_CHECKS.json'
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._ -]{0,63}')
SEATBELT = '/usr/bin/sandbox-exec'
DEFAULT_TIMEOUT = 900
# What a check inherits from the caller's environment. Everything else may be a secret or a handle to a service.
VARIABLES = re.compile(r'PATH|SHELL|USER|LOGNAME|LANG|LC_\w+|TZ|TERM|TMPDIR|CI|JAVA_HOME|DEVELOPER_DIR|SDKROOT|'
                       r'PYTHONDONTWRITEBYTECODE|__CF_USER_TEXT_ENCODING|ADL_SESSION\w*')
# Folders in the home folder the user lets every check read, one per line, such as a toolchain.
APPROVED = '~/.config/check-folders'
# Git in a check finds this instead of the user's settings.
GIT_SETTINGS = '[user]\n\tname = Check\n\temail = check@localhost\n[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n'


class Invalid(ValueError):
    pass


def parse(data):
    """The listed checks. No file means no checks; a file ADL cannot read is an error, never an empty list."""
    if data is None:
        return []
    try:
        value = json.loads(data)
        rows = value['checks']
        assert isinstance(rows, list) and len(rows) <= 32
        result = []
        for row in rows:
            name, run = row['name'], row['run']
            timeout, network = row.get('timeout', DEFAULT_TIMEOUT), row.get('network', False)
            assert isinstance(name, str) and NAME.fullmatch(name)
            assert isinstance(run, str) and run.strip()
            assert type(timeout) is int and 0 < timeout <= 7200 and type(network) is bool
            result.append({'name': name, 'run': run, 'timeout': timeout, 'network': network})
        assert len({row['name'] for row in result}) == len(result)
    except (ValueError, KeyError, TypeError, AttributeError, AssertionError) as exc:
        raise Invalid(f'{FILE} must be {{"checks": [{{"name": ..., "run": ...}}]}} with unique names') from exc
    return result


def _homes():
    """The user's home folders, an inner one first: the one the environment names and the account's own."""
    import pwd
    found = {os.path.realpath(path) for path in (os.path.expanduser('~'), pwd.getpwuid(os.getuid()).pw_dir)}
    return sorted((path for path in found if path != '/' and os.path.isdir(path)), key=len, reverse=True)


def _inside(path, folder):
    return Path(path).is_relative_to(folder)


def _tools(homes):
    """The folders in a home that hold the tools on PATH."""
    found = set()
    for entry in filter(os.path.isabs, os.environ.get('PATH', '').split(os.pathsep)):
        path = os.path.realpath(entry)
        home = next((home for home in homes if _inside(path, home)), path)
        if path not in homes and path != home:
            parts = Path(path).relative_to(home).parts
            # A tool's own folder, such as ~/.nvm/versions/node/v22, holds what its bin needs. A folder directly in
            # the home, such as ~/.cargo, also holds logins, so only its bin is opened.
            whole = parts[-1] == 'bin' and parts[0].startswith('.') and len(parts) > 2
            above = os.path.dirname(path)
            found.add(above if whole and not any(_inside(home, above) for home in homes) else path)
    return found


def _approved(homes):
    """The names the user approved and the folders they lead to."""
    found = {}
    listed = Path(os.path.expanduser(APPROVED))
    for line in listed.read_text().splitlines() if listed.is_file() else ():
        line = line.strip()
        if line and not line.startswith('#'):
            name = os.path.expanduser(line)
            path = os.path.realpath(name)
            if not os.path.isabs(name) or any(_inside(home, path) for home in homes):
                raise Invalid(f'{APPROVED} lists {line}, which is not a folder inside the home folder; name the '
                              'narrower folder a check needs')
            found[os.path.abspath(name)] = path
    return found


def _link(private, homes, folders):
    """Show these folders at their usual place in the check's home, where tools look for them."""
    for name, path in sorted(folders.items()):
        for home in (os.path.expanduser('~'), *homes):  # the first may be a link to one of the others
            place = Path(private, os.path.relpath(name, home))
            if _inside(name, home) and not os.path.lexists(place) and place.parent.resolve() == place.parent:
                place.parent.mkdir(parents=True, exist_ok=True)
                place.symlink_to(path)


def _seatbelt_profile(writable, denied, homes, readable, network):
    quote = lambda path: json.dumps(str(path))
    paths = lambda kind, found: ' '.join(f'({kind} {quote(path)})' for path in found)
    opened = [*writable, *denied, *readable]
    above = sorted({str(parent) for path in opened for parent in Path(path).parents})
    rules = ['(version 1)', '(allow default)', '(deny file-write*)',
             '(allow file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/dtracehelper") '
             '(regex #"^/dev/tty") (regex #"^/dev/fd/") ' + paths('subpath', writable) + ')']
    # Later rules win, so these stay closed even inside a writable folder.
    rules += [f'(deny file-write* (subpath {quote(path)}))' for path in denied]
    if homes:
        rules += [f'(deny file-read* {paths("subpath", homes)})', f'(allow file-read* {paths("subpath", opened)})',
                  f'(allow file-read-metadata {paths("literal", above)})']
    # The keychain, other programs' environments, and starting an app, which would run outside this sandbox.
    rules += ['(deny mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd.xpc"))',
              '(deny process-info*)', '(allow process-info* (target same-sandbox))',
              '(deny sysctl-read (sysctl-name-prefix "kern.procargs"))', '(deny lsopen)', '(deny appleevent-send)']
    if not network:
        rules += ['(deny network*)', '(allow network-bind (local ip "localhost:*"))',
                  '(allow network-inbound (local ip "localhost:*"))',
                  '(allow network-outbound (remote ip "localhost:*"))']
    return ''.join(rules)


def confine(command, tree, denied, private, extra_writable=(), network=False):
    """(command, how it is confined, environment). `private` is an empty folder that becomes the check's home.
    Raises Invalid where this machine cannot confine it."""
    private = os.path.realpath(private)
    Path(private, '.gitconfig').write_text(GIT_SETTINGS)
    homes = _homes()
    extra = {os.path.abspath(path): os.path.realpath(path) for path in extra_writable}
    approved = _approved(homes)
    _link(private, homes, approved | extra)
    readable = sorted(path for path in _tools(homes).union(approved.values()) if os.path.exists(path))
    temporary = {os.path.realpath(path) for path in (tempfile.gettempdir(), '/tmp')}
    denied = [os.path.realpath(path) for path in denied]
    env = {key: value for key, value in os.environ.items() if VARIABLES.fullmatch(key)}
    env['HOME'] = private
    if os.access(SEATBELT, os.X_OK):
        probe = subprocess.run([SEATBELT, '-p', '(version 1)(allow default)', '/usr/bin/true'], capture_output=True)
        if probe.returncode == 0:
            writable = [os.path.realpath(tree), private, *sorted(temporary), *extra.values()]
            profile = _seatbelt_profile(writable, denied, homes, readable, network)
            return [SEATBELT, '-p', profile, *command], 'sandbox-exec', env
        # macOS does not nest sandboxes: this exact refusal means the caller is already confined.
        if b'sandbox_apply: Operation not permitted' in probe.stderr:
            return command, 'caller-sandbox', env
    bwrap = shutil.which('bwrap')
    if bwrap:
        # The host's temporary folders hold other programs' sockets, so a check gets an empty /tmp of its own.
        args = [bwrap, '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--die-with-parent',
                '--unshare-pid', '--unshare-ipc', '--tmpfs', '/tmp']
        # Service sockets live under /run; a check allowed to use the network may need the rest of what is there.
        if not network:
            args += ['--tmpfs', '/run']
        elif os.path.isdir('/run/user'):
            args += ['--tmpfs', '/run/user']
        for path in reversed(homes):  # the outer one first, or it would hide the inner one
            args += ['--tmpfs', path]
        for path in readable:
            args += ['--ro-bind', path, path]
        for path in (str(tree), private, *extra.values()):
            args += ['--bind', path, path]
        for path in denied:
            if os.path.exists(path):
                args += ['--ro-bind', path, path]
        args += [] if network else ['--unshare-net']
        if 'PATH' in env:
            env['PATH'] = os.pathsep.join(os.path.realpath(p) if os.path.isabs(p) else p
                                         for p in env['PATH'].split(os.pathsep))
        return [*args, '--setenv', 'TMPDIR', '/tmp', '--chdir', str(tree), '--', *command], 'bwrap', env
    raise Invalid('This machine cannot confine the project checks (no sandbox-exec or bwrap), and they run the '
                  'code under review. Install bubblewrap; nothing was run')
