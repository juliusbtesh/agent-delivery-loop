#!/usr/bin/env python3
"""Launch one delivery-loop role on an assigned provider and verify its handoff.

    python3 delegate.py implement --provider codex --worktree ../my-task --slug my-task
    python3 delegate.py audit --provider claude --worktree ../my-task --slug my-task
    python3 delegate.py pin --worktree ../my-task --slug my-task

The call starts a fresh, non-interactive session of the provider's own CLI in the
task worktree, tells it to load the role's skill for the dispatch, waits for it to
finish, checks the handoff it left and prints one JSON line. Exit status 0 means the
handoff was completed and verified; 2 means blocked, with the reason in the JSON.

`pin` records, before any implementation, the task source and entry the dispatch
authorizes the audit's closure to mark done. `implement` pins on first launch; run
`pin` yourself before a native implementer starts. A pin is taken only while the
worktree is still exactly the dispatch's `Base`, with no changes, new files or
handoffs: once implementation has started nothing can be pinned. An audit requires
the pin and never re-reads it from the dispatch.

The launcher runs on macOS, Linux and WSL. On native Windows it launches nothing and
replies `blocked`: it cannot stop a session's process group or confine the session there.

When ADL_DELEGATION_BRIDGE names a directory, the same request goes to the host
process that serves that directory instead of a local launch. The ADL benchmark
uses this to launch provider sessions outside the coordinator's sandbox.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import signal
import subprocess
import sys
import threading
import time
from uuid import uuid4

ROLES = ('implement', 'audit')
PROVIDERS = ('claude', 'codex', 'antigravity')
BRIDGE_ENV = 'ADL_DELEGATION_BRIDGE'
DEFAULT_TIMEOUT = 1800
# Load exact sibling source even when the benchmark imports this launcher by file path.
_quality_spec = importlib.util.spec_from_file_location('adl_quality', Path(__file__).resolve().with_name('quality.py'))
quality = importlib.util.module_from_spec(_quality_spec)
_quality_spec.loader.exec_module(quality)
# Closure and ordinary launcher share one exact canonical class identity.
_capability_path = Path(__file__).resolve().with_name("protected_capability.py")
protected_capability = sys.modules.get("protected_capability")
if protected_capability is None:
    _capability_spec = importlib.util.spec_from_file_location("protected_capability", _capability_path)
    protected_capability = importlib.util.module_from_spec(_capability_spec)
    sys.modules["protected_capability"] = protected_capability
    _capability_spec.loader.exec_module(protected_capability)
elif Path(getattr(protected_capability, "__file__", "")).resolve() != _capability_path:
    raise ImportError("Foreign protected capability module")
VERDICTS = {'accepted': 'accepted', 'remediation needed': 'remediation_needed',
            'cannot verify': 'cannot_verify'}
# Tools a delegated Claude Code session may use. No Agent: a role never launches another role.
CLAUDE_TOOLS = 'Bash,Edit,Glob,Grep,Read,Skill,Write,TodoWrite'
# Pre-approved without a path; Edit and Write are approved only inside the task worktree.
CLAUDE_UNSCOPED_TOOLS = ('Bash', 'Glob', 'Grep', 'Read', 'Skill', 'TodoWrite')
# The launcher's own Git commands never run repository hooks or an fsmonitor command.
SAFE_GIT = ('-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null')


class Blocked(ValueError):
    """The role could not be launched or its handoff could not be verified."""


SNAPSHOT_RUNTIME_LEGACY = 'legacy'
SNAPSHOT_RUNTIME_PROTECTED = 'protected-v1'
SNAPSHOT_RUNTIME_HOLD = (
    'Protected snapshot runtime unavailable: authenticated host role and generation '
    'authority, immutable read consumers, and worker isolation are not integrated. '
    'Nothing was read, pinned, or launched; no legacy fallback.'
)


def require_runtime_route(owner_mode=SNAPSHOT_RUNTIME_LEGACY, request_mode=None):
    """Fail before worker-controlled reads; host mode is independent of requester.

    This is the protected runtime selection seam, NOT an authentication grant.
    Current adapters supply only synthetic snapshots and cannot enter a live
    protected route. Never fall back when either route explicitly requests it.
    """
    allowed = (SNAPSHOT_RUNTIME_LEGACY, SNAPSHOT_RUNTIME_PROTECTED)
    if type(owner_mode) is not str or owner_mode not in allowed or (
            request_mode is not None and
            (type(request_mode) is not str or request_mode not in allowed)):
        raise Blocked('Unknown snapshot runtime; no legacy fallback')
    if SNAPSHOT_RUNTIME_PROTECTED in (owner_mode, request_mode):
        raise Blocked(SNAPSHOT_RUNTIME_HOLD)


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
    environment.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0')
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


def protected_paths(state):
    """Files that decide which repository and configuration Git uses, and so what it may run."""
    common, own = state['git_common_dir'], state['git_dir']
    return [common / 'config', common / 'config.worktree', common / 'commondir', common / 'hooks', common / 'info',
            own / 'config.worktree', own / 'commondir', own / 'gitdir', state['tree'] / '.git']


def fingerprint(paths):
    """Content of each path (recursively for folders) without running Git."""
    result = {}
    for root in paths:
        pending = [root]
        while pending:
            path = pending.pop()
            if path.is_symlink():
                result[str(path)] = 'link:' + os.readlink(path)
            elif path.is_dir():
                result[str(path)] = 'dir'
                pending += sorted(path.iterdir())
            elif path.is_file():
                result[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
            elif path.exists():
                result[str(path)] = 'other'
    return result


def handoff_paths(tree, slug):
    dispatch = tree / '.agent-delivery' / 'dispatch' / (slug + '.md')
    return {'dispatch': dispatch, 'summary': dispatch.with_name(slug + '.summary.md'),
            'audit': dispatch.with_name(slug + '.audit.md'),
            'records': dispatch.with_name(slug + '.delegation')}


def read(path):
    return path.read_bytes() if path.is_file() and not path.is_symlink() else None


def branch_tips(tree, repo=None):
    rows = git(tree, 'for-each-ref', '--format=%(refname) %(objectname)', 'refs/heads', repo=repo)
    return dict(row.split(' ', 1) for row in rows.splitlines() if row)


# A task-source status field, as the backlog and audit skills write it, and the values closure may set.
STATUS_LINE = re.compile(
    r'^( {0,3}(?:[-*+][ \t]+)?(?:\*\*|__)?Status(?:\*\*|__)?[ \t]*:(?:\*\*|__)?[ \t]*)(.*?)[ \t]*$', re.I)
CLOSED_STATUSES = ('done', 'accepted')
# What an implementer may not write: any value that reads as finished, however it is qualified or decorated.
READS_CLOSED = re.compile(r'(?:done|accepted|completed?|closed|finished|shipped|merged|resolved|delivered)(?![a-z])',
                          re.I)
HEADING_LINE = re.compile(r'^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$')
SETEXT_UNDERLINE = re.compile(r'^ {0,3}(=+|-+)[ \t]*$')
FENCE_LINE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
PIN_FOLDER = 'adl-task-pins'


def markdown_lines(lines):
    """One (kind, level, title) per line: 'heading', 'text', or 'hidden' for a line inside a fenced code
    block or an HTML comment. Where Markdown is ambiguous a line counts as a heading, never as text, so a
    Status field is recognized in fewer places rather than more."""
    result, fence, comment = [], None, False
    for line in lines:
        line = line.rstrip('\r\n')
        opened = FENCE_LINE.match(line)
        if fence:
            if opened and opened[1][0] == fence[0] and len(opened[1]) >= len(fence) and not opened[2].strip():
                fence = None
            result.append(('hidden', 0, ''))
        elif comment:
            comment = '-->' not in line
            result.append(('hidden', 0, ''))
        elif opened:
            fence = opened[1]
            result.append(('hidden', 0, ''))
        elif (heading := HEADING_LINE.match(line)):
            result.append(('heading', len(heading[1]), (heading[2] or '').strip('`*_ ')))
        elif SETEXT_UNDERLINE.match(line) and result and result[-1][0] == 'text' and result[-1][2].strip():
            # The line above is a Setext heading; it is no longer a line of body text.
            result[-1] = ('heading', 1 if '=' in line else 2, result[-1][2].strip().strip('`*_ '))
            result.append(('hidden', 0, ''))
        else:
            comment = '<!--' in line and '-->' not in line.split('<!--')[-1]
            result.append(('hidden' if comment else 'text', 0, line))
    return result


def entry_section(lines, entry):
    """The task entry's section: (heading line, end line, lines of its own Status fields), or None when no
    single heading names the entry. A Status field is the entry's own only before its first subsection and
    outside code blocks and comments."""
    kinds = markdown_lines(lines)
    found = [index for index, (kind, _, title) in enumerate(kinds) if kind == 'heading' and title == entry]
    if len(found) != 1:
        return None
    start, level = found[0], kinds[found[0]][1]
    headings = [index for index in range(start + 1, len(lines)) if kinds[index][0] == 'heading']
    end = next((index for index in headings if kinds[index][1] <= level), len(lines))
    own_end = headings[0] if headings else len(lines)
    own = [index for index in range(start + 1, own_end)
           if kinds[index][0] == 'text' and STATUS_LINE.match(kinds[index][2])]
    return start, end, own


def entry_statuses(data, entry):
    """The values of the entry's own Status fields, or None when the file has no single heading for it."""
    lines = data.decode('utf-8', errors='replace').splitlines(keepends=True)
    section = entry_section(lines, entry)
    if section is None:
        return None
    return [STATUS_LINE.match(lines[index].rstrip('\r\n'))[2] for index in section[2]]


def reads_closed(value):
    return bool(READS_CLOSED.match(re.sub(r'^[^A-Za-z0-9]+', '', value)))


def status_change_only(before, after, entry):
    """True when the only difference is the entry's own, single Status field moving to done or accepted."""
    try:
        old = before.decode('utf-8').splitlines(keepends=True)
        new = after.decode('utf-8').splitlines(keepends=True)
    except UnicodeDecodeError:
        return False
    changed = [index for index, (a, b) in enumerate(zip(old, new)) if a != b]
    section = entry_section(old, entry)
    if len(old) != len(new) or len(changed) != 1 or not section:
        return False
    index = changed[0]
    # More than one Status field of its own is ambiguous, so none of them may be changed.
    if section[2] != [index] or entry_section(new, entry) != section:
        return False
    was, now = (STATUS_LINE.match(line.rstrip('\r\n')) for line in (old[index], new[index]))
    ending = lambda line: line[len(line.rstrip('\r\n')):]
    return bool(now and was[1] == now[1] and ending(old[index]) == ending(new[index])
                and now[2].strip('`*_ ').lower() in CLOSED_STATUSES)


def pin_location(state):
    """Kept in the repository's shared info folder, which delegated sessions cannot write and the launcher
    fingerprints, one file per task worktree and slug."""
    return state['git_common_dir'] / 'info' / PIN_FOLDER / f'{state["git_dir"].name}--{state["slug"]}.json'


def closure_location(state):
    """Where the launcher records the closure commit it verified: beside the pin, under a name no pin has."""
    path = pin_location(state)
    return path.with_name(path.name + '.closure')


def record_closure(state, commit):
    closure_location(state).write_text(
        json.dumps({'commit': commit, 'slug': state['slug'], 'branch': state['branch']}) + '\n')


def verified_closure_statuses(state):
    """The entry's Status fields in the closure commit this launcher verified, when that commit is still
    part of the feature branch; otherwise None."""
    data = read(closure_location(state))
    commit = json.loads(data).get('commit') if data else None
    if not commit or not re.fullmatch(r'[0-9a-f]{40,64}', commit):
        return None
    tree, name = state['tree'], f'{commit}:{state["pin"]["task_source"]}'
    # Always through the repository folders recorded at the start: this also runs after a session.
    if (git(tree, 'merge-base', '--is-ancestor', commit, 'HEAD', check=False, repo=state)
            or git(tree, 'cat-file', '-e', name, check=False, repo=state)):
        return None
    return entry_statuses(git(tree, 'cat-file', 'blob', name, repo=state, raw=True), state['pin']['entry'])


def check_task_open(state, who):
    """Only a verified audit closure marks the task done. Whoever implemented must have left the pinned
    entry open, with its single Status field still in place. Nothing is restored."""
    pin = state['pin']
    target = pinned_source(pin)
    if target is None:
        return
    source, entry = target
    data = read(state['tree'] / source)
    statuses = entry_statuses(data, entry) if data is not None else None
    if statuses is None:
        raise Blocked(f'{who} left the pinned task source {source} without a single heading for entry '
                      f'{entry!r}; removing or duplicating a task is not how it is closed, and the file was '
                      'left as found')
    closed = [value for value in statuses if reads_closed(value)]
    if closed and statuses != verified_closure_statuses(state):
        raise Blocked(f'{who} left the pinned entry {entry!r} in {source} marked {closed[0]!r}. Only an '
                      'accepted audit\'s verified closure marks a task done; reopen the entry before '
                      'delegating. It was left as found')
    if pin.get('status') is not None and len(statuses) != 1:
        raise Blocked(f'{who} left the pinned entry {entry!r} in {source} with {len(statuses)} Status fields '
                      'of its own where it was pinned with one; it was left as found')


def source_markup(text):
    """Remove paired emphasis across the declaration, preserving code spans and intraword underscores."""
    return re.sub(r'`[^`]*`|(?<!\w)(\*{1,2}|_{1,2})(?=\S)(.+?)(?<=\S)(?:(?<=\W)\1|\1(?!\w))',
                  lambda match: match[2] if match[1] else match[0], text)


def task_source(values, slug, *, saved=False):
    """Resolve one entire declaration. Only an absent field means no task source."""
    if values == []:
        return None
    if not isinstance(values, list) or len(values) != 1 or not isinstance(values[0], str):
        raise Blocked('Expected exactly one Task source declaration')
    value = source_markup(values[0]) if saved else values[0]
    token = r'[^\s`*#;,()]+'
    # Allow a single trailing note, never another target or an arbitrary suffix.
    pattern = re.compile(
        rf'(?P<target>`{token}#{token}`|(?:{token}|`{token}`)'
        rf'(?:#(?:{token}|`{token}`)|\s*`#{token}`)?)'
        r'(?:\s+\([^()#`;,]+\))?')
    candidates = [value]
    if saved and '`' in value:
        # Older writers stripped outer backticks. All valid readings must
        # resolve to one target, which read_pin compares to the protected pair.
        candidates.extend(('`' + value, value + '`', '`' + value + '`'))
    targets = {''.join(match['target'].replace('`', '').split()) for candidate in candidates
               if (match := pattern.fullmatch(candidate))}
    if len(targets) != 1:
        raise Blocked('Blank, malformed or ambiguous Task source. Use path or path#entry')
    name, _, entry = targets.pop().partition('#')
    path = Path(name)
    if (not path.parts or path.is_absolute() or '..' in path.parts or path.parts[0] in ('.git', '.agent-delivery')):
        raise Blocked(f'Task source {name!r} must be a relative file inside the worktree')
    return str(path), entry or slug


def dispatch_source(text, slug):
    values = []
    for line in metadata_lines(text):
        label, colon, value = source_markup(line).partition(':')
        if colon and label.strip().casefold() == 'task source':
            values.append(value.strip())
        elif colon and label.strip().replace('*', '').replace('_', '').casefold() == 'task source':
            raise Blocked('Malformed emphasis in Task source declaration')
    return task_source(values, slug)


def pinned_source(pin):
    source, entry = pin['task_source'], pin['entry']
    return None if source is None and entry is None else (source, entry)


def read_pin(state):
    path = pin_location(state)
    data = read(path)
    if data is None:
        return None
    try:
        pin = json.loads(data)
    except ValueError as exc:
        raise Blocked(f'Invalid task-source pin at {path}') from exc
    if not isinstance(pin, dict):
        raise Blocked(f'Invalid task-source pin at {path}')
    if (pin.get('worktree'), pin.get('branch'), pin.get('slug')) != (str(state['tree']), state['branch'],
                                                                      state['slug']):
        raise Blocked(f'The task-source pin at {path} belongs to another task; remove it before delegating')
    if 'task_source' not in pin or 'entry' not in pin:
        raise Blocked('Task-source pin lacks a resolved path or entry')
    target = pinned_source(pin)
    declared = dispatch_source(state['dispatch'].decode(errors='replace'), state['slug'])
    if 'source_kind' in pin:
        expected = 'absent' if target is None else 'resolved'
        if pin['source_kind'] != expected or 'source_fields' in pin:
            raise Blocked('Inconsistent task-source pin')
    elif 'source_fields' not in pin:
        if target is None or target != declared:
            raise Blocked('Cannot establish the original task source and entry from the legacy pin and dispatch')
        pin.setdefault('round', 1)
    elif task_source(pin['source_fields'], state['slug'], saved=True) != target:
        raise Blocked('Saved Task source declaration disagrees with the pinned path and entry')
    if declared != target:
        raise Blocked('Dispatch Task source differs from the pinned path and entry')
    return pin


def check_unimplemented(state):
    """A pin is only worth trusting when nothing can have touched the dispatch's instructions or the task
    source since dispatch: the worktree is exactly the dispatch's Base and holds no work or handoff yet."""
    tree, paths = state['tree'], state['paths']
    refuse = ('; the task source can only be pinned before implementation. Nothing was pinned or launched. '
              'Ask the owner whether to re-dispatch the task or have it audited without this launcher')
    bases = set(field(state['dispatch'].decode(errors='replace'), 'Base'))
    match = re.match(r'([0-9a-fA-F]{7,64})(?![0-9A-Za-z])', bases.pop()) if len(bases) == 1 else None
    if not match:
        raise Blocked('The dispatch must record exactly one Base commit SHA' + refuse)
    base = match[1]
    if git(tree, 'rev-parse', '--verify', '--quiet', base + '^{commit}', check=False):
        raise Blocked(f'The dispatch\'s Base {base} is not a commit in this repository' + refuse)
    if git(tree, 'rev-parse', '--verify', base + '^{commit}') != state['head']:
        raise Blocked(f'The feature branch is at {state["head"][:12]}, not at the dispatch\'s Base {base[:12]}'
                      + refuse)
    left = [paths[name].name for name in ('summary', 'audit') if paths[name].exists() or paths[name].is_symlink()]
    if left:
        raise Blocked('The worktree already holds a handoff (' + ', '.join(left) + ')' + refuse)
    changed = git(tree, 'status', '--porcelain', '--untracked-files=all', raw=True)
    if changed:
        names = [row[3:] for row in changed.decode(errors='replace').splitlines()]
        raise Blocked('The worktree already has changes or new files (' + ', '.join(names[:10])
                      + (', ...' if len(names) > 10 else '') + ')' + refuse)


def visual_gate(dispatch):
    values = field(dispatch.decode(errors='replace'), '(?:Pre-commit |Owner )?visual approval')
    if not values:
        return False
    if len(values) != 1 or values[0].lower() not in ('required', 'pending', 'not required'):
        raise Blocked('Specify Owner visual approval: required or not required')
    return values[0].lower() != 'not required'


def pending_path(state):
    return Path(str(pin_location(state)) + '.pending')


def handoff_round(data, kind, slug):
    lines = (data or b'').decode(errors='replace').splitlines()
    headings = [title for kind, level, title in markdown_lines(lines)
                if level == 1 and re.match(r'(Dispatch|Implementation summary|Audit):', title, re.I)]
    match = re.fullmatch(rf'# {kind}: {re.escape(slug)} [—–-] Round ([1-9][0-9]{{0,8}})',
                         lines[0].strip()) if lines else None
    if not match or len(headings) != 1:
        raise Blocked(f'Expected one # {kind}: {slug} — Round <N> heading')
    return int(match[1])


def candidate_id(state, head, snapshot, summary_hash):
    payload = [str(state['tree']), state['branch'], state['slug'], state['round'], head,
               snapshot, summary_hash]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def check_summary(state, data):
    if handoff_round(data, 'Implementation summary', state['slug']) != state['round']:
        raise Blocked('Implementation summary is for a different round')
    text = data.decode(errors='replace')
    bases = field(text, 'Base')
    if (len(bases) != 1 or not re.fullmatch('[0-9a-f]{7,64}', bases[0])
            or pinned_git(state, 'rev-parse', '--verify', bases[0] + '^{commit}') != state['pin']['base']):
        raise Blocked('Implementation summary must identify the pinned Base')
    if field(text, 'Branch') not in ([], [state['branch']]):
        raise Blocked('Wrong implementation summary Branch')
    if not summary_worktree_matches(text, str(state['tree'])):
        raise Blocked('Wrong implementation summary Worktree')


def prepare_closure(state, approve_visual=None, no_commit=False):
    # Only the invoking coordinator can supply the owner's decision.
    summary = state['summary']
    check_summary(state, summary)
    candidate = candidate_id(state, state['head'], state['candidate'], hashlib.sha256(summary).hexdigest())
    receipt = state['receipt']
    if state['pin'].get('quality') and not receipt.get('candidate'):
        raise Blocked('Opt-in quality policy requires a launcher-verified implementation receipt; '
                      'do not credit an unbound native summary')
    if receipt and not receipt.get('awaiting_summary'):
        if receipt.get('candidate') != candidate:
            raise Blocked('Stale implementation summary or changed candidate. Refresh implementation evidence')
    elif field(summary.decode(errors='replace'), 'Handoff ID'):
        raise Blocked('No verified implementation receipt for this summary')
    pending = read(pending_path(state))
    if approve_visual and (approve_visual != candidate or pending != candidate.encode()):
        raise Blocked('Visual approval does not match a pending audited candidate')
    gated = visual_gate(state['dispatch']) or state['pin'].get('visual_gate') or pending is not None
    state.update(candidate_id=candidate, approved=bool(approve_visual),
                 pending=bool(gated and not approve_visual), no_commit=no_commit)


def quality_path(state):
    return state['paths']['dispatch'].with_suffix('.quality.json')


def quality_bytes(path):
    if not path.exists() and not path.is_symlink():
        return None
    try:
        if (path.resolve() != path or not path.is_file() or path.stat().st_size > 65536):
            raise Blocked(f'Quality input must be a bounded regular file: {path.name}')
        return path.read_bytes()
    except (OSError, RuntimeError) as exc:
        raise Blocked(f'Cannot read bounded quality input: {path.name}') from exc


def read_quality(state, base):
    """Read the committed project policy and coordinator's ignored dispatch before pinning."""
    tree = state['tree']
    # Read the policy from the pinned base; working-tree changes can't opt out or alter its risk floors.
    base_row = pinned_git(state, 'ls-tree', base, '--', quality.POLICY)
    policy_file = tree / quality.POLICY
    spec_file = quality_path(state)
    if not base_row:
        if spec_file.exists() or spec_file.is_symlink():
            raise Blocked('Quality dispatch exists without a committed project policy')
        # A legacy repository may adopt the policy in a normal reviewed change.
        return None
    base_bits = base_row.split()
    if len(base_bits) != 4 or base_bits[0] != '100644' or base_bits[1] != 'blob':
        raise Blocked('Quality policy must be a non-executable regular file at the pinned base')
    committed = git(tree, 'cat-file', 'blob', base_bits[2], repo=state, raw=True)
    if quality_bytes(policy_file) != committed:
        raise Blocked('Working quality policy differs from the pinned base')
    try:
        spec_bytes = quality_bytes(spec_file)
        policy = quality.policy_from(committed)
        sha = quality.digest(committed)
        spec = quality.dispatch_from(spec_bytes, sha)
    except quality.Invalid as exc:
        raise Blocked(str(exc)) from exc
    return {'policy_sha256': sha, 'spec_sha256': quality.digest(spec_bytes),
            'policy': policy, 'spec': spec}


def check_quality_config(state):
    pinned = state['pin'].get('quality')
    current = read_quality(state, state['pin']['base'])
    if current != pinned:
        raise Blocked('The pinned quality policy or acceptance matrix changed; coordinator must re-dispatch')
    return pinned


def quality_risk(state, candidate):
    pinned = check_quality_config(state)
    if pinned is None:
        return None
    try:
        risk, _changed = quality.risk_for(pinned['policy'], pinned['spec'],
                                          commit_tree(state, state['pin']['base']), candidate)
        prior = state.get('receipt', {}).get('quality_risk', pinned['spec']['risk'])
        risk = max(risk, quality.tier(prior))
        quality.check_floor(pinned['spec'], risk)
    except quality.Invalid as exc:
        raise Blocked(str(exc)) from exc
    return risk


def quality_root(state):
    return state['paths']['dispatch'].with_suffix('.quality-evidence') / state['launch_id']


def quality_audit(state):
    pinned = check_quality_config(state)
    if pinned is None:
        return None
    try:
        root = quality_root(state)
        return quality.check_receipts(quality_bytes(root / 'receipts.json'), pinned['spec'],
                                      launch=state['launch_id'], candidate=state['candidate_id'],
                                      risk=state['quality_risk'], evidence_root=root)
    except quality.MandatoryCaseFailed as exc:
        state['quality_mandatory_case_failed'] = True
        raise Blocked(f'Quality gate blocked (mandatory case failed): {exc}. Preserve the candidate and failure; '
                      'correct any confirmed in-scope defect or resolve the test gap before closure. '
                      'Never relabel failure as pass or silently widen scope. Preserve any existing commit.') from exc
    except (ValueError, OSError, RuntimeError) as exc:
        state['quality_receipt_blocked'] = True
        raise Blocked(f'Quality gate blocked (evidence missing or invalid): {exc}. Preserve the implementation; '
                      'inspect retained results before deciding whether to reconcile evidence or correct a defect. '
                      'If a commit exists, preserve it and reconcile closure without rewriting branch history.') from exc


def new_pin(state):
    """The task source and entry the dispatch authorizes, read before any implementation."""
    tree = state['tree']
    check_unimplemented(state)
    pin = {'worktree': str(tree), 'branch': state['branch'], 'slug': state['slug'], 'base': state['head'],
           'visual_gate': visual_gate(state['dispatch']),
           'round': handoff_round(state['dispatch'], 'Dispatch', state['slug']),
           'dispatch_sha256': hashlib.sha256(state['dispatch']).hexdigest(), 'task_source': None, 'entry': None}
    pinned_quality = read_quality(state, state['head'])
    if pinned_quality is not None:
        pin['quality'] = pinned_quality
        if pin['round'] != 1:
            raise Blocked('Quality policy pin must start at round one')
    target = dispatch_source(state['dispatch'].decode(errors='replace'), state['slug'])
    pin['source_kind'] = 'absent' if target is None else 'resolved'
    if target is None:
        return pin
    name, entry = target
    staged = git(tree, '--literal-pathspecs', 'ls-files', '-s', '--', name).split()
    path = tree / name
    if (len(staged) != 4 or staged[0] not in ('100644', '100755') or staged[3] != name
            or path.resolve() != path or not path.is_file()):
        raise Blocked(f'Task source {name!r} must be a tracked regular file in the worktree')
    content = path.read_bytes()
    statuses = entry_statuses(content, entry)
    if statuses is None:
        raise Blocked(f'Task source {name} must have a single heading for entry {entry!r}')
    if any(reads_closed(value) for value in statuses):
        raise Blocked(f'Entry {entry!r} in {name} is already marked done or accepted before implementation; '
                      'reopen it or correct the dispatch. Nothing was pinned or launched')
    pin = dict(pin, task_source=name, entry=entry, task_source_sha256=hashlib.sha256(content).hexdigest(),
               status=statuses[0] if len(statuses) == 1 else None)
    if len(statuses) != 1:
        pin['reason'] = (f'Entry {entry!r} in {name} has {len(statuses)} Status fields of its own, not one; '
                         'closure may change nothing')
    return pin


def write_pin(state, pin):
    path = pin_location(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except FileExistsError:
        raise Blocked(f'A task-source pin appeared at {path} while pinning; check it before delegating') from None
    with os.fdopen(handle, 'w') as stream:
        json.dump(pin, stream, indent=2)
        stream.write('\n')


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


def unexpected_files(before, after):
    """New, non-ignored files the session left that the reviewed candidate did not have, other than caches."""
    return sorted(path for path in after.keys() - before.keys() if not ordinary_cache(path))


def differences(expected, actual, keys=None):
    return sorted(path for path in (keys if keys is not None else expected.keys() | actual.keys())
                  if expected.get(path) != actual.get(path))


def bookkeeping_allowed(state, path, after_mode, after_content):
    """Whether a difference at path is the pinned entry's expected status change."""
    before = state['candidate'].get(path)
    return (path == state['pin']['task_source'] and before and before[0] in ('100644', '100755')
            and after_mode == before[0] and after_content is not None
            and status_change_only(state['task_source_content'], after_content, state['pin']['entry']))


def correction_lines(text):
    """Ignore headings, examples, formatting and dispatch bookkeeping."""
    for kind, _, line in markdown_lines(text.splitlines()):
        if kind != 'text' or re.match(r'^(?: {4}|\t| *>)', line):
            continue
        value = re.sub(r'^\s*(?:[-*+]\s+)?', '', line).replace('**', '').replace('__', '')
        if re.match(r'(?:status|round|base|feature branch|parent branch|integration branch|worktree'
                    r'|worktree setup|pre-existing changes|task source|(?:owner |pre-commit )?visual approval'
                    r'|(?:live )?walkthrough(?: mode| coverage)?)\s*:', value, re.I):
            continue
        if re.search(r'\w', value):
            yield value


def check_remediation(state, previous, updated, number):
    old, new = previous.decode(errors='replace'), (updated or b'').decode(errors='replace')
    # Rewrapping, deleting or repeating existing prose supplies no correction.
    prior = ''.join(''.join(correction_lines(old)).split()).casefold()
    added = any(len(re.findall(r'\w+', line)) >= 2 and ''.join(line.split()).casefold() not in prior
                for line in correction_lines(new))
    if (handoff_round(updated, 'Dispatch', state['slug']) != number + 1
            or field(new, 'Feature branch') != [state['branch']]
            or field(new, 'Base') != field(old, 'Base')
            or dispatch_source(old, state['slug']) != pinned_source(state['pin'])
            or dispatch_source(new, state['slug']) != pinned_source(state['pin'])
            or not added):
        raise Blocked('Remediation must write the next round with the same task and substantive corrections')


def check_native_remediation(state, receipt, number):
    """Only a native audit of the last verified implementation can advance without a delegated audit receipt."""
    data = read(state['paths']['audit'])
    text = (data or b'').decode(errors='replace')
    if (state['role'] != 'implement' or not receipt.get('candidate') or receipt.get('audit_started')
            or (data and hashlib.sha256(data).hexdigest() == receipt.get('prior_audit'))
            or number != receipt['round'] + 1 or not receipt.get('dispatch')
            or handoff_round(data, 'Audit', state['slug']) != receipt['round']
            or field(text, 'Handoff ID') or field(text, 'Commit') or field(text, 'Closure')
            or field(text, 'Candidate') not in ([], [receipt['candidate']])
            or [v.lower().rstrip('.') for v in field(text, 'Verdict')] != ['remediation needed']):
        raise Blocked('Dispatch does not match the expected round')
    check_remediation(state, receipt['dispatch'].encode(), state['dispatch'], receipt['round'])
    prior = dict(state, round=receipt['round'])
    summary = read(state['paths']['summary'])
    if ((summary is not None and hashlib.sha256(summary).hexdigest() != receipt['summary_hash'])
            or candidate_id(prior, state['head'], candidate_tree(state), receipt['summary_hash']) != receipt['candidate']):
        raise Blocked('Native remediation does not match the previous implementation')


def remediation_module():
    rs = importlib.util.spec_from_file_location("adl_remediation", Path(__file__).resolve().with_name("remediation.py"))
    module = importlib.util.module_from_spec(rs)
    rs.loader.exec_module(module)
    return module


def load_remediation_plan(path, expected_sha=None):
    """Revalidate the same content-addressed plan/evidence at every corrective transition."""
    raw = quality_bytes(path)
    if raw is None:
        raise Blocked(f"Coordinator remediation plan required at {path}")
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha is not None and digest != expected_sha:
        raise Blocked("Remediation plan changed after prior verification")
    try:
        plan = quality.parse(raw)
        module = remediation_module()
        module.check_comparison_artifacts(plan, Path(str(path) + ".evidence"))
        return plan, digest, module
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise Blocked(f"Remediation plan/evidence blocked: {exc}") from exc


TRANSITION_FIELDS = {"version","phase","round","candidate","summary_sha256","summary_present",
    "dispatch_sha256","prior_audit_sha256","policy_sha256","spec_sha256","risk","plan_sha256",
    "parent_receipt_sha256","ready_receipt_sha256","host_parent_receipt_sha256","launch_id","transport"}
def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()

def transition_seal(receipt, envelope):
    return dict(receipt, transition=envelope, transition_sha256=sha_bytes(quality.canonical(envelope)))

def transition_read(receipt):
    if type(receipt) is not dict:raise Blocked("Invalid remediation receipt")
    e=receipt.get("transition")
    if (type(e) is not dict or set(e)!=TRANSITION_FIELDS or type(e.get("version")) is not int or e.get("version")!=1
            or sha_bytes(quality.canonical(e))!=receipt.get("transition_sha256")):
        raise Blocked("Missing or altered canonical remediation transition; replan")
    hashes=("candidate","summary_sha256","dispatch_sha256","prior_audit_sha256","policy_sha256","spec_sha256","parent_receipt_sha256")
    if (not all(type(e[k]) is str and re.fullmatch("[a-f0-9]{64}",e[k]) for k in hashes)
            or type(e["summary_present"]) is not bool or type(e["round"]) is not int or e["round"]<2
            or e["risk"] not in quality.TIERS or e["round"]!=receipt.get("round") or e["risk"]!=receipt.get("quality_risk")
            or (e["plan_sha256"] is not None and (type(e["plan_sha256"]) is not str or not re.fullmatch("[a-f0-9]{64}",e["plan_sha256"])))):
        raise Blocked("Malformed remediation transition identity")
    phase=e["phase"]
    if phase in ("correction-ready","audit-ready"):
        if any(e[k] is not None for k in ("ready_receipt_sha256","host_parent_receipt_sha256","launch_id","transport")):
            raise Blocked("Ready transition carries an in-flight identity")
    elif phase in ("correction-inflight","audit-inflight","correction-host-inflight","audit-host-inflight"):
        if (type(e["ready_receipt_sha256"]) is not str or not re.fullmatch("[a-f0-9]{64}",e["ready_receipt_sha256"])
                or type(e["launch_id"]) is not str or not re.fullmatch("[a-f0-9]{32}",e["launch_id"])
                or e["transport"] not in ("local","bridge") or (phase.endswith("host-inflight") and e["transport"]!="bridge")):
            raise Blocked("Invalid consumed transition identity")
    elif phase not in ("terminal-replan","terminal-accepted","terminal-hold"):
        raise Blocked("Unknown remediation transition phase")
    if phase.endswith("host-inflight"):
        if type(e["host_parent_receipt_sha256"]) is not str or not re.fullmatch("[a-f0-9]{64}",e["host_parent_receipt_sha256"]):
            raise Blocked("Host claim has no consumed client receipt identity")
    elif e["host_parent_receipt_sha256"] is not None:
        raise Blocked("Unexpected host-claim identity")

    return e

def transition_make(state, receipt, phase, *, candidate, summary_sha, present, dispatch_sha, audit_sha, plan_sha):
    pin=state["pin"]["quality"]
    return {"version":1,"phase":phase,"round":receipt["round"],"candidate":candidate,
        "summary_sha256":summary_sha,"summary_present":present,"dispatch_sha256":dispatch_sha,
        "prior_audit_sha256":audit_sha,"policy_sha256":pin["policy_sha256"],"spec_sha256":pin["spec_sha256"],
        "risk":receipt["quality_risk"],"plan_sha256":plan_sha,
        "parent_receipt_sha256":sha_bytes(read(state["receipt_path"]) or b""),
        "ready_receipt_sha256":None,"host_parent_receipt_sha256":None,"launch_id":None,"transport":None}

def transition_archive_path(state, digest):
    root=Path(str(pin_location(state))+".transitions")
    if (root.is_symlink() or root.resolve()!=root or not isinstance(digest,str)
            or not re.fullmatch("[a-f0-9]{64}",digest)):
        raise Blocked("Unsafe transition archive identity")
    return root/digest


def archive_transition_receipt(state, raw):
    need=transition_archive_path(state,sha_bytes(raw))
    need.parent.mkdir(exist_ok=True)
    if need.exists() or need.is_symlink():
        if quality_bytes(need)!=raw:raise Blocked("Changed archived transition receipt")
    else:
        try:
            with need.open("xb") as f:f.write(raw)
        except FileExistsError:
            if quality_bytes(need)!=raw:raise Blocked("Changed archived transition receipt")
    return need


def verify_transition_archive(state,e):
    refs={}
    for key in ("parent_receipt_sha256","ready_receipt_sha256","host_parent_receipt_sha256"):
        d=e[key]
        if d is not None:
            raw=quality_bytes(transition_archive_path(state,d))
            if raw is None or sha_bytes(raw)!=d:
                raise Blocked("Missing or changed prior transition receipt archive")
            try:refs[key]=quality.parse(raw)
            except ValueError as exc:raise Blocked("Malformed archived transition receipt") from exc
    parent=refs["parent_receipt_sha256"]
    if type(parent) is not dict or parent.get("quality_risk") not in quality.TIERS or quality.tier(parent["quality_risk"])>quality.tier(e["risk"]):
        raise Blocked("Archived transition risk lineage cannot be weakened")
    if e["phase"]=="correction-ready":
        if (parent.get("round")!=e["round"]-1 or parent.get("candidate")!=e["candidate"]
                or parent.get("summary_hash")!=e["summary_sha256"] or parent.get("audit_started") is not True):
            raise Blocked("Correction transition parent does not identify the audited candidate")
    if e["phase"]=="audit-ready":
        prior=transition_read(parent)
        if (prior["phase"] not in ("correction-inflight","correction-host-inflight","audit-inflight","audit-host-inflight")
                or any(prior[k]!=e[k] for k in ("round","dispatch_sha256","policy_sha256","spec_sha256","plan_sha256"))):
            raise Blocked("Audit transition parent does not identify the consumed correction/audit")
    if e["ready_receipt_sha256"] is not None:
        ready=transition_read(refs["ready_receipt_sha256"])
        label=e["phase"].split("-")[0]
        if (ready["phase"]!=label+"-ready"
                or any(ready[k]!=e[k] for k in ("round","candidate","summary_sha256","summary_present","dispatch_sha256",
                       "prior_audit_sha256","policy_sha256","spec_sha256","parent_receipt_sha256"))
                or quality.tier(ready["risk"])>quality.tier(e["risk"])
                or (label=="audit" and ready["plan_sha256"]!=e["plan_sha256"])):
            raise Blocked("Consumed transition differs from archived ready inputs")
    if e["host_parent_receipt_sha256"] is not None:
        client=refs["host_parent_receipt_sha256"]; prior=transition_read(client)
        if host_claim_value(client,prior)["transition"]!=e:
            raise Blocked("Claimed host phase differs from archived client launch")


def verify_transition_inputs(state, receipt, e, number, role):
    """One canonical observation of active dispatch/candidate/evidence before a role (and again before launch)."""
    verify_transition_archive(state,e)
    pin=check_quality_config(state)
    if (e["round"]!=number or e["policy_sha256"]!=pin["policy_sha256"] or e["spec_sha256"]!=pin["spec_sha256"]
            or e["risk"]!=receipt["quality_risk"]):
        raise Blocked("Remediation transition policy, risk or round changed")
    summary=read(state["paths"]["summary"])
    if (summary is not None)!=e["summary_present"] or (summary is not None and sha_bytes(summary)!=e["summary_sha256"]):
        raise Blocked("Remediation summary presence or bytes changed")
    if sha_bytes(read(state["paths"]["dispatch"]) or b"")!=e["dispatch_sha256"] or sha_bytes(read(state["paths"]["audit"]) or b"")!=e["prior_audit_sha256"]:
        raise Blocked("Remediation active dispatch or prior audit changed")
    actual=candidate_id(dict(state,round=number-1 if role=="implement" else number),
                        pinned_git(state,"rev-parse","HEAD"),candidate_tree(state,repo=state),e["summary_sha256"])
    if actual!=e["candidate"]:
        raise Blocked("Remediation audited candidate changed before role; replan")
    if role=="implement":
        original=receipt.get("remediation")
        expect={"candidate":e["candidate"],"summary_sha256":e["summary_sha256"],"summary_present":e["summary_present"],
                "audit_sha256":e["prior_audit_sha256"],"dispatch_sha256":e["dispatch_sha256"]}
        if original!=expect or not receipt.get("awaiting_summary"):
            raise Blocked("Remediation provenance differs from canonical transition")
    else:
        if (not e["summary_present"] or receipt.get("candidate")!=e["candidate"]
                or receipt.get("summary_hash")!=e["summary_sha256"] or receipt.get("prior_audit")!=e["prior_audit_sha256"]
                or sha_bytes(receipt.get("dispatch","").encode())!=e["dispatch_sha256"]
                or receipt.get("remediation_plan_sha256")!=e["plan_sha256"]):
            raise Blocked("Corrective implementation receipt differs from canonical transition")

def verify_transition_role(state, receipt, number, receipt_path, bridge_launch):
    """Ready is coordinator-only; a consumed bridge request is host-only and exact-once."""
    role=state["role"]
    e=transition_read(receipt)
    label="correction" if role=="implement" else "audit"
    expected=label+("-inflight" if bridge_launch is not None else "-ready")
    if (e["phase"]!=expected or (bridge_launch is not None and
            (e["transport"]!="bridge" or e["launch_id"]!=bridge_launch))):
        raise Blocked("Wrong or consumed remediation transition; do not restart")
    if role=="implement" and number>2:
        raise Blocked("One quality remediation attempt: replan")
    verify_transition_inputs(state,receipt,e,number,role)
    path=Path(str(pin_location(state))+f".remediation-{number}.json")
    plan,plan_sha,module=load_remediation_plan(path,e["plan_sha256"])
    if role=="implement":
        original=receipt["remediation"]
        binding=dict(original,round=number,receipt_sha256=e["ready_receipt_sha256"] if bridge_launch is not None else sha_bytes(read(receipt_path) or b""),
                     policy_sha256=e["policy_sha256"],spec_sha256=e["spec_sha256"],quality_risk=e["risk"])
        try: module.check_plan(plan,binding,[c["id"] for c in state["pin"]["quality"]["spec"]["cases"]])
        except (ValueError,TypeError,KeyError,OSError) as exc: raise Blocked(f"Remediation plan blocked: {exc}") from exc
        state["remediation_plan_path"]=path
    else:
        if not e["plan_sha256"]: raise Blocked("Missing corrected implementation plan identity")
        state["remediation_audit_plan"]=plan
        state["remediation_audit_plan_path"]=path
    state.update(remediation_plan_sha256=plan_sha,transition=e,
                 transition_receipt_sha256=sha_bytes(read(receipt_path) or b""),transition_bridge_host=bridge_launch is not None)

def transition_current(state, *, before_role=False):
    """Re-read protected receipt and bound plan/artifacts; optionally recompute active worktree."""
    raw=read(state["receipt_path"]) or b""
    if sha_bytes(raw)!=state["transition_receipt_sha256"]:
        raise Blocked("Remediation receipt changed between transitions")
    receipt=json.loads(raw)
    e=transition_read(receipt)
    if e!=state["transition"]: raise Blocked("Remediation envelope changed")
    verify_transition_archive(state,e)
    path=state.get("remediation_plan_path") or state.get("remediation_audit_plan_path")
    load_remediation_plan(path,state["remediation_plan_sha256"])
    if before_role:
        verify_transition_inputs(state,receipt,e,state["round"],state["role"])
    return receipt,e

def transition_write(state, receipt, e):
    receipt=transition_seal(receipt,e)
    raw=quality.canonical(receipt)
    old=read(state["receipt_path"])
    if not old:raise Blocked("Missing preceding transition receipt")
    archive_transition_receipt(state,old)
    verify_transition_archive(state,e)
    # Write whole canonical receipt atomically within protected single-writer
    # state, not an OS-level multi-writer transaction.
    import tempfile
    with tempfile.NamedTemporaryFile(dir=state["receipt_path"].parent,delete=False) as f:
        f.write(raw);f.flush();os.fsync(f.fileno())
        temp=Path(f.name)
    try:os.replace(temp,state["receipt_path"])
    finally:
        if temp.exists():temp.unlink()
    state.update(transition=e,transition_receipt_sha256=sha_bytes(raw))

def transition_consume(state, transport):
    receipt,e=transition_current(state,before_role=True)
    check_protected(state)
    if not e["phase"].endswith("-ready"):
        raise Blocked("Remediation transition already consumed")
    risk=quality.TIERS[state["quality_risk"]] if state["role"]=="audit" else e["risk"]
    if quality.tier(risk)<quality.tier(e["risk"]):raise Blocked("Remediation risk cannot decrease")
    e=dict(e,phase=e["phase"].replace("-ready","-inflight"),risk=risk,plan_sha256=state["remediation_plan_sha256"],
           ready_receipt_sha256=state["transition_receipt_sha256"],launch_id=state["launch_id"],transport=transport)
    receipt["quality_risk"]=risk
    if state["role"]=="audit":receipt["audit_started"]=True
    transition_write(state,receipt,e)
    state["protected"]=fingerprint(protected_paths(state))

def host_claim_value(receipt,e):
    if e["transport"]!="bridge" or e["phase"] not in ("correction-inflight","audit-inflight"):
        raise Blocked("Wrong or replayed host continuation")
    return transition_seal(receipt,dict(e,phase=e["phase"].replace("-inflight","-host-inflight"),host_parent_receipt_sha256=sha_bytes(quality.canonical(receipt))))

def claim_bridge_transition(state):
    """Host-only at connector boundary; ordinary launcher cannot enter this phase."""
    if not state.get("transition"): return
    if not state.get("transition_bridge_host"):
        mark_attempt(state)
        return
    receipt,e=transition_current(state,before_role=True)
    check_protected(state)
    if e["launch_id"]!=state["launch_id"]:raise Blocked("Wrong host launch identity")
    new=host_claim_value(receipt,e)
    transition_write(state,new,new["transition"])
    state["protected"]=fingerprint(protected_paths(state))

def adopt_bridge_transition(state):
    """Client accepts only the exact deterministic host claim, not arbitrary protected edits."""
    if not state.get("transition"):return
    old=state["transition_consumed_receipt"]
    expected=host_claim_value(old,state["transition"])
    raw=read(state["receipt_path"]) or b""
    if raw!=quality.canonical(expected):raise Blocked("Missing, stale or mismatched host remediation claim")
    e=expected["transition"]
    verify_transition_archive(state,e)
    now=fingerprint(protected_paths(state))
    path=str(state["receipt_path"])
    claim=str(transition_archive_path(state,e["host_parent_receipt_sha256"]))
    expected_protected=dict(state["protected"])
    expected_protected[path]=sha_bytes(raw);expected_protected[claim]=e["host_parent_receipt_sha256"]
    if now!=expected_protected:
        raise Blocked("Protected evidence changed during host handoff")
    state.update(transition=e,transition_receipt_sha256=sha_bytes(raw),protected=now)

def verify_transition_outcome(state, reply):
    if not state.get("transition"):return
    _,e=transition_current(state)
    if e["launch_id"]!=state["launch_id"] or e["phase"] not in ("correction-inflight","audit-inflight","correction-host-inflight","audit-host-inflight"):
        raise Blocked("Remediation outcome not bound to in-flight launch")
    if e["transport"]=="bridge" and not e["phase"].endswith("host-inflight"):
        raise Blocked("No verified host claim")
    if state["role"]=="implement":
        if sha_bytes(read(state["paths"]["dispatch"]) or b"")!=e["dispatch_sha256"] or sha_bytes(read(state["paths"]["audit"]) or b"")!=e["prior_audit_sha256"]:
            raise Blocked("Corrective implementation changed active dispatch/prior audit")
    elif reply.get("verdict")!="remediation_needed":
        if (sha_bytes(read(state["paths"]["dispatch"]) or b"")!=e["dispatch_sha256"]
                or sha_bytes(read(state["paths"]["summary"]) or b"")!=e["summary_sha256"]):
            raise Blocked("Corrective audit changed active dispatch/summary")
    # New audit/summary was independently verified by existing handoff identity
    # and status-only Git closure rules; the prior audit SHA stays in envelope.


def task_state(role, worktree, slug, *, bridge_launch=None, snapshot_runtime=SNAPSHOT_RUNTIME_LEGACY):
    """Check that the role is being sent to a task worktree with a current dispatch."""
    require_runtime_route(snapshot_runtime)
    if role not in (*ROLES, 'pin'):
        raise Blocked(f'Unknown role {role!r}')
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
    recorded = set(field(read(paths['dispatch']).decode(errors='replace'), 'Feature branch'))
    if len(recorded) != 1:
        raise Blocked('The dispatch must record exactly one Feature branch; reconcile it before delegating')
    if recorded != {branch}:
        raise Blocked(f'The task worktree is on {branch}, but the dispatch records Feature branch '
                      f'{recorded.pop()}; nothing was launched')
    probe = paths['records'] / 'probe'
    if git(tree, 'check-ignore', '-q', str(probe), check=False):
        raise Blocked('.agent-delivery/dispatch/ must be ignored by Git before delegating')
    if role == 'audit' and not read(paths['summary']):
        raise Blocked('Audit requires the implementation summary')
    evidence = paths['summary' if role == 'implement' else 'audit']
    state = {'role': role, 'tree': tree, 'git_common_dir': common, 'git_dir': own, 'branch': branch,
             'slug': slug, 'paths': paths, 'evidence': evidence, 'previous': read(evidence),
             'dispatch': read(paths['dispatch']), 'head': git(tree, 'rev-parse', 'HEAD'),
             'tips': {ref: sha for ref, sha in branch_tips(tree).items() if ref != 'refs/heads/' + branch}}
    state['object_format'] = git(tree, 'rev-parse', '--show-object-format')
    state['file_mode'] = git(tree, 'config', '--bool', '--default', 'true', '--get', 'core.filemode') == 'true'
    # The task source and entry closure may update are pinned before implementation, from the dispatch the
    # coordinator wrote, and never re-read from a dispatch a session could have edited since.
    state['pin'] = read_pin(state)
    if state['pin'] is None:
        if role == 'audit':
            raise Blocked('No task-source pin for this task. Pin it before implementation with: python3 '
                          f'{Path(__file__).resolve()} pin --worktree {tree} --slug {slug}')
        state['pin'] = new_pin(state)
        write_pin(state, state['pin'])
    check_quality_config(state)
    if role == 'audit':
        # Refused before launch, so no auditor reviews, and no closure commits, a task already marked done.
        check_task_open(state, 'The implementation')
    if role != 'pin':
        number = handoff_round(state['dispatch'], 'Dispatch', slug)
        pinned_quality = state['pin'].get('quality')
        if pinned_quality and number > 1 + pinned_quality['policy']['max_remediation_rounds']:
            raise Blocked('Quality remediation round cap reached; replan, never downgrade acceptance')
        receipt_path = Path(str(pin_location(state)) + '.round')
        if pinned_quality and number > 1:
            try:
                receipt=quality.parse(quality_bytes(receipt_path))
                if type(receipt) is not dict:raise ValueError("invalid remediation receipt")
            except ValueError as exc:raise Blocked("Malformed corrective round receipt") from exc
        else:receipt = json.loads(read(receipt_path) or b'{}')
        if number != receipt.get('round', state['pin'].get('round', number)):
            if pinned_quality:
                raise Blocked('Opt-in quality policy requires a launcher-verified remediation receipt')
            check_native_remediation(state, receipt, number)
        state.update(round=number, receipt=receipt, receipt_path=receipt_path,
                     launch_id=bridge_launch or uuid4().hex, summary=read(paths['summary']))
        if pinned_quality and number > 1:
            verify_transition_role(state,receipt,number,receipt_path,bridge_launch)

    state['protected'] = fingerprint(protected_paths(state))
    if role == 'audit':
        # Exactly what the auditor is about to review, so a credited commit can be tied back to it.
        state['candidate'] = candidate_tree(state)
        state['quality_risk'] = quality_risk(state, state['candidate'])
        source = state['pin']['task_source']
        state['task_source_content'] = read(tree / source) if source else None
    return state


def walkthrough_instruction(dispatch):
    modes = field(dispatch.decode(errors='replace'), '(?:Live )?Walkthrough(?: mode| coverage)?')
    if len(modes) == 1:
        mode = re.split(r'\s*[:;,—–(]|\s+-\s+', modes[0].lower(), maxsplit=1)[0].strip(' .')
        if mode == 'skip':
            return 'Skip the live walkthrough and record the dispatch reason. Keep other required checks.'
        if mode == 'focused':
            return 'Run a focused walkthrough of the affected controls, transitions and recovery in the dispatch.'
        if mode in ('full', 'full journey'):
            return 'Run the full journey end to end, including the dispatch’s recovery and replay paths.'
    return 'Use the documented local walkthrough.'


def role_prompt(role, skill_instruction, dispatch, tree, branch, state=None):
    """The handoff instruction a delegated session receives, wherever it is launched."""
    walkthrough = walkthrough_instruction(state['dispatch'] if state else read(dispatch) or b'')
    prompt = (
        f'This is a single ADL {role} handoff, not the whole delivery loop. '
        f'{skill_instruction} for the assignment in {dispatch}. '
        f'Your only task worktree is {tree} on {branch}. Run project commands from that worktree. '
        'Read the task source, the product brief and repository rules named by the dispatch. '
        'For a backlog task, read the corresponding BACKLOG.md entry as well as the dispatch. '
        'Follow any explicit supporting-skill requirements for the assigned deliverables and record what you used. '
        f'{walkthrough} Use stdout or the task scratch directory for temporary evidence. '
        'Do not start another agent, reinvoke the delegation launcher, integrate, or promote. '
        'Complete the normal ADL handoff in its recorded location and report your outcome.'
    )
    if role == 'audit':
        if state and state['pending']:
            prompt += ' Await owner visual approval. Leave HEAD and task source unchanged. Write Closure: pending visual approval.'
        elif state and state['no_commit']:
            prompt += ' Authorized opt-out. Leave HEAD and task source unchanged. Write Closure: no-commit.'
        else:
            if state and state['approved']:
                prompt += ' The owner approved this exact candidate visually.'
            prompt += ' On acceptance follow the audit closure rules. Record Closure: committed and the SHA only after closure.'
    if state and state.get("remediation_plan_path"):
        prompt += (f' Read the coordinator-owned checked remediation plan {state["remediation_plan_path"]} '
                   'and implement only its selected correction; preserve unchanged acceptance cases and measured budgets. '
                   'Do not modify the protected plan, rerun unrelated valid evidence or choose a different design.')
    if state and state['pin'].get('quality'):
        prompt += (' The project opted into ADL quality policy v1. Follow the pinned acceptance matrix in '
                   f'{quality_path(state)}. Never edit the policy or matrix. '
                   'Risk may rise on the actual diff, never fall. Do not count skipped or mocked runtime checks '
                   'as passing. If evidence is insufficient, report Cannot verify; do not mark done or commit.')
        if role == 'audit':
            plan = state.get("remediation_audit_plan")
            if plan and plan["triage"]["correction"]["structural"]:
                prompt += (f' Before Accepted/commit, independently measure the actual candidate against each protected '
                           f'remediation budget in {state["remediation_audit_plan_path"]}. Write {quality_root(state) / "remediation-measurements.json"} with version:1, '
                           f'candidate:{state["candidate_id"]}, launch:{state["launch_id"]}, plan_sha256:{state["remediation_plan_sha256"]}, '
                           'measurements object keyed by exact metric IDs, each {value,artifact,sha256} of observed evidence '
                           'in this launch directory. Use same units, direction and scope; unknown or worse than selected '
                           'design, baseline or limit means Cannot verify, not Accepted. ')
            pinned_quality = state['pin']['quality']
            preflight = [sys.executable, str(Path(__file__).resolve().with_name('quality.py')),
                         'check-receipts', '--spec', str(quality_path(state)),
                         '--spec-sha256', pinned_quality['spec_sha256'],
                         '--policy-sha256', pinned_quality['policy_sha256'],
                         '--launch', state['launch_id'], '--candidate', state['candidate_id'],
                         '--risk', quality.TIERS[state['quality_risk']], '--evidence-root', str(quality_root(state))]
            if plan and plan["triage"]["correction"]["structural"]:
                preflight.extend(["--remediation-plan", str(state["remediation_audit_plan_path"]),
                                  "--remediation-plan-sha256", state["remediation_plan_sha256"]])

            if state["quality_risk"] == quality.tier("R1") and quality.shared_r1_module(pinned_quality["spec"]) is not None:
                prompt += (' Pinned structured R1 observations: use r1_observe.py once per pinned argv group '
                           'inside your existing auditor sandbox; it records actual structured stdout and emits distinct case receipt rows. '
                           'Use the exact spec/launch/candidate/worktree/evidence-root from this task. No duplicated command or extra harness '
                           'to recreate observations. Inspect case mapping and run targeted checks for uncovered criteria. ')
            prompt += (f' The computed minimum risk is {quality.TIERS[state["quality_risk"]]}. '
                       f'Save independent observed evidence in {quality_root(state)}. '
                       'Before accepting or committing, create receipts.json in that exact directory with '
                       'version:1, launch (Handoff ID), candidate (Candidate), risk (R0..R3), and cases array. '
                       'Each pinned case needs {id (stable case ID from immutable matrix), execution (source/test/runtime '
                       'as policy requires), result:"observed_pass", artifact (unique relative output filename), '
                       'sha256 (SHA256 of the actual output file bytes)}. All required cases must be independently '
                       'observed now. Never fabricate evidence or reuse another launch. If a higher risk floor '
                       'needs cases missing from the pin, report Cannot verify and request re-dispatch. '
                       'Before writing Accepted or committing run the read-only receipt preflight: '
                       + shlex.join(preflight) + '. If it fails, fix the evidence only when you can '
                       'truthfully substantiate the same candidate. This is not a request to change product code.')
    if state:
        prompt += identity_prompt(state['launch_id'], state.get('candidate_id'))
    return prompt


def identity_prompt(launch_id, candidate):
    if not re.fullmatch('[a-f0-9]{32}', launch_id) or (candidate and not re.fullmatch('[a-f0-9]{64}', candidate)):
        raise ValueError('Invalid launch identity')
    return (' Use the exact skill heading with slug and round. Copy these lines once below it:\n'
            f'Handoff ID: {launch_id}\n' + (f'Candidate: {candidate}\n' if candidate else ''))


def skill_instruction(provider, role):
    skill = 'delivery-' + role
    if provider == 'claude':
        return f'Invoke the {skill} skill by name using the Skill tool'
    return f'Load and follow the {skill} skill'


def metadata_lines(text):
    lines = text.splitlines()
    for line, (kind, _, _) in zip(lines, markdown_lines(lines)):
        if kind != 'hidden' and not re.match(r'^(?: {4}|\t)', line):
            yield re.sub(r'^\s*(?:[-*+]\s+)?', '', line)


def field(text, name):
    """The value of a `Name:` line as delivery-audit writes it, ignoring Markdown emphasis."""
    values = []
    for line in metadata_lines(text):
        line = line.replace('**', '').replace('__', '')
        match = re.match(rf'{name}\s*:\s*(.*)$', line, re.I)
        if match:
            values.append(match[1].strip().strip('`*_ ').strip())
    return values


def worktree_v1(path):
    """One canonical summary line. Escape '<' so paths cannot open Markdown comments."""
    value = json.dumps({'v': 1, 'path': path}, ensure_ascii=True, separators=(',', ':'))
    return 'Worktree: ' + value.replace('<', r'\u003c')


def summary_worktree_matches(text, expected):
    """Compare optional metadata to the existing checkout identity, never select a path."""
    values = field(text, 'Worktree')
    if '<!--' in text:
        # A malformed object can open a Markdown comment on its own line.
        # Refuse if removing that tail would change which fields we see.
        probe = re.sub(r'(?im)^([ \t]*(?:[-*+][ \t]+)?Worktree[ \t]*:[ \t]*\{)[^\r\n]*<!--[^\r\n]*',
                       r'\1', text)
        if field(probe, 'Worktree') != values:
            return False
    if not values:
        return True
    if len(values) != 1:
        return False
    # Compare the original line to the sole permitted serialization. No JSON
    # coercion, duplicate keys, alternate versions or legacy fallback for objects.
    for line in metadata_lines(text):
        label, sep, raw = line.partition(':')
        if not sep or not re.fullmatch(r'Worktree\s*', label.replace('**', '').replace('__', ''), re.I):
            continue
        if raw.lstrip().startswith('{'):
            return expected.isprintable() and not expected.endswith(' ') and line == worktree_v1(expected)
        # Require both the legacy match and an intact literal. Decoration may
        # surround a path, but deleting markers within it must never create a match.
        if values != [expected]:
            return False
        for marker in ('**', '__'):
            if label.startswith(marker) and raw.startswith(marker):
                raw = raw[len(marker):]
            elif label.startswith(marker) and not label.rstrip().endswith(marker) and raw.endswith(marker):
                raw = raw[:-len(marker)]
        literal = raw.strip()
        for mark in ('**', '__', '*', '_', '`'):
            if literal.startswith(mark) and literal.endswith(mark):
                literal = literal[len(mark):-len(mark)]
        return literal == expected
    return False


def audit_outcome(text):
    # The verdict is the leading term; auditors often qualify it ("Accepted (technical) — awaiting ...").
    verdicts = {VERDICTS.get(match[1]) if (match := re.match(
        r'(accepted|remediation needed|cannot verify)(?![a-z])', value.lower())) else None
        for value in field(text, 'Verdict')}
    verdict = verdicts.pop() if len(verdicts) == 1 else None
    # Every SHA the record names; no SHA means closure was deferred.
    commits = {match[0].lower() for value in field(text, 'Commit')
               if (match := re.match(r'[0-9a-f]{7,64}', value, re.I))}
    return verdict, tuple(sorted(commits))


def owed_verification(text):
    """The follow-ups an accepted audit records as `Owed verification:` lines, for the coordinator to add to the
    task source after closure. [] when the record says None; None when it says nothing either way."""
    values = field(text, 'Owed verification')
    if not values:
        return None
    return [value for value in values if value.strip('.` ').lower() not in ('none', 'n/a')]


def check_protected(state):
    now = fingerprint(protected_paths(state))
    if now != state['protected']:
        changed = sorted(path for path in now.keys() | state['protected'].keys()
                         if now.get(path) != state['protected'].get(path))
        raise Blocked('The delegated session changed protected Git files (' + ', '.join(changed)
                      + '); restore them before running Git in this worktree')


def verify_outcome(state, failure=None):
    """Check what the finished session left behind. Returns the reply fields or raises Blocked.

    A session that failed or timed out still gets the Git integrity checks; its own failure stays the
    reason, followed by anything those checks found."""
    try:
        # Before any Git command: changed configuration, hooks or repository pointers could make it run code.
        check_protected(state)
        try:
            check_git_integrity(state, failed=failure is not None)
            reply = None if failure else verified_handoff(state)
            if reply is not None:
                verify_transition_outcome(state, reply)
        finally:
            # And after the last one, so a change made while the checks ran is not missed.
            check_protected(state)
    except Blocked as exc:
        if failure:
            raise Blocked(f'{failure}. The integrity check after the session also found: {exc}') from None
        raise
    if failure:
        raise Blocked(failure)
    return reply


def pinned_git(state, *args):
    return git(state['tree'], *args, repo=state)


def check_git_integrity(state, failed=False):
    """Branches, and for an audit the reviewed candidate, as the session left them."""
    branch = state['branch']
    if pinned_git(state, 'branch', '--show-current') != branch:
        raise Blocked('The delegated session changed the task branch')
    tips = {ref: sha for ref, sha in branch_tips(state['tree'], repo=state).items()
            if ref != 'refs/heads/' + branch}
    if tips != state['tips']:
        # Reported, not repaired: the owner decides what to restore.
        moved = []
        for ref in sorted(tips.keys() | state['tips'].keys()):
            before, after = state['tips'].get(ref), tips.get(ref)
            if before != after:
                moved.append(f'{ref} (created at {after[:12]})' if before is None else
                             f'{ref} (deleted, was {before[:12]})' if after is None else
                             f'{ref} ({before[:12]} -> {after[:12]})')
        raise Blocked('The delegated session moved other branches: ' + ', '.join(moved)
                      + '; nothing was restored')
    if state['role'] != 'audit':
        check_task_open(state, 'The implementer')
        return
    # An auditor is read-only until its verdict. Nothing is restored: every mismatch is reported as found.
    after = candidate_tree(state, repo=state, submodules=False)
    before = {path: (mode, None if mode == '160000' else oid) for path, (mode, oid) in state['candidate'].items()}
    state['unexpected_files'] = unexpected_files(before, after)
    source = state['pin']['task_source']
    changed = differences(before, after, keys=before.keys())
    state['task_source_changed'] = source in changed
    others = [path for path in changed if path != source]
    if others:
        raise Blocked('The audit changed the implementation it reviewed: ' + ', '.join(others))
    if state['task_source_changed']:
        if failed:
            raise Blocked(f'The pinned task source {source} changed although the session did not complete; '
                          'it must stay byte-for-byte unchanged and was left as found')
        if not bookkeeping_allowed(state, source, (after.get(source) or (None,))[0], read(state['tree'] / source)):
            raise Blocked(f'The audit changed the pinned task source {source} beyond the entry\'s status '
                          'moving to done or accepted; it was left as found')
    if failed and (head := pinned_git(state, 'rev-parse', 'HEAD')) != state['head']:
        raise Blocked(f'The audit moved the feature branch from {state["head"][:12]} to {head[:12]}')


def closure_commit(state, head):
    """The tip an accepted audit may credit: the reviewed state itself, or one closure commit on top of it.
    Either way the commit's own tree must be exactly the reviewed candidate, paths, modes, contents and
    submodule pointers alike, apart from the pinned entry's status change."""
    if head != state['head']:
        parents = pinned_git(state, 'rev-list', '--parents', '-n', '1', head).split()
        if parents != [head, state['head']]:
            raise Blocked(f'The accepted audit left the feature branch at {head[:12]}, which is not a single '
                          f'closure commit on the reviewed state {state["head"][:12]}')
    committed = commit_tree(state, head)
    changed = []
    for path in differences(state['candidate'], committed):
        mode, oid = committed.get(path, (None, None))
        content = (git(state['tree'], 'cat-file', 'blob', oid, repo=state, raw=True)
                   if mode in ('100644', '100755') else None)
        if not bookkeeping_allowed(state, path, mode, content):
            changed.append(path)
    if changed:
        raise Blocked(f'The credited commit {head[:12]} differs from the reviewed candidate: ' + ', '.join(changed))
    target = pinned_source(state['pin'])
    if target is not None:
        source, entry = target
        blob = git(state['tree'], 'cat-file', 'blob', f'{head}:{source}', repo=state, raw=True)
        statuses = entry_statuses(blob, entry)
        if (not statuses or len(statuses) != 1 or statuses[0].strip('`*_ ').lower() not in CLOSED_STATUSES
                or read(state['tree'] / source) != blob):
            raise Blocked(f'The pinned entry in {source} must be done or accepted in the commit and worktree')
    if pinned_git(state, 'status', '--porcelain', '--untracked-files=no'):
        raise Blocked('The accepted and committed worktree still has uncommitted changes to tracked files')
    return head


def verified_handoff(state):
    outcome = read(state['evidence'])
    if not outcome or outcome == state['previous']:
        raise Blocked(f'{state["role"]} did not leave a fresh handoff at {state["evidence"]}')
    head = pinned_git(state, 'rev-parse', 'HEAD')
    reply = {'handoff': str(state['evidence']), 'head': head}
    text = outcome.decode(errors='replace')
    if field(text, 'Handoff ID') != [state['launch_id']]:
        raise Blocked('Missing or replayed handoff ID')
    dispatch = read(state['paths']['dispatch'])
    state['outcome'] = outcome
    check_quality_config(state)
    if state['role'] == 'implement':
        if dispatch != state['dispatch']:
            raise Blocked('Implementation changed the dispatch')
        check_summary(state, outcome)
        snapshot = candidate_tree(state, repo=state)
        risk = quality_risk(state, snapshot)
        if risk is not None:
            reply['quality'] = {'risk': quality.TIERS[risk], 'readiness': 'implementation_candidate'}
        reply['candidate'] = candidate_id(state, head, snapshot, hashlib.sha256(outcome).hexdigest())
        return reply
    if (handoff_round(outcome, 'Audit', state['slug']) != state['round']
            or field(text, 'Candidate') != [state['candidate_id']]):
        raise Blocked('Audit does not identify this round and candidate')
    verdict, commits = audit_outcome(text)
    if verdict != 'remediation_needed' and dispatch != state['dispatch']:
        raise Blocked('Only remediation may update the dispatch')
    summary = read(state['paths']['summary'])
    if summary != state['summary'] and not (verdict == 'remediation_needed' and summary is None):
        raise Blocked('Audit changed its implementation summary')
    if verdict is None or len(field(text, 'Verdict')) != 1:
        raise Blocked('The audit record has no single Verdict of Accepted, Remediation needed or Cannot verify')
    if verdict == 'accepted':
        quality_result = quality_audit(state)
        plan = state.get("remediation_audit_plan")
        if plan and plan["triage"]["correction"]["structural"]:
            try:
                plan, _, module = load_remediation_plan(state["remediation_audit_plan_path"], state["remediation_plan_sha256"])
                root = quality_root(state)
                raw = quality_bytes(root / "remediation-measurements.json")
                module.check_measurements(plan, quality.parse(raw), candidate=state["candidate_id"],
                    launch=state["launch_id"], plan_sha=state["remediation_plan_sha256"], evidence_root=root)
                quality_result["remediation_measurements_sha256"] = hashlib.sha256(raw).hexdigest()
            except (ValueError, OSError, TypeError, KeyError) as exc:
                raise Blocked(f"Remediation actual budget proof blocked: {exc}; preserve candidate, no closure credit") from exc

        if quality_result is not None:
            reply['quality'] = quality_result
    reply['verdict'] = state['verdict'] = verdict

    def source_unchanged(outcome):
        # Done or Accepted is written only by a verified closure; any other outcome leaves the entry as it was.
        if state['task_source_changed']:
            raise Blocked(f'{outcome} changed the pinned task source {state["pin"]["task_source"]}; without a '
                          'verified closure it must stay byte-for-byte unchanged, and it was left as found')

    if verdict != 'accepted':
        source_unchanged(f'A {verdict.replace("_", " ")} audit')
        if head != state['head']:
            raise Blocked(f'A {verdict.replace("_", " ")} audit moved the feature branch from '
                          f'{state["head"][:12]} to {head[:12]}')
        if verdict == 'remediation_needed':
            check_remediation(state, state['dispatch'], dispatch, state['round'])
        return reply
    # Reported for the coordinator, who records these in the task source; the closure itself may not.
    reply['owed_verification'] = owed_verification(text)
    closures = [value.lower() for value in field(text, 'Closure')]
    verdicts = field(text, 'Verdict')
    named = field(text, 'Commit')
    if (len(closures) > 1 or
            any(not re.fullmatch(r'[a-f0-9]{7,64}|none(?: yet)?(?: \([^)]*\))?', v, re.I) for v in named)
            or (commits and any(v.lower().startswith('none') for v in named))):
        raise Blocked('Ambiguous accepted audit verdict or commit')
    closure = closures[0] if closures else None
    visual = field(text, '(?:Pre-commit |Owner )?visual approval')
    if len(visual) > 1 or (visual and visual[0].lower() not in ('required', 'pending', 'not required', 'approved')):
        raise Blocked('Ambiguous owner visual approval')
    approval = visual[0].lower() if visual else None
    if approval == 'approved' and not state['approved']:
        raise Blocked('A provider cannot grant visual approval')
    waiting = approval in ('pending', 'required') or bool(re.search(
        r'\b(?:awaiting|pending) (?:owner )?visual approval\b', ' '.join(verdicts + named), re.I))
    if (waiting or closure == 'pending visual approval') and approval in ('not required', 'approved'):
        raise Blocked('Conflicting visual approval metadata')
    if closure == 'pending visual approval' or waiting or state['pending'] or state['no_commit']:
        source_unchanged('An accepted audit with deferred closure')
        if head != state['head'] or commits:
            raise Blocked('Deferred closure cannot move HEAD or credit a commit')
        if closure == 'pending visual approval' or waiting:
            if closure not in (None, 'pending visual approval'):
                raise Blocked('Conflicting closure instructions')
            return dict(reply, closure='pending_visual', audited_commit=None)
        if state['no_commit'] and not state['pending'] and closure == 'no-commit':
            return dict(reply, closure='no_commit', audited_commit=None)
        raise Blocked('Missing required pending visual or authorized no-commit closure')
    if (closure not in (None, 'committed') or not re.fullmatch('accepted[.]?', verdicts[0], re.I)
            or (named and not commits)):
        raise Blocked('Accepted but closure blocked or unauthorized')
    if commits:
        resolved = {pinned_git(state, 'rev-parse', '--verify', commit + '^{commit}') for commit in commits}
        if len(resolved) > 1:
            raise Blocked('The accepted audit record names conflicting commits (' + ', '.join(commits)
                          + '); reconcile the audit record before crediting it')
        if resolved.pop() != head:
            raise Blocked('The accepted audit names a commit other than the feature branch tip')
        reply['audited_commit'] = closure_commit(state, head)
    elif head != state['head']:
        # The record omits the SHA, but the only new commit is the verified closure of the reviewed candidate.
        reply['audited_commit'] = closure_commit(state, head)
    else:
        source_unchanged('An accepted audit with deferred closure')
        raise Blocked('Accepted but no verified closure')
    reply['closure'] = 'committed'
    return reply


def launch_command(provider, prompt, state, model=None, effort=None, extra_writable=()):
    """A non-interactive session of the provider CLI, writing only to the task worktree, the Git data a
    commit on its branch needs and any extra directories the project's checks need."""
    tree = state['tree']
    git_paths = git_write_paths(state['git_common_dir'], state['git_dir'], state['branch'])
    writable = [str(tree), *map(str, git_paths), *(str(Path(path).expanduser().resolve()) for path in extra_writable)]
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
        return command + ['--', prompt]
    if provider == 'codex':
        command = [shutil.which('codex') or 'codex', '-a', 'never', 'exec', '--json', '-C', str(tree),
                   '-c', 'sandbox_mode="workspace-write"',
                   '-c', f'sandbox_workspace_write.writable_roots={json.dumps(writable)}']
        command += ['-m', model] if model else []
        command += ['-c', f'model_reasoning_effort={json.dumps(effort)}'] if effort else []
        return command + [prompt]
    if provider == 'antigravity':
        settings = {'toolPermission': 'proceed-in-sandbox', 'allowNonWorkspaceAccess': False}
        command = [shutil.which('agy') or 'agy', '--sandbox', '--mode', 'accept-edits',
                   *[arg for path in writable for arg in ('--add-dir', path)],
                   '--settings', json.dumps(settings), '--print', prompt, '--output-format', 'stream-json']
        command += ['--model', model] if model else []
        command += ['--effort', effort] if effort else []
        return command
    raise Blocked(f'Unknown provider {provider!r}')


def observed_session(provider, log, role, output=None):
    """What the provider's own event stream shows: model and whether the role skill was loaded."""
    skill = 'delivery-' + role
    model, skill_loaded, completed, denied = None, False, None, []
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
            for item in (row.get('message') or {}).get('content') or []:
                if (isinstance(item, dict) and item.get('type') == 'tool_use' and item.get('name') == 'Skill'
                        and (item.get('input') or {}).get('skill') == skill):
                    skill_loaded = True
            if row.get('type') == 'result':
                completed = row.get('subtype') == 'success' and not row.get('is_error')
                denied += [item.get('tool_name') for item in row.get('permission_denials') or []
                           if isinstance(item, dict)]
        elif provider == 'codex':
            item = row.get('item') or {}
            if item.get('status') == 'declined':
                denied.append(item.get('type'))
        elif provider == 'antigravity':
            if row.get('event') == 'init':
                model = (row.get('init') or {}).get('model') or model
            if row.get('event') == 'result':
                completed = (row.get('result') or {}).get('status') in ('SUCCESS', 'OK')
                denied += [item.get('action') for item in (row.get('result') or {}).get('denied_actions') or []
                           if isinstance(item, dict)]
    if provider != 'claude' and re.search(rf'{skill}/SKILL\.md', '\n'.join(lines)):
        skill_loaded = True
    return {'observed_model': model, 'skill_loaded': skill_loaded, 'completed_turn': completed,
            'denied_actions': sorted(set(filter(None, denied)))}


SESSION_ENV = 'ADL_SESSION_ID'
OUTPUT_LIMIT = 50_000_000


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
    done = subprocess.run(['ps', '-axo', 'pid=,ppid=,pgid=,uid=,stat=,lstart='], capture_output=True, text=True,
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
    done = subprocess.run(['ps', '-axEww', '-o', 'pid=,command='], capture_output=True)
    return {int(line.split(None, 1)[0]) for line in done.stdout.splitlines() if token.encode() in line}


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
    # They are reported, never stopped: they may not be ours.
    if not shutil.which('lsof'):
        return []
    done = subprocess.run(['lsof', '-a', '-u', str(os.getuid()), '-d', 'cwd', '-Fpn'], capture_output=True, text=True)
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


def run_session(command, state, timeout, out_path, err_path, stop_with_parent=False):
    # Run the provider session and stop everything it started, also when this launcher is interrupted.
    # Returns the exit status (None on timeout), its output as this launcher received it, which no other
    # process can rewrite, and the processes that survived.
    marker = state['launch_id']
    environment = dict(os.environ, **{SESSION_ENV: marker})
    captured = bytearray()

    def pump(source, target, keep):
        for chunk in iter(lambda: source.read1(65536), b''):
            target.write(chunk)
            target.flush()
            if keep and len(captured) < OUTPUT_LIMIT:
                captured.extend(chunk)

    def interrupted(signum, frame):
        raise Interrupted(signum)

    parent = os.getppid()
    previous = {number: signal.signal(number, interrupted)
                for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    session = None
    try:
        with open_record(state['tree'], out_path) as out, open_record(state['tree'], err_path) as err:
            mark_attempt(state)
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
    return code, bytes(captured).decode(errors='replace'), survivors


def final_message(provider, output):
    # The provider's own last answer, taken from its event stream.
    last = ''
    for line in output.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        text = None
        if provider == 'claude' and row.get('type') == 'result':
            text = row.get('result')
        elif provider == 'codex' and (row.get('item') or {}).get('type') == 'agent_message':
            text = row['item'].get('text')
        elif provider == 'antigravity' and row.get('event') == 'result':
            text = (row.get('result') or {}).get('response')
        if isinstance(text, str) and text:
            last = text
    return last


def confirm_verdict(message, verdict):
    # The record lives in the worktree, where a leftover process could rewrite it; the final answer does not.
    plain = re.sub(r'[*_`]', '', message).lower()
    said = {VERDICTS[found] for found in
            re.findall(r'verdict\s*:\s*(accepted|remediation needed|cannot verify)(?![a-z])', plain)}
    if said != {verdict}:
        raise Blocked('The reviewer\'s final answer does not confirm the recorded verdict '
                      f'{verdict!r}; the audit record may have been changed. Nothing was credited')


def end_process_group(pid):
    """Kill every process still in the session's process group. Processes that left the group are followed
    and stopped by Session."""
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def save_verified(state, record):
    # Only after protected-file checks. Preserve the ordinary receipt contract.
    corrective=state.get("transition")
    if state['role']=='implement':
        receipt={'round':state['round'],'candidate':record['candidate'],
                 'dispatch':state['dispatch'].decode(errors='replace'),
                 'summary_hash':sha_bytes(state['outcome']),
                 'prior_audit':sha_bytes(read(state['paths']['audit']) or b'')}
        if corrective: receipt["remediation_plan_sha256"]=state["remediation_plan_sha256"]
    elif record['verdict']=='remediation_needed':
        receipt={'round':state['round']+1,'awaiting_summary':True}
        if state["pin"].get("quality"):
            receipt["remediation"]={"candidate":state["candidate_id"],"summary_sha256":sha_bytes(state["summary"]),
                "summary_present":read(state["paths"]["summary"]) is not None,
                "audit_sha256":sha_bytes(state["outcome"]),"dispatch_sha256":sha_bytes(read(state["paths"]["dispatch"]) or b"")}
    else:
        record['candidate']=state['candidate_id']
        if record.get('closure')=='pending_visual':
            pending_path(state).write_bytes(state['candidate_id'].encode())
        elif state['approved'] and record.get('closure') in ('committed','no_commit'):
            pending_path(state).unlink()
        if record.get('audited_commit'):record_closure(state,record['audited_commit'])
        if not corrective:return
        # Audit accepted/deferred/cannot-verify can never silently re-open a
        # consumed phase. Only verified deferred visual closure may become ready.
        receipt=dict(state["receipt"])
        receipt["quality_risk"]=quality.TIERS[state["quality_risk"]]
        receipt["prior_audit"]=sha_bytes(state["outcome"])
        phase="audit-ready" if record.get("closure")=="pending_visual" else ("terminal-accepted" if record.get("verdict")=="accepted" else "terminal-hold")
        env=transition_make(state,receipt,phase,candidate=corrective["candidate"],
            summary_sha=corrective["summary_sha256"],present=True,dispatch_sha=corrective["dispatch_sha256"],
            audit_sha=receipt["prior_audit"],plan_sha=corrective["plan_sha256"])
        transition_write(state,receipt,env);return
    if state['pin'].get('quality'):
        receipt['quality_risk']=record.get('quality',{}).get('risk',state.get('receipt',{}).get('quality_risk',state['pin']['quality']['spec']['risk']))
        if state.get('quality_risk') is not None:
            receipt['quality_risk']=quality.TIERS[max(quality.tier(receipt['quality_risk']),state['quality_risk'])]
    if state["pin"].get("quality") and receipt.get("remediation"):
        original=receipt["remediation"]
        phase="terminal-replan" if corrective else "correction-ready"
        env=transition_make(state,receipt,phase,candidate=original["candidate"],summary_sha=original["summary_sha256"],
            present=original["summary_present"],dispatch_sha=original["dispatch_sha256"],audit_sha=original["audit_sha256"],plan_sha=None)
        transition_write(state,receipt,env)
    elif corrective and state["role"]=="implement":
        env=transition_make(state,receipt,"audit-ready",candidate=receipt["candidate"],summary_sha=receipt["summary_hash"],
            present=True,dispatch_sha=corrective["dispatch_sha256"],audit_sha=receipt["prior_audit"],plan_sha=corrective["plan_sha256"])
        transition_write(state,receipt,env)
    else:state['receipt_path'].write_text(json.dumps(receipt))


def mark_attempt(state, transport="local"):
    """Consume one validated corrective transition; ordinary receipts unchanged."""
    if state.get("transition"):
        transition_consume(state,transport)
        if transport=="bridge":
            state["transition_consumed_receipt"]=json.loads(read(state["receipt_path"]))
        return
    if state['role']=='implement':
        receipt={'round':state['round']}
        if state['pin'].get('quality'):
            receipt['quality_risk']=state.get('receipt',{}).get('quality_risk',state['pin']['quality']['spec']['risk'])
    elif state['receipt'].get('candidate'):
        receipt=dict(state['receipt'],audit_started=True)
    else:return
    state['receipt_path'].write_text(json.dumps(receipt))
    state['protected']=fingerprint(protected_paths(state))


def run_local(args, state):
    prompt = role_prompt(args.role, skill_instruction(args.provider, args.role),
                         state['paths']['dispatch'], state['tree'], state['branch'], state)
    command = launch_command(args.provider, prompt, state, args.model, args.effort, args.allow_write)
    if not shutil.which(command[0]):
        raise Blocked(f'The {args.provider} CLI ({command[0]}) is not installed or not on PATH')
    records = state['paths']['records']
    os.close(open_folder(state['tree'], records))
    number = len(list(records.glob('*.json'))) + 1
    stem = records / f'{number:02d}-{args.role}-{args.provider}'
    if args.confirm_verdict and args.role == 'audit':
        prompt += (' End your final answer with a line `Verdict: <the verdict you recorded>`; the coordinator '
                   'checks it against the record.')
    write_record(state, stem.with_suffix('.prompt.txt'), prompt)
    command[-1 if args.provider != 'antigravity' else command.index('--print') + 1] = prompt
    # A branch ref kept only in packed-refs is rewritten as a loose ref, so its folder must exist up front.
    for path in git_write_paths(state['git_common_dir'], state['git_dir'], state['branch'])[2:]:
        path.mkdir(parents=True, exist_ok=True)
    started = time.time()
    code, output, survivors = run_session(command, state, args.timeout, stem.with_suffix('.jsonl'),
                                          stem.with_suffix('.stderr'), args.stop_with_parent)
    survivors = sorted({*survivors, *worktree_users(state['tree'], started)})
    record = {'role': args.role, 'provider': args.provider, 'requested_model': args.model,
              'requested_effort': args.effort, 'worktree': str(state['tree']), 'branch': state['branch'],
              'slug': state['slug'], 'exit_code': code, 'elapsed_seconds': round(time.time() - started, 1),
              'log': str(stem.with_suffix('.jsonl')),
              **observed_session(args.provider, stem.with_suffix('.jsonl'), args.role, output),
              'final_message': final_message(args.provider, output)[-20000:]}
    failure = None
    if survivors:
        failure = ('Processes started during the session are still running: '
                   + ', '.join(map(str, survivors)))
    elif code is None:
        failure = f'The {args.provider} session timed out after {args.timeout} seconds'
    elif code != 0:
        failure = f'The {args.provider} session exited with status {code}; see {stem}.stderr'
    elif args.model and record['observed_model'] and record['observed_model'] != args.model:
        failure = f'Requested {args.model} but the session reported {record["observed_model"]}'
    try:
        verified = verify_outcome(state, failure)
        if args.confirm_verdict and args.role == 'audit':
            confirm_verdict(record['final_message'], verified['verdict'])
        record.update(verified, status='completed')
        suffix = '.summary.md' if args.role == 'implement' else '.audit.md'
        write_record(state, stem.with_suffix(suffix), state['outcome'])
        write_record(state, stem.with_suffix('.dispatch.md'), state['dispatch'])
        if args.role == 'audit':
            write_record(state, stem.with_suffix('.summary.md'), state['summary'])
        save_verified(state, record)
    except Blocked as exc:
        if state.get('verdict') == 'accepted':
            record.update(verdict='accepted', closure='blocked')
        reason = str(exc)
        if record['denied_actions']:
            reason += ('. The provider denied these actions in its non-interactive session: '
                       + ', '.join(record['denied_actions']))
        record.update(status='blocked', reason=reason)
        if state.get('quality_mandatory_case_failed'):
            record['quality_status'] = 'mandatory_case_failed'
        elif state.get('quality_receipt_blocked'):
            record['quality_status'] = 'receipt_blocked'
    if 'unexpected_files' in state:
        # Reported on its own, whatever the outcome; ordinary caches are left out and nothing blocks on it.
        record['unexpected_files'] = state['unexpected_files']
    write_record(state, stem.with_suffix('.json'), json.dumps(record, indent=2) + '\n')
    return record


def bridge_acknowledgement(state, verified):
    """Both sides independently identify the exact launch, evidence and outcome."""
    identity = {'launch_id': state['launch_id'], 'role': state['role'], 'slug': state['slug'],
                'round': state['round'], 'worktree': str(state['tree']), 'branch': state['branch'],
                'candidate': state.get('candidate_id') or verified['candidate'],
                'handoff_sha256': hashlib.sha256(state['outcome']).hexdigest(),
                'verdict': verified.get('verdict'), 'closure': verified.get('closure'),
                'audited_commit': verified.get('audited_commit')}
    # Both host and client verified the same quality attestation; retain it in
    # the benchmark acknowledgement while preserving exact legacy identity.
    if 'quality' in verified:
        identity['quality'] = verified['quality']
    return identity


def run_bridge(args, state, directory):
    directory = Path(directory)
    token = uuid4().hex
    pending, request, reply, ack = (directory / (token + suffix)
                                    for suffix in ('.pending', '.json', '.reply', '.ack'))
    deadline = time.monotonic() + args.timeout
    pending.write_text(json.dumps({'role': args.role, 'provider': args.provider, 'model': args.model,
                                   'effort': args.effort, 'worktree': str(state['tree']), 'slug': args.slug,
                                   'launch_id': state['launch_id'], 'candidate': state.get('candidate_id'),
                                   'no_commit': args.no_commit}))
    mark_attempt(state,"bridge")
    pending.replace(request)
    while time.monotonic() < deadline:
        if reply.is_file():
            result = json.loads(reply.read_text())
            if result.get('status') != 'provisional':
                raise Blocked(result.get('reason') or 'Bridge rejected the handoff')
            adopt_bridge_transition(state)
            verified = verify_outcome(state)
            identity = bridge_acknowledgement(state, verified)
            if result.get('identity') != identity:
                raise Blocked('Launcher and bridge disagree on the verified handoff')
            if time.monotonic() >= deadline:
                break
            save_verified(state, verified)
            pending.write_text(json.dumps(identity))
            pending.replace(ack)
            return dict(verified, status='completed', role=args.role, provider=args.provider)
        time.sleep(.05)
    raise Blocked('Delegation reply timed out')


def protected_host_type(host):
    """Trusted in-process controller only; no file/path/environment discovery."""
    module = sys.modules.get("protected_controller")
    expected = Path(__file__).resolve().parents[3] / "benchmarks" / "protected_controller.py"
    if (module is None or Path(getattr(module, "__file__", "")).resolve() != expected or
            type(host) is not getattr(module, "ProtectedController", None)):
        raise Blocked("No exact trusted protected host controller; no legacy fallback")
    return host


def protected_role(host, ref, request, *, lease, run, max_timeout=None):
    """Ordinary programmatic role entry; lease belongs to trusted scheduler."""
    host = protected_host_type(host)
    if ref != host.manifest_ref:
        raise Blocked("Owner capability reference mismatch")
    if (type(request) is not dict or set(request) != {"job_id","role","provider","model","effort",
                                                       "timeout_seconds","worktree","slug"} or
            type(request["timeout_seconds"]) is not int or
            any(type(request[k]) is not str for k in request if k not in ("job_id","timeout_seconds")) or
            (request["job_id"] is not None and type(request["job_id"]) is not str)):
        raise Blocked("Malformed protected role request")
    try:
        grant = host.registration.role(**request)
        return host.run_role(grant, lease=lease, run=run, max_timeout=max_timeout)
    except (ValueError, OSError) as exc:
        raise Blocked(str(exc)) from exc


def main(argv=None, *, _protected_host=None, _lease=None, _run=None, _job_id=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('role', choices=(*ROLES, 'pin'))
    parser.add_argument('--snapshot-runtime', choices=(SNAPSHOT_RUNTIME_LEGACY, SNAPSHOT_RUNTIME_PROTECTED),
                        default=SNAPSHOT_RUNTIME_LEGACY, help='Protected mode requires an integrated host transport')
    parser.add_argument('--capability', help='Owner-registered protected capability digest; not an authorization token')
    parser.add_argument('--provider', choices=PROVIDERS, help='Required for implement and audit')
    parser.add_argument('--worktree', required=True, help='The task worktree recorded in the dispatch')
    parser.add_argument('--slug', required=True, help='The dispatch slug')
    parser.add_argument('--model', help='Model for the provider session; the CLI default when omitted')
    parser.add_argument('--effort', help='Reasoning effort for the provider session, where supported')
    parser.add_argument('--timeout', type=int, default=DEFAULT_TIMEOUT, help='Seconds to wait for the session')
    parser.add_argument('--allow-write', action='append', default=[], metavar='DIR',
                        help='Another directory the project\'s checks must write to (repeatable)')
    parser.add_argument('--approve-visual', metavar='CANDIDATE', help='Owner approved this pending candidate')
    parser.add_argument('--confirm-verdict', action='store_true',
                        help='Require an audit\'s final answer to repeat the recorded verdict')
    parser.add_argument('--stop-with-parent', action='store_true',
                        help='Stop the provider session if the process that started this launcher exits')
    parser.add_argument('--no-commit', action='store_true', help='Owner or project explicitly opted out of commit')
    args = parser.parse_args(argv)
    if args.role != 'pin' and not args.provider:
        parser.error(f'{args.role} needs --provider')
    try:
        if _protected_host is not None:
            if (args.snapshot_runtime != SNAPSHOT_RUNTIME_PROTECTED or args.role not in ROLES or
                    args.allow_write or args.approve_visual or args.no_commit or os.environ.get(BRIDGE_ENV)):
                raise Blocked("Protected owner mode cannot downgrade or use legacy closure/write options")
            result = protected_role(_protected_host, args.capability,
                dict(job_id=_job_id, role=args.role, provider=args.provider, model=args.model,
                     effort=args.effort, timeout_seconds=args.timeout, worktree=args.worktree, slug=args.slug),
                lease=_lease, run=_run)
            print(json.dumps(result), flush=True)
            # Candidate-only result deliberately never reports accepted closure.
            return 2
        try:
            protected_capability.require_route(args.snapshot_runtime, args.capability)
        except protected_capability.Hold as exc:
            raise Blocked(str(exc)) from exc
        require_runtime_route(args.snapshot_runtime)
        check_platform()
        if args.role != 'audit' and (args.approve_visual or args.no_commit):
            raise Blocked('Closure decisions apply only to audit')
        state = task_state(args.role, args.worktree, args.slug)
        if args.role == 'pin':
            print(json.dumps(dict(state['pin'], status='pinned', pin=str(pin_location(state)))), flush=True)
            return 0
        bridge = os.environ.get(BRIDGE_ENV)
        if args.role == 'audit':
            prepare_closure(state, args.approve_visual, args.no_commit)
            if bridge and args.approve_visual:
                raise Blocked('Benchmark bridge cannot grant visual approval')
        result = run_bridge(args, state, bridge) if bridge else run_local(args, state)
    except Blocked as exc:
        result = {'status': 'blocked', 'role': args.role, 'provider': args.provider, 'reason': str(exc)}
    print(json.dumps(result), flush=True)
    return 0 if result.get('status') == 'completed' else 2


if __name__ == '__main__':
    raise SystemExit(main())
