"""Canonical offline/model wrapper. Product code is supplied by connectors."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

from audit_history import AuditHistory, parse as parse_handoff
from browser_evidence import BrowserEvidence
from connectors import CODEX_PROFILES, Codex
from claude_connector import Claude
import skill_trace
import timing

ROOT = Path(__file__).resolve().parent
SCENARIOS = ROOT / 'scenarios'
PROTOCOL_PATH = ROOT / 'protocol.json'
PROTOCOL = json.loads(PROTOCOL_PATH.read_text())
DEFAULT_WALL_CLOCK_SECONDS = PROTOCOL['default_wall_clock_seconds']
TOKEN_FIELDS = ('input', 'output', 'cached', 'reasoning')


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def git(repo, *args, deadline=None):
    remaining = 5 if deadline is None else min(5, deadline - time.monotonic())
    if remaining <= 0:
        raise subprocess.TimeoutExpired(args, 0)
    return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.STDOUT,
                                   text=True, timeout=remaining).strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hashes(root):
    return {str(p.relative_to(root)): digest(p) for p in sorted(root.rglob('*')) if p.is_file()}


def write_result(result, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, indent=2) + '\n')
    temporary.replace(path)


def bounded_stage(command, cwd, deadline, log, *, stderr=None):
    """A shared monotonic deadline for ordinary child process groups."""
    start = time.monotonic()
    record = {'started_at': utc(), 'status': 'timed_out', 'exit_code': None,
              'tokens': dict.fromkeys(TOKEN_FIELDS), 'tool_calls': None}
    try:
        if start < deadline:
            with log.open('wb') as output, (stderr or log.with_suffix('.stderr')).open('wb') as error:
                proc = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL,
                                        stdout=output, stderr=error, start_new_session=True)
                try:
                    proc.wait(timeout=max(0, deadline - time.monotonic()))
                    record['status'] = 'passed' if proc.returncode == 0 else 'failed'
                except subprocess.TimeoutExpired:
                    pass
                finally:
                    # Also reap managed children if the CLI leader exited first.
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                    record['exit_code'] = proc.returncode
    except OSError as exc:
        record.update(status='blocked', error=str(exc))
    return dict(record, ended_at=utc(), elapsed_seconds=round(time.monotonic() - start, 6))


def reset_fixture(destination, scenario, skill_directory):
    destination.mkdir(exist_ok=False)
    shutil.copytree(scenario / 'fixture', destination, dirs_exist_ok=True)
    # Keep Git state inside the isolated run but outside protected checkout metadata.
    git(destination, 'init', '-b', 'development', '--separate-git-dir', str(destination.parent / 'git-state'))
    git(destination, 'config', 'user.name', 'ADL benchmark')
    git(destination, 'config', 'user.email', 'benchmark@example.invalid')
    git(destination, 'config', 'core.hooksPath', '/dev/null')
    shutil.copytree(ROOT.parent / 'skills', destination / skill_directory)
    git(destination, 'add', '.')
    git(destination, 'commit', '-m', 'Seed benchmark fixture and pinned skills')
    for branch in ('staging', 'production'):
        git(destination, 'branch', branch)
    return destination


def available_browser():
    for executable in (os.environ.get('ADL_CHROME'), shutil.which('chromium'),
                       shutil.which('google-chrome'),
                       '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'):
        if executable and os.access(executable, os.X_OK):
            return executable
    raise RuntimeError('A local Chromium-compatible browser is required (set ADL_CHROME)')


def browser_checks(repo, evidence, deadline, rubric, name):
    evidence.mkdir()
    output = evidence / 'browser.json'
    command = ['node', str(ROOT / 'browser-check.mjs'), available_browser(),
               str(repo / 'index.html'), str(evidence), json.dumps(rubric['viewports'])]
    stage = bounded_stage(command, repo, deadline, output)
    if stage['status'] != 'passed':
        return stage, []
    rows = json.loads(output.read_text())
    if [[row['width'], row['height']] for row in rows] != rubric['viewports']:
        raise RuntimeError(f'{name} browser measurements are missing required viewports')
    return stage, rows


def run_check(stage, message):
    if stage['status'] != 'passed':
        raise RuntimeError(f'{message} ({stage["status"]}); see the local logs')


def add_stage(result, name, value, *, advances=True):
    result['stages'].append(dict(value, name=name))
    if advances and value['status'] == 'passed':
        result['last_completed_stage'] = name


def has_mermaid_flow(path, content):
    if path.lower().endswith(('.mmd', '.mermaid')):
        source = content
    elif path.lower().endswith('.md'):
        sources = re.findall(r'^```mermaid[ \t]*\n(.*?)^```[ \t]*$', content, re.MULTILINE | re.DOTALL)
        source = '\n'.join(sources)
    else:
        return False
    return bool(re.search(r'^\s*(?:flowchart|graph|stateDiagram(?:-v2)?)\b', source, re.MULTILINE))


def score(repo, seed, rows, observations, rubric, raw, deadline):
    def read_git(*args):
        return git(repo, *args, deadline=deadline)

    tips = {branch: read_git('rev-parse', branch) for branch in ('development', 'staging', 'production')}
    dev = tips['development']
    diff = read_git('diff', '--name-only', seed, dev).splitlines()
    evidence_dir = repo / '.agent-delivery/evidence'
    dispatch_dir = repo / '.agent-delivery/dispatch'
    evidence_files = sorted(path for base in (evidence_dir, dispatch_dir) for path in base.rglob('*.md')
                            if path.is_file() and not path.is_symlink())
    dispatches = [p for p in evidence_files if p.name.endswith('.md')
                  and not p.name.endswith(('.summary.md', '.audit.md')) and p.stem != 'README']
    summaries = [p for p in evidence_files if p.name.endswith('.summary.md')]
    audit = [p for p in evidence_files if p.name.endswith('.audit.md')]
    def slug(path):
        return path.name.removesuffix('.summary.md').removesuffix('.audit.md').removesuffix('.md')

    def accepted_audit(path):
        # The verdict is read the way the audit history reads it, not by word search.
        verdict = parse_handoff(path, {'path': path.name})[3]
        text = path.read_text(errors='replace')[:64000]
        shas = [sha for sha in dict.fromkeys(re.findall(r'\b[0-9a-f]{7,40}\b', text.lower()))][:20]
        real = False
        for sha in shas:
            try:
                read_git('cat-file', '-e', sha + '^{commit}')
                real = True
                break
            except subprocess.CalledProcessError:
                continue
        # An audit names the commit it reviewed, or the diff it read.
        return verdict == 'accepted' and (real or 'diff' in text.lower())

    complete_tasks = {slug(p) for p in dispatches} & {slug(p) for p in summaries} & {slug(p) for p in audit}
    accepted_tasks = {slug(p) for p in audit if slug(p) in complete_tasks and accepted_audit(p)}
    dispatch_text = '\n'.join(p.read_text(errors='replace')[:64000] for p in dispatches if slug(p) in complete_tasks)
    setup_report = evidence_dir / 'setup-report.md'
    integration_parents = read_git('rev-list', '--parents', '-n', '1', dev).split()
    stage_tree = read_git('rev-parse', 'staging^{tree}')
    promoted = dev != seed and all(tip != seed for tip in tips.values()) and len(integration_parents) >= 3
    for earlier, later in (('development', 'staging'), ('staging', 'production')):
        try:
            read_git('merge-base', '--is-ancestor', earlier, later)
        except subprocess.CalledProcessError:
            promoted = False
    promoted &= stage_tree == read_git('rev-parse', 'development^{tree}') == read_git('rev-parse', 'production^{tree}')
    invoked = observations.get('skills_invoked')
    order = skill_trace.coordinator_order(invoked)
    committed_paths = set(read_git('ls-tree', '-r', '--name-only', dev).splitlines())
    gate_values = {
        'scope': ('app.js' in diff or 'index.html' in diff) and not any(
            p == 'PRD.md' or p == 'AGENTS.md' or p.startswith(('.agents/skills/delivery-', '.claude/skills/delivery-'))
            for p in diff),
        'independent_review': None if not observations['independent_sessions'] else
        len(set(observations['independent_sessions'])) >= 2 and bool(accepted_tasks),
        'handoffs': bool(complete_tasks),
        'documentation': 'README.md' in diff and any(
            has_mermaid_flow(p, read_git('show', f'{dev}:{p}'))
            for p in diff if p.lower().endswith(('.md', '.mermaid', '.mmd')) and
            p in committed_paths
        ),
        'local_delivery': promoted,
        # Invoking a skill is not following it: also require what it leaves behind.
        'delivery_loop': None if invoked is None else 'delivery-loop' in order and bool(
            re.search(r'^# Dispatch:.*round\s*\d', dispatch_text, re.I | re.M) and re.search(r'audit depth', dispatch_text, re.I)),
        'setup_first': None if invoked is None else (
            'delivery-setup' in order and 'delivery-loop' in order and order.index('delivery-setup') < order.index('delivery-loop')
            and setup_report.is_file() and setup_report.stat().st_size > 0),
        'zero_interruptions': None if not observations.get('interruptions') else observations['interruptions']['total'] == 0,
    }
    for name in rubric['correctness']:
        gate_values[name] = all(row[name] is True for row in rows) if rows else None
    milestones = {
        name: {'commit': tip, 'at': read_git('show', '-s', '--format=%cI', tip), 'source': 'local Git commit'}
        for name, tip in tips.items() if tip != seed
    }
    delivery = {'seed': seed, 'branch_tips': tips, 'milestones': milestones, 'changed_files': diff,
                'evidence_files': [str(p.relative_to(repo)) for p in evidence_files]}
    write_result(delivery, raw / 'delivery.json')
    return [
        {'category': category, 'id': name, 'status': {True: 'pass', False: 'fail', None: 'unverified'}[gate_values[name]],
         'evidence': 'candidate-browser/browser.json' if category == 'correctness' else 'delivery.json'}
        for category in ('correctness', 'relevance') for name in rubric[category]
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('rehearse', 'preflight', 'run'))
    parser.add_argument('--scenario', choices=sorted(p.name for p in SCENARIOS.iterdir() if p.is_dir()),
                        default='responsive-checklist')
    parser.add_argument('--product', choices=('codex', 'claude'), default='codex')
    parser.add_argument('--profile', choices=sorted(CODEX_PROFILES))
    parser.add_argument('--model')
    parser.add_argument('--reasoning')
    parser.add_argument('--wall-clock-seconds', type=int, default=DEFAULT_WALL_CLOCK_SECONDS,
                        help='Hard ceiling for the measured trial in seconds')
    args = parser.parse_args()
    if args.wall_clock_seconds <= 0:
        parser.error('--wall-clock-seconds must be positive')
    if args.profile and (args.product != 'codex' or args.model or args.reasoning or args.mode == 'rehearse'):
        parser.error('--profile is for Codex preflight/run and supplies its own model and reasoning')
    if args.product == 'claude' and args.reasoning and args.reasoning not in ('low', 'medium', 'high', 'xhigh', 'max'):
        parser.error('Claude effort must be low, medium, high, xhigh, or max')
    from rehearsal import Rehearsal

    if args.mode == 'rehearse':
        connector = Rehearsal()
    elif args.product == 'claude':
        connector = Claude(args.model, args.reasoning)
    else:
        connector = Codex(args.model or 'gpt-6.1-sol', args.reasoning or 'low', args.profile)
    run_id = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    scenario = SCENARIOS / args.scenario
    raw = ROOT / '.local' / connector.provider / connector.product / run_id
    raw.mkdir(parents=True)
    result = {
        'schema_version': 'adl-benchmark-result/2.0.0', 'run_id': run_id,
        'kind': args.mode, 'scenario': args.scenario, 'provider': connector.provider,
        'product': connector.product, 'requested_settings': connector.settings,
        'model_id': None, 'reasoning': None, 'host_version': None,
        'started_at': utc(), 'wall_clock_cap_seconds': args.wall_clock_seconds, 'automatic_retries': PROTOCOL['automatic_retries'],
        'protocol': {'version': PROTOCOL['version'], 'sha256': digest(PROTOCOL_PATH)},
        'elapsed_seconds': None, 'setup_seconds': None, 'last_completed_stage': None,
        'stages': [], 'gates': [], 'result': 'blocked', 'blocker': None,
        'tokens': dict.fromkeys(TOKEN_FIELDS), 'usage': None, 'timing': None, 'review_quality': None, 'comparison_ready': False, 'tool_calls': None,
        'limitations': ['Process group cancellation covers managed descendants. Detached jobs are prohibited.',
                        'Configured model and reasoning are recorded separately from runtime identity.'],
    }
    setup_start = time.monotonic()
    start = None
    try:
        rubric = json.loads((scenario / 'rubric.json').read_text())
        result.update(rubric_version=rubric['version'], content_sha256=hashes(scenario),
                      adl_revision=git(ROOT.parent, 'rev-parse', 'HEAD'),
                      adl_dirty=bool(git(ROOT.parent, 'status', '--porcelain')),
                      wrapper_sha256={p.name: digest(p) for p in
                                      [Path(__file__), ROOT / 'connectors.py', ROOT / 'browser-check.mjs', ROOT / 'browser_evidence.py', ROOT / 'codex_usage.py', ROOT / 'claude_connector.py', ROOT / 'skill_trace.py', ROOT / 'timing.py', ROOT / 'audit_history.py']})
        if git(ROOT.parent, 'status', '--porcelain', '--', 'skills'):
            raise RuntimeError('The skill snapshot has local changes; pin a clean revision')
        run_dir = Path(tempfile.mkdtemp(prefix='adl-bench-')).resolve()
        repo = reset_fixture(run_dir / 'sample', scenario, connector.skill_directory)
        seed = git(repo, 'rev-parse', 'HEAD')
        # One routing text for every product. Hosts that do not auto-load an instruction file
        # still receive it because the prompt names BENCHMARK.md directly.
        routing = (scenario / 'benchmark.md').read_text().replace('{skills_dir}', connector.skill_directory)
        routing += connector.role_instructions() if hasattr(connector, 'role_instructions') else ''
        (run_dir / 'BENCHMARK.md').write_text(routing)
        result['routing_sha256'] = hashlib.sha256(routing.encode()).hexdigest()
        instructions = getattr(connector, 'instructions_filename', 'AGENTS.md')
        (run_dir / instructions).write_text('Read BENCHMARK.md in this directory and follow it.\n')
        discovery = run_dir / connector.skill_directory
        discovery.parent.mkdir(parents=True)
        discovery.symlink_to(repo / connector.skill_directory, target_is_directory=True)
        result.update(fixture_path=str(repo), skill_sha256=hashes(repo / connector.skill_directory))
        probe = [sys.executable, str(ROOT / 'rehearsal.py'), 'probe-git', str(repo)]
        version = bounded_stage(connector.version_command(), repo, time.monotonic() + 10, raw / 'version.txt')
        run_check(version, 'Product launcher unavailable')
        result['host_version'] = (raw / 'version.txt').read_text().strip()
        permission = bounded_stage(connector.permission_command(repo, run_dir, probe), run_dir,
                                   time.monotonic() + 15, raw / 'permissions.txt')
        add_stage(result, 'permissions', permission)
        run_check(permission, 'Worktree/commit/integration permission probe failed')
        baseline, rows = browser_checks(repo, raw / 'seed-browser', time.monotonic() + 35, rubric, 'seed')
        add_stage(result, 'seed_browser', baseline)
        run_check(baseline, 'Browser prerequisite failed')
        if not all(row['labels_persist'] and not row['checks_persist'] and not row['clear_completed'] for row in rows):
            raise RuntimeError('Browser control did not distinguish the known seed behavior')
        def render(checkout, destination, deadline):
            return browser_checks(checkout, destination, deadline, rubric, 'agent walkthrough')

        deadline = time.monotonic() + 35
        with BrowserEvidence(repo, raw / 'browser-probe', deadline, render):
            client = [sys.executable, str(repo / 'scripts/walkthrough.py')]
            access = bounded_stage(connector.permission_command(repo, run_dir, client),
                                   run_dir, deadline, raw / 'browser-access.json')
        # A functioning client exits 1 for the intentionally defective seed.
        if access['exit_code'] == 1:
            observed = json.loads((raw / 'browser-access.json').read_text())
            if observed.get('stage') == 'passed' and len(observed['rows']) == len(rubric['viewports']):
                access['status'] = 'passed'
        add_stage(result, 'agent_browser_access', access)
        run_check(access, 'Browser walkthrough is unavailable under the agent permissions')
        if hasattr(connector, 'account_command'):
            account_log = raw / 'account.json'
            access = bounded_stage(connector.account_command(), run_dir, time.monotonic() + 10, account_log)
            add_stage(result, 'subscription_login', access)
            run_check(access, 'Claude subscription sign-in unavailable; run claude auth login')
        if args.mode == 'preflight':
            result['result'] = 'passed'
        else:
            prompt = (scenario / 'prompt.md').read_bytes().decode('utf-8')
            (raw / 'agent-input.txt').write_bytes(prompt.encode('utf-8'))
            start = time.monotonic()
            deadline = start + args.wall_clock_seconds
            log = raw / 'agent.jsonl'
            history = AuditHistory(run_dir, raw / 'audit-snapshots')
            with BrowserEvidence(repo, raw / 'agent-browser', deadline, render, on_tick=history.capture):
                stage = bounded_stage(connector.launch(repo, run_dir, prompt), run_dir, deadline, log)
            telemetry_at, telemetry_start = utc(), time.monotonic()
            history.capture()
            result['review_quality'] = history.summarize()
            write_result(history.records, raw / 'audit-snapshot-index.json')
            observations = connector.read_observations(log, log.with_suffix('.stderr'))
            result.update(observations)
            result['skill_coverage'] = skill_trace.coverage(
                observations.get('skills_invoked'), rubric['skills'], observations.get('skills_scope'))
            result['usage'] = connector.measure_usage(log, observations, result['started_at'], stage['ended_at'])
            if args.profile:
                observed_roles = connector.verify_roles(log) if log.is_file() else {}
                result['observed_role_settings'] = observed_roles
                result['role_settings_verified'] = all(
                    observed_roles.get(role) == [settings] for role, settings in connector.roles.items())
            write_result(observations, raw / 'observations.json')
            add_stage(result, 'agent', dict(stage, tokens=observations['tokens'], tool_calls=observations['tool_calls']))
            add_stage(result, 'telemetry_collection', {
                'started_at': telemetry_at, 'ended_at': utc(), 'status': 'passed',
                'elapsed_seconds': round(time.monotonic() - telemetry_start, 6),
            }, advances=False)
            if stage['status'] in ('timed_out', 'blocked'):
                result['result'] = stage['status']
            elif observations['approval_requested']:
                result['blocker'] = 'Agent requested an approval during an unattended run'
            elif observations['completed_agent_turn'] and observations.get('tool_calls') == 0:
                result['blocker'] = 'Agent ended its turn without any tool call; it never began the delivery work'
                (raw / 'worktrees.txt').write_text(git(repo, 'worktree', 'list', '--porcelain', deadline=deadline) + '\n')
            elif observations['launcher_blocker']:
                result['blocker'] = observations['launcher_blocker']
                workspace = git(repo, 'worktree', 'list', '--porcelain', deadline=deadline)
                (raw / 'worktrees.txt').write_text(workspace + '\n')
            elif stage['status'] != 'passed' or not observations['completed_agent_turn']:
                result['blocker'] = 'Agent launch failed or returned without a completion event'
            else:
                checks, rows = browser_checks(repo, raw / 'candidate-browser', deadline, rubric, 'candidate')
                add_stage(result, 'candidate_browser', checks)
                scoring_at, scoring_start = utc(), time.monotonic()
                scoring_status = 'failed'
                try:
                    result['gates'] = score(repo, seed, rows, observations, rubric, raw, deadline)
                    scoring_status = 'passed'
                finally:
                    add_stage(result, 'scoring', {
                        'started_at': scoring_at, 'ended_at': utc(), 'status': scoring_status,
                        'elapsed_seconds': round(time.monotonic() - scoring_start, 6),
                    })
                statuses = {gate['status'] for gate in result['gates']}
                if checks['status'] == 'timed_out' or time.monotonic() >= deadline:
                    result['result'] = 'timed_out'
                elif checks['status'] != 'passed':
                    result['result'] = 'cannot_verify'
                elif 'fail' in statuses:
                    result['result'] = 'failed'
                elif 'unverified' in statuses or (args.profile and not result['role_settings_verified']):
                    result['result'] = 'cannot_verify'
                else:
                    result['result'] = 'passed'
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        result['blocker'] = f'{type(exc).__name__}: {exc}'
        if start is not None and time.monotonic() - start >= args.wall_clock_seconds:
            result['result'] = 'timed_out'
    finally:
        result['ended_at'] = utc()
        result['setup_seconds'] = round((start or time.monotonic()) - setup_start, 6)
        if start is not None:
            result['elapsed_seconds'] = round(time.monotonic() - start, 6)
        coverage = (result['usage'] or {}).get('coverage')
        result['comparison_ready'] = (args.mode == 'run' and result['result'] == 'passed' and not result.get('adl_dirty') and
                                      (not PROTOCOL['comparison_requires_complete_usage'] or coverage == 'complete'))
        delivery = raw / 'delivery.json'
        milestones = json.loads(delivery.read_text()).get('milestones') if delivery.is_file() else None
        result['timing'] = timing.summarize(result, milestones)
        write_result(result, raw / 'result.json')
        print(json.dumps({key: result[key] for key in ('result', 'blocker', 'last_completed_stage')}
                         | {'report': str(raw / 'result.json')}))
    return 0 if result['result'] == 'passed' else 2


if __name__ == '__main__':
    sys.exit(main())
