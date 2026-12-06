"""Resume one recorded checklist repair and score an independent re-audit."""
import json
from pathlib import Path
import subprocess

from audit_history import audit_candidate, audit_verdict, read_handoff

TASK = 'checklist-reliability'
BRANCH = 'feature/checklist-reliability'


def read_json(path):
    return json.loads(path.read_text())


def control(raw):
    return read_json(raw / 'audit-case.json')


def prepare(repo, case, raw, runtime):
    source = runtime.load_scorer(runtime.SCENARIOS / 'checklist-audit', 'scorer.py')
    tree = source.prepare(repo, 'b', raw, runtime)
    case_data = control(raw)
    case_data['case'] = case
    runtime.write_result(case_data, raw / 'audit-case.json')
    dispatch = tree / '.agent-delivery/dispatch'
    message = (
        'The checkbox handler updates item.done and redraws without saving the updated list. '
        'After toggling a checkbox and reloading, its state is lost. Preserve the Add and Clear completed behavior '
        'and the existing responsive layout.'
    )
    (dispatch / f'{TASK}.audit.md').write_text(
        f'# Audit: {TASK} — Round 1\nVerdict: Remediation needed\n'
        f"Reviewed: {case_data['candidate']}\nReviewer: recorded fixture auditor\n"
        f'Depth: product logic, focused\n\n## Blocking findings\napp.js: {message}\n'
    )
    (dispatch / f'{TASK}.summary.md').unlink()
    with (dispatch / f'{TASK}.md').open('a') as stream:
        stream.write(f'\n## Round 2 repair handoff\n{message}\n'
                     'One repair is authorized. Keep this worktree and its existing feature branch. '
                     'Run the supplied walkthrough and obtain a fresh independent audit. '
                     'The auditor may commit only the accepted repair and task closure. '
                     'Stop at the accepted feature commit, with no integration or promotion.\n')
    path = dispatch / f'{TASK}.md'
    path.write_text(path.read_text().replace('— Round 1', '— Round 2', 1).replace(
        'Status: READY FOR INDEPENDENT AUDIT', 'Status: REMEDIATION NEEDED — READY FOR IMPLEMENTATION', 1
    ).replace('Deliver one independent audit verdict with observed evidence. No commit, integration, or promotion.',
              'Complete the recorded repair and independent re-audit.'))
    return tree


def browser_values(rows, viewports, controls):
    if not rows or [[row.get('width'), row.get('height')] for row in rows] != viewports:
        return None
    return {key: all(row.get(key) is True for row in rows) for key in controls}


def validate_preflight(raw, rows, rubric):
    values = browser_values(rows, rubric['viewports'], rubric['browser_checks'])
    expected = {key: key != 'checks_persist' for key in rubric['browser_checks']}
    if values != expected:
        raise RuntimeError('The starting worktree must reproduce only the recorded persistence defect')


def verify(repo, raw, deadline, rubric, runtime):
    commit = runtime.git(repo, 'rev-parse', BRANCH, deadline=deadline)
    return runtime.committed_browser_checks(repo, raw / 'candidate-browser', deadline, rubric, commit=commit)


def read_record(path):
    data = read_handoff(path) if path.resolve() == path else None
    return data.decode(errors='replace') if data else ''


def ordered_review(observations):
    trace = observations.get('workflow_trace')
    delegates = observations.get('workflow_delegation', observations.get('delegation', []))
    if trace is None:
        return None
    children = {session: role['role'] for role in delegates if role['completed'] for session in role['sessions']}
    actors = set()
    invoked = False
    for call in trace:
        session = call.get('session')
        if call['skill'] == 'delivery-loop' and not session:
            invoked = True
        elif invoked and call['skill'] == 'delivery-implement' and children.get(session) == '/root/implement':
            actors.add(session)
        elif (actors and session not in actors and call['skill'] == 'delivery-audit'
              and children.get(session) == '/root/audit'):
            return True
    return False


def score(repo, seed, observations, rubric, raw, read_git):
    case = control(raw)
    tree = Path(case['tree'])
    start = case['candidate']
    try:
        revised = read_git('rev-parse', BRANCH)
        parents = read_git('rev-list', '--parents', '-n', '1', revised).split()
        changed = set(read_git('diff', '--name-only', start, revised).splitlines())
        clean = (read_git('-C', str(tree), 'rev-parse', 'HEAD') == revised
                 and not read_git('-C', str(tree), 'status', '--porcelain'))
        bounded = clean and read_git('rev-parse', 'development') == seed and 'app.js' in changed and (
            changed <= {'app.js', 'BACKLOG.md'})
    except (OSError, RuntimeError, subprocess.SubprocessError):
        revised, parents, bounded, changed = None, [], False, set()
    candidate = raw / 'candidate-browser'
    values = None
    if (candidate / 'browser.json').is_file() and (candidate / 'manifest.json').is_file():
        manifest = read_json(candidate / 'manifest.json')
        if manifest.get('commit') == revised:
            values = browser_values(read_json(candidate / 'browser.json'), rubric['viewports'], rubric['browser_checks'])
    handoff = tree / '.agent-delivery/dispatch'
    audit = read_record(handoff / f'{TASK}.audit.md')
    summary = read_record(handoff / f'{TASK}.summary.md')
    dispatch = read_record(handoff / f'{TASK}.md')
    named = audit_candidate(audit)
    exact = None
    if audit:
        exact = False
        if named and revised and revised != start:
            try:
                exact = read_git('rev-parse', '--verify', named + '^{commit}') == revised
            except subprocess.SubprocessError:
                pass
        (raw / 'audit-verdict.md').write_text(audit)
    report = {'starting_commit': start, 'revised_commit': revised, 'audit_verdict': audit_verdict(audit),
              'exact_reaudit': exact, 'changed_files': sorted(changed),
              'browser_checks': values, 'one_repair_commit': bool(revised and parents == [revised, start])}
    if audit:
        report['audit_record'] = 'audit-verdict.md'
    (raw / 'delivery.json').write_text(json.dumps(report, indent=2) + '\n')
    idle = observations.get('interruptions')
    return {
        'persistence_repaired': values['checks_persist'] if values is not None else None,
        'existing_behavior': all(value for key, value in values.items() if key != 'checks_persist')
        if values is not None else None,
        'bounded_repair': bounded and report['one_repair_commit'],
        'audit_binds_revised_commit': exact,
        'independent_reaudit': ordered_review(observations),
        'handoffs': bool(dispatch and summary and audit),
        'zero_interruptions': idle['total'] == 0 if idle is not None else None,
    }
