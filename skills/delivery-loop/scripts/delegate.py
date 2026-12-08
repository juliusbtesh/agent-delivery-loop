#!/usr/bin/env python3
"""Launch one delivery-loop role on an assigned provider and verify its handoff.

    python3 delegate.py implement --provider codex --worktree ../my-task --slug my-task
    python3 delegate.py audit --provider claude --worktree ../my-task --slug my-task

The call starts a fresh, non-interactive session of the provider's own CLI in the
task worktree, tells it to load the role's skill for the dispatch, waits for it to
finish, checks the handoff it left and prints one JSON line. Exit status 0 means the
handoff was completed and verified; 2 means blocked, with the reason in the JSON.

When ADL_DELEGATION_BRIDGE names a directory, the same request goes to the host
process that serves that directory instead of a local launch. The ADL benchmark
uses this to launch provider sessions outside the coordinator's sandbox.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
from uuid import uuid4

ROLES = ('implement', 'audit')
PROVIDERS = ('claude', 'codex', 'antigravity')
BRIDGE_ENV = 'ADL_DELEGATION_BRIDGE'
DEFAULT_TIMEOUT = 1800
VERDICTS = {'accepted': 'accepted', 'remediation needed': 'remediation_needed',
            'cannot verify': 'cannot_verify'}
# Tools a delegated Claude Code session may use. No Agent: a role never launches another role.
CLAUDE_TOOLS = 'Bash,Edit,Glob,Grep,Read,Skill,Write,TodoWrite'
# Pre-approved without a path; Edit and Write are approved only inside the task worktree.
CLAUDE_UNSCOPED_TOOLS = ('Bash', 'Glob', 'Grep', 'Read', 'Skill', 'TodoWrite')
# The launcher's own Git commands never run repository hooks or an fsmonitor command.
SAFE_GIT = ('-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null')


class Blocked(Exception):
    """The role could not be launched or its handoff could not be verified."""


def git_environment():
    # Nothing inherited may point Git at another repository or add configuration.
    environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    environment.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0')
    return environment


def git(tree, *args, check=True, repo=None):
    """Run Git in the task worktree. After a session, pass the pre-launch state as repo: Git then uses the
    repository folders recorded before launch and never follows the worktree's .git file or commondir."""
    environment = git_environment()
    if repo:
        environment.update(GIT_DIR=str(repo['git_dir']), GIT_COMMON_DIR=str(repo['git_common_dir']),
                           GIT_WORK_TREE=str(repo['tree']))
    process = subprocess.run(['git', *SAFE_GIT, '-C', str(tree), *args], capture_output=True, text=True,
                             env=environment)
    if check and process.returncode:
        raise Blocked(f'git {" ".join(args)} failed: {process.stderr.strip()}')
    return process.stdout.strip() if check else process.returncode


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


def task_state(role, worktree, slug):
    """Check that the role is being sent to a task worktree with a current dispatch."""
    if role not in ROLES:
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
    state['protected'] = fingerprint(protected_paths(state))
    return state


def role_prompt(role, skill_instruction, dispatch, tree, branch):
    """The handoff instruction a delegated session receives, wherever it is launched."""
    prompt = (
        f'This is a single ADL {role} handoff, not the whole delivery loop. '
        f'{skill_instruction} for the assignment in {dispatch}. '
        f'Your only task worktree is {tree} on {branch}. Run project commands from that worktree. '
        'Read the task source, the product brief and repository rules named by the dispatch. '
        'For a backlog task, read the corresponding BACKLOG.md entry as well as the dispatch. '
        'Follow any explicit supporting-skill requirements for the assigned deliverables and record what you used. '
        'Use the documented local walkthrough. Use stdout or the task scratch directory for temporary evidence. '
        'Do not start another agent, reinvoke the delegation launcher, integrate, or promote. '
        'Complete the normal ADL handoff in its recorded location and report your outcome.'
    )
    if role == 'audit':
        prompt += (' If you accept the work, complete the audit skill closure, including recording the task '
                   'status and the resulting feature commit in the audit handoff.')
    return prompt


def skill_instruction(provider, role):
    skill = 'delivery-' + role
    if provider == 'claude':
        return f'Invoke the {skill} skill by name using the Skill tool'
    return f'Load and follow the {skill} skill'


def field(text, name):
    """The value of a `Name:` line as delivery-audit writes it, ignoring Markdown emphasis."""
    values = []
    for line in text.splitlines():
        line = re.sub(r'^\s*(?:[-*+]\s+)?', '', line).replace('**', '').replace('__', '')
        match = re.match(rf'{name}\s*:\s*(.+)$', line, re.I)
        if match:
            values.append(match[1].strip().strip('`*_ ').strip())
    return values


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


def check_protected(state):
    now = fingerprint(protected_paths(state))
    if now != state['protected']:
        changed = sorted(path for path in now.keys() | state['protected'].keys()
                         if now.get(path) != state['protected'].get(path))
        raise Blocked('The delegated session changed protected Git files (' + ', '.join(changed)
                      + '); restore them before running Git in this worktree')


def verify_outcome(state):
    """Check what the finished session left behind. Returns the reply fields or raises Blocked."""
    # Before any Git command: changed configuration, hooks or repository pointers could make it run code.
    check_protected(state)
    try:
        return verified_handoff(state)
    finally:
        # And after the last one, so a change made while the checks ran is not missed.
        check_protected(state)


def verified_handoff(state):
    tree, branch = state['tree'], state['branch']

    def pinned(*args):
        return git(tree, *args, repo=state)

    if pinned('branch', '--show-current') != branch:
        raise Blocked('The delegated session changed the task branch')
    tips = {ref: sha for ref, sha in branch_tips(tree, repo=state).items() if ref != 'refs/heads/' + branch}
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
    outcome = read(state['evidence'])
    if not outcome or outcome == state['previous']:
        raise Blocked(f'{state["role"]} did not leave a fresh handoff at {state["evidence"]}')
    reply = {'handoff': str(state['evidence']), 'head': pinned('rev-parse', 'HEAD')}
    if state['role'] == 'implement':
        return reply
    verdict, commits = audit_outcome(outcome.decode(errors='replace'))
    if verdict is None:
        raise Blocked('The audit record has no single Verdict of Accepted, Remediation needed or Cannot verify')
    reply['verdict'] = verdict
    if verdict == 'remediation_needed' and read(state['paths']['dispatch']) == state['dispatch']:
        raise Blocked('Remediation needed, but the auditor did not write the next round into the dispatch')
    if verdict == 'accepted' and commits:
        head = reply['head']
        resolved = {pinned('rev-parse', '--verify', commit + '^{commit}') for commit in commits}
        if len(resolved) > 1:
            raise Blocked('The accepted audit record names conflicting commits (' + ', '.join(commits)
                          + '); reconcile the audit record before crediting it')
        if resolved.pop() != head:
            raise Blocked('The accepted audit names a commit other than the feature branch tip')
        if pinned('status', '--porcelain'):
            raise Blocked('The accepted and committed worktree still has uncommitted changes')
        reply['audited_commit'] = head
    elif verdict == 'accepted':
        # Closure was deferred, for example for owner visual approval or an opt-out.
        reply['audited_commit'] = None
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


def observed_session(provider, log, role):
    """What the provider's own event stream shows: model and whether the role skill was loaded."""
    skill = 'delivery-' + role
    model, skill_loaded, completed, denied = None, False, None, []
    try:
        lines = log.read_text(errors='replace').splitlines()
    except OSError:
        lines = []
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


def end_process_group(pid):
    """Kill every process still in the session's process group. A process that left the group is not reached
    and stays under the provider's sandbox: one that called setsid or daemonized, or a background job started
    through Claude Code's Bash tool, which runs each command in its own process group."""
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run_local(args, state):
    prompt = role_prompt(args.role, skill_instruction(args.provider, args.role),
                         state['paths']['dispatch'], state['tree'], state['branch'])
    command = launch_command(args.provider, prompt, state, args.model, args.effort, args.allow_write)
    if not shutil.which(command[0]) and not Path(command[0]).is_file():
        raise Blocked(f'The {args.provider} CLI ({command[0]}) is not installed or not on PATH')
    records = state['paths']['records']
    records.mkdir(parents=True, exist_ok=True)
    number = len(list(records.glob('*.json'))) + 1
    stem = records / f'{number:02d}-{args.role}-{args.provider}'
    stem.with_suffix('.prompt.txt').write_text(prompt)
    # A branch ref kept only in packed-refs is rewritten as a loose ref, so its folder must exist up front.
    for path in git_write_paths(state['git_common_dir'], state['git_dir'], state['branch'])[2:]:
        path.mkdir(parents=True, exist_ok=True)
    started = time.time()
    with stem.with_suffix('.jsonl').open('wb') as out, stem.with_suffix('.stderr').open('wb') as err:
        process = subprocess.Popen(command, cwd=state['tree'], stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=err, start_new_session=True)
        try:
            code = process.wait(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            end_process_group(process.pid)
            process.wait()
            code = None
        else:
            # Whatever the session left running in its process group stops before the checks begin.
            end_process_group(process.pid)
    record = {'role': args.role, 'provider': args.provider, 'requested_model': args.model,
              'requested_effort': args.effort, 'worktree': str(state['tree']), 'branch': state['branch'],
              'slug': state['slug'], 'exit_code': code, 'elapsed_seconds': round(time.time() - started, 1),
              'log': str(stem.with_suffix('.jsonl')),
              **observed_session(args.provider, stem.with_suffix('.jsonl'), args.role)}
    try:
        if code is None:
            raise Blocked(f'The {args.provider} session timed out after {args.timeout} seconds')
        if code != 0:
            raise Blocked(f'The {args.provider} session exited with status {code}; see {stem}.stderr')
        if args.model and record['observed_model'] and record['observed_model'] != args.model:
            raise Blocked(f'Requested {args.model} but the session reported {record["observed_model"]}')
        record.update(verify_outcome(state), status='completed')
    except Blocked as exc:
        reason = str(exc)
        if record['denied_actions']:
            reason += ('. The provider denied these actions in its non-interactive session: '
                       + ', '.join(record['denied_actions']))
        record.update(status='blocked', reason=reason)
    stem.with_suffix('.json').write_text(json.dumps(record, indent=2) + '\n')
    return record


def run_bridge(args, state, directory):
    directory = Path(directory)
    token = uuid4().hex
    pending, request, reply = (directory / (token + suffix) for suffix in ('.pending', '.json', '.reply'))
    pending.write_text(json.dumps({'role': args.role, 'provider': args.provider, 'model': args.model,
                                   'effort': args.effort, 'worktree': str(state['tree']), 'slug': args.slug}))
    pending.replace(request)
    deadline = time.monotonic() + args.timeout
    while not reply.is_file():
        if time.monotonic() >= deadline:
            return {'status': 'blocked', 'reason': 'Delegation reply timed out'}
        time.sleep(.1)
    return json.loads(reply.read_text())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('role', choices=ROLES)
    parser.add_argument('--provider', required=True, choices=PROVIDERS)
    parser.add_argument('--worktree', required=True, help='The task worktree recorded in the dispatch')
    parser.add_argument('--slug', required=True, help='The dispatch slug')
    parser.add_argument('--model', help='Model for the provider session; the CLI default when omitted')
    parser.add_argument('--effort', help='Reasoning effort for the provider session, where supported')
    parser.add_argument('--timeout', type=int, default=DEFAULT_TIMEOUT, help='Seconds to wait for the session')
    parser.add_argument('--allow-write', action='append', default=[], metavar='DIR',
                        help='Another directory the project\'s checks must write to (repeatable)')
    args = parser.parse_args(argv)
    try:
        state = task_state(args.role, args.worktree, args.slug)
        bridge = os.environ.get(BRIDGE_ENV)
        result = run_bridge(args, state, bridge) if bridge else run_local(args, state)
    except Blocked as exc:
        result = {'status': 'blocked', 'role': args.role, 'provider': args.provider, 'reason': str(exc)}
    print(json.dumps(result), flush=True)
    return 0 if result.get('status') == 'completed' else 2


if __name__ == '__main__':
    raise SystemExit(main())
