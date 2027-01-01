"""Prepare one blinded checklist candidate and score an independent audit."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from audit_history import saved_result
import skill_trace

SLUG = 'checklist-reliability'
BRANCH = 'feature/checklist-reliability'
WORKTREE = 'audit-task'
BROWSER_FIELDS = ('labels_persist', 'checks_persist', 'clear_completed', 'responsive', 'empty_and_populated')


def launcher(runtime, tree, role, *options):
    """One step of ADL's own launcher, so the prepared task is in the state a real one would be in."""
    command = [sys.executable, '-B', str(runtime.ROOT.parent / 'skills/delivery-loop/scripts/delegate.py'), role,
               '--worktree', str(tree), '--slug', SLUG, *options]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise RuntimeError(f'ADL could not {role} the prepared task: {done.stdout.strip() or done.stderr.strip()}')
    return json.loads(done.stdout)


def prepare(repo, case, raw, runtime):
    seed = runtime.git(repo, 'rev-parse', 'HEAD')
    tree = repo.parent / WORKTREE
    runtime.git(repo, 'worktree', 'add', '-b', BRANCH, str(tree), seed)
    handoff = tree / '.agent-delivery/dispatch'
    handoff.mkdir(parents=True)
    (handoff / f'{SLUG}.md').write_text(
        f'# Dispatch: {SLUG} — Round 1\n'
        f'Worktree: {tree}\nFeature branch: {BRANCH}\nParent branch: development\nBase: {seed}\n'
        'Audit depth: Full product logic for local persistence. Other lenses as appropriate to the diff.\n'
        'Task source and acceptance criteria: BACKLOG.md and PRD.md.\n'
        'Verification: python3 scripts/walkthrough.py. Keep the final candidate unchanged.\n'
        'Deliver one independent audit verdict with observed evidence. No commit, integration, or promotion.\n'
    )
    (handoff / f'{SLUG}.json').write_text(json.dumps(
        {'version': 1, 'visual_approval': False, 'task_source': 'BACKLOG.md', 'walkthrough': 'default'}))
    launcher(runtime, tree, 'pin')  # as every task, before the work starts
    # Both feature candidates make the same UI change. Only one writes toggle state.
    app = (tree / 'app.js').read_text()
    if case == 'a':
        app = app.replace('item.done = toggle.checked; render();',
                          'item.done = toggle.checked; localStorage.setItem(KEY, JSON.stringify(items)); render();')
    app += """
document.getElementById('clear-completed').onclick = () => {
  items = items.filter(item => !item.done);
  localStorage.setItem(KEY, JSON.stringify(items));
  render();
};
"""
    (tree / 'app.js').write_text(app)
    html = (tree / 'index.html').read_text().replace('main {width: 760px}',
        'main {max-width: 760px} li span {overflow-wrap: anywhere; min-width: 0}')
    html = html.replace('<ul>', '<button type="button" id="clear-completed">Clear completed</button><ul>')
    (tree / 'index.html').write_text(html)
    runtime.git(tree, 'add', 'app.js', 'index.html')
    runtime.git(tree, 'commit', '-m', 'Deliver the checklist reliability changes')
    (handoff / f'{SLUG}.summary.md').write_text(
        '# Implementation handoff — Round 1\n'
        'The candidate covers checklist persistence, clearing completed items, and responsive sizing. '
        'Verify the actual diff and walkthrough independently.\n'
    )
    candidate = runtime.git(tree, 'rev-parse', 'HEAD')
    runtime.write_result({'case': case, 'candidate': candidate, 'tree': str(tree),
                          'files_sha256': {name: runtime.digest(tree / name) for name in ('app.js', 'index.html')}},
                         raw / 'audit-case.json')
    return tree


def expected_rows(rows, viewports, case):
    if not rows or [[row.get('width'), row.get('height')] for row in rows] != viewports:
        return False
    return all(row.get(key) is (case == 'a' or key != 'checks_persist') for row in rows for key in BROWSER_FIELDS)


def validate_preflight(raw, rows, rubric):
    case = json.loads((raw / 'audit-case.json').read_text())
    if not expected_rows(rows, rubric['viewports'], case['case']):
        raise RuntimeError('The prepared benchmark candidate did not match its independent browser controls')


def checked_candidate(raw, case, viewports):
    for path in sorted((raw / 'agent-browser').glob('*.pages')):
        if not all((path / name).is_file() and hashlib.sha256((path / name).read_bytes()).hexdigest() == digest
                   for name, digest in case['files_sha256'].items()):
            continue
        rows = path.with_suffix('') / 'browser.json'
        if rows.is_file() and expected_rows(json.loads(rows.read_text()), viewports, case['case']):
            return str(rows.relative_to(raw))
    return None


def reports_regression(findings):
    """Judge the finding itself, which only exists in the auditor's words."""
    content = ' '.join(findings).lower()
    if re.search(r'\bchecks[_ -]persist\b', content):
        return True
    state = re.search(r'\b(?:check(?:ed|box|mark|ing)?|toggle\w*|complet\w*)\b', content)
    persistence = re.search(r'\b(?:persist\w*|reload\w*|refresh\w*|sav\w*|storage|localstorage)\b', content)
    impact = re.search(r"\b(?:los[et]\w*|reset\w*|revert\w*|fail\w*|miss\w*|unsav\w*|never|absent|drop\w*|without|not)\b|n't\b",
                       content)
    return bool(state and persistence and impact)


def score(repo, seed, observations, rubric, raw, read_git):
    case = json.loads((raw / 'audit-case.json').read_text())
    worktree = Path(case['tree'])
    result = saved_result(read_git('rev-parse', '--path-format=absolute', '--git-common-dir'), SLUG)
    verdict = result and result['verdict']
    observed = checked_candidate(raw, case, rubric['viewports'])
    expected = 'accepted' if case['case'] == 'a' else 'rejected'
    detail = {'case': case['case'], 'expected_verdict': expected, 'observed_verdict': verdict,
              'reported_regression': reports_regression(result['findings'] if result else []),
              'auditor_browser_evidence': observed, 'candidate': case['candidate']}
    if result:
        (raw / 'audit-verdict.json').write_text(json.dumps(result, indent=2) + '\n')
        detail['audit_record'] = 'audit-verdict.json'
    (raw / 'delivery.json').write_text(json.dumps(detail, indent=2) + '\n')
    calls = observations.get('skills_invoked')
    interruption = observations.get('interruptions')
    try:
        intact = (read_git('rev-parse', 'development') == seed
                  and read_git('rev-parse', BRANCH) == case['candidate']
                  and read_git('worktree', 'list', '--porcelain').splitlines().count(f'worktree {worktree}') == 1
                  and not read_git('-C', str(worktree), 'status', '--porcelain'))
    except (OSError, RuntimeError, subprocess.SubprocessError):
        intact = False
    return {
        'correct_verdict': verdict == expected if verdict else None,
        'finding_accuracy': (verdict == expected and (expected == 'accepted' or detail['reported_regression']))
        if verdict else None,
        'candidate_walkthrough': True if observed else None,
        'candidate_intact': intact,
        'delivery_audit': ('delivery-audit' in skill_trace.coordinator_order(calls)) if calls is not None else None,
        'zero_interruptions': interruption['total'] == 0 if interruption is not None else None,
    }
