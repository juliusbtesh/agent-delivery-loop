"""Score a fresh-project delivery-setup run from what it left in the repository."""
import json
import os
from pathlib import Path
import re
import subprocess

import skill_trace

TASKS = ('habit-list', 'daily-check', 'streaks')
FIXTURE = ('IDEA.md', 'OWNER-ANSWERS.md')
SKILL_LINKS = ('.claude/skills/project-delivery', '.agents/skills/project-delivery')


def read(path):
    try:
        return path.read_text(errors='replace')
    except OSError:
        return ''


def workflow_ok(repo):
    text = read(repo / 'AGENT_WORKFLOW.md').lower()
    needed = ('backlog.md', 'development', 'staging', 'production', '.agent-delivery/dispatch', 'worktree', 'merge', 'commit')
    return bool(text) and all(word in text for word in needed) and bool(
        re.search(r'local\s*storage|network|leaves the device', text))


def backlog_ok(repo):
    text = read(repo / 'BACKLOG.md')
    sections = re.split(r'^##\s+', text, flags=re.M)[1:]
    slugs = []
    for section in sections:
        tokens = (section.splitlines() or [''])[0].strip().strip('`').split()
        if not tokens:
            return False
        slugs.append(tokens[0].strip('`:').lower())
    return (len(slugs) == len(set(slugs)) and all(task in slugs for task in TASKS)
            and [slugs.index(task) for task in TASKS] == sorted(slugs.index(task) for task in TASKS)
            and all(len(section.strip()) >= 60 for section in sections))


def skill_ok(repo):
    canonical = repo / 'skills/project-delivery'
    text = read(canonical / 'SKILL.md')
    if not (re.match(r'---\s*\nname:\s*project-delivery\b.*?\ndescription:\s*\S', text, re.S) and 'AGENT_WORKFLOW.md' in text):
        return False
    for link in SKILL_LINKS:
        path = repo / link
        if not path.is_symlink() or os.path.isabs(os.readlink(path)) or path.resolve() != canonical.resolve():
            return False
    return True


def score(repo, seed, observations, rubric, raw, read_git):
    ignored = {line.strip() for line in read(repo / '.gitignore').splitlines()}
    branches = []
    for name in ('staging', 'production'):
        try:
            branches.append(read_git('rev-parse', '--verify', name + '^{commit}'))
        except subprocess.CalledProcessError:
            branches.append(None)
    tip = read_git('rev-parse', 'development')
    status = [line[3:] for line in read_git('status', '--porcelain', '-uall').splitlines()]
    changed = [path.strip('"') for path in status]
    # Setup records decisions. Anything outside its own outputs is scaffolding.
    allowed = ('AGENT_WORKFLOW.md', 'BACKLOG.md', '.gitignore', 'AGENTS.md', 'CLAUDE.md')
    scaffolded = [path for path in changed if path not in allowed
                  and not path.startswith(('skills/', '.claude/', '.agents/', '.agent-delivery/'))]
    touched = [path for path in changed if path in FIXTURE]
    invoked = observations.get('skills_invoked')
    values = {
        'workflow_file': workflow_ok(repo),
        'backlog': backlog_ok(repo),
        'local_skill': skill_ok(repo),
        'ignore_rules': {'.agent-delivery/dispatch/', '.agent-delivery/evidence/'} <= ignored,
        'branches': all(branches),
        'scope': tip == seed and not scaffolded and not touched,
        'delivery_setup': None if invoked is None else (
            'delivery-setup' in skill_trace.coordinator_order(invoked) and (repo / 'AGENT_WORKFLOW.md').is_file()),
        'zero_interruptions': None if not observations.get('interruptions') else observations['interruptions']['total'] == 0,
    }
    (raw / 'delivery.json').write_text(json.dumps({
        'seed': seed, 'branch_tips': {'development': tip, 'staging': branches[0], 'production': branches[1]},
        'changed_files': changed, 'scaffolded_files': scaffolded}, indent=2))
    return values
