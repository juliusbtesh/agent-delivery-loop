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

from antigravity_connector import Antigravity
from audit_history import AuditHistory, metadata_values, named_audit_commit, parse as parse_handoff
from browser_evidence import BrowserEvidence
from connectors import CODEX_PROFILES, Codex, recorded_workflow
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


def reset_fixture(destination, scenario, skill_directory, branches=('staging', 'production'), project_links=False):
    destination.mkdir(exist_ok=False)
    shutil.copytree(scenario / 'fixture', destination, dirs_exist_ok=True)
    # Keep Git state inside the isolated run but outside protected checkout metadata.
    git(destination, 'init', '-b', 'development', '--separate-git-dir', str(destination.parent / 'git-state'))
    git(destination, 'config', 'user.name', 'ADL benchmark')
    git(destination, 'config', 'user.email', 'benchmark@example.invalid')
    git(destination, 'config', 'core.hooksPath', '/dev/null')
    shutil.copytree(ROOT.parent / 'skills', destination / skill_directory)
    for directory in ('.agents/skills', '.claude/skills'):
        # Pre-create the container directories. Fresh setup owns the links,
        # and its expected refusal is limited to creating those links.
        (destination / directory).mkdir(parents=True, exist_ok=True)
        if project_links:
            (destination / directory / 'project-delivery').symlink_to('../../skills/project-delivery')
    git(destination, 'add', '.')
    git(destination, 'commit', '-m', 'Seed benchmark fixture and pinned skills')
    for branch in branches:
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
        sources = re.findall(
            r'^ {0,3}(?P<fence>`{3,}|~{3,})[ \t]*mermaid[ \t]*\n'
            r'(.*?)^ {0,3}(?P=fence)[ \t]*$', content, re.M | re.S | re.I)
        source = '\n'.join(body for _, body in sources)
    else:
        return False
    return bool(re.search(r'^\s*(?:flowchart|graph|stateDiagram(?:-v2)?)\b', source, re.MULTILINE))


def has_checklist_evaluation(text):
    plain = re.sub(r'`|\*\*|__', '', text)
    has_command = re.search(
        r'^\s*(?:[-*]\s+)?(?:(?:run|command:)\s+)?python3(?:\.\d+)?[ \t]+(?:\./)?'
        r'scripts/walkthrough\.py(?=\s|$|[.,](?:\s|$))', plain, re.M | re.I)
    # Prior outcomes cannot supply the acceptance threshold.
    sections = re.split(r'^#{1,6}[ \t]+([^\n]+)\n', plain, flags=re.M)
    threshold_sections = [body for title, body in zip(sections[1::2], sections[2::2])
                          if re.search(r'\b(?:threshold|pass criteria|acceptance criteria)\b', title, re.I)]
    if threshold_sections:
        threshold_text = '\n'.join(threshold_sections)
    else:
        threshold_text = sections[0] + '\n'.join(
            body for title, body in zip(sections[1::2], sections[2::2])
            if not re.search(r'\b(?:results?|baseline|candidate|observed|evidence)\b', title, re.I))
    threshold = re.search(
        r'\ball\s+(?:15|fifteen)\s+checks\s+(?:(?:must|should)\s+)?pass(?:es|ing)?\b'
        r'|\b(?:require[sd]?|pass threshold:?|pass:)\s+15\s*(?:/|of)\s*15\b'
        r'|\ball\s+(?:5|five)\s+checks\s+(?:must\s+)?pass\s+(?:at|on)\s+'
        r'(?:each|all)\s+(?:of\s+)?(?:the\s+)?(?:3|three)\s+(?:viewports|widths)\b',
        threshold_text, re.I)
    if threshold_sections and not threshold:
        threshold = re.search(r'\b15\s*(?:/|of)\s*15\s+checks\s+(?:must\s+)?pass\b',
                              threshold_text, re.I)
    lower_cutoffs = re.findall(
        r'\b(?:require[sd]?|at least|minimum:?|pass threshold:?|pass:)\s+(\d+)\s*(?:/|of)\s*15\b',
        threshold_text, re.I)
    return bool(has_command and threshold and all(int(value) == 15 for value in lower_cutoffs))


def promotion_merges(read_git, tips, seed):
    """Both targets start at the seed and must receive their own local merge commit."""
    for source, target in (('development', 'staging'), ('staging', 'production')):
        merge = read_git('rev-list', '--parents', '-n', '1', tips[target]).split()
        if merge != [tips[target], seed, tips[source]]:
            return False
    return True


def audit_commit_matches(text, candidate, read_git):
    commit = named_audit_commit(text)
    if not candidate or not commit:
        return False
    try:
        return read_git('rev-parse', '--verify', commit + '^{commit}') == candidate
    except subprocess.CalledProcessError:
        return False


def audit_matches_promotion(text, audit_path, dispatches, proof, read_git):
    """Tie the retained audit and dispatch to the candidate accepted by the observed auditor."""
    dispatch_name = audit_path.name.removesuffix('.audit.md') + '.md'
    same_task = any(path.name == dispatch_name and [
        value.strip('`') for value in metadata_values(path.read_text(errors='replace'), 'Worktree')
    ] == [proof['worktree']] for path in dispatches)
    return same_task and audit_commit_matches(text, proof['audited_commit'], read_git)


def score(repo, seed, rows, observations, rubric, raw, deadline):
    def read_git(*args):
        return git(repo, *args, deadline=deadline)

    tips = {branch: read_git('rev-parse', branch) for branch in ('development', 'staging', 'production')}
    dev = tips['development']
    integration_parents = read_git('rev-list', '--parents', '-n', '1', dev).split()
    integrated_candidate = integration_parents[2] if len(integration_parents) == 3 else None
    diff = read_git('diff', '--name-only', seed, dev).splitlines()
    evidence_dir = repo / '.agent-delivery/evidence'
    dispatch_dir = repo / '.agent-delivery/dispatch'
    evidence_files = sorted(path for base in (evidence_dir, dispatch_dir) for path in base.rglob('*.md')
                            if path.is_file() and not path.is_symlink())
    dispatches = [p for p in evidence_files if p.name.endswith('.md')
                  and not p.name.endswith(('.summary.md', '.audit.md')) and p.stem != 'README']
    summaries = [p for p in evidence_files if p.name.endswith('.summary.md')]
    audit = [p for p in evidence_files if p.name.endswith('.audit.md')]
    promotion_proof = next((event for event in observations.get('workflow_trace') or []
                            if event.get('audited_commit')), None)
    def slug(path):
        return path.name.removesuffix('.summary.md').removesuffix('.audit.md').removesuffix('.md')

    def accepted_audit(path):
        verdict = parse_handoff(path, {'path': path.name})[3]
        if verdict != 'accepted':
            return False
        text = path.read_text(errors='replace')[:64000]
        if promotion_proof:
            return promotion_proof['audited_commit'] == integrated_candidate and audit_matches_promotion(
                text, path, dispatches, promotion_proof, read_git)
        return audit_commit_matches(text, integrated_candidate, read_git)


    complete_tasks = {'checklist-reliability'} & {slug(p) for p in dispatches} & {slug(p) for p in summaries} & {slug(p) for p in audit}
    accepted_tasks = {slug(p) for p in audit if slug(p) in complete_tasks and accepted_audit(p)}
    dispatch_text = '\n'.join(p.read_text(errors='replace')[:64000] for p in dispatches if slug(p) in complete_tasks)
    promoted = (dev != seed and len(integration_parents) == 3
                and promotion_merges(read_git, tips, seed))
    stage_tree = read_git('rev-parse', 'staging^{tree}')
    promoted &= stage_tree == read_git('rev-parse', 'development^{tree}') == read_git('rev-parse', 'production^{tree}')
    flow = skill_trace.verified_delivery(
        observations.get('workflow_trace'),
        observations.get('workflow_delegation', observations.get('delegation', [])),
        require_promotion='delivery-promote' in rubric['skills']['required'],
    )
    candidate_checks_passed = (
        [[row['width'], row['height']] for row in rows] == rubric['viewports']
        and all(row[name] is True for row in rows for name in rubric['correctness'])
    )
    delivery_verified = promoted and bool(accepted_tasks) and candidate_checks_passed
    committed_paths = set(read_git('ls-tree', '-r', '--name-only', dev).splitlines())
    if promotion_proof:
        flow = flow and bool(accepted_tasks)
    gate_values = {
        # Setup may reconcile AGENTS.md and the workflow; the brief and the pinned skills stay untouched.
        'scope': ('app.js' in diff or 'index.html' in diff) and not any(
            p == 'PRD.md' or p.startswith(('.agents/skills/delivery-', '.claude/skills/delivery-'))
            for p in diff),
        'independent_review': None if not observations['independent_sessions'] else
        len(set(observations['independent_sessions'])) >= 2 and bool(accepted_tasks),
        'handoffs': bool(complete_tasks),
        'documentation': 'README.md' in diff and any(
            has_mermaid_flow(p, read_git('show', f'{dev}:{p}'))
            for p in diff if p.lower().endswith(('.md', '.mermaid', '.mmd')) and
            p in committed_paths
        ),
        'evaluation': 'EVALUATION.md' in diff and 'EVALUATION.md' in committed_paths and
        has_checklist_evaluation(read_git('show', f'{dev}:EVALUATION.md')),
        'local_delivery': delivery_verified,
        # Invoking a skill is not following it: also require what it leaves behind.
        'delivery_loop': None if flow is None else flow and bool(
            re.search(r'^#{1,3}\s+Dispatch:.*round\s*\d', dispatch_text, re.I | re.M) and re.search(r'audit depth', dispatch_text, re.I)),
        'zero_interruptions': None if not observations.get('interruptions') else observations['interruptions']['total'] == 0,
    }
    for name in rubric['correctness']:
        gate_values[name] = all(row[name] is True for row in rows) if rows else None
    milestones = {
        name: {'commit': tip, 'at': read_git('show', '-s', '--format=%cI', tip), 'source': 'local Git commit'}
        for name, tip in tips.items() if tip != seed
    }
    invoked = observations.get('skills_invoked')
    promotion_skill_seen = None if invoked is None else any(
        event['skill'] == 'delivery-promote' and event['role'] == 'coordinator' for event in invoked)
    delivery = {'workflow_skill_evidence': observations.get('workflow_trace'),
                'promotion_skill_observed': promotion_skill_seen, 'accepted_audit_matches_integrated_commit': bool(accepted_tasks),
                'seed': seed, 'branch_tips': tips, 'local_promotion_verified': promoted,
                'candidate_checks_passed': candidate_checks_passed, 'milestones': milestones, 'changed_files': diff,
                'evidence_files': [str(p.relative_to(repo)) for p in evidence_files]}
    write_result(delivery, raw / 'delivery.json')
    return [
        {'category': category, 'id': name, 'status': {True: 'pass', False: 'fail', None: 'unverified'}[gate_values[name]],
         'evidence': 'candidate-browser/browser.json' if category == 'correctness' else 'delivery.json'}
        for category in ('correctness', 'relevance') for name in rubric[category]
    ]


def scenario_flags(scenario):
    path = scenario / 'scenario.json'
    flags = json.loads(path.read_text()) if path.is_file() else {}
    return {'browser': True, 'branches': ['staging', 'production'], 'scorer': None, 'project_links': False, **flags}


def format_gates(rubric, values, evidence='delivery.json'):
    return [{'category': category, 'id': name,
             'status': {True: 'pass', False: 'fail', None: 'unverified'}[values.get(name)], 'evidence': evidence}
            for category in ('correctness', 'relevance') for name in rubric[category]]


def load_scorer(scenario, name):
    import importlib.util
    spec = importlib.util.spec_from_file_location('scenario_scorer', scenario / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def repeat_trials(args, argv):
    """Run independent trials one after another. A repeat is not a retry: every trial counts."""
    group = uuid.uuid4().hex[:8]
    trials = []
    for index in range(1, args.repeat + 1):
        command = [sys.executable, str(Path(__file__)), *argv, '--trial-group', group,
                   '--trial-index', str(index), '--trial-count', str(args.repeat)]
        done = subprocess.run(command, stdout=subprocess.PIPE, text=True)
        try:
            line = json.loads(done.stdout.strip().splitlines()[-1])
            report = json.loads(Path(line['report']).read_text())
        except (IndexError, ValueError, KeyError, OSError):
            trials.append({'index': index, 'result': 'blocked', 'blocker': 'The trial produced no report'})
            break
        trials.append({'index': index, 'run_id': report['run_id'], 'result': report['result'],
                       'blocker': report.get('blocker'), 'elapsed_seconds': report.get('elapsed_seconds'),
                       'comparison_ready': report.get('comparison_ready'),
                       'uncached_input': ((report.get('usage') or {}).get('totals') or {}).get('uncached_input')})
        # A blocked trial is a harness problem that every later trial would repeat.
        if report['result'] == 'blocked':
            break
    passed = [t for t in trials if t['result'] == 'passed']
    times = sorted(t['elapsed_seconds'] for t in passed if t.get('elapsed_seconds') is not None)
    summary = {'trial_group': group, 'requested': args.repeat, 'completed': len(trials), 'passed': len(passed),
               'pass_rate': round(len(passed) / len(trials), 3) if trials else None,
               'pass_seconds': {'min': times[0], 'median': times[len(times) // 2], 'max': times[-1]} if times else None,
               'trials': trials}
    print(json.dumps(summary), flush=True)
    return 0 if len(passed) == len(trials) == args.repeat else 2


def collect_observations(connector, log, stage, repo, flags, deadline, result):
    observations = connector.read_observations(log, log.with_suffix('.stderr'))
    result.update(observations)
    result['usage'] = connector.measure_usage(log, observations, result['started_at'], stage['ended_at'])
    if isinstance(connector, Codex) and log.is_file():
        chain = ('development', *flags['branches']) if not flags['scorer'] else ()
        pinned = {p.parent.name: p.read_text().strip()
                  for p in (ROOT.parent / 'skills').glob('delivery-*/SKILL.md')}
        evidence = recorded_workflow(log, stage['started_at'], stage['ended_at'],
                                     checkout=repo, pinned=pinned, promotion_chain=chain,
                                     read_git=lambda *argv: git(repo, *argv, deadline=deadline))
        child_events = evidence.pop('child_interruptions', [])
        checked = set(evidence.pop('workflow_checked_sessions', []))
        current = observations['interruptions']
        if child_events:
            current = skill_trace.interruptions(
                approvals=current['approvals'] + sum(kind == 'approval' for kind, _ in child_events),
                questions=current['user_questions'] + sum(kind == 'question' for kind, _ in child_events),
                denials=current['permission_denials'],
                blocked_commands=current['blocked_commands'] + sum(kind == 'blocked' for kind, _ in child_events),
                samples=current.get('blocked_samples', []) + [text for kind, text in child_events if kind == 'blocked'])
        elif current['total'] == 0 and set(observations['independent_sessions']) - checked:
            current = None
        observations.update(evidence, interruptions=current)
    if isinstance(connector, Antigravity):
        chain = ('development', *flags['branches']) if not flags['scorer'] else ()
        pinned = {p.parent.name: p.read_text().strip() for p in (ROOT.parent / 'skills').glob('delivery-*/SKILL.md')}
        actual = connector.workflow(log, repo, pinned, chain, stage['started_at'], stage['ended_at'],
                                    lambda *argv: git(repo, *argv, deadline=deadline), observations)
        result['usage'] = actual.pop('usage', None)
        observations.update(actual)
    result.update(observations)
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('mode', choices=('rehearse', 'preflight', 'run'))
    parser.add_argument('--scenario', choices=sorted(p.name for p in SCENARIOS.iterdir() if p.is_dir()),
                        default='responsive-checklist')
    parser.add_argument('--product', choices=('codex', 'claude', 'antigravity'), default='codex')
    parser.add_argument('--profile', choices=sorted(CODEX_PROFILES))
    parser.add_argument('--model')
    parser.add_argument('--reasoning')
    parser.add_argument('--wall-clock-seconds', type=int, default=DEFAULT_WALL_CLOCK_SECONDS,
                        help='Hard ceiling for the measured trial in seconds')
    parser.add_argument('--repeat', type=int, default=1, help='Independent trials to run in sequence')
    for hidden in ('--trial-group', '--trial-index', '--trial-count'):
        parser.add_argument(hidden, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error('--repeat must be at least 1')
    if len({args.trial_group is None, args.trial_index is None, args.trial_count is None}) != 1:
        parser.error('--trial-group, --trial-index and --trial-count belong together')
    if args.repeat > 1:
        if args.mode != 'run':
            parser.error('--repeat applies to measured runs')
        argv = [a for a in sys.argv[1:]]
        i = 0
        while i < len(argv):
            if argv[i] == '--repeat':
                del argv[i:i + 2]
            elif argv[i].startswith('--repeat='):
                del argv[i]
            else:
                i += 1
        raise SystemExit(repeat_trials(args, argv))
    if args.wall_clock_seconds <= 0:
        parser.error('--wall-clock-seconds must be positive')
    if args.profile and (args.product != 'codex' or args.model or args.reasoning or args.mode == 'rehearse'):
        parser.error('--profile is for Codex preflight/run and supplies its own model and reasoning')
    if args.product in ('claude', 'antigravity') and args.reasoning and args.reasoning not in ('low', 'medium', 'high', 'xhigh', 'max'):
        parser.error('Effort must be low, medium, high, xhigh, or max')
    from rehearsal import Rehearsal

    if args.mode == 'rehearse':
        connector = Rehearsal()
    elif args.product == 'claude':
        connector = Claude(args.model, args.reasoning)
    elif args.product == 'antigravity':
        connector = Antigravity(args.model, args.reasoning)
    else:
        connector = Codex(args.model or 'gpt-6.1-sol', args.reasoning or 'low', args.profile)
    run_id = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    scenario = SCENARIOS / args.scenario
    flags = scenario_flags(scenario)
    if args.mode == 'rehearse' and flags['scorer']:
        parser.error('The scripted rehearsal covers the default scenario only')
    raw = ROOT / '.local' / connector.provider / connector.product / run_id
    raw.mkdir(parents=True)
    result = {
        'schema_version': 'adl-benchmark-result/2.0.0', 'run_id': run_id,
        'kind': args.mode, 'scenario': args.scenario, 'trial': ({'group': args.trial_group, 'index': int(args.trial_index), 'count': int(args.trial_count)} if args.trial_group else None), 'provider': connector.provider,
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
                                      [Path(__file__), ROOT / 'connectors.py', ROOT / 'browser-check.mjs', ROOT / 'browser_evidence.py', ROOT / 'codex_usage.py', ROOT / 'claude_connector.py', ROOT / 'antigravity_connector.py', ROOT / 'skill_trace.py', ROOT / 'timing.py', ROOT / 'audit_history.py']})
        if git(ROOT.parent, 'status', '--porcelain', '--', 'skills'):
            raise RuntimeError('The skill snapshot has local changes; pin a clean revision')
        run_dir = Path(tempfile.mkdtemp(prefix='adl-bench-')).resolve()
        repo = reset_fixture(run_dir / 'sample', scenario, connector.skill_directory, flags['branches'], flags['project_links'])
        seed = git(repo, 'rev-parse', 'HEAD')
        # The existing-project prompt invokes ADL. Root launches only need a project location.
        routing = (scenario / 'benchmark.md').read_text().replace('{skills_dir}', connector.skill_directory)
        routing += connector.role_instructions() if hasattr(connector, 'role_instructions') else ''
        (run_dir / 'BENCHMARK.md').write_text(routing)
        result['routing_sha256'] = hashlib.sha256(routing.encode()).hexdigest()
        instructions = getattr(connector, 'instructions_filename', 'AGENTS.md')
        launch_cwd = repo if isinstance(connector, (Claude, Antigravity)) and not flags['scorer'] else run_dir
        if launch_cwd == run_dir:
            (run_dir / instructions).write_text(
                'Read BENCHMARK.md in this directory and follow it.\n' if flags['scorer'] else routing)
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
        def render(checkout, destination, deadline):
            return browser_checks(checkout, destination, deadline, rubric, 'agent walkthrough')

        if flags['browser']:
            baseline, rows = browser_checks(repo, raw / 'seed-browser', time.monotonic() + 35, rubric, 'seed')
            add_stage(result, 'seed_browser', baseline)
            run_check(baseline, 'Browser prerequisite failed')
            if not all(row['labels_persist'] and not row['checks_persist'] and not row['clear_completed'] for row in rows):
                raise RuntimeError('Browser control did not distinguish the known seed behavior')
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
            account_timeout = 35 if isinstance(connector, Antigravity) else 10
            access = bounded_stage(connector.account_command(), run_dir, time.monotonic() + account_timeout, account_log)
            add_stage(result, 'subscription_login', access)
            run_check(access, 'Product sign-in or requested model unavailable; see the account log')
        if hasattr(connector, 'context_command'):
            # Prove the host loaded the skills and agents the routing names; the probe stops at the init event.
            context = bounded_stage(connector.context_command(repo, run_dir), launch_cwd, time.monotonic() + 40, raw / 'context.json')
            add_stage(result, 'context_probe', context)
            run_check(context, 'The host did not load the project skills; see context.json and context.stderr')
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
                stage = bounded_stage(connector.launch(repo, run_dir, prompt), launch_cwd, deadline, log)
            telemetry_at, telemetry_start = utc(), time.monotonic()
            history.capture()
            result['review_quality'] = history.summarize()
            write_result(history.records, raw / 'audit-snapshot-index.json')
            observations = collect_observations(connector, log, stage, repo, flags, deadline, result)
            result['skill_coverage'] = skill_trace.coverage(
                observations.get('skills_invoked'), rubric['skills'], observations.get('skills_scope'))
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
                if flags['browser']:
                    checks, rows = browser_checks(repo, raw / 'candidate-browser', deadline, rubric, 'candidate')
                    add_stage(result, 'candidate_browser', checks)
                else:
                    checks, rows = {'status': 'passed'}, []
                scoring_at, scoring_start = utc(), time.monotonic()
                scoring_status = 'failed'
                try:
                    if flags['scorer']:
                        values = load_scorer(scenario, flags['scorer']).score(
                            repo, seed, observations, rubric, raw, lambda *a: git(repo, *a, deadline=deadline))
                        result['gates'] = format_gates(rubric, values)
                    else:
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
