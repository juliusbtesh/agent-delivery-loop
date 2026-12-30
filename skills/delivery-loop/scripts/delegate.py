#!/usr/bin/env python3
"""Hand one task to a builder, then to a fresh reviewer, and keep what actually happened.

    python3 delegate.py pin --worktree ../my-task --slug my-task
    python3 delegate.py implement --provider codex --worktree ../my-task --slug my-task
    python3 delegate.py audit --provider claude --worktree ../my-task --slug my-task

`implement` and `audit` start a fresh, non-interactive session of the provider's own CLI in the task worktree,
wait for it, check what it left and print one JSON line. Exit status 0 means the role finished; 2 means
blocked, with the reason.

A review done in a chat instead records the same result:

    python3 delegate.py begin-review --worktree ../my-task --slug my-task
    python3 delegate.py record --worktree ../my-task --slug my-task --candidate ID --verdict verdict.json

The reviewer only judges, answering in a set JSON shape. Task names, rounds, candidate and commit IDs are
observed by this launcher, never typed by a model. The reviewer makes the commit, so hooks and signing run,
and the launcher checks it against Git. The project's checks, listed in ADL_CHECKS.json, are run here.

`pin` records, before any implementation, where the task started. `implement` pins on first launch; run `pin`
yourself before a native implementer starts. The launcher runs on macOS, Linux and WSL; on native Windows it
launches nothing and replies `blocked`.

When ADL_DELEGATION_BRIDGE names a directory, the request goes to the host process that serves that directory
instead of a local launch. The ADL benchmark uses this.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from uuid import uuid4


def _sibling(name):
    # Load the exact file beside this one, also when the benchmark imports this launcher by path.
    spec = importlib.util.spec_from_file_location('adl_' + name, Path(__file__).resolve().with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


review = _sibling('review')
checks = _sibling('checks')

ROLES = ('implement', 'audit')
PROVIDERS = ('claude', 'codex', 'antigravity')
BRIDGE_ENV = 'ADL_DELEGATION_BRIDGE'
DEFAULT_TIMEOUT = 1800
MAX_FIX_ROUNDS = 2
ASKS = 3  # the review, then two requests to restate an answer or finish the commit
# Tools a delegated Claude Code session may use. No Agent: a role never launches another role.
CLAUDE_TOOLS = 'Bash,Edit,Glob,Grep,Read,Skill,Write,TodoWrite'
# Pre-approved without a path; Edit and Write are approved only inside the task worktree.
CLAUDE_UNSCOPED_TOOLS = ('Bash', 'Glob', 'Grep', 'Read', 'Skill', 'TodoWrite')
# Git tidies a repository up in the background after some commits, which would outlast the session or command that
# set it off. Off for the launcher's own Git commands and in every session.
NO_HOUSEKEEPING = (('maintenance.auto', 'false'), ('gc.auto', '0'))
# The launcher's own Git commands never run repository hooks or an fsmonitor command.
SAFE_GIT = ('-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null',
            *(part for key, value in NO_HOUSEKEEPING for part in ('-c', f'{key}={value}')))
SETTLE = 10  # seconds a process may still work in the worktree before it counts as left running
# Where agent CLIs look for settings, hooks, skills and servers they load by themselves.
AGENT_DIRS = ('.claude', '.codex', '.gemini', '.agents', '.agent', '.antigravity', '.antigravitycli')
AGENT_FILES = ('.mcp.json',)
# A task never runs on a branch other work is integrated or released from.
SHARED_BRANCHES = ('main', 'master', 'trunk', 'development', 'develop', 'staging', 'production')
STATUS_LINE = re.compile(r'[\s>*+_-]*status[\s*_]*:', re.I)
CHECKBOX = re.compile(r'^(\s*(?:[-*+]|\d+\.)\s+\[)[ xX](\])')


SANDBOX_RULE = ('Work inside your sandbox. Never ask to leave it, turn it off or widen your permissions (for Antigravity, '
                'never set BypassSandbox): nobody is there to answer. If a check or command cannot run inside it, say '
                'which one, what you ran and the error, then carry on with the rest. Do not work around the sandbox or '
                'change a check so that it passes.')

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


class Blocked(ValueError):
    """The role could not be launched, or what it left needs a person."""


class Unready(Blocked):
    """An accepted review whose commit is not there yet; the reviewer can be asked to finish it."""


def check_platform(name=None):
    """Refuse before anything is pinned or launched where the launcher's guarantees cannot hold: stopping the
    session's process group, writing the pin without following links, and the provider's own sandbox."""
    if (name or os.name) != 'posix':
        raise Blocked('The provider launcher runs on macOS, Linux or WSL, not on native Windows. Nothing was '
                      'pinned or launched. Run the delivery loop from WSL to assign a role to a provider, or '
                      'ask the owner whether to run that role with the host\'s own agents')


def git_environment():
    # Nothing inherited may point Git at another repository or add configuration.
    environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    # A replace ref would show other content under a commit ADL has recorded, so none is ever honored.
    environment.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GIT_NO_REPLACE_OBJECTS='1')
    return environment


def session_environment(marker, inherited=os.environ):
    """Add the session marker and Git overrides after choosing what the session or check inherits."""
    environment = dict(inherited, **{SESSION_ENV: marker, 'GIT_NO_REPLACE_OBJECTS': '1'})
    count = environment.get('GIT_CONFIG_COUNT') or '0'
    if count.isascii() and count.isdigit():  # added after the caller's own settings; Git itself refuses any other count
        for number, (key, value) in enumerate(NO_HOUSEKEEPING, int(count)):
            environment.update({f'GIT_CONFIG_KEY_{number}': key, f'GIT_CONFIG_VALUE_{number}': value})
        environment['GIT_CONFIG_COUNT'] = str(int(count) + len(NO_HOUSEKEEPING))
    return environment


def git(tree, *args, check=True, repo=None, raw=False):
    """Run Git in the task worktree. After a session, pass the pre-launch state as repo: Git then uses the
    repository folders recorded before launch and never follows the worktree's .git file or commondir.
    raw returns the exact output bytes."""
    environment = git_environment()
    if repo:
        environment.update(GIT_DIR=str(repo['git_dir']), GIT_COMMON_DIR=str(repo['git_common_dir']),
                           GIT_WORK_TREE=str(repo['tree']))
    process = subprocess.run(['git', *SAFE_GIT, '-C', str(tree), *args], capture_output=True, env=environment)
    if check and process.returncode:
        raise Blocked(f'git {" ".join(args)} failed: {process.stderr.decode(errors="replace").strip()}')
    if not check:
        return process.returncode
    return process.stdout if raw else process.stdout.decode(errors='surrogateescape').strip()


def git_write_paths(common, own, branch):
    """The Git data a commit on the task branch writes: objects, that branch's ref and reflog folders and
    the worktree's own administrative folder. Shared config, hooks, info and other refs stay read-only."""
    folder = Path('refs', 'heads', branch).parent
    return [own, common / 'objects', common / folder, common / 'logs' / folder]


def shared_paths(common):
    return [common / name for name in ('config', 'config.worktree', 'commondir', 'hooks', 'info')]


def protected_paths(state):
    """Files that decide which repository and configuration Git uses, and so what it may run."""
    common, own = state['git_common_dir'], state['git_dir']
    return [*shared_paths(common), own / 'config.worktree', own / 'commondir', own / 'gitdir', state['tree'] / '.git']


def watched(state):
    """What a session must leave alone: the protected paths and this task's own saved state. The folders
    other tasks write are skipped, so their runs are not mistaken for tampering."""
    results = results_folder(state)
    ours = [task_path(state), *sorted(results.glob(f'{state["slug"]}--*.json')),
            *sorted((results / 'checks').glob(f'{state["slug"]}--*'))]
    found = fingerprint([*ours, *protected_paths(state)], adl_folders(state), state['git_common_dir'] / 'info')
    found.update({str(folder): 'link:' + os.readlink(folder)
                  for folder in (*adl_folders(state), results / 'checks') if folder.is_symlink()})
    return found


def fingerprint(paths, skip=(), info=None):
    """Content of each path, and of every file below it, without running Git. A folder decides nothing by being
    there, only through the files in it or as a link elsewhere. In Git's info folder, the one file Git writes by
    itself is left out, with the name it writes it under first: a list of refs for web servers, which Git never
    reads. Only follow links in shared settings, hooks and info. A session can write both its worktree and
    its own Git folder."""
    result, entered = {}, set()
    shared = shared_paths(info.parent) if info else []
    for root in paths:
        pending = [root]
        while pending:
            path = pending.pop()
            if path in skip or str(path) in result:
                continue
            link = os.readlink(path) if path.is_symlink() else None
            if link and not any(path.is_relative_to(folder) for folder in shared):
                result[str(path)] = 'link:' + link
                continue
            if path.is_dir():
                folder = path.resolve()
                if folder not in entered:  # links may lead in a circle
                    entered.add(folder)
                    pending += sorted(path.iterdir())
                value = 'other' if link else None
            elif path.parent == info and re.fullmatch(r'refs(_[A-Za-z0-9]{6})?', path.name):
                value = None
            elif path.is_file():
                value = hashlib.sha256(path.read_bytes()).hexdigest()
            elif path.exists():
                value = 'other'
            else:
                value = 'missing' if link else None
            if link:
                result[str(path)] = 'link:' + json.dumps([link, value])
            elif value:
                result[str(path)] = value
    return result


def adl_folders(state):
    """Shared by every task of the repository, so another task's run changes them."""
    return (state['git_common_dir'] / 'info' / 'adl-tasks', state['git_common_dir'] / 'info' / 'adl-results')


def handoff_paths(tree, slug):
    dispatch = tree / '.agent-delivery' / 'dispatch' / (slug + '.md')
    return {'dispatch': dispatch, 'summary': dispatch.with_name(slug + '.summary.md'),
            'audit': dispatch.with_name(slug + '.audit.md'),
            'records': dispatch.with_name(slug + '.delegation')}


def read(path):
    return path.read_bytes() if path.is_file() and not path.is_symlink() else None


def branch_tips(tree, repo=None):
    rows = git(tree, 'for-each-ref', '--format=%(refname) %(objectname)', 'refs/heads', 'refs/replace', repo=repo)
    return dict(row.split(' ', 1) for row in rows.splitlines() if row)


def pinned_git(state, *args):
    return git(state['tree'], *args, repo=state)


def object_id(state, kind, data=None, path=None):
    """The Git object ID of a blob, computed here so no repository filter or command runs."""
    digest = hashlib.new(state['object_format'])
    if path is not None:
        digest.update(f'{kind} {path.stat().st_size}\0'.encode())
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1 << 20), b''):
                digest.update(block)
    else:
        digest.update(f'{kind} {len(data)}\0'.encode() + data)
    return digest.hexdigest()


def candidate_tree(state, repo=None, submodules=True):
    """{path: (mode, object ID)}: the tree a commit of exactly the worktree's tracked and untracked,
    non-ignored files would record. Submodule pointers are the checked-out commit, or the staged one when
    the submodule is not checked out; with submodules=False they are left unknown (None)."""
    tree = state['tree']
    staged = {}
    for row in git(tree, 'ls-files', '-z', '--stage', repo=repo).split('\0'):
        if row:
            meta, name = row.split('\t', 1)
            mode, oid = meta.split()[:2]
            staged[name] = (mode, oid)
    listed = git(tree, 'ls-files', '-z', '--cached', '--others', '--exclude-standard', repo=repo)
    result = {}
    for name in sorted(set(listed.split('\0')) - {''}):
        if name not in staged and runtime_cache(name):
            continue  # Left by running the code; a project need not ignore it for reviewed work to count.
        path = tree / name
        if not path.parent.resolve().is_relative_to(tree):
            raise Blocked(f'Candidate path {name} lies outside the task worktree')
        index_mode = staged.get(name, ('',))[0]
        if index_mode == '160000':
            if not submodules:
                result[name] = ('160000', None)
            elif (path / '.git').exists():
                result[name] = ('160000', git(path, 'rev-parse', 'HEAD'))
            else:
                result[name] = staged[name]
        elif path.is_symlink():
            result[name] = ('120000', object_id(state, 'blob', os.fsencode(os.readlink(path))))
        elif path.is_file():
            executable = (path.stat().st_mode & 0o100 if state['file_mode']
                          else index_mode == '100755')
            result[name] = ('100755' if executable else '100644', object_id(state, 'blob', path=path))
        elif path.exists():
            raise Blocked(f'Candidate path {name} is neither a file, a link nor a submodule')
    return result


def commit_tree(state, commit):
    """{path: (mode, object ID)} of a commit's full tree, read from the repository recorded before launch."""
    rows = pinned_git(state, 'ls-tree', '-r', '-z', '--full-tree', commit)
    result = {}
    for row in rows.split('\0'):
        if row:
            meta, name = row.split('\t', 1)
            mode, _, oid = meta.split()
            result[name] = (mode, oid)
    return result


# Files that test and tool runs commonly leave behind. They are not reported as unexpected new files.
CACHE_FOLDERS = {'__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.hypothesis', '.tox', '.nox',
                 '.cache', '.parcel-cache', '.turbo', '.next', '.nyc_output', '.gradle', '.eslintcache'}
CACHE_FILES = re.compile(r'.*\.py[co]$|\.coverage(?:\..*)?$|.*\.tsbuildinfo$|\.eslintcache$')


def ordinary_cache(path):
    parts = Path(path).parts
    return bool(set(parts[:-1]) & CACHE_FOLDERS) or parts[-1] in CACHE_FOLDERS or bool(
        CACHE_FILES.fullmatch(parts[-1]))


def runtime_cache(path):
    """A cache a tool writes for itself. Bytecode outside __pycache__ can be imported without its source, so it
    stays part of the work."""
    parts = Path(path).parts
    return bool(set(parts[:-1]) & CACHE_FOLDERS) or bool(
        re.fullmatch(r'\.coverage(?:\..*)?|.*\.tsbuildinfo|\.eslintcache', parts[-1]))


def unexpected_files(before, after):
    """New, non-ignored files the session left that the reviewed candidate did not have, other than caches."""
    return sorted(path for path in after.keys() - before.keys() if not ordinary_cache(path))


def differences(expected, actual, keys=None):
    return sorted(path for path in (keys if keys is not None else expected.keys() | actual.keys())
                  if expected.get(path) != actual.get(path))


# Task state. It lives in the repository's shared info folder, which delegated sessions cannot write.

def task_path(state):
    return state['git_common_dir'] / 'info' / 'adl-tasks' / f'{state["git_dir"].name}--{state["slug"]}.json'


def results_folder(state):
    return state['git_common_dir'] / 'info' / 'adl-results'


def write_owned(path, data):
    """Replace a file in the protected folder, never through a link."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{uuid4().hex}')
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(handle, 'wb') as stream:
        stream.write(data)
    os.replace(temporary, path)


def save_task(state):
    write_owned(task_path(state), (json.dumps(state['task'], indent=2) + '\n').encode())


def agent_config(tree):
    """Fingerprint of everything in the worktree an agent CLI loads by itself, links followed inside it.
    Names match without case because the macOS filesystem does. Installed packages are not searched: no CLI
    loads settings from them at start."""
    found, seen = {}, set()

    def add(path):
        key = str(path.relative_to(tree))
        if path.is_symlink():
            found[key] = 'link:' + os.readlink(path)
            target = path.resolve()
            if target.is_relative_to(tree) and target.exists() and target not in seen:
                seen.add(target)
                add(target)
        elif path.is_dir():
            # A folder alone loads nothing, and CLIs make empty ones for their own bookkeeping.
            for child in sorted(path.iterdir()):
                add(child)
        elif path.is_file():
            found[key] = hashlib.sha256(path.read_bytes()).hexdigest()
        elif path.exists():
            found[key] = 'other'

    for folder, folders, files in os.walk(tree):
        for name in sorted([*folders, *files]):
            if name.lower() in AGENT_DIRS or name.lower() in AGENT_FILES:
                add(Path(folder) / name)
        folders[:] = [name for name in folders
                      if name.lower() not in AGENT_DIRS and name not in ('.git', 'node_modules')]
    return found


def check_agent_config(state):
    """A provider CLI runs hooks from these files outside its own sandbox, so a session may only ever see what
    was there before any session of this task ran."""
    before = state['task']['agent_config']
    if before is None:
        raise Blocked('This task was pinned after implementation, so ADL cannot tell which agent settings were '
                      'there before it. No agent CLI is launched for it; review it in a chat')
    now = agent_config(state['tree'])
    if now != before:
        changed = sorted(path for path in now.keys() | before.keys() if now.get(path) != before.get(path))
        raise Blocked('Agent settings in the worktree changed since the task was pinned (' + ', '.join(changed[:8])
                      + '). An agent CLI would load them and could run them outside its sandbox, so nothing more '
                      'is launched. Remove the change, or review this work in a chat')


def declared_task_source(state):
    """The backlog file the dispatch names, else BACKLOG.md, when it is a tracked file; else None."""
    names = []
    for line in state['dispatch'].decode(errors='replace').splitlines():
        match = re.match(r'[\s>*+_-]*task source[\s*_]*:(.*)', line, re.I)
        if match:
            names += re.findall(r'[^\s`*#()\[\],;<>]+', match[1])[:1]
    for name in [*names, 'BACKLOG.md']:
        path = state['tree'] / name
        if (not Path(name).is_absolute() and '..' not in Path(name).parts and path.is_file()
                and path.resolve() == path
                and git(state['tree'], '--literal-pathspecs', 'ls-files', '--', name) == name):
            return name
    return None


# The only ways to say no approval is needed: the bare statement as a whole line. No text may follow, because
# free text can take the statement back.
NO_VISUAL = re.compile(
    r'(?:(?:owner )?visual (?:approval|review)(?: before commit)?\s*(?::|=|is)?\s*'
    r'(?:not required|not needed|not necessary|none|no|n/a)'
    r'|no (?:owner )?visual (?:approval|review)(?: is)?(?: needed| required)?)\.?', re.I)


def needs_visual(dispatch):
    """True when any line speaks of visual approval or review, unless that whole line says none is needed.
    Asking once too often costs an approval; missing a gate commits work the owner wanted to see first."""
    for line in dispatch.decode(errors='replace').splitlines():
        plain = re.sub(r'\s+', ' ', re.sub(r'[*_`]', '', line)).strip().lstrip('-+># ')
        if re.search(r'visual (?:approval|review)', plain, re.I) and not NO_VISUAL.fullmatch(plain):
            return True
    return False


def new_task(state, task_source=None, visual=False, *, late=False):
    """Where the task started. Taken before implementation; a chat review may take it late, without the
    guarantees that depend on having seen the untouched worktree."""
    tree = state['tree']
    if state['branch'] in SHARED_BRANCHES:
        raise Blocked(f'{state["branch"]} is a shared branch; give the task its own feature branch')
    if not late:
        changed = git(tree, 'status', '--porcelain', '--untracked-files=all')
        left = [state['paths'][name].name for name in ('summary', 'audit') if state['paths'][name].exists()]
        if changed or left:
            raise Blocked('Implementation has already started here ('
                          + ', '.join(left + [row[3:] for row in changed.splitlines()][:10])
                          + '); a task is pinned before it. Nothing was pinned or launched')
    base = git(tree, 'rev-parse', 'HEAD')
    load_checks(state, base)  # An unreadable list stops the task now, not after the work is done.
    if task_source and not (tree / task_source).is_file():
        raise Blocked(f'--task-source {task_source} is not a file in the worktree')
    return {'format': 1, 'slug': state['slug'], 'branch': state['branch'], 'worktree': str(tree), 'base': base,
            'task_source': task_source or declared_task_source(state),
            'visual': bool(visual or needs_visual(state['dispatch'])), 'late': late,
            'agent_config': None if late else agent_config(tree), 'round': 1, 'builder': None, 'rejected': None,
            'pending_visual': None, 'review': None}


def load_task(state):
    data = read(task_path(state))
    if data is None:
        return None
    try:
        task = json.loads(data)
        assert task['format'] == 1 and task['base'] and isinstance(task['round'], int)
    except (ValueError, KeyError, TypeError, AssertionError) as exc:
        raise Blocked(f'The task state at {task_path(state)} is unreadable') from exc
    if (task['worktree'], task['branch']) != (str(state['tree']), state['branch']):
        raise Blocked(f'This task was pinned on {task["branch"]} in {task["worktree"]}; the owner must remove '
                      f'{task_path(state)} to start it again elsewhere')
    return task


def open_task(worktree, slug, *, pin=True, task_source=None, visual=False, late=False):
    """Check that the slug names a current dispatch in a task worktree, and load or start its state."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}', slug):
        raise Blocked('Use the dispatch slug, for example my-task')
    tree = Path(worktree).expanduser().resolve()
    if not tree.is_dir():
        raise Blocked(f'Task worktree {tree} does not exist')
    if Path(git(tree, 'rev-parse', '--show-toplevel')).resolve() != tree:
        raise Blocked('Pass the top directory of the task worktree')
    common = Path(git(tree, 'rev-parse', '--path-format=absolute', '--git-common-dir')).resolve()
    own = Path(git(tree, 'rev-parse', '--path-format=absolute', '--git-dir')).resolve()
    if own == common:
        raise Blocked('A role runs in the task\'s own linked worktree, never in the main checkout')
    branch = git(tree, 'branch', '--show-current')
    if not branch:
        raise Blocked('The task worktree must be on its feature branch, not a detached HEAD')
    paths = handoff_paths(tree, slug)
    if not read(paths['dispatch']):
        raise Blocked(f'No current dispatch at {paths["dispatch"]}')
    if git(tree, 'check-ignore', '-q', str(paths['records'] / 'probe'), check=False):
        raise Blocked('.agent-delivery/dispatch/ must be ignored by Git before delegating')
    state = {'tree': tree, 'git_common_dir': common, 'git_dir': own, 'branch': branch, 'slug': slug,
             'paths': paths, 'dispatch': read(paths['dispatch']), 'launch_id': uuid4().hex,
             'object_format': git(tree, 'rev-parse', '--show-object-format'),
             'file_mode': git(tree, 'config', '--bool', '--default', 'true', '--get', 'core.filemode') == 'true'}
    state['task'] = load_task(state)
    if state['task'] is None:
        if not pin:
            raise Blocked('This task was not pinned before implementation. Pin it with: python3 '
                          f'{Path(__file__).resolve()} pin --worktree {tree} --slug {slug}')
        state['task'] = new_task(state, task_source, visual, late=late)
        save_task(state)
    return state


def check_rounds(state):
    if state['task']['round'] > 1 + MAX_FIX_ROUNDS:
        raise Blocked(f'Review rejected this task {MAX_FIX_ROUNDS + 1} times, so both fix rounds are used. The '
                      'owner decides how to replan it')


# Integrity: what no session may change.

def seal(state):
    """Record what a session must leave alone, immediately before it starts."""
    state['head'] = git(state['tree'], 'rev-parse', 'HEAD')
    state['tips'] = {ref: tip for ref, tip in branch_tips(state['tree']).items()
                     if ref != 'refs/heads/' + state['branch']}
    state['protected'] = watched(state)


def check_protected(state):
    now = watched(state)
    if now != state['protected']:
        changed = sorted(path for path in now.keys() | state['protected'].keys()
                         if now.get(path) != state['protected'].get(path))
        raise Blocked('The delegated session changed protected Git files (' + ', '.join(changed)
                      + '); restore them before running Git in this worktree')


def check_branches(state):
    if pinned_git(state, 'branch', '--show-current') != state['branch']:
        raise Blocked('The session changed the task branch')
    tips = {ref: tip for ref, tip in branch_tips(state['tree'], repo=state).items()
            if ref != 'refs/heads/' + state['branch']}
    if tips != state['tips']:
        # Reported, not repaired: the owner decides what to restore.
        moved = []
        for ref in sorted(tips.keys() | state['tips'].keys()):
            before, after = state['tips'].get(ref), tips.get(ref)
            if before != after:
                moved.append(f'{ref} (created at {after[:12]})' if before is None else
                             f'{ref} (deleted, was {before[:12]})' if after is None else
                             f'{ref} ({before[:12]} -> {after[:12]})')
        raise Blocked('Other branches moved during the session: ' + ', '.join(moved) + '; nothing was restored')


def check_integrity(state):
    # Before any Git command: changed configuration, hooks or repository pointers could make it run code.
    check_protected(state)
    try:
        check_branches(state)
        check_agent_config(state)
    finally:
        # And after the last one, so a change made while the checks ran is not missed.
        check_protected(state)


def restore_dispatch(state, notes):
    if read(state['paths']['dispatch']) != state['dispatch']:
        write_record(state, state['paths']['dispatch'], state['dispatch'])
        notes.append(note('The session changed the dispatch', 'the launcher restored the instructions'))


def note(what, reason):
    return {'what': what, 'reason': reason}


# The implementer.

def prepare_implement(state):
    check_rounds(state)
    state['previous_summary'] = read(state['paths']['summary'])


def complete_implement(state, session, final):
    """Keep the implementer's account of the work. Nothing in it has to be typed a certain way."""
    notes, summary = [], read(state['paths']['summary'])
    number = state['task']['round']
    restore_dispatch(state, notes)
    if not summary or summary == state.get('previous_summary'):
        summary = (f'# Implementation summary: {state["slug"]} — Round {number}\n\n## Notes from the implementer\n\n'
                   + review.quoted(final)).encode(errors='replace')
        write_record(state, state['paths']['summary'], summary)
    snapshot = candidate_tree(state, repo=state)
    if snapshot == commit_tree(state, state['task']['base']):
        notes.append(note('The implementation changed no files', 'the reviewer judges whether that is right'))
    state['task']['builder'] = session
    save_task(state)
    head = pinned_git(state, 'rev-parse', 'HEAD')
    return {'handoff': str(state['paths']['summary']), 'round': number, 'head': head,
            'candidate': candidate_id(head, snapshot), 'follow_ups': notes}


# The project's checks.

def load_checks(state, base):
    row = git(state['tree'], 'ls-tree', base, '--', checks.FILE).split()
    data = git(state['tree'], 'cat-file', 'blob', row[2], raw=True) if row else None
    try:
        return checks.parse(data)
    except checks.Invalid as exc:
        raise Blocked(str(exc)) from exc


def run_checks(state, snapshot, extra_writable=(), stop_with_parent=False):
    """Run each listed check on the work about to be reviewed and keep its real output."""
    listed, results = load_checks(state, state['task']['base']), []
    if not listed:
        return results
    tree, records = state['tree'], state['paths']['records']
    denied = [state['git_common_dir'], tree / '.git', *(tree / name for name in (*AGENT_DIRS, *AGENT_FILES))]
    folder = results_folder(state) / 'checks' / f'{state["slug"]}--{uuid4().hex[:12]}'
    head = git(tree, 'rev-parse', 'HEAD')
    for number, check in enumerate(listed, 1):
        seal(state)
        stem = records / f'checks-{state["launch_id"][:8]}-{number:02d}'
        started, home = time.time(), tempfile.mkdtemp(prefix='check-home-')
        try:
            shell = ['/bin/sh', '-c', 'exec 2>&1\n' + check['run']]
            command, confinement, env = checks.confine(shell, tree, denied, home, extra_writable, check['network'])
            code, output, survivors = run_session(command, state, check['timeout'], stem.with_suffix('.log'),
                                                  stem.with_suffix('.stderr'), stop_with_parent, env)
        except checks.Invalid as exc:
            raise Blocked(str(exc)) from exc
        finally:
            shutil.rmtree(home, ignore_errors=True)
        check_protected(state)
        check_branches(state)
        data = output.encode(errors='replace')
        log = folder / f'{number:02d}.log'
        write_owned(log, data)
        results.append({'name': check['name'], 'run': check['run'], 'exit_code': code,
                        'seconds': round(time.time() - started, 1), 'confinement': confinement,
                        'log': str(log), 'sha256': hashlib.sha256(data).hexdigest()})
        if survivors:
            raise Blocked(f'Check {check["name"]!r} left processes running: ' + ', '.join(map(str, survivors)))
        if code is None or code in (126, 127):
            why = (f'did not finish within {check["timeout"]} seconds' if code is None
                   else 'could not start its command')
            raise Blocked(f'Check {check["name"]!r} {why}; see {log}. This is not a fix round: repair the check or '
                          'its setup, then run the review again')
    now = candidate_tree(state)
    changed = differences(snapshot, now, keys=snapshot.keys())
    if changed or git(tree, 'rev-parse', 'HEAD') != head:
        raise Blocked('The project checks changed the work they were checking: ' + ', '.join(changed[:8])
                      + '. Make the checks read-only, then run the review again')
    return results


def check_findings(results):
    return [f'Check {row["name"]!r} failed with exit status {row["exit_code"]}. The end of its output:\n'
            + Path(row['log']).read_text(errors='replace')[-3000:]
            for row in results if row['exit_code'] != 0]


# The review.

def candidate_id(head, snapshot):
    return hashlib.sha256(json.dumps([head, snapshot], sort_keys=True).encode()).hexdigest()


def content_id(snapshot):
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def begin_review(state, *, approve_visual=None, no_commit=False, extra_writable=(), stop_with_parent=False):
    """Fix what is being reviewed, then run the checks on it."""
    check_rounds(state)
    task = state['task']
    head = git(state['tree'], 'rev-parse', 'HEAD')
    snapshot = candidate_tree(state)
    if snapshot == commit_tree(state, task['base']):
        raise Blocked('There is nothing to review: the work is the same as the base commit')
    if content_id(snapshot) == task['rejected']:
        raise Blocked('Nothing changed since review rejected this work; implement the findings first')
    candidate = candidate_id(head, snapshot)
    # Only the invoking coordinator can supply the owner's decision.
    if approve_visual and approve_visual != candidate:
        raise Blocked('The work changed since the owner was asked, so that visual approval does not apply')
    if approve_visual and task['pending_visual'] != candidate:
        raise Blocked('Nothing is waiting for that visual approval')
    # The gate may have reached the dispatch after the task was pinned.
    waiting = not approve_visual and bool(task['visual'] or task['pending_visual']
                                          or needs_visual(state['dispatch']))
    source = task['task_source'] and read(state['tree'] / task['task_source'])
    untracked = git(state['tree'], 'ls-files', '-z', '--others', '--exclude-standard').split('\0')
    return {'left_out': sorted(filter(runtime_cache, filter(None, untracked)))[:8],
            'source': (source or b'').decode(errors='surrogateescape').strip(),
            'head': head, 'tree': snapshot, 'candidate': candidate, 'approved': bool(approve_visual),
            'pending': waiting and not no_commit, 'no_commit': no_commit,
            'checks': run_checks(state, snapshot, extra_writable, stop_with_parent)}


def commit_instruction(state, ctx):
    source = state['task']['task_source']
    if ctx['pending']:
        return 'Owner visual approval is still pending: do not commit or change any file, even if you accept.'
    if ctx['no_commit']:
        return 'The owner opted out of a commit: do not commit or change any file.'
    return (('The owner approved this exact work visually. ' if ctx['approved'] else '')
            + 'Only if you accept: '
            + (f'mark this task\'s status done in {source} if it has one, then ' if source else '')
            + 'commit all of the reviewed work (not caches or build output) on this branch in one new commit, following the project\'s commit '
            'rules (nothing to commit is fine when it is committed already). Then give your answer.')


def recorded(state):
    """The result already saved for exactly this commit, so a repeated audit does not redo it."""
    head = git(state['tree'], 'rev-parse', 'HEAD')
    path = result_path(state, head)
    data = read(path)
    if not data or commit_tree(state, head) != candidate_tree(state):
        return None
    result = json.loads(data)
    if result['verdict'] != 'accepted':
        return None
    return {'verdict': 'accepted', 'closure': 'committed', 'audited_commit': head, 'result': result,
            'result_path': str(path), 'follow_ups': result['follow_ups'], 'recovered': True}


def result_path(state, identity):
    return results_folder(state) / f'{state["slug"]}--{identity[:16]}.json'


def save_result(state, ctx, verdict, commit, reviewer, notes):
    """The plain accepted or rejected result, kept where no delegated session can write."""
    accepted = verdict['verdict'] == 'accepted'
    result = {'format': 1, 'task': state['slug'], 'verdict': 'accepted' if accepted else 'rejected',
              'commit': commit, 'builder': state['task']['builder'], 'reviewer': reviewer,
              'branch': state['branch'], 'base': state['task']['base'], 'round': state['task']['round'],
              'task_source': state['task']['task_source'],
              'checks': ('none' if not ctx['checks'] else
                         'passed' if all(row['exit_code'] == 0 for row in ctx['checks']) else 'failed'),
              'check_runs': ctx['checks'], 'summary': verdict['summary'], 'findings': verdict['findings'],
              'follow_ups': notes}
    path = result_path(state, commit or ctx['candidate'])
    write_owned(path, (json.dumps(result, indent=2) + '\n').encode())
    return result, path


def check_commit(state, ctx):
    """The commit an accepted review may be credited with: the reviewed state itself, or one commit on it,
    holding exactly the reviewed work. Only the task source may differ, for its status."""
    head = pinned_git(state, 'rev-parse', 'HEAD')
    if head != ctx['head']:
        if pinned_git(state, 'rev-list', '--parents', '-n', '1', head).split() != [head, ctx['head']]:
            raise Unready(f'the branch is at {head[:12]}, which is not one commit on the reviewed state '
                          f'{ctx["head"][:12]}; squash or amend into a single commit')
    committed = commit_tree(state, head)
    source = state['task']['task_source']
    before, after = ctx['tree'].get(source), committed.get(source)
    if source and before != after and not (before and after and before[0] == after[0] and status_only(
            ctx['source'], pinned_git(state, 'cat-file', 'blob', after[1]))):
        raise Unready(f'commit {head[:12]} changes {source} beyond the task status; keep the file and change only '
                      'its status line')
    changed = [path for path in differences(ctx['tree'], committed) if path != source]
    if changed:
        what = 'the reviewed work is not committed' if head == ctx['head'] else (
            f'commit {head[:12]} does not hold exactly the reviewed work')
        raise Unready(what + ': ' + ', '.join(changed[:8]) + '; commit (or amend) the reviewed files unchanged')
    if pinned_git(state, 'status', '--porcelain', '--untracked-files=no', '--ignore-submodules=all'):
        raise Unready('tracked files still have uncommitted changes')
    return head


def status_only(before, after):
    """True when the two texts of a backlog differ only in status lines, ticked boxes and blank lines."""
    old, new = ([CHECKBOX.sub(r'\1 \2', line) for line in text.splitlines()
                 if line.strip() and not STATUS_LINE.match(line)] for text in (before, after))
    return old == new


def source_notes(state, ctx, commit):
    """Task status is bookkeeping: a status left as it was is noted, never a reason to discard reviewed work."""
    source = state['task']['task_source']
    if not source:
        return []
    if commit_tree(state, commit).get(source) in (ctx['tree'].get(source),
                                                  commit_tree(state, state['task']['base']).get(source)):
        return [note(f'The review did not update the task status in {source}',
                     'check it says done, or mark it in a bookkeeping change')]
    return []


def complete_review(state, ctx, verdict, reviewer, extra=()):
    """Record a readable verdict, after checking what the reviewer left against Git."""
    task, number = state['task'], state['task']['round']
    notes = list(verdict['follow_ups']) + list(extra)
    if ctx.get('left_out'):
        notes.append(note('Unignored cache files were not part of the reviewed work: ' + ', '.join(ctx['left_out']),
                          'ignore them in .gitignore, or commit them if the work needs them'))
    restore_dispatch(state, notes)
    head = pinned_git(state, 'rev-parse', 'HEAD')
    after = candidate_tree(state, repo=state, submodules=False)
    before = {path: (mode, None if mode == '160000' else oid) for path, (mode, oid) in ctx['tree'].items()}
    reply = {'verdict': verdict['verdict'], 'round': number, 'candidate': ctx['candidate'],
             'handoff': str(state['paths']['audit']), 'audited_commit': None, 'findings': verdict['findings']}
    stray = unexpected_files(before, after)
    if stray:
        reply['unexpected_files'] = stray
        notes.append(note('New files were left uncommitted: ' + ', '.join(stray[:8]), 'nobody reviewed them'))
    decision, commit = verdict['verdict'], None
    if decision != 'accepted' or ctx['pending'] or ctx['no_commit']:
        # Only an accepted review that may commit moves the branch or touches the reviewed work.
        if head != ctx['head']:
            raise Blocked(f'The reviewer committed although this review may not: the branch moved from '
                          f'{ctx["head"][:12]} to {head[:12]}')
        changed = differences(before, after, keys=before.keys())
        others = [path for path in changed if path != task['task_source']]
        if others:
            raise Blocked('The reviewer changed the work it reviewed: ' + ', '.join(others[:8]))
        if changed:
            notes.append(note(f'The reviewer edited {task["task_source"]} without accepting a commit',
                              'check its task status'))
    else:
        commit = check_commit(state, ctx)
        notes += source_notes(state, ctx, commit)

    document = review.audit_document(state['slug'], number, dict(verdict, follow_ups=notes), ctx['candidate'], commit)
    write_record(state, state['paths']['audit'], document)
    reply['follow_ups'] = notes
    if decision == 'cannot_verify':
        raise Blocked('The reviewer could not verify the work: ' + (verdict['summary'] or '; '.join(verdict['findings'])))
    if decision == 'accepted' and ctx['pending']:
        task['pending_visual'] = ctx['candidate']
        save_task(state)
        return dict(reply, closure='pending_visual')
    if ctx['no_commit'] and decision == 'accepted':
        notes.append(note('No commit was made', 'the owner or project opted out'))
    reply['closure'] = ('committed' if commit else 'no_commit' if decision == 'accepted' else None)
    reply['audited_commit'] = commit
    result, path = save_result(state, ctx, verdict, commit, reviewer, notes)
    reply.update(result=result, result_path=str(path))
    if decision == 'accepted':
        task['pending_visual'] = None
    else:
        write_record(state, state['paths']['dispatch'],
                     state['dispatch'] + review.findings_section(number, verdict['findings']).encode(errors='replace'))
        task.update(round=number + 1, rejected=content_id(ctx['tree']), pending_visual=None)
    task['review'] = None
    save_task(state)
    return reply


def reject_failed_checks(state, ctx):
    """Work that fails the project's own checks goes to a fix round without spending a review on it."""
    findings = check_findings(ctx['checks'])
    if not findings:
        return None
    verdict = {'verdict': 'remediation_needed', 'summary': 'The project checks failed.', 'findings': findings,
               'follow_ups': []}
    state['head'] = ctx['head']
    return complete_review(state, ctx, verdict, None)


# Sessions.

def walkthrough_instruction(dispatch):
    match = re.search(r'(?im)^[\s>*+_-]*(?:live )?walkthrough(?: mode| coverage)?[\s*_]*:[\s*_`]*(skip|focused|full)\b',
                      dispatch.decode(errors='replace'))
    return {'skip': 'Skip the live walkthrough and record the dispatch reason. Keep other required checks.',
            'focused': 'Run a focused walkthrough of the affected controls, transitions and recovery in the dispatch.',
            'full': 'Run the full journey end to end, including the dispatch’s recovery and replay paths.',
            None: 'Use the documented local walkthrough.'}[match and match[1].lower()]


def skill_instruction(provider, role):
    skill = 'delivery-' + role
    if provider == 'claude':
        return f'Invoke the {skill} skill by name using the Skill tool'
    return f'Load and follow the {skill} skill'


def role_prompt(role, instruction, state, ctx=None):
    """The handoff instruction a delegated session receives, wherever it is launched."""
    paths = state['paths']
    prompt = (
        f'This is a single ADL {role} handoff, not the whole delivery loop. '
        f'{instruction} for the assignment in {paths["dispatch"]}. '
        f'Your only task worktree is {state["tree"]} on {state["branch"]}. Run project commands from that worktree. '
        'Read the task source, the product brief and repository rules named by the dispatch. '
        'For a backlog task, read the corresponding BACKLOG.md entry as well as the dispatch. '
        'Follow any explicit supporting-skill requirements for the assigned deliverables and record what you used. '
        f'{walkthrough_instruction(state["dispatch"])} Use stdout or the task scratch directory for temporary '
        'evidence. Do not start another agent, reinvoke the delegation launcher, integrate, push or promote. '
        'Do not create, move or delete any other branch, and do not add or change agent settings (.claude, .codex, '
        '.gemini, .agents, .mcp.json): ADL holds a task that does. '
        f'The task started at commit {state["task"]["base"]}. {SANDBOX_RULE} ')
    if role == 'implement':
        return prompt + (f'Do not commit; the reviewer does. Write your summary to {paths["summary"]}: what you '
                         'changed, the checks you ran with their results, and anything not done. End your answer '
                         'with the same notes.')
    ran = ' '.join(f'{row["name"]}: passed (output in {row["log"]}).' for row in ctx['checks'])
    return prompt + (
        f'The implementer\'s summary, if any, is in {paths["summary"]}. '
        + (f'The launcher ran the project\'s checks on this exact work. {ran} ' if ran else
           'This project lists no checks, so verify behavior yourself. ')
        + 'Do not change implementation files. Accept work that does what was asked and has no defect that '
        'matters; record a minor gap as a follow-up with its reason instead of rejecting for it. '
        'If you reject, change nothing and list what must change: the launcher writes the next round. '
        + commit_instruction(state, ctx)
        + ' This answer replaces the audit record and remediation dispatch the skill describes. End with one JSON '
        'object of this shape and nothing after it: ' + review.shape())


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
        readable = [skills, *sorted({link.resolve() for link in skills.iterdir()})]
        (home / 'config' / 'config.json').write_text(guard_settings(readable))
        (home / 'config' / 'hooks.json').write_text(guard_hooks(home))
        (home / 'config' / 'seen.jsonl').touch()
    except BaseException:
        shutil.rmtree(home, ignore_errors=True)
        raise
    return home


def guard_report(home, output):
    """(requests the guard refused, why the session cannot be trusted or None)."""
    ran = [(row.get('conversation_id'), step) for row in rows(output)
           for step in [mapping(row.get('step_update'))] if step.get('tool_name') == 'run_command']
    ran = [(step.get('conversation_id') or outer, step.get('step_index')) for outer, step in ran]
    if any(not isinstance(conversation, str) or type(index) is not int for conversation, index in ran):
        return [], 'Antigravity reported a command in a form that cannot be checked against the sandbox guard'
    steps = set(ran)
    hooks, log = Path(home) / 'config' / 'hooks.json', Path(home) / 'config' / 'seen.jsonl'
    try:
        if hooks.is_symlink() or log.is_symlink() or log.stat().st_nlink != 1 or hooks.read_text() != guard_hooks(home):
            return [], 'The session changed the sandbox guard'
        seen = [mapping(json.loads(line)) for line in log.read_text().splitlines()]
    except (OSError, ValueError):
        return [], 'The sandbox guard cannot be read back'
    if sum(row.get('tool') == 'run_command' for row in seen) < len(steps):
        return [], ('Antigravity ran commands without the sandbox guard, so it cannot be stopped from asking to '
                    'leave its sandbox; do not use it unattended with this version of agy')
    # Without the command, which may hold a secret and is in the session's own log.
    return [{'action': str(row.get('tool'))}
            for row in seen if row.get('refused')][:10], None


def one_line(value):
    return ' '.join(str(value or '').split())[:500]


def launch_command(provider, prompt, state, model=None, effort=None, extra_writable=(), schema=None, resume=None,
                   guard=None):
    """A non-interactive session of the provider CLI, writing only to the task worktree, the Git data a
    commit on its branch needs and any extra directories the project's checks need."""
    tree = state['tree']
    git_paths = git_write_paths(state['git_common_dir'], state['git_dir'], state['branch'])
    writable = [str(tree), *map(str, git_paths), *(str(Path(path).expanduser().resolve()) for path in extra_writable)]
    shape = schema and json.dumps(review.SCHEMA, separators=(',', ':'))
    if provider == 'claude':
        # Claude Code also opens a linked worktree's shared Git folder to sandboxed commands; the files that
        # choose the repository and its configuration stay read-only there and inside the writable folders.
        protected = [str(path) for path in protected_paths(state)]
        settings = {'sandbox': {'enabled': True, 'failIfUnavailable': True, 'allowUnsandboxedCommands': False,
                                'autoAllowBashIfSandboxed': True,
                                'filesystem': {'allowWrite': writable, 'denyWrite': protected}},
                    'permissions': {'deny': [f'Edit(/{path})' for path in protected]}}
        # File tools write only inside the task worktree; everything else in dontAsk mode is refused.
        allowed = [*CLAUDE_UNSCOPED_TOOLS, f'Edit(/{tree}/**)', f'Write(/{tree}/**)']
        command = [shutil.which('claude') or 'claude', '-p', '--verbose', '--output-format', 'stream-json',
                   '--permission-mode', 'dontAsk', '--tools', CLAUDE_TOOLS, '--allowedTools', *allowed,
                   '--settings', json.dumps(settings, separators=(',', ':'))]
        command += ['--model', model] if model else []
        command += ['--effort', effort] if effort else []
        command += ['--json-schema', shape] if shape else []
        command += [f'--resume={resume}'] if resume else []
        return command + ['--', prompt]
    if provider == 'codex':
        command = [shutil.which('codex') or 'codex', '-a', 'never', 'exec', *(['resume'] if resume else []), '--json',
                   *([] if resume else ['-C', str(tree)]), '-c', 'sandbox_mode="workspace-write"',
                   '-c', f'sandbox_workspace_write.writable_roots={json.dumps(writable)}']
        command += ['-m', model] if model else []
        command += ['-c', f'model_reasoning_effort={json.dumps(effort)}'] if effort else []
        command += ['--output-schema', str(schema)] if schema else []
        return command + ([resume] if resume else []) + [prompt]
    if provider == 'antigravity':
        settings = {'toolPermission': 'proceed-in-sandbox', 'allowNonWorkspaceAccess': False}
        command = [shutil.which('agy') or 'agy', '--sandbox', '--mode', 'accept-edits',
                   *[arg for path in writable for arg in ('--add-dir', path)],
                   '--settings', json.dumps(settings), '--print', prompt, '--output-format', 'stream-json']
        command += ['--model', model] if model else []
        command += ['--effort', effort] if effort else []
        command += ['--json-schema', shape] if shape else []
        command += ['--conversation', resume] if resume else []
        command[1:1] = ['--gemini_dir', str(guard)] if guard else []
        return command
    raise Blocked(f'Unknown provider {provider!r}')


def mapping(value):
    return value if isinstance(value, dict) else {}


def listed(value):
    return value if isinstance(value, list) else []


def observed_session(provider, log, role, output=None):
    """What the provider's own event stream shows: model and whether the role skill was loaded."""
    skill = 'delivery-' + role
    model, skill_loaded, completed, denied, requests = None, False, None, [], []
    if output is None:
        try:
            output = log.read_text(errors='replace')
        except OSError:
            output = ''
    lines = output.splitlines()
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        if provider == 'claude':
            if row.get('type') == 'system' and row.get('subtype') == 'init':
                model = row.get('model') or model
            for item in listed(mapping(row.get('message')).get('content')):
                if (isinstance(item, dict) and item.get('type') == 'tool_use' and item.get('name') == 'Skill'
                        and mapping(item.get('input')).get('skill') == skill):
                    skill_loaded = True
            if row.get('type') == 'result':
                completed = row.get('subtype') == 'success' and not row.get('is_error')
                denied += [str(mapping(item).get('tool_name') or '')
                           for item in listed(row.get('permission_denials'))]
                for item in listed(row.get('permission_denials')):
                    asked = mapping(mapping(item).get('tool_input'))
                    requests.append((mapping(item).get('tool_name'),
                                     asked.get('command') or asked.get('file_path') or asked.get('url')))
        elif provider == 'codex':
            item = mapping(row.get('item'))
            if item.get('status') == 'declined':
                denied.append(str(item.get('type') or ''))
                requests.append((item.get('type'), item.get('command')))
        elif provider == 'antigravity':
            step = mapping(row.get('step_update'))
            if step.get('state') == 'ERROR':
                message = str(mapping(mapping(step.get('tool_info')).get('error')).get('message') or '')
                asked = re.match(r'permission check failed for (\w+) "(.*?)": user denied', message, re.S)
                if asked:
                    requests.append(asked.groups())
            if row.get('event') == 'init':
                model = mapping(row.get('init')).get('model') or model
            if row.get('event') == 'result':
                completed = mapping(row.get('result')).get('status') in ('SUCCESS', 'OK')
                denied += [str(mapping(item).get('action') or '')
                           for item in listed(mapping(row.get('result')).get('denied_actions'))]
    if provider != 'claude' and re.search(rf'{skill}/SKILL\.md', '\n'.join(lines)):
        skill_loaded = True
    return {'observed_model': model, 'skill_loaded': skill_loaded, 'completed_turn': completed,
            'denied_actions': sorted(set(filter(None, denied))),
            'denied_requests': [{'action': one_line(a), 'command': one_line(c)} for a, c in requests][:10]}


SESSION_ENV = 'ADL_SESSION_ID'
OUTPUT_LIMIT = 50_000_000


def system_tool(name):
    # A caller may run this launcher with a PATH that lacks the system folders; a PATH entry never replaces them.
    fixed = (folder + name for folder in ('/bin/', '/usr/bin/', '/usr/sbin/'))
    return next((path for path in fixed if os.access(path, os.X_OK)), None) or shutil.which(name)


def open_folder(tree, folder):
    # Open a folder below the worktree one component at a time, creating it, and never through a link:
    # an implementer can write inside the worktree, and the launcher is not sandboxed.
    fd = os.open(tree, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in Path(folder).relative_to(tree).parts:
            try:
                os.mkdir(part, dir_fd=fd)
            except FileExistsError:
                pass
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = following
    except OSError as exc:
        os.close(fd)
        raise Blocked(f'{folder} is not a plain folder inside the worktree; nothing was written through it') from exc
    return fd


def open_record(tree, path):
    # A new regular file at path. Whatever stood there, a link included, is removed, never written into.
    folder = open_folder(tree, path.parent)
    try:
        try:
            os.unlink(path.name, dir_fd=folder)
        except FileNotFoundError:
            pass
        handle = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=folder)
        return os.fdopen(handle, 'wb')
    except OSError as exc:
        raise Blocked(f'Cannot write the launcher record {path} without following a link') from exc
    finally:
        os.close(folder)


def write_record(state, path, data):
    with open_record(state['tree'], path) as stream:
        stream.write(data.encode(errors='surrogateescape') if isinstance(data, str) else data)


def process_table():
    # pid -> (parent, process group, start time) of every process of this user.
    # A process that has ended but is not yet reaped runs nothing, so it is left out.
    done = subprocess.run([system_tool('ps') or 'ps', '-axo', 'pid=,ppid=,pgid=,uid=,stat=,lstart='], capture_output=True, text=True,
                          env=dict(os.environ, LC_ALL='C'))  # start times are parsed as English dates
    table = {}
    for line in done.stdout.splitlines():
        parts = line.split(None, 5)
        if len(parts) == 6 and parts[3] == str(os.getuid()) and not parts[4].startswith('Z'):
            table[int(parts[0])] = (int(parts[1]), int(parts[2]), parts[5].strip())
    return table


def marked_processes(marker):
    # Processes that still carry this session's environment marker, wherever they moved to. macOS hides the
    # environment of its own system binaries; those are found by following the process tree instead.
    token = f'{SESSION_ENV}={marker}'
    if Path('/proc/self/environ').exists():
        found = set()
        for entry in Path('/proc').iterdir():
            if entry.name.isdigit():
                try:
                    if token.encode() in (entry / 'environ').read_bytes().split(b'\0'):
                        found.add(int(entry.name))
                except OSError:
                    continue
        return found
    done = subprocess.run([system_tool('ps') or 'ps', '-axEww', '-o', 'pid=,command='], capture_output=True)
    return {int(line.split(None, 1)[0]) for line in done.stdout.splitlines() if token.encode() in line}


def end_process_group(pid):
    """Kill every process still in the session's process group. Processes that left the group are followed
    and stopped by Session."""
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


class Session:
    # Every process one provider session starts, followed while it runs.
    def __init__(self, pid, marker):
        self.pid, self.marker, self.seen = pid, marker, {}
        self.done = threading.Event()
        self.look()
        self.thread = threading.Thread(target=self.follow, daemon=True)
        self.thread.start()

    def look(self):
        table = process_table()
        known = {self.pid, *(pid for pid, started in self.seen.items() if table.get(pid, (0, 0, ''))[2] == started)}
        grew = True
        while grew:
            grew = False
            for pid, (parent, group, started) in table.items():
                if pid not in known and pid != os.getpid() and (parent in known or group == self.pid):
                    known.add(pid)
                    grew = True
        for pid in known:
            if pid in table:
                self.seen.setdefault(pid, table[pid][2])

    def follow(self):
        while not self.done.wait(0.2):
            self.look()

    def stop(self):
        # Kill what the session started; returns any that would not die.
        self.done.set()
        self.thread.join()
        left = set()
        for _ in range(5):
            self.look()
            table = process_table()
            left = {pid for pid, started in self.seen.items() if table.get(pid, (0, 0, ''))[2] == started}
            left |= marked_processes(self.marker) & set(table)
            left.discard(os.getpid())
            end_process_group(self.pid)
            if not left:
                break
            for pid in left:
                try:
                    os.kill(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            time.sleep(0.1)
        return sorted(left)


def worktree_users(tree, since):
    # Processes started during the session that still work inside the worktree but could not be tied to it.
    # They are reported, never stopped: they may not be ours. One that ends by itself within a few seconds, such
    # as Git tidying up after a commit, was not left running.
    late = time.monotonic() + SETTLE
    while True:
        found = seen_in(tree, since)
        if not found or time.monotonic() >= late:
            return found
        time.sleep(0.5)


def seen_in(tree, since):
    if not system_tool('lsof'):
        return []
    done = subprocess.run([system_tool('lsof'), '-a', '-u', str(os.getuid()), '-d', 'cwd', '-Fpn'], capture_output=True, text=True)
    found, pid = set(), None
    for line in done.stdout.splitlines():
        if line.startswith('p'):
            pid = int(line[1:])
        elif line.startswith('n') and pid not in (None, os.getpid(), os.getppid()):
            if line[1:] == str(tree) or line[1:].startswith(str(tree) + os.sep):
                found.add(pid)
    table = process_table()
    return sorted(pid for pid in found if pid in table
                  and time.mktime(time.strptime(table[pid][2])) >= int(since))


class Interrupted(BaseException):
    pass


def run_session(command, state, timeout, out_path, err_path, stop_with_parent=False, inherited=os.environ):
    # Run the provider session and stop everything it started, also when this launcher is interrupted.
    # Returns the exit status (None on timeout), its output as this launcher received it, which no other
    # process can rewrite, and the processes that survived. It returns only once nothing the session may have left
    # works in the worktree, or that has not ended in time: what such a process changes until then is there to be
    # compared, so no caller can compare too early.
    marker = state['launch_id']
    environment = session_environment(marker, inherited)
    captured, started = bytearray(), time.time()

    def pump(source, target, keep):
        for chunk in iter(lambda: source.read1(65536), b''):
            target.write(chunk)
            target.flush()
            if keep and len(captured) < OUTPUT_LIMIT:
                captured.extend(chunk)

    def interrupted(signum, frame):
        raise Interrupted(signum)

    parent = os.getppid()
    handled = ((signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
               if threading.current_thread() is threading.main_thread() else ())
    previous = {number: signal.signal(number, interrupted) for number in handled}
    session = None
    try:
        with open_record(state['tree'], out_path) as out, open_record(state['tree'], err_path) as err:
            process = subprocess.Popen(command, cwd=state['tree'], stdin=subprocess.DEVNULL, env=environment,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            readers = [threading.Thread(target=pump, args=(process.stdout, out, True), daemon=True),
                       threading.Thread(target=pump, args=(process.stderr, err, False), daemon=True)]
            survivors = []
            try:
                session = Session(process.pid, marker)
                for reader in readers:
                    reader.start()
                deadline, code = time.monotonic() + timeout, None
                while time.monotonic() < deadline:
                    try:
                        code = process.wait(timeout=0.2)
                        break
                    except subprocess.TimeoutExpired:
                        if stop_with_parent and os.getppid() != parent:
                            raise Interrupted('the caller exited')
            finally:
                # A second interrupt must not cut the cleanup short.
                for number in previous:
                    signal.signal(number, signal.SIG_IGN)
                survivors = session.stop() if session else []
                if not session:
                    end_process_group(process.pid)
                process.wait()
                for reader in readers:
                    if reader.is_alive():
                        reader.join(timeout=5)
    except Interrupted as exc:
        raise Blocked(f'The session was interrupted ({exc}); its processes were stopped and nothing was '
                      'credited') from None
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    survivors = sorted({*survivors, *worktree_users(state['tree'], started)})
    return code, bytes(captured).decode(errors='replace'), survivors


def rows(output):
    for line in output.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def final_message(provider, output):
    # The provider's own last answer, taken from its event stream.
    last = ''
    for row in rows(output):
        text = None
        if provider == 'claude' and row.get('type') == 'result':
            text = row.get('result')
        elif provider == 'codex' and mapping(row.get('item')).get('type') == 'agent_message':
            text = row['item'].get('text')
        elif provider == 'antigravity' and row.get('event') == 'result':
            text = mapping(row.get('result')).get('response')
        if isinstance(text, str) and text:
            last = text
    return last


def final_answer(provider, output):
    """What to read the verdict from: the schema-checked object where the provider reports one, else its text.
    Never a file in the worktree, which a leftover process could rewrite."""
    for row in reversed(list(rows(output))):
        holder = row if provider == 'claude' and row.get('type') == 'result' else (
            row.get('result') if provider == 'antigravity' and row.get('event') == 'result' else None)
        if isinstance(holder, dict) and isinstance(holder.get('structured_output'), dict):
            return holder['structured_output']
    return final_message(provider, output)


def session_identity(provider, output):
    """The provider's own session ID. It is recorded, never required."""
    key = {'claude': 'session_id', 'codex': 'thread_id', 'antigravity': 'conversation_id'}[provider]
    for row in rows(output):
        found = row.get(key)
        if isinstance(found, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,79}', found):
            return found
    return None


def chat_session(environment=os.environ):
    """The reviewing chat's ID where exactly one tool's variable says it; otherwise unknown. A tool started
    from another inherits the outer one's variables, so Claude's counts only when nothing else is there."""
    inner = [environment[key] for key in ('CODEX_THREAD_ID', 'ANTIGRAVITY_CONVERSATION_ID') if environment.get(key)]
    if len(inner) > 1:
        return None
    return inner[0] if inner else environment.get('CLAUDE_CODE_SESSION_ID')


def check_writable(state, folders):
    """An extra writable folder may never open what runs outside a sandbox: agent or Git settings."""
    home = Path.home().resolve()
    guarded = [*(home / name for name in (*AGENT_DIRS, '.config', '.gitconfig')), guard_base().resolve(),
               user_hooks(), state['git_common_dir']]
    for folder in folders:
        path = Path(folder).expanduser().resolve()
        if home.is_relative_to(path) or any(path.is_relative_to(other) or other.is_relative_to(path)
                                            for other in guarded):
            raise Blocked(f'--allow-write {folder} would let a session change settings that run unsandboxed; name '
                          'a narrower folder, such as one tool cache')


def next_stem(state, role, provider):
    records = state['paths']['records']
    os.close(open_folder(state['tree'], records))
    number = 1 + max((int(path.name[:2]) for path in records.iterdir() if re.match(r'\d\d-', path.name)), default=0)
    return records / f'{number:02d}-{role}-{provider}'


def launch_agent(args, state, prompt, stem, resume=None):
    """Start one provider session and report what it did. The only way this launcher starts an agent CLI."""
    schema = None
    if args.role == 'audit':
        schema = stem.with_suffix('.schema')
        write_record(state, schema, json.dumps(review.SCHEMA))
    guard = None
    if args.provider == 'antigravity':  # one folder for the whole role, so a session can be resumed
        if user_hooks().is_relative_to(state['tree']):
            raise Blocked('~/.gemini/config/hooks.json points into the task worktree, which the session writes')
        guard = state.get('agy_home') or make_guard()
        state['agy_home'] = guard
        (guard / 'config' / 'seen.jsonl').write_text('')
    command = launch_command(args.provider, prompt, state, args.model, args.effort, args.allow_write, schema, resume,
                             guard)
    if not shutil.which(command[0]):
        raise Blocked(f'The {args.provider} CLI ({command[0]}) is not installed or not on PATH')
    write_record(state, stem.with_suffix('.prompt.txt'), prompt)
    # A branch ref kept only in packed-refs is rewritten as a loose ref, so its folder must exist up front.
    for path in git_write_paths(state['git_common_dir'], state['git_dir'], state['branch'])[2:]:
        path.mkdir(parents=True, exist_ok=True)
    check_agent_config(state)  # Before every start: an earlier session or check could have written some.
    started = time.time()
    code, output, survivors = run_session(command, state, args.timeout, stem.with_suffix('.jsonl'),
                                          stem.with_suffix('.stderr'), args.stop_with_parent)
    refused, unguarded = guard_report(guard, output) if guard else ([], None)
    record = {'role': args.role, 'provider': args.provider, 'requested_model': args.model,
              'requested_effort': args.effort, 'worktree': str(state['tree']), 'branch': state['branch'],
              'slug': state['slug'], 'exit_code': code, 'elapsed_seconds': round(time.time() - started, 1),
              'log': str(stem.with_suffix('.jsonl')), 'session': session_identity(args.provider, output),
              **observed_session(args.provider, stem.with_suffix('.jsonl'), args.role, output),
              'final_message': final_message(args.provider, output)[-20000:]}
    if refused:
        record['blocked_requests'] = refused
    failure = None
    if survivors:
        failure = 'Processes started during the session are still running: ' + ', '.join(map(str, survivors))
    elif code is None:
        failure = f'The {args.provider} session timed out after {args.timeout} seconds'
    elif code != 0:
        failure = f'The {args.provider} session exited with status {code}; see {stem}.stderr'
    elif args.model and record['observed_model'] and record['observed_model'] != args.model:
        failure = f'Requested {args.model} but the session reported {record["observed_model"]}'
    if unguarded:
        failure, record['unguarded'] = f'{failure}. {unguarded}' if failure else unguarded, True
    # These also run after a failed session; its failure stays the reason, with anything found added to it.
    try:
        check_integrity(state)
    except Blocked as exc:
        failure = f'{failure}. The integrity check after the session also found: {exc}' if failure else str(exc)
    return record, failure, final_answer(args.provider, output)


def run_implement(args, state, record):
    prepare_implement(state)
    seal(state)
    stem = state['stem'] = next_stem(state, args.role, args.provider)
    prompt = role_prompt('implement', skill_instruction(args.provider, 'implement'), state)
    session, failure, _ = launch_agent(args, state, prompt, stem)
    record.update(session)
    if failure:
        raise Blocked(failure)
    record.update(complete_implement(state, session['session'], session['final_message']))
    write_record(state, stem.with_suffix('.dispatch.md'), state['dispatch'])
    write_record(state, stem.with_suffix('.summary.md'), read(state['paths']['summary']))


def run_audit(args, state, record):
    kept = recorded(state)
    if kept:
        record.update(kept)
        return
    ctx = begin_review(state, approve_visual=args.approve_visual, no_commit=args.no_commit,
                       extra_writable=args.allow_write, stop_with_parent=args.stop_with_parent)
    failed = reject_failed_checks(state, ctx)
    if failed:
        record.update(failed)
        return
    seal(state)
    stem = first = state['stem'] = next_stem(state, args.role, args.provider)
    prompt = role_prompt('audit', skill_instruction(args.provider, 'audit'), state, ctx)
    resume, again, skilled = None, prompt, False
    for attempt in range(1, ASKS + 1):
        session, failure, answer = launch_agent(args, state, again, stem, resume)
        skilled = skilled or session['skill_loaded']
        record.update(session, skill_loaded=skilled, attempts=attempt)
        if failure:
            raise Blocked(failure)
        verdict, problem = review.parse(answer)
        if verdict:
            extra = [note('The session did not show it loaded delivery-audit',
                          'read its log before relying on the review')] if not skilled else []
            try:
                record.update(complete_review(state, ctx, verdict, session['session'], extra))
                write_record(state, first.with_suffix('.audit.md'), read(state['paths']['audit']))
                write_record(state, first.with_suffix('.dispatch.md'), state['dispatch'])
                return
            except Unready as exc:
                problem = str(exc)
                again = (f'You accepted the work, but {problem}. Finish that, changing nothing else, then answer '
                         'again with the same JSON shape.')
        else:
            again = (f'Your verdict could not be read: {problem}. Do not redo the review or change anything. Answer '
                     'with only the JSON object: ' + review.shape())
        # A session that cannot be resumed is asked afresh, with the whole assignment.
        resume = session['session']
        again = again if resume else prompt + ' A previous attempt ended because ' + problem + '.'
        stem = first.with_name(f'{first.name}-ask{attempt + 1}')
    raise Blocked(f'After {ASKS} attempts the review is still not usable: {problem}. The work is left as it is; run '
                  'the audit again, without rebuilding')


def run_bridge(args, state, directory, record):
    """Ask the trusted host to run the role; it does every check and write."""
    directory = Path(directory)
    token = uuid4().hex
    pending, request, reply = (directory / (token + suffix) for suffix in ('.pending', '.json', '.reply'))
    deadline = time.monotonic() + args.timeout
    pending.write_text(json.dumps({'role': args.role, 'provider': args.provider, 'model': args.model,
                                   'effort': args.effort, 'worktree': str(state['tree']), 'slug': args.slug,
                                   'no_commit': args.no_commit}))
    pending.replace(request)
    while time.monotonic() < deadline:
        if reply.is_file():
            result = json.loads(reply.read_text())
            if result.get('status') != 'completed':
                raise Blocked(result.get('reason') or 'Bridge rejected the handoff')
            (directory / (token + '.ack')).write_text('read')
            record.update(result)
            return
        time.sleep(.05)
    raise Blocked('Delegation reply timed out')


# A review done in a chat.

def run_begin_review(args, state, record):
    ctx = begin_review(state, approve_visual=args.approve_visual, no_commit=args.no_commit,
                       extra_writable=args.allow_write)
    failed = reject_failed_checks(state, ctx)
    if failed:
        record.update(failed)
        return
    seal(state)
    state['task']['review'] = dict(ctx, tips=state['tips'])
    save_task(state)
    record.update(candidate=ctx['candidate'], checks=ctx['checks'], round=state['task']['round'],
                  base=state['task']['base'], instructions=commit_instruction(state, ctx), verdict_shape=review.shape())


def run_record(args, state, record):
    ctx = state['task']['review']
    if not ctx or ctx['candidate'] != args.candidate:
        raise Blocked('No open review of that candidate. Run begin-review, review, then record')
    verdict, problem = review.parse(Path(args.verdict).read_text(errors='replace'))
    if not verdict:
        raise Blocked(f'The verdict could not be read: {problem}. Write one JSON object: {review.shape()}')
    ctx = dict(ctx, tree={path: tuple(row) for path, row in ctx['tree'].items()})
    state['tips'] = ctx['tips']
    state['head'] = ctx['head']
    check_branches(state)
    extra = [note('The task was pinned after implementation', 'checks came from the commit reviewed on')] \
        if state['task']['late'] else []
    record.update(complete_review(state, ctx, verdict, chat_session(), extra))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('role', choices=('pin', *ROLES, 'begin-review', 'record'))
    parser.add_argument('--provider', choices=PROVIDERS, help='Required for implement and audit')
    parser.add_argument('--worktree', required=True, help='The task worktree recorded in the dispatch')
    parser.add_argument('--slug', required=True, help='The dispatch slug')
    parser.add_argument('--model', help='Model for the provider session; the CLI default when omitted')
    parser.add_argument('--effort', help='Reasoning effort for the provider session, where supported')
    parser.add_argument('--timeout', type=int, default=DEFAULT_TIMEOUT, help='Seconds to wait for the session')
    parser.add_argument('--allow-write', action='append', default=[], metavar='DIR',
                        help='Another directory the project\'s checks must write to (repeatable)')
    parser.add_argument('--task-source', metavar='PATH', help='pin: the backlog file, when the dispatch does not say')
    parser.add_argument('--visual', action='store_true', help='pin: the owner must approve this task visually')
    parser.add_argument('--approve-visual', metavar='CANDIDATE', help='The owner approved this pending candidate')
    parser.add_argument('--no-commit', action='store_true', help='Owner or project explicitly opted out of commit')
    parser.add_argument('--stop-with-parent', action='store_true',
                        help='Stop the provider session if the process that started this launcher exits')
    parser.add_argument('--candidate', help='record: the ID begin-review printed')
    parser.add_argument('--verdict', help='record: a file holding the reviewer\'s JSON answer')
    args = parser.parse_args(argv)
    if args.role in ROLES and not args.provider:
        parser.error(f'{args.role} needs --provider')
    if args.role == 'record' and not (args.candidate and args.verdict):
        parser.error('record needs --candidate and --verdict')
    record = {'role': args.role, 'provider': args.provider}
    state = None
    try:
        check_platform()
        if args.role not in ('audit', 'begin-review') and (args.approve_visual or args.no_commit):
            raise Blocked('Closure decisions apply only to a review')
        bridge = os.environ.get(BRIDGE_ENV) if args.role in ROLES else None
        if bridge and args.approve_visual:
            raise Blocked('Benchmark bridge cannot grant visual approval')
        state = open_task(args.worktree, args.slug, pin=args.role not in ('audit', 'record'), task_source=args.task_source,
                          visual=args.visual, late=args.role == 'begin-review')
        check_writable(state, args.allow_write)
        if args.role == 'pin':
            record.update(state['task'], status='pinned', pin=str(task_path(state)))
            record.pop('agent_config')
            print(json.dumps(record), flush=True)
            return 0
        if bridge:
            run_bridge(args, state, bridge, record)
        else:
            {'implement': run_implement, 'audit': run_audit, 'begin-review': run_begin_review,
             'record': run_record}[args.role](args, state, record)
        record['status'] = 'completed'
    except (Blocked, OSError, ValueError) as exc:
        reason = str(exc)
        if record.get('denied_actions'):
            reason += ('. The provider denied these actions in its non-interactive session: '
                       + ', '.join(record['denied_actions']))
            reason += ''.join(f'; asked for {row["action"]}: {row["command"]}'
                              for row in record.get('denied_requests', [])[:3] if row['command'])
        record.update(status='blocked', reason=reason)
    except Exception as exc:
        traceback.print_exc()
        record.update(status='blocked', reason=f'The launcher failed unexpectedly ({type(exc).__name__}: {exc}); '
                      'nothing was credited. This is a fault in ADL: report it with the traceback on stderr')
    if state and state.get('agy_home'):
        shutil.rmtree(state['agy_home'], ignore_errors=True)  # the launcher's own folder
    if state and args.role in ROLES and state['paths']['records'].is_dir():
        try:
            stem = state.get('stem') or next_stem(state, args.role, args.provider)
            write_record(state, stem.with_suffix('.json'),
                         json.dumps(record, indent=2) + '\n')
        except (Blocked, OSError, ValueError) as exc:
            record['records_error'] = str(exc)
    print(json.dumps(record), flush=True)
    return 0 if record['status'] == 'completed' else 2


if __name__ == '__main__':
    raise SystemExit(main())
