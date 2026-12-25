"""Canonical offline/model wrapper. Product code is supplied by connectors."""
import argparse
from contextlib import nullcontext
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
from audit_history import AuditHistory, audit_candidate, read_handoff
from browser_evidence import BROWSER_FILE_LIMIT, BROWSER_SUFFIXES, BrowserEvidence
from connectors import CODEX_PROFILES, Codex, recorded_workflow
from delegation_bridge import (DelegationBridge, PROFILES as CROSS_PROFILES, REQUEST_DIR,
                               SKILL_LAUNCHER, combined_usage, launcher as delivery_launcher)
from markdown_evidence import HEADING, display_quotes, display_spaces, evidence_lines, metadata_values
from claude_connector import CLAUDE_PROFILES, Claude, merge_pinned_root_reads
import execution_quality
import skill_trace
import skill_delivery
import timing

ROOT = Path(__file__).resolve().parent
SCENARIOS = ROOT / 'scenarios'
PROTOCOL_PATH = ROOT / 'protocol.json'
PROTOCOL = json.loads(PROTOCOL_PATH.read_text())
DEFAULT_WALL_CLOCK_SECONDS = PROTOCOL['default_wall_clock_seconds']
TOKEN_FIELDS = ('input', 'output', 'cached', 'reasoning')


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def git(repo, *args, deadline=None, binary=False):
    remaining = 5 if deadline is None else min(5, deadline - time.monotonic())
    if remaining <= 0:
        raise subprocess.TimeoutExpired(args, 0)
    output = subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.STDOUT,
                                     text=not binary, timeout=remaining)
    return output if binary else output.strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot_proposed_changes(adl, destination):
    """Save the uncommitted ADL changes a run measures, so the run can be rebuilt from its revision."""
    destination.mkdir()
    patch = git(adl, 'diff', 'HEAD', '--binary', binary=True)
    (destination / 'tracked.patch').write_bytes(patch)
    untracked = sorted(name for name in git(adl, 'ls-files', '-z', '--others', '--exclude-standard',
                                            binary=True).decode().split('\0') if name)
    files = {}
    for name in untracked:
        source = adl / name
        if source.is_symlink() or not source.is_file():
            raise RuntimeError(f'Proposed change {name} is not a regular file')
        copy = destination / 'untracked' / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(source.read_bytes())
        files[name] = digest(source)
    combined = hashlib.sha256(patch + json.dumps(files, sort_keys=True).encode()).hexdigest()
    if not patch and not files:
        raise RuntimeError('--proposed-changes was given, but the ADL checkout has no uncommitted changes')
    return {'sha256': combined, 'tracked_patch_sha256': hashlib.sha256(patch).hexdigest(),
            'untracked_sha256': files, 'saved_to': str(destination),
            'changed_paths': git(adl, 'diff', 'HEAD', '--name-only').splitlines()}


def hashes(root):
    return {str(p.relative_to(root)): digest(p) for p in sorted(root.rglob('*')) if p.is_file()}


def write_result(result, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, indent=2) + '\n')
    temporary.replace(path)


def bounded_stage(command, cwd, deadline, log, *, stderr=None, cancel=None, env=None):
    """A shared monotonic deadline for ordinary child process groups."""
    start = time.monotonic()
    record = {'started_at': utc(), 'status': 'timed_out', 'exit_code': None,
              'tokens': dict.fromkeys(TOKEN_FIELDS), 'tool_calls': None}
    try:
        if start < deadline:
            with log.open('wb') as output, (stderr or log.with_suffix('.stderr')).open('wb') as error:
                proc = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, env=env,
                                        stdout=output, stderr=error, start_new_session=True)
                try:
                    if cancel is None:
                        proc.wait(timeout=max(0, deadline - time.monotonic()))
                    else:
                        while proc.poll() is None:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0 or cancel.wait(min(.1, remaining)):
                                raise subprocess.TimeoutExpired(command, 0)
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


def reset_fixture(destination, scenario, skill_directory, branches=('staging', 'production'),
                  project_links=False, *, extra_skill_dirs=()):
    destination.mkdir(exist_ok=False)
    if base := fixture_base(scenario):
        shutil.copytree(base / 'fixture', destination, dirs_exist_ok=True)
    shutil.copytree(scenario / 'fixture', destination, dirs_exist_ok=True)
    # Keep Git state inside the isolated run but outside protected checkout metadata.
    git(destination, 'init', '-b', 'development', '--separate-git-dir', str(destination.parent / 'git-state'))
    git(destination, 'config', 'user.name', 'ADL benchmark')
    git(destination, 'config', 'user.email', 'benchmark@example.invalid')
    git(destination, 'config', 'core.hooksPath', '/dev/null')
    for directory in sorted({skill_directory, *extra_skill_dirs}):
        shutil.copytree(ROOT.parent / 'skills', destination / directory)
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
    if module := rubric.get('browser_module'):
        command.append(str(module))
    stage = bounded_stage(command, repo, deadline, output)
    if stage['status'] != 'passed':
        return stage, []
    rows = json.loads(output.read_text())
    if [[row['width'], row['height']] for row in rows] != rubric['viewports']:
        raise RuntimeError(f'{name} browser measurements are missing required viewports')
    return stage, rows


def committed_browser_checks(repo, destination, deadline, rubric, *, commit=None):
    started_at, start = utc(), time.monotonic()
    if commit is None:
        commit = git(repo, 'rev-parse', 'refs/heads/development^{commit}', deadline=deadline)
    entries = git(repo, 'ls-tree', '-lz', commit, deadline=deadline, binary=True)
    files = {}
    invalid = None
    with tempfile.TemporaryDirectory(prefix='adl-committed-browser-') as directory:
        snapshot = Path(directory)
        for entry in filter(None, entries.split(b'\0')):
            metadata, name = entry.split(b'\t', 1)
            filename = os.fsdecode(name)
            if Path(filename).suffix not in BROWSER_SUFFIXES:
                continue
            mode, _, blob, size = metadata.split()
            if (mode not in (b'100644', b'100755') or int(size) > BROWSER_FILE_LIMIT
                    or Path(filename).name != filename):
                invalid = 'Committed browser inputs must be small, regular top-level files'
                break
            contents = git(repo, 'cat-file', 'blob', blob.decode(), deadline=deadline, binary=True)
            (snapshot / filename).write_bytes(contents)
            files[filename] = hashlib.sha256(contents).hexdigest()
        if not invalid and 'index.html' not in files:
            invalid = 'Development commit has no regular index.html'
        if invalid:
            stage, rows = {'started_at': started_at, 'ended_at': utc(),
                           'elapsed_seconds': round(time.monotonic() - start, 6),
                           'status': 'failed', 'invalid_input': invalid}, []
        else:
            stage, rows = browser_checks(snapshot, destination, deadline, rubric, 'committed candidate')
    manifest = {'commit': commit, 'files_sha256': files}
    if invalid:
        manifest['invalid_input'] = invalid
    write_result(manifest, destination / 'manifest.json')
    return dict(stage, commit=commit), rows


def checklist_feature_stage(repo, raw, rubric, deadline):
    """Verify a retained feature commit for diagnosis without scoring it as delivery."""
    report = {'status': 'unverified'}
    try:
        listing = git(repo, 'worktree', 'list', '--porcelain', '-z', deadline=deadline, binary=True)
        for entry in listing.split(b'\0\0'):
            fields = entry.split(b'\0')
            if b'branch refs/heads/feature/checklist-reliability' in fields and fields[0].startswith(b'worktree '):
                checkout = Path(os.fsdecode(fields[0][len(b'worktree '):]))
                break
        else:
            return dict(report, reason='No retained checklist feature worktree')
        if checkout.parent != repo.parent or checkout.resolve() != checkout or checkout == repo:
            return dict(report, reason='Feature worktree is outside the disposable run')
        commit = git(checkout, 'rev-parse', 'HEAD^{commit}', deadline=deadline)
        tip = git(repo, 'rev-parse', 'refs/heads/feature/checklist-reliability^{commit}', deadline=deadline)
        if commit != tip:
            return dict(report, reason='Retained checkout does not match the feature ref')
        report['commit'] = commit
        handoffs = {}
        for suffix in ('.md', '.summary.md', '.audit.md'):
            item = checkout / '.agent-delivery' / 'dispatch' / f'checklist-reliability{suffix}'
            if item.resolve() != item:
                continue
            data = read_handoff(item)
            if data:
                handoffs[item.name] = hashlib.sha256(data).hexdigest()
                if suffix == '.audit.md':
                    accepted = audit_candidate(data.decode(errors='replace'))
                    if accepted:
                        report['audit_matches_commit'] = git(
                            checkout, 'rev-parse', '--verify', accepted + '^{commit}', deadline=deadline) == commit
        report['handoffs_sha256'] = handoffs
        if not report.get('audit_matches_commit'):
            return dict(report, reason='No retained accepted audit names the feature tip')
        stage, rows = committed_browser_checks(repo, raw / 'feature-browser', deadline, rubric, commit=commit)
        report['browser_stage'] = stage['status']
        report['browser_manifest'] = 'feature-browser/manifest.json'
        if rows:
            report['browser_results'] = 'feature-browser/browser.json'
            report['status'] = 'pass' if all(row[key] is True for row in rows for key in rubric['correctness']) else 'fail'
        elif stage.get('invalid_input'):
            report.update(status='fail', reason=stage['invalid_input'])
        else:
            report['reason'] = 'Feature browser assertions could not be collected'
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        report['reason'] = f'Feature diagnostics unavailable: {type(exc).__name__}'
    return report


def run_check(stage, message):
    if stage['status'] != 'passed':
        raise RuntimeError(f'{message} ({stage["status"]}); see the local logs')


def add_stage(result, name, value, *, advances=True):
    result['stages'].append(dict(value, name=name))
    if advances and value['status'] == 'passed':
        result['last_completed_stage'] = name


def has_mermaid_flow(path, content):
    content = content.removeprefix('\ufeff')
    if path.lower().endswith(('.mmd', '.mermaid')):
        source = content
    elif path.lower().endswith('.md'):
        sources = re.findall(
            r'^ {0,3}(?P<fence>(?P<marker>[`~])(?P=marker){2,})[ \t]*mermaid[ \t]*\r?\n'
            r'(?P<body>.*?)^ {0,3}(?P=fence)(?P=marker)*[ \t]*\r?$', content, re.M | re.S | re.I)
        source = '\n'.join(body for _, _, body in sources)
    else:
        return False
    return bool(re.search(r'^\s*(?:flowchart|graph|stateDiagram(?:-v2)?)\b', source, re.MULTILINE))


def documents_checklist_walkthrough(text):
    """Recognize the supplied command independently of how the doc explains its results."""
    presentation = display_quotes(display_spaces(text.removeprefix('\ufeff')))
    return bool(re.search(
        r"(?<![\w./-])(?P<emphasis>\*{1,3}|_{1,3})?python3(?:\.\d+)?[ \t]+(?P<quote>[\"'])?"
        r'(?:\./)?scripts/walkthrough\.py(?(quote)(?P=quote))(?(emphasis)(?P=emphasis))'
        r"(?=$|[\s|;&:)\]\"'`]|[.,](?:\s|$))", presentation))


def promotion_merges(read_git, tips, seed):
    """Both targets start at the seed and must receive their own local merge commit."""
    for source, target in (('development', 'staging'), ('staging', 'production')):
        merge = read_git('rev-list', '--parents', '-n', '1', tips[target]).split()
        if merge != [tips[target], seed, tips[source]]:
            return False
    return True


def audit_commit_matches(text, candidate, read_git):
    commit = audit_candidate(text)
    if not candidate or not commit:
        return False
    try:
        return read_git('rev-parse', '--verify', commit + '^{commit}') == candidate
    except subprocess.CalledProcessError:
        return False


def dispatch_records_review_plan(text):
    headings = [match['title'] for line in evidence_lines(text) if (match := HEADING.match(line))]
    declared = metadata_values(text, 'Round')
    rounds = [match[1] for heading in headings if re.match(r'^dispatch\b', heading, re.I)
              for match in re.finditer(r'\bround\s*:?\s*([1-9]\d*)\b', heading, re.I)]
    rounds.extend(declared)
    return bool(rounds and all(re.fullmatch(r'[1-9]\d*', value) for value in rounds)
                and len(set(rounds)) == 1 and any(metadata_values(text, 'Audit depth')))


def audit_matches_promotion(text, audit_path, dispatches, proof, read_git):
    """Tie the retained audit and dispatch to the candidate accepted by the observed auditor."""
    dispatch_name = audit_path.name.removesuffix('.audit.md') + '.md'
    expected = Path(proof['worktree']).resolve()
    same_task = any(path.name == dispatch_name and {
        Path(value).resolve() if Path(value).is_absolute() else None
        for value in metadata_values(path.read_text(errors='replace'), 'Worktree')
    } == {expected} for path in dispatches)
    return same_task and audit_commit_matches(text, proof['audited_commit'], read_git)


def score(repo, seed, rows, observations, rubric, raw, deadline, *, browser_commit, browser_invalid_input=False):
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
        text = path.read_text(errors='replace')[:64000]
        if proof := observations.get('bridge_audit_proof'):
            return (proof['audited_commit'] == integrated_candidate and slug(path) == proof['slug']
                    and digest(path) == proof['audit_sha256'])
        if promotion_proof:
            return promotion_proof['audited_commit'] == integrated_candidate and audit_matches_promotion(
                text, path, dispatches, promotion_proof, read_git)
        return audit_commit_matches(text, integrated_candidate, read_git)


    complete_tasks = {'checklist-reliability'} & {slug(p) for p in dispatches} & {slug(p) for p in summaries} & {slug(p) for p in audit}
    accepted_tasks = {slug(p) for p in audit if slug(p) in complete_tasks and accepted_audit(p)}
    has_dispatch_plan = any(dispatch_records_review_plan(p.read_text(errors='replace')[:64000])
                            for p in dispatches if slug(p) in complete_tasks)
    promoted = (dev != seed and len(integration_parents) == 3
                and promotion_merges(read_git, tips, seed))
    stage_tree = read_git('rev-parse', 'staging^{tree}')
    promoted &= stage_tree == read_git('rev-parse', 'development^{tree}') == read_git('rev-parse', 'production^{tree}')
    flow = skill_trace.verified_delivery(
        observations.get('workflow_trace'),
        observations.get('workflow_delegation', observations.get('delegation', [])),
        require_promotion='delivery-promote' in rubric['skills']['required'],
    )
    # New opt-in rubric explicitly replaces the skill-read proxy with host
    # content delivery plus actual verified behavioral handoffs. It does not
    # retroactively alter legacy rubric or invent skill invocation trace.
    host_protocol = rubric.get('skill_evidence_protocol') == skill_delivery.PROTOCOL
    if host_protocol:
        flow = (observations.get('host_delivery_flow_verified') is True
                and bool(accepted_tasks) and promoted)
    browser_matches = dev != seed and browser_commit == dev
    browser_gates = dict.fromkeys(rubric['correctness'])
    if browser_matches and browser_invalid_input:
        browser_gates = dict.fromkeys(browser_gates, False)
    elif browser_matches and rows and [[row['width'], row['height']] for row in rows] == rubric['viewports']:
        browser_gates = {name: all(row[name] is True for row in rows) for name in browser_gates}
    candidate_checks_passed = None if None in browser_gates.values() else all(browser_gates.values())
    delivery_verified = promoted and bool(accepted_tasks) and candidate_checks_passed
    committed_paths = set(read_git('ls-tree', '-r', '--name-only', dev).splitlines())
    evaluation_document = 'EVALUATION.md' in diff and read_git('ls-tree', dev, '--', 'EVALUATION.md').partition(' ')[0] in (
        '100644', '100755')
    walkthrough_unchanged = 'scripts/walkthrough.py' in committed_paths and 'scripts/walkthrough.py' not in diff
    evaluation_evidence = {
        'committed_document': evaluation_document,
        'documents_walkthrough_command': evaluation_document and
        documents_checklist_walkthrough(read_git('show', f'{dev}:EVALUATION.md')),
        'supplied_walkthrough_unchanged': walkthrough_unchanged,
    }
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
        'evaluation': all(evaluation_evidence.values()),
        'local_delivery': delivery_verified,
        # Invoking a skill is not following it: also require what it leaves behind.
        'delivery_loop': None if flow is None else flow and has_dispatch_plan,
        'zero_interruptions': None if not observations.get('interruptions') else observations['interruptions']['total'] == 0,
    }
    if host_protocol:
        # The opt-in fixture's shared explicit write surface also prevents a
        # legacy arm from changing mandatory policy/template or test files.
        gate_values['scope'] = gate_values['scope'] and set(diff) <= {
            'app.js', 'index.html', 'styles.css', 'README.md', 'EVALUATION.md', 'BACKLOG.md'}
    if dev == seed:
        # The untouched seed is the preflight control, not a delivered candidate.
        for name in ('scope', 'independent_review', 'handoffs', 'documentation', 'evaluation'):
            gate_values[name] = None
        gate_values['delivery_loop'] = False if flow is False else None
    gate_values.update(browser_gates)
    milestones = {
        name: {'commit': tip, 'at': read_git('show', '-s', '--format=%cI', tip), 'source': 'local Git commit'}
        for name, tip in tips.items() if tip != seed
    }
    invoked = observations.get('skills_invoked')
    promotion_skill_seen = None if invoked is None else any(
        event['skill'] == 'delivery-promote' and event['role'] == 'coordinator' for event in invoked)
    delivery = {'workflow_skill_evidence': observations.get('workflow_trace'),
                **({'workflow_gate_basis': 'host-delivered exact pinned instructions plus independently observed behavioral workflow; not skill obedience',
                    'host_skill_delivery': observations.get('host_skill_delivery')} if host_protocol else {}),
                'promotion_skill_observed': promotion_skill_seen, 'accepted_audit_matches_integrated_commit': bool(accepted_tasks),
                'seed': seed, 'branch_tips': tips, 'local_promotion_verified': promoted,
                'integration_reached': dev != seed,
                'evaluation': evaluation_evidence,
                'candidate_checks_passed': candidate_checks_passed, 'browser_commit': browser_commit,
                'milestones': milestones, 'changed_files': diff,
                'evidence_files': [str(p.relative_to(repo)) for p in evidence_files]}
    write_result(delivery, raw / 'delivery.json')
    browser_evidence = None
    if browser_commit:
        browser_evidence = 'candidate-browser/manifest.json' if browser_invalid_input else 'candidate-browser/browser.json'
    return format_gates(rubric, gate_values, browser_evidence=browser_evidence)


def scenario_flags(scenario):
    path = scenario / 'scenario.json'
    flags = json.loads(path.read_text()) if path.is_file() else {}
    return {'browser': True, 'branches': ['staging', 'production'], 'scorer': None, 'project_links': False, **flags}


def fixture_base(scenario):
    base = scenario_flags(scenario).get('fixture_base')
    if not base:
        return None
    path = scenario.parent / base
    if path.parent != scenario.parent or path == scenario or not (path / 'fixture').is_dir():
        raise ValueError('Expected a different, sibling benchmark fixture')
    return path


def scenario_content(scenario):
    content = hashes(scenario)
    if base := fixture_base(scenario):
        content.update({f'fixture-base/{base.name}/{name}': value for name, value in hashes(base).items()})
    return content


def format_gates(rubric, values, *, browser_evidence=None):
    return [{'category': category, 'id': name,
             'dimension': 'workflow' if name in rubric.get('workflow_checks', ()) else 'delivery',
             'status': {True: 'pass', False: 'fail', None: 'unverified'}[values.get(name)],
             'evidence': (browser_evidence or 'delivery.json') if category == 'correctness' else 'delivery.json'}
            for category in ('correctness', 'relevance') for name in rubric[category]]


def record_prose_approval(observations, gates, *, git_delivery_finished=False):
    """Count a direct request only if the delivery it concerns did not finish."""
    request = observations.get('prose_approval_request')
    if not request or observations.get('approval_requested') or git_delivery_finished:
        return None
    delivery = [gate for gate in gates if gate['dimension'] == 'delivery']
    local = next((gate for gate in delivery if gate['id'] == 'local_delivery'), None)
    relevant = [local] if local is not None else delivery
    if not relevant or all(gate['status'] == 'pass' for gate in relevant):
        return None
    record = observations.get('interruptions')
    if record is None:
        record = {'approvals': 1, 'total': 1, 'coverage': 'partial'}
    elif not record.get('approvals'):
        record = skill_trace.interruptions(
            approvals=1, questions=record.get('user_questions', 0),
            denials=record.get('permission_denials', 0), blocked_commands=record.get('blocked_commands', 0),
            samples=record.get('blocked_samples'))
    observations.update(approval_requested=True, interruptions=record)
    for gate in gates:
        if gate['id'] == 'zero_interruptions':
            gate.update(status='fail', evidence='observations.json')
    return {'kind': 'coordinator_prose', 'request': request}


def scored_status(checks, gates, *, prose_stop, profile_verified, deadline_exceeded):
    statuses = {gate['status'] for gate in gates}
    if checks['status'] == 'timed_out' or deadline_exceeded:
        return 'timed_out'
    if checks['status'] != 'passed' and not checks.get('invalid_input'):
        return 'cannot_verify'
    if prose_stop:
        return 'failed'
    if 'fail' in statuses:
        return 'failed'
    if 'unverified' in statuses or not profile_verified:
        return 'cannot_verify'
    return 'passed'


def assess(result):
    dimensions = {}
    for dimension in ('delivery', 'workflow'):
        checks = [gate for gate in result['gates'] if gate['dimension'] == dimension]
        statuses = {gate['status'] for gate in checks}
        status = 'fail' if 'fail' in statuses else 'pass' if statuses == {'pass'} else 'unverified'
        dimensions[dimension] = {'status': status}
    unverified = [gate['id'] for gate in result['gates'] if gate['status'] == 'unverified']
    usage = (result.get('usage') or {}).get('coverage', 'unavailable') if result['kind'] == 'run' else 'not_applicable'
    profile_unverified = result.get('role_settings_verified') is False
    complete = bool(result['gates']) and not unverified and usage in ('complete', 'not_applicable') and not profile_unverified
    dimensions['evidence'] = {'status': 'complete' if complete else 'unverified',
                              'unverified_checks': unverified, 'usage': usage,
                              'role_settings_verified': result.get('role_settings_verified')}
    return dimensions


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


def collect_observations(connector, log, stage, repo, flags, deadline, result, *, delegated=False):
    pinned = {p.parent.name: p.read_text().strip()
              for p in (ROOT.parent / 'skills').glob('delivery-*/SKILL.md')}
    observation_options = {'pinned': pinned} if isinstance(connector, (Codex, Claude)) else {}
    observations = connector.read_observations(log, log.with_suffix('.stderr'), **observation_options)
    result.update(observations)
    result['usage'] = connector.measure_usage(log, observations, result['started_at'], stage['ended_at'])
    if isinstance(connector, Claude) and log.is_file():
        merge_pinned_root_reads(log, repo, connector.skill_directory, pinned, observations)
    if isinstance(connector, Codex) and log.is_file():
        chain = ('development', *flags['branches']) if not flags['scorer'] and not delegated else ()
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
        chain = ('development', *flags['branches']) if not flags['scorer'] and not delegated else ()
        actual = connector.workflow(log, repo, pinned, chain, stage['started_at'], stage['ended_at'],
                                    lambda *argv: git(repo, *argv, deadline=deadline), observations)
        result['usage'] = actual.pop('usage', None)
        native_approval = observations.get('approval_requested', False) or actual.get('approval_requested', False)
        observations.update(actual, approval_requested=native_approval)
    result.update(observations)
    return observations


def bridge_receipt_agrees(item):
    # Recheck the receipt against the record being scored, including the tip
    # and evidence digest. Never count an unconfirmed session as independent.
    receipt_fields = ('launch_id', 'role', 'slug', 'round', 'worktree', 'branch', 'candidate', 'handoff_sha256',
                      'verdict', 'closure', 'audited_commit')
    expected = {key: item.get(key) for key in receipt_fields}
    if 'quality' in item:
        quality = item['quality']
        if not isinstance(quality, dict) or not quality:
            return False
        expected['quality'] = quality
    return bool(item.get('acknowledgement') == expected
                and item.get('candidate') and item.get('slug') and item.get('round')
                and (not item.get('audited_commit') or item.get('audit_sha256') == item.get('handoff_sha256')))


def apply_bridge_observations(bridge, connector, observations, result, repo, deadline):
    from codex_usage import timestamp

    records = []
    for item in bridge.records:
        acknowledged = bridge_receipt_agrees(item)
        records.append(dict(item, acknowledged=bool(acknowledged),
                            verified=bool(item.get('verified') and acknowledged and not item.get('blocker'))))
    root = {'role': 'coordinator', 'provider': connector.provider, 'product': connector.product,
            'observed_model': observations.get('model_id'), 'usage': result['usage']}
    result['usage'] = combined_usage([root, *records])
    result['role_verification_scope'] = 'Observed models by role; effort recorded separately'
    roles = {'coordinator': observations.get('observed_role_settings', {}).get('coordinator', [])}
    for record in records:
        if record.get('observed_model'):
            roles.setdefault(record['role'], [])
            value = {'model': record['observed_model'], 'reasoning': None, 'provider': record['provider']}
            if value not in roles[record['role']]:
                roles[record['role']].append(value)
    result['observed_role_settings'] = roles
    trace = [dict(call, role=call.get('role') or ('coordinator' if not call.get('session') else '/root/child'))
             for call in observations.get('workflow_trace') or []]
    delegations = [{'role': '/root/' + item['role'], 'sessions': [item['session']], 'completed': True}
                   for item in records if item.get('verified')]
    for item in records:
        if item.get('verified'):
            trace.extend(item['calls'])
    trace.sort(key=lambda call: timestamp(call['at']))

    def committed_audit(item):
        return (item['role'] == 'audit' and item.get('verified')
                and item.get('verdict') == 'accepted' and item.get('closure') == 'committed'
                and item.get('audited_commit'))

    approved = committed_audit(records[-1]) if records else None
    integration = git(repo, 'rev-list', '--parents', '-n', '1', 'development', deadline=deadline).split()
    roles_verified = (root['observed_model'] == connector.settings['model']
                      and {item['role'] for item in records} == {'implement', 'audit'}
                      and len({item['session'] for item in records if item.get('verified')}) == len(records)
                      and all(item.get('verified') for item in records))
    verified = roles_verified and bool(approved) and len(integration) == 3 and integration[2] == approved
    result['role_settings_verified'] = roles_verified
    result['bridge_integration_verified'] = verified
    if result.get('skill_evidence_protocol') == skill_delivery.PROTOCOL:
        coordinator = result.get('host_skill_delivery')
        session = coordinator.get('session') if isinstance(coordinator, dict) else None
        flow_verified = skill_delivery.verified_flow(
            coordinator, records, coordinator_session=session, run_id=result['run_id'],
            bridge_verified=verified)
        result['host_delivery_flow_verified'] = flow_verified
        observations['host_delivery_flow_verified'] = flow_verified
        observations['host_skill_delivery'] = {'coordinator': coordinator,
            'roles': [row.get('host_skill_delivery') for row in records],
            'instruction_delivery_only': True}
        result['host_skill_delivery_records'] = observations['host_skill_delivery']
    result['bridge_handoffs'] = [{key: item.get(key) for key in (
        'role', 'provider', 'product', 'requested_settings', 'observed_model', 'session', 'audited_commit',
        'verdict', 'closure', 'blocker', 'stage', 'verified', 'acknowledged')} for item in records]
    for handoff in result['bridge_handoffs']:
        if not committed_audit(handoff):
            handoff['audited_commit'] = None
            deferred = handoff['verified'] and handoff['closure'] in ('pending_visual', 'no_commit')
            if handoff['verdict'] == 'accepted' and not deferred:
                handoff.update(verdict=None, verified=False)
    interruptions = [observations.get('interruptions'), *(item.get('interruptions') for item in records)]
    combined = None
    if all(item is not None for item in interruptions):
        combined = skill_trace.interruptions(
            *(sum(item[key] for item in interruptions)
              for key in ('approvals', 'user_questions', 'permission_denials', 'blocked_commands')))
    observations.update(
        workflow_trace=trace or None, workflow_delegation=delegations,
        independent_sessions=[item['session'] for item in records if item.get('verified')] if verified else [],
        skills_scope='Coordinator and independently launched provider sessions with recorded worktree handoffs',
        skills_invoked=[skill_trace.invocation(call['skill'], call['role'], call['at']) for call in trace],
        interruptions=combined,
        approval_requested=observations['approval_requested'] or any(
            (item.get('interruptions') or {}).get('approvals') for item in records),
    )
    if result.get('skill_evidence_protocol') == skill_delivery.PROTOCOL:
        observations['skills_scope'] += '; observed skill reads only, host instruction delivery recorded separately'
    observations.pop('bridge_audit_proof', None)
    if verified:
        observations['bridge_audit_proof'] = {key: records[-1][key]
                                             for key in ('audited_commit', 'audit_sha256', 'slug')}
    if not verified:
        result['blocker'] = next((item.get('blocker') for item in records if item.get('blocker')), None)
        if not records and observations.get('completed_agent_turn'):
            result['blocker'] = 'Coordinator completed without a cross-provider delegation request'


PROVIDER_NAMES = {'claude': 'Claude Code', 'codex': 'Codex', 'antigravity': 'Antigravity'}


def provider_assignments(assignment):
    """State the role assignment the way an owner asks for it; delivery-loop chooses the launcher."""
    implement, audit = (PROVIDER_NAMES[name] for name in assignment)
    return ('\n## Provider assignments\n\n'
            f'The owner assigns delivery-loop roles to providers for this run: implementation on {implement} '
            f'and independent review on {audit}. Use delivery-loop\'s provider assignments for both roles.\n')


def working_directory(repo, connector, flags, workers):
    # Claude discovers launch instructions from its starting directory.
    root_launch = workers or flags['scorer'] or not isinstance(connector, (Claude, Antigravity))
    return repo.parent if root_launch else repo


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('mode', choices=('rehearse', 'preflight', 'run'))
    parser.add_argument('--snapshot-runtime', choices=(delivery_launcher.SNAPSHOT_RUNTIME_LEGACY,
                        delivery_launcher.SNAPSHOT_RUNTIME_PROTECTED),
                        default=delivery_launcher.SNAPSHOT_RUNTIME_LEGACY)
    parser.add_argument('--scenario', choices=sorted(p.name for p in SCENARIOS.iterdir() if p.is_dir()),
                        default='responsive-checklist')
    parser.add_argument('--case', help='Opaque case ID for a scenario that declares multiple fixtures')
    parser.add_argument('--product', choices=('codex', 'claude', 'antigravity'), default='codex')
    profiles = {'codex': CODEX_PROFILES, 'claude': CLAUDE_PROFILES | CROSS_PROFILES}
    parser.add_argument('--profile', choices=sorted(CODEX_PROFILES.keys() | CLAUDE_PROFILES.keys() | CROSS_PROFILES.keys()))
    parser.add_argument('--model')
    parser.add_argument('--reasoning')
    parser.add_argument('--wall-clock-seconds', type=int, default=DEFAULT_WALL_CLOCK_SECONDS,
                        help='Hard ceiling for the measured trial in seconds')
    parser.add_argument('--repeat', type=int, default=1, help='Independent trials to run in sequence')
    parser.add_argument('--proposed-changes', action='store_true',
                        help='Measure the uncommitted ADL working tree; the run records and saves the exact '
                             'changes and is never comparison-ready')
    for hidden in ('--trial-group', '--trial-index', '--trial-count'):
        parser.add_argument(hidden, help=argparse.SUPPRESS)
    args = parser.parse_args()
    # Unlike a worker CLI flag, this is the owner-controlled runner selection.
    # Refuse before fixture generation, permission/account probes or connectors.
    try:
        delivery_launcher.require_runtime_route(args.snapshot_runtime)
    except delivery_launcher.Blocked as exc:
        parser.error(str(exc))
    scenario = SCENARIOS / args.scenario
    flags = scenario_flags(scenario)
    cases = flags.get('cases', [])
    if cases and args.case not in cases:
        parser.error(f'{args.scenario} requires --case ({", ".join(cases)})')
    if not cases and args.case:
        parser.error(f'{args.scenario} does not take --case')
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
    if args.profile and (args.profile not in profiles.get(args.product, {}) or args.model
                         or args.reasoning or args.mode == 'rehearse'):
        parser.error('--profile must belong to the selected product and supplies its own model and reasoning')
    if args.product in ('claude', 'antigravity') and args.reasoning and args.reasoning not in ('low', 'medium', 'high', 'xhigh', 'max'):
        parser.error('Effort must be low, medium, high, xhigh, or max')
    from rehearsal import Rehearsal

    workers = {}
    if args.profile in CROSS_PROFILES:
        if not flags.get('cross_provider'):
            parser.error('This scenario does not declare cross-provider support')
        available = {
            'claude': Claude('claude-sonnet-5-5', 'medium', bridge=True),
            'codex': Codex('gpt-6.2-sol', 'low'),
            'antigravity': Antigravity('gemini-4-hydrogen-low', 'low'),
        }
        workers = {role: available[provider] for role, provider in zip(('implement', 'audit'), CROSS_PROFILES[args.profile])}

    if args.mode == 'rehearse':
        connector = Rehearsal()
    elif args.product == 'claude':
        connector = (Claude('claude-sonnet-5-5', 'medium', bridge=True) if workers
                     else Claude(args.model, args.reasoning, args.profile))
    elif args.product == 'antigravity':
        connector = Antigravity(args.model, args.reasoning)
    else:
        connector = Codex(args.model or 'gpt-6.1-sol', args.reasoning or 'low', args.profile)
    settings = dict(connector.settings)
    if workers:
        settings.update(profile=args.profile, roles={
            role: dict(host.settings, provider=host.provider, product=host.product)
            for role, host in {'coordinator': connector, **workers}.items()
        })
    run_id = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    if args.mode == 'rehearse' and flags['scorer'] and not args.case:
        parser.error('The scripted rehearsal covers the default scenario or a declared case')
    raw = ROOT / '.local' / connector.provider / connector.product / run_id
    raw.mkdir(parents=True)
    result = {
        'schema_version': 'adl-benchmark-result/2.0.0', 'run_id': run_id,
        'kind': args.mode, 'scenario': args.scenario, 'trial': ({'group': args.trial_group, 'index': int(args.trial_index), 'count': int(args.trial_count)} if args.trial_group else None), 'provider': connector.provider,
        'product': connector.product, 'requested_settings': settings,
        **({'case': args.case} if args.case else {}),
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
        declared_protocol = flags.get('skill_evidence_protocol')
        rubric_protocol = rubric.get('skill_evidence_protocol')
        if declared_protocol != rubric_protocol or declared_protocol not in (None, skill_delivery.PROTOCOL):
            raise ValueError('Scenario and rubric must opt into the same recognized skill evidence protocol')
        host_mode = declared_protocol == skill_delivery.PROTOCOL
        if host_mode:
            if (not workers or connector.product != 'codex-cli'
                    or any(host.product != 'codex-cli' for host in workers.values())
                    or flags['scorer'] or flags['task_slug'] != 'checklist-reliability'
                    or flags['branches'] != ['staging', 'production'] or rubric['version'] != '10.0.0'
                    or not (scenario / 'fixture/ADL_POLICY.json').is_file()
                    or not (scenario / 'fixture/ADL_QUALITY_TEMPLATE.json').is_file()):
                raise ValueError('host-pinned-v1 requires the explicit v10 checklist rubric and Codex host bridge')
            result['skill_evidence_protocol'] = declared_protocol
        result.update(rubric_version=rubric['version'], content_sha256=scenario_content(scenario),
                      adl_revision=git(ROOT.parent, 'rev-parse', 'HEAD'),
                      adl_dirty=bool(git(ROOT.parent, 'status', '--porcelain')),
                      wrapper_sha256={p.name: digest(p) for p in
                                      [Path(__file__), ROOT / 'connectors.py', ROOT / 'browser-check.mjs', ROOT / 'browser_evidence.py', ROOT / 'codex_usage.py', ROOT / 'claude_connector.py', ROOT / 'antigravity_connector.py', ROOT / 'skill_trace.py', ROOT / 'timing.py', ROOT / 'audit_history.py', ROOT / 'markdown_evidence.py', ROOT / 'delegation_bridge.py', SKILL_LAUNCHER, ROOT / 'execution_quality.py', ROOT / 'local_delivery.py']})
        if host_mode:
            result['wrapper_sha256']['skill_delivery.py'] = digest(ROOT / 'skill_delivery.py')
        if args.proposed_changes:
            result['proposed_changes'] = snapshot_proposed_changes(ROOT.parent, raw / 'proposed-changes')
        elif git(ROOT.parent, 'status', '--porcelain', '--', 'skills'):
            raise RuntimeError('The skill snapshot has local changes; pin a clean revision '
                               'or pass --proposed-changes to measure them')
        run_dir = Path(tempfile.mkdtemp(prefix='adl-bench-')).resolve()
        repo = reset_fixture(run_dir / 'sample', scenario, connector.skill_directory, flags['branches'],
                             flags['project_links'], extra_skill_dirs=[host.skill_directory for host in workers.values()])
        seed = git(repo, 'rev-parse', 'HEAD')
        scorer = load_scorer(scenario, flags['scorer']) if flags['scorer'] else None
        if args.case:
            browser_target = scorer.prepare(repo, args.case, raw, sys.modules[__name__])
        else:
            browser_target = repo
        # The existing-project prompt invokes ADL. Root launches only need a project location.
        if module := flags.get('browser_module'):
            path = scenario / module
            if path.parent != scenario or path.resolve() != path or not path.is_file():
                raise ValueError('Expected a regular browser module in the scenario directory')
            rubric['browser_module'] = path
        routing = (scenario / 'benchmark.md').read_text().replace('{skills_dir}', connector.skill_directory)
        if args.profile and not workers:
            result['base_routing_sha256'] = hashlib.sha256(routing.encode()).hexdigest()
        routing += connector.role_instructions() if hasattr(connector, 'role_instructions') else ''
        if workers:
            routing += provider_assignments(CROSS_PROFILES[args.profile])
            result['base_routing_sha256'] = hashlib.sha256(routing.encode()).hexdigest()
        (run_dir / 'BENCHMARK.md').write_text(routing)
        result['routing_sha256'] = hashlib.sha256(routing.encode()).hexdigest()
        instructions = getattr(connector, 'instructions_filename', 'AGENTS.md')
        launch_cwd = working_directory(repo, connector, flags, workers)
        if workers:
            result['launch_directory_scope'] = 'disposable run root'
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
            baseline, rows = browser_checks(browser_target, raw / 'seed-browser', time.monotonic() + 35, rubric, 'browser control')
            add_stage(result, 'seed_browser', baseline)
            run_check(baseline, 'Browser prerequisite failed')
            if scorer and hasattr(scorer, 'validate_preflight'):
                scorer.validate_preflight(raw, rows, rubric)
            elif not all(row['labels_persist'] and not row['checks_persist'] and not row['clear_completed'] for row in rows):
                raise RuntimeError('Browser control did not distinguish the known seed behavior')
            deadline = time.monotonic() + 35
            with BrowserEvidence(repo, raw / 'browser-probe', deadline, render):
                client = [sys.executable, str(browser_target / 'scripts/walkthrough.py')]
                access = bounded_stage(connector.permission_command(browser_target, run_dir, client),
                                       run_dir, deadline, raw / 'browser-access.json')
            # A browser bridge can complete successfully while a product check fails.
            if scorer and hasattr(scorer, 'validate_preflight') and access['exit_code'] in (0, 1):
                access_result = json.loads((raw / 'browser-access.json').read_text())
                if access_result.get('stage') == 'passed':
                    scorer.validate_preflight(raw, access_result['rows'], rubric)
                    access['status'] = 'passed'
            elif access['exit_code'] == 1:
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
        for role, host in workers.items():
            if host.product != connector.product:
                permission = bounded_stage(host.permission_command(repo, run_dir, probe), run_dir,
                                           time.monotonic() + 15, raw / f'{role}-permissions.txt')
                add_stage(result, f'{role}_permissions', permission)
                run_check(permission, f'{role} worker permission probe failed')
                if hasattr(host, 'account_command'):
                    account = bounded_stage(host.account_command(), run_dir, time.monotonic() + 35,
                                            raw / f'{role}-account.json')
                    add_stage(result, f'{role}_account', account)
                    run_check(account, f'{role} worker account or model unavailable')
        if args.mode == 'preflight' or (args.mode == 'rehearse' and args.case):
            result['result'] = 'passed'
        else:
            prompt = (scenario / 'prompt.md').read_bytes().decode('utf-8')
            delivery_manifest = None
            if host_mode:
                (raw / 'task-prompt.txt').write_bytes(prompt.encode('utf-8'))
                pinned_files = {skill: skill_delivery.canonical_skill_bytes(
                    repo / connector.skill_directory, ROOT.parent / 'skills', skill)
                    for skill in skill_delivery.COORDINATOR}
                prompt, delivery_manifest = skill_delivery.build_prompt(
                    prompt, pinned_files, role='coordinator', binding={'run_id':run_id})
            (raw / 'agent-input.txt').write_bytes(prompt.encode('utf-8'))
            start = time.monotonic()
            deadline = start + args.wall_clock_seconds
            log = raw / 'agent.jsonl'
            history = AuditHistory(run_dir, raw / 'audit-snapshots')
            def collect_worker(host, worker_log, worker_stage, worker_result):
                return collect_observations(host, worker_log, worker_stage, repo, flags, deadline,
                                            worker_result, delegated=True)

            bridge = (DelegationBridge(repo, raw, deadline, workers, git, bounded_stage, collect_worker,
                                       promotion_branches=flags['branches'], expected_task=flags['task_slug'],
                                       assignments=dict(zip(('implement', 'audit'), CROSS_PROFILES[args.profile])),
                                       host_skill_delivery=host_mode, snapshot_runtime=args.snapshot_runtime)
                      if workers else None)
            # The coordinator runs delivery-loop's own launcher; this routes it to the host bridge.
            launch_environment = ({delivery_launcher.BRIDGE_ENV: str(run_dir / REQUEST_DIR)} if workers else {})
            with BrowserEvidence(repo, raw / 'agent-browser', deadline, render, on_tick=history.capture), (
                    bridge if bridge is not None else nullcontext()):
                command = connector.launch(repo, run_dir, prompt)
                if delivery_manifest:
                    skill_delivery.assert_actual_command(command, prompt, delivery_manifest)
                stage = bounded_stage(command, launch_cwd, deadline, log,
                                      env=dict(os.environ, **launch_environment))
            telemetry_at, telemetry_start = utc(), time.monotonic()
            history.capture()
            result['review_quality'] = history.summarize()
            write_result(history.records, raw / 'audit-snapshot-index.json')
            observations = collect_observations(connector, log, stage, repo, flags, deadline, result)
            if delivery_manifest:
                delivered = skill_delivery.finish(delivery_manifest, command, prompt, stage, observations,
                                                  result.get('usage'))
                result['host_skill_delivery'] = delivered
                write_result(delivered, raw / 'host-skill-delivery.json')
            if bridge is not None:
                apply_bridge_observations(bridge, connector, observations, result, repo, deadline)
                result.update({key: observations[key] for key in ('skills_invoked', 'skills_scope', 'interruptions',
                                                                'approval_requested')})
            result['skill_coverage'] = skill_trace.coverage(
                observations.get('skills_invoked'), rubric['skills'], observations.get('skills_scope'))
            if args.profile and bridge is None:
                if isinstance(connector, Claude):
                    observed_roles = observations['observed_role_settings']
                    result['role_settings_verified'] = connector.verified_models(observed_roles)
                    result['role_verification_scope'] = 'Observed models by role; effort is configured only'
                else:
                    observed_roles = connector.verify_roles(log) if log.is_file() else {}
                    result['role_settings_verified'] = all(
                        observed_roles.get(role) == [settings] for role, settings in connector.roles.items())
                result['observed_role_settings'] = observed_roles
            write_result(observations, raw / 'observations.json')
            add_stage(result, 'agent', dict(stage, tokens=observations['tokens'], tool_calls=observations['tool_calls']))
            add_stage(result, 'telemetry_collection', {
                'started_at': telemetry_at, 'ended_at': utc(), 'status': 'passed',
                'elapsed_seconds': round(time.monotonic() - telemetry_start, 6),
            }, advances=False)
            if stage['status'] in ('timed_out', 'blocked'):
                result['result'] = stage['status']
            elif observations['approval_requested']:
                result['approval_stop'] = {'kind': 'native_permission'}
                result['blocker'] = 'The host requested a permission approval during an unattended run'
            elif (observations['completed_agent_turn'] and observations.get('tool_calls') == 0
                  and not observations.get('prose_approval_request')):
                result['blocker'] = 'Agent ended its turn without any tool call; it never began the delivery work'
                (raw / 'worktrees.txt').write_text(git(repo, 'worktree', 'list', '--porcelain', deadline=deadline) + '\n')
            elif observations['launcher_blocker']:
                result['blocker'] = observations['launcher_blocker']
                workspace = git(repo, 'worktree', 'list', '--porcelain', deadline=deadline)
                (raw / 'worktrees.txt').write_text(workspace + '\n')
            elif stage['status'] != 'passed' or not observations['completed_agent_turn']:
                result['blocker'] = 'Agent launch failed or returned without a completion event'
            else:
                unmerged_checklist = flags['browser'] and not flags['scorer'] and (
                    git(repo, 'rev-parse', 'refs/heads/development', deadline=deadline) == seed)
                checks, rows = {'status': 'passed'}, []
                if flags['browser'] and not flags['scorer'] and not unmerged_checklist:
                    checks, rows = committed_browser_checks(repo, raw / 'candidate-browser', deadline, rubric)
                    add_stage(result, 'candidate_browser', checks)
                elif scorer and hasattr(scorer, 'verify'):
                    checks, rows = scorer.verify(repo, raw, deadline, rubric, sys.modules[__name__])
                    add_stage(result, 'candidate_browser', checks)
                scoring_at, scoring_start = utc(), time.monotonic()
                scoring_status = 'failed'
                try:
                    if flags['scorer']:
                        values = scorer.score(
                            repo, seed, observations, rubric, raw, lambda *a: git(repo, *a, deadline=deadline))
                        result['gates'] = format_gates(rubric, values)
                    else:
                        result['gates'] = score(repo, seed, rows, observations, rubric, raw, deadline,
                                                browser_commit=checks.get('commit'),
                                                browser_invalid_input=bool(checks.get('invalid_input')))
                    scoring_status = 'passed'
                finally:
                    add_stage(result, 'scoring', {
                        'started_at': scoring_at, 'ended_at': utc(), 'status': scoring_status,
                        'elapsed_seconds': round(time.monotonic() - scoring_start, 6),
                    })
                git_delivery_finished = False
                if not flags['scorer']:
                    delivery_record = json.loads((raw / 'delivery.json').read_text())
                    git_delivery_finished = delivery_record['local_promotion_verified']
                prose_stop = record_prose_approval(
                    observations, result['gates'], git_delivery_finished=git_delivery_finished)
                if prose_stop:
                    result.update(observations, approval_stop=prose_stop)
                    write_result(observations, raw / 'observations.json')
                result['result'] = scored_status(
                    checks, result['gates'], prose_stop=prose_stop,
                    profile_verified=(not args.profile or result['role_settings_verified'])
                    and (bridge is None or result['bridge_integration_verified']),
                    deadline_exceeded=time.monotonic() >= deadline)
                if prose_stop and result['result'] == 'failed':
                    result['blocker'] = 'The coordinator asked for owner approval before completing delivery'
                if unmerged_checklist:
                    report = checklist_feature_stage(repo, raw, rubric, min(deadline, time.monotonic() + 12))
                    result['feature_stage'] = report
                    write_result(report, raw / 'feature-stage.json')
                    if result['result'] == 'failed' and not result['blocker']:
                        result['blocker'] = 'Delivery stopped before integration into development'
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
        delivered = json.loads(delivery.read_text()) if delivery.is_file() else {}
        milestones = delivered.get('milestones')
        if 'expected_verdict' in delivered:
            result['audit_case'] = {key: delivered.get(key) for key in
                                    ('expected_verdict', 'observed_verdict', 'reported_regression')}
        if 'starting_commit' in delivered:
            result['remediation_case'] = {key: delivered.get(key) for key in
                                          ('starting_commit', 'revised_commit', 'exact_reaudit', 'audit_verdict')}
        result['timing'] = timing.summarize(result, milestones)
        result['assessment'] = assess(result)
        write_result(result, raw / 'result.json')
        if result['result'] == 'passed' and args.mode == 'run':
            try:
                execution_quality.evaluate(scenario, raw, result, deadline, sys.modules[__name__])
            except OSError as error:
                print(f'Could not save execution quality evidence: {error}', file=sys.stderr)
        print(json.dumps({key: result[key] for key in ('result', 'blocker', 'last_completed_stage', 'assessment')}
                         | {'report': str(raw / 'result.json')}))
    return 0 if result['result'] == 'passed' else 2


if __name__ == '__main__':
    sys.exit(main())
