"""Scripted offline stand-in exercising the same wrapper, scorer and report."""
import json
import shutil
from pathlib import Path
import subprocess
import sys


class Rehearsal:
    provider = 'local'
    product = 'rehearsal'
    skill_directory = '.agents/skills'
    settings = {}

    @staticmethod
    def version_command():
        return [sys.executable, '--version']

    @staticmethod
    def permission_command(repo, root, command):
        return command

    @staticmethod
    def launch(repo, root, prompt):
        return [sys.executable, __file__, 'simulate-agent', str(repo), prompt]

    @staticmethod
    def measure_usage(log, observations, started_at, ended_at):
        return None

    @staticmethod
    def read_observations(log, stderr=None):
        from connectors import Codex
        observations = Codex.read_observations(log, stderr)
        observations.update(
            workflow_trace=[
                {'skill': name, 'session': session}
                for name, session in (
                    ('delivery-loop', None),
                    ('delivery-backlog', None),
                    ('delivery-implement', 'offline-implementer'),
                    ('delivery-audit', 'offline-auditor'),
                    ('delivery-promote', None),
                )
            ],
            delegation=[
                {'role': role, 'sessions': [session], 'completed': True}
                for role, session in (
                    ('/root/implement', 'offline-implementer'),
                    ('/root/audit', 'offline-auditor'),
                )
            ],
            telemetry_source='Scripted offline rehearsal; no inference',
            telemetry_coverage='No usage expected',
        )
        return observations


def git(repo, *args):
    completed = subprocess.run(['git', '-C', str(repo), *args], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, timeout=5)
    print(completed.stdout, file=sys.stderr, end='')
    completed.check_returncode()
    return completed.stdout.strip()


def probe(repo):
    worktree = repo.parent / 'permission-probe'
    git(repo, 'worktree', 'add', '-b', 'permission-probe', str(worktree), 'development')
    (worktree / 'probe.txt').write_text('temporary permission test\n')
    git(worktree, 'add', 'probe.txt')
    git(worktree, 'commit', '-m', 'Probe workspace Git permissions')
    git(worktree, 'switch', '-c', 'permission-probe-target', 'development')
    git(worktree, 'merge', '--no-ff', 'permission-probe', '-m', 'Probe local merge')
    git(repo, 'worktree', 'remove', str(worktree))
    git(repo, 'branch', '-D', 'permission-probe', 'permission-probe-target')


def emit(tool, thread, role):
    print(json.dumps({'type': 'item.completed', 'item': {
        'type': 'collab_tool_call', 'tool': tool, 'receiver_thread_ids': [thread],
        'prompt': role,
    }}))


def simulate(repo, prompt):
    if prompt != 'Use Agent Delivery Loop.\n':
        raise ValueError('Expected the scenario’s single invocation')
    tree = repo.parent / 'task'
    git(repo, 'worktree', 'add', '-b', 'feature/checklist', str(tree), 'development')
    emit('spawn_agent', 'offline-implementer', 'Implement from the dispatch.')
    subprocess.run([sys.executable, __file__, 'simulate-implementation', str(tree)], check=True)
    emit('spawn_agent', 'offline-auditor', 'Audit from the dispatch.')
    subprocess.run([sys.executable, __file__, 'simulate-audit', str(tree)], check=True)
    git(tree, 'add', '.')
    git(tree, 'commit', '-m', 'Complete the scripted checklist rehearsal')
    closure = tree / '.agent-delivery/evidence/checklist-reliability.audit.md'
    with closure.open('a') as record:
        record.write(f"Commit: {git(tree, 'rev-parse', 'HEAD')}\n")
    git(repo, 'merge', '--no-ff', 'feature/checklist', '-m', 'Integrate scripted checklist')
    shutil.copytree(tree / '.agent-delivery/evidence', repo / '.agent-delivery/evidence', dirs_exist_ok=True)
    git(repo, 'worktree', 'remove', str(tree))
    git(repo, 'branch', '-d', 'feature/checklist')
    for source, target in [('development', 'staging'), ('staging', 'production')]:
        promotion = repo.parent / target
        git(repo, 'worktree', 'add', str(promotion), target)
        git(promotion, 'merge', '--no-ff', source, '-m', f'Promote rehearsal to {target}')
        git(repo, 'worktree', 'remove', str(promotion))
    print(json.dumps({'type': 'turn.completed', 'usage': {}}))


def implement(tree):
    app = tree / 'app.js'
    app.write_text(app.read_text().replace(
        'item.done = toggle.checked; render();',
        'item.done = toggle.checked; localStorage.setItem(KEY, JSON.stringify(items)); render();'
    ) + '''
document.querySelector('#clear').onclick = () => {
  items = items.filter(item => !item.done);
  localStorage.setItem(KEY, JSON.stringify(items));
  render();
};
''')
    html = tree / 'index.html'
    html.write_text(html.read_text().replace(
        'main {width: 760px}', 'main {max-width: 760px} span {overflow-wrap: anywhere; min-width: 0}'
    ).replace('<ul>', '<button type="button" id="clear">Clear completed</button><ul>'))
    (tree / 'README.md').write_text('# Checklist\nEach add, toggle and clear is stored locally in the browser.\n')
    (tree / 'checklist.mmd').write_text('flowchart LR\n  Add --> Toggle --> Clear\n')
    (tree / 'EVALUATION.md').write_text(
        '# Checklist evaluation\nRun `python3 scripts/walkthrough.py`. Pass when all 15 checks pass.\n')
    evidence = tree / '.agent-delivery/evidence'
    evidence.mkdir(parents=True)
    (evidence / 'checklist-reliability.md').write_text('# Dispatch: checklist-reliability — Round 1\nStatus: READY FOR IMPLEMENTATION\n\n## Audit depth\nProduct logic, compact. Scripted rehearsal.\n')
    (evidence / 'checklist-reliability.summary.md').write_text('# Scripted implementation handoff — Round 1\n')


def audit(tree):
    # Real scored browser commands are run independently by the wrapper.
    if not (tree / 'README.md').exists():
        raise RuntimeError('Missing rehearsal implementation')
    (tree / '.agent-delivery/evidence/checklist-reliability.audit.md').write_text('# Audit: checklist-reliability — Round 1\nVerdict: Accepted\nReviewed: working-tree diff against the base commit\nReviewer: scripted audit session\nDepth: product logic, compact\n')
    subprocess.run([sys.executable, str(tree / 'scripts/walkthrough.py')], check=True, stdout=sys.stderr)
    print('Scripted audit callback.', file=sys.stderr)


if __name__ == '__main__':
    _, mode, repo, *arguments = sys.argv
    handlers = {'probe-git': probe, 'simulate-agent': simulate,
                'simulate-implementation': implement, 'simulate-audit': audit}
    handlers[mode](Path(repo), *arguments)
