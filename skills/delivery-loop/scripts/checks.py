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
# Handles to the caller's agents and services, which the code under review has no business reaching.
HANDLES = ('SSH_AUTH_SOCK', 'SSH_AGENT_PID', 'GPG_AGENT_INFO', 'DBUS_SESSION_BUS_ADDRESS', 'DOCKER_HOST')
# Home folders holding keys and agent sockets.
SECRET_FOLDERS = ('.ssh', '.gnupg', '.docker')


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


def _secret_folders():
    home = os.path.expanduser('~')
    return [os.path.realpath(path) for path in (os.path.join(home, name) for name in SECRET_FOLDERS)
            if os.path.isdir(path)]


def _seatbelt_profile(writable, denied, network):
    quote = lambda path: json.dumps(str(path))
    rules = ['(version 1)', '(allow default)', '(deny file-write*)',
             '(allow file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/dtracehelper") '
             '(regex #"^/dev/tty") (regex #"^/dev/fd/") '
             + ' '.join(f'(subpath {quote(path)})' for path in writable) + ')']
    # Later rules win, so these stay closed even inside a writable folder.
    rules += [f'(deny file-write* (subpath {quote(path)}))' for path in denied]
    rules += [f'(deny file-read* file-write* (subpath {quote(path)}))' for path in _secret_folders()]
    if not network:
        rules += ['(deny network*)', '(allow network-bind (local ip "localhost:*"))',
                  '(allow network-inbound (local ip "localhost:*"))',
                  '(allow network-outbound (remote ip "localhost:*"))']
    return ''.join(rules)


def confine(command, tree, denied, extra_writable=(), network=False):
    """(command, how it is confined). Raises Invalid where this machine cannot confine it."""
    temporary = {os.path.realpath(path) for path in (tempfile.gettempdir(), '/tmp')}
    writable = [str(tree), *sorted(temporary), *(os.path.realpath(path) for path in extra_writable)]
    denied = [os.path.realpath(path) for path in denied]
    command = ['/usr/bin/env', *(part for name in HANDLES for part in ('-u', name)), *command]
    if os.access(SEATBELT, os.X_OK):
        probe = subprocess.run([SEATBELT, '-p', '(version 1)(allow default)', '/usr/bin/true'], capture_output=True)
        if probe.returncode == 0:
            profile = _seatbelt_profile(writable, denied, network)
            return [SEATBELT, '-p', profile, *command], 'sandbox-exec'
        # macOS does not nest sandboxes: this exact refusal means the caller is already confined.
        if b'sandbox_apply: Operation not permitted' in probe.stderr:
            return command, 'caller-sandbox'
    bwrap = shutil.which('bwrap')
    if bwrap:
        # The host's temporary folders hold other programs' sockets, so a check gets an empty /tmp of its own.
        writable = [str(tree), *(os.path.realpath(path) for path in extra_writable)]
        args = [bwrap, '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc', '--die-with-parent',
                '--unshare-pid', '--unshare-ipc', '--tmpfs', '/tmp']
        # Service sockets live under /run; only a check allowed to use the network may need what is there.
        args += [] if network else ['--tmpfs', '/run']
        for folder in _secret_folders():
            args += ['--tmpfs', folder]
        for path in writable:
            args += ['--bind', path, path]
        for path in denied:
            if os.path.exists(path):
                args += ['--ro-bind', path, path]
        args += [] if network else ['--unshare-net']
        return [*args, '--setenv', 'TMPDIR', '/tmp', '--chdir', str(tree), '--', *command], 'bwrap'
    raise Invalid('This machine cannot confine the project checks (no sandbox-exec or bwrap), and they run the '
                  'code under review. Install bubblewrap; nothing was run')
