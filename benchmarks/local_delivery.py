"""Shared scoring for browser tasks delivered to an audited local integration."""
import hashlib
import json
from pathlib import Path
import subprocess

from audit_history import AUDIT_COMMIT_FIELDS, audit_candidate, audit_verdict, read_handoff
from codex_usage import timestamp
from markdown_evidence import metadata_values
from skill_trace import completed_child_roles, independent_review, verified_delivery

def results(rows, viewports, keys):
    if [[row.get('width'), row.get('height')] for row in rows] != viewports:
        return dict.fromkeys(keys)
    return {key: all(row.get(key) for row in rows) if all(type(row.get(key)) is bool for row in rows)
            else None for key in keys}


def verify(repo, raw, deadline, rubric, runtime):
    return runtime.committed_browser_checks(repo, raw / 'candidate-browser', deadline, rubric)


def verified_dispatches(repo, raw, seed, observations, retained_digest, *, slug):
    """Join the native handoff to a pre-launch snapshot of the retained task dispatch."""
    handoffs = observations.get('workflow_dispatch_handoffs') or []
    raw = raw.resolve()
    index = raw / 'audit-snapshot-index.json'
    if not (handoffs and retained_digest and index.is_file()):
        return []
    snapshots = json.loads(index.read_text())
    trace = observations.get('workflow_trace') or []
    accepted = []
    for handoff in handoffs:
        path = Path(handoff['path'])
        if not path.is_relative_to(repo.parent):
            continue
        relative = path.relative_to(repo.parent)
        if (len(relative.parts) != 4 or relative.parts[1:] != ('.agent-delivery', 'dispatch', slug + '.md')
                or relative.parts[0] in (repo.name, '..')):
            continue
        task_tree = repo.parent / relative.parts[0]
        sent, launched = (timestamp(handoff[key]) for key in ('handoff_at', 'launched_at'))
        if not any(call.get('session') == handoff['dispatcher_session'] and call['skill'] == 'delivery-backlog'
                   and call.get('completed_at') and timestamp(call['at']) <= sent
                   and timestamp(call['completed_at']) <= launched for call in trace):
            continue
        if not any(call.get('session') == handoff['implementer_session'] and call['skill'] == 'delivery-implement'
                   and call.get('task_worktree') == str(task_tree) and timestamp(call['at']) >= launched
                   for call in trace):
            continue
        for snap in snapshots:
            if (snap['path'] != str(relative) or snap['sha256'] != retained_digest
                    or timestamp(snap['observed_at']) > launched):
                continue
            snapshot = raw / snap['snapshot']
            if (snapshot.parent != raw / 'audit-snapshots' or snapshot.resolve() != snapshot
                    or not (data := read_handoff(snapshot)) or hashlib.sha256(data).hexdigest() != retained_digest):
                continue
            dispatch = data.decode(errors='replace')
            bases = metadata_values(dispatch, 'Base', 'Base commit')
            worktrees = metadata_values(dispatch, 'Worktree')
            if (len(bases) == 1 and len(bases[0]) >= 7 and seed.startswith(bases[0])
                    and worktrees == [str(task_tree)]):
                accepted.append(dict(handoff, dispatch_sha256=retained_digest))
                break
    return accepted


def audit_commit_evidence(text, name, observations, tip, feature, read_git):
    """Use the retained verdict and bind its commit to the native auditor or file."""
    if not feature or audit_verdict(text) != 'accepted':
        return None

    def resolve(candidate):
        try:
            return read_git('rev-parse', '--verify', candidate + '^{commit}')
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return None

    recorded = audit_candidate(text)
    if recorded and resolve(recorded) != feature:
        return None
    if not recorded and metadata_values(text, *AUDIT_COMMIT_FIELDS):
        return None  # An invalid or conflicting file declaration cannot be overridden.

    if bridge := observations.get('bridge_audit_proof'):
        if (name != bridge['slug'] + '.audit.md' or bridge['audited_commit'] != feature
                or bridge['audit_sha256'] != hashlib.sha256(text.encode()).hexdigest()):
            return None
        return {'source': 'audit_file' if recorded else 'verified_bridge', 'commit': feature}
    if recorded:
        return {'source': 'audit_file', 'commit': feature}

    trace = observations.get('workflow_trace') or []
    roles = completed_child_roles(observations.get('workflow_delegation', observations.get('delegation', [])))
    integrated_at = None
    matches = []
    for handoff in observations.get('workflow_audit_handoffs') or []:
        path = Path(handoff['path'])
        session = handoff['audit_session']
        if path.name != name or roles.get(session) != '/root/audit':
            continue
        if not any(call['skill'] == 'delivery-audit' and call.get('session') == session
                   and call.get('task_worktree') == str(path.parents[2]) for call in trace):
            continue
        if integrated_at is None:
            integrated_at = timestamp(read_git('show', '-s', '--format=%cI', tip))
        if timestamp(handoff['at']) <= integrated_at:
            matches.append(handoff)
    if matches and all(resolve(handoff['commit']) == feature for handoff in matches):
        return dict(matches[-1], source='auditor_session', commit=feature)
    return None


def score(repo, seed, observations, rubric, raw, read_git, *, slug):
    tip = read_git('rev-parse', 'refs/heads/development')
    parents = read_git('rev-list', '--parents', '-n', '1', tip).split()
    feature = parents[2] if len(parents) == 3 and parents[1] == seed else None
    manifest = raw / 'candidate-browser/manifest.json'
    browser = manifest.with_name('browser.json')
    identity = json.loads(manifest.read_text()) if manifest.is_file() else {}
    values = dict.fromkeys(rubric['correctness'])
    if identity.get('commit') == tip:
        if identity.get('invalid_input'):
            values = dict.fromkeys(values, False)
        elif browser.is_file():
            values = results(json.loads(browser.read_text()), rubric['viewports'], values)

    root_dirs = (repo / '.agent-delivery/evidence', repo / '.agent-delivery/dispatch')
    audit_proof = None
    retained_digest = None
    for root in root_dirs:
        for audit in root.rglob(f'{slug}.audit.md'):
            dispatch = audit.with_name(f'{slug}.md')
            summary = audit.with_name(f'{slug}.summary.md')
            if audit.resolve() != audit or not (data := read_handoff(audit)):
                continue
            text = data.decode(errors='replace')
            proof = audit_commit_evidence(text, audit.name, observations, tip, feature, read_git)
            if not proof:
                continue
            audit_proof = proof
            (raw / 'audit-verdict.md').write_text(text)
            if (dispatch.resolve() == dispatch and summary.resolve() == summary
                    and read_handoff(summary) and (dispatch_data := read_handoff(dispatch))):
                retained_digest = hashlib.sha256(dispatch_data).hexdigest()
                break
        if retained_digest:
            break
    changed = set(read_git('diff', '--name-only', seed, tip).splitlines())
    bounded_change = ('README.md' in changed and 'scripts/walkthrough.py' not in changed
                      and 'PRD.md' not in changed and not any(
                          path.startswith(('.agents/skills/delivery-', '.claude/skills/delivery-'))
                          for path in changed))
    integrated = (bool(feature) and read_git('rev-parse', f'{feature}^{{tree}}') ==
                  read_git('rev-parse', f'{tip}^{{tree}}') and bounded_change)
    trace = observations.get('workflow_trace')
    delegates = observations.get('workflow_delegation', observations.get('delegation', []))
    dispatches = verified_dispatches(repo, raw, seed, observations, retained_digest, slug=slug)
    flow = verified_delivery(trace, delegates, require_promotion=False, accepted_dispatches=dispatches)
    review = independent_review(trace, delegates)
    interruptions = observations.get('interruptions')
    values.update(
        local_delivery=integrated,
        independent_review=None if review is None else review and bool(audit_proof),
        delivery_loop=flow,
        zero_interruptions=None if interruptions is None else interruptions['total'] == 0,
    )
    (raw / 'delivery.json').write_text(json.dumps({
        'seed': seed, 'branch_tips': {'development': tip}, 'feature_commit': feature,
        'browser_commit': identity.get('commit'), 'accepted_audit_matches_integrated_commit': bool(audit_proof),
        'audit_commit_evidence': audit_proof,
        'audit_handoff_issues': ['The retained audit file omits the accepted commit SHA.']
        if audit_proof and audit_proof['source'] in ('auditor_session', 'verified_bridge') else [],
        'changed_files': sorted(changed), 'verified_delegated_dispatches': dispatches, 'checks': values,
    }, indent=2) + '\n')
    return values


def measure_quality(raw, config, viewports):
    directory = raw / 'candidate-browser'
    manifest = json.loads((directory / 'manifest.json').read_text())
    delivery = json.loads((raw / 'delivery.json').read_text())
    if manifest['commit'] != delivery['branch_tips']['development']:
        raise ValueError('Quality evidence does not match the integrated commit')
    rows = json.loads((directory / 'browser.json').read_text())
    if [[row.get('width'), row.get('height')] for row in rows] != viewports:
        raise ValueError('Quality evidence lacks the required viewports')
    checks = {}
    for key in config['checks']:
        values = [row.get(key) for row in rows]
        checks[key] = ('unverified' if any(type(value) is not bool for value in values)
                       else 'pass' if all(values) else 'fail')
    return {'commit': manifest['commit'], 'checks': checks}
