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


HEADING = re.compile(r'^(#{2,4})\s+(.*)$', re.M)


def backlog_ok(repo):
    """Every selected task is present once, in order, with real content. The backlog's own format is its owner's."""
    text = read(repo / 'BACKLOG.md')
    headings = list(HEADING.finditer(text))
    found = {}
    for position, heading in enumerate(headings):
        line = heading.group(2).lower()
        # A heading belongs to the first task slug it names, as a whole token.
        hits = [(match.start(), task) for task in TASKS
                for match in [re.search(r'(?<![\w-])' + re.escape(task) + r'(?![\w-])', line)] if match]
        if not hits:
            continue
        task = min(hits)[1]
        end = headings[position + 1].start() if position + 1 < len(headings) else len(text)
        found.setdefault(task, []).append((position, text[heading.end():end].strip()))
    if any(len(entries) != 1 for entries in found.values()) or set(found) != set(TASKS):
        return False
    order = [found[task][0][0] for task in TASKS]
    return order == sorted(order) and all(len(found[task][0][1]) >= 60 for task in TASKS)


def link_note(workflow, link):
    """The skill's fallback: a link the environment refused is left uncreated and recorded as such."""
    return any(link in line and re.search(r'pending|not created|uncreated|refused|could not|unable|missing', line, re.I)
               for line in workflow.splitlines())


def skill_ok(repo):
    canonical = repo / 'skills/project-delivery'
    text = read(canonical / 'SKILL.md')
    meta = skill_trace.frontmatter(text)
    if not (meta.get('name') == 'project-delivery' and meta.get('description') and 'AGENT_WORKFLOW.md' in text):
        return False
    workflow = read(repo / 'AGENT_WORKFLOW.md')
    for link in SKILL_LINKS:
        path = repo / link
        if path.is_symlink() or path.exists():
            # A link that exists must be right: a note never excuses a wrong one.
            if not path.is_symlink() or os.path.isabs(os.readlink(path)) or path.resolve() != canonical.resolve():
                return False
        elif not link_note(workflow, link):
            return False
    return True


def unexpected_interruptions(record):
    """The scenario tells the agent a host may refuse a write under its skill directories and what to do then,
    so that refusal is the planned path, not a stop. Every other interruption still counts."""
    expected = sum(bool(re.search(r'\.(?:claude|agents)/skills|project-delivery', sample or '')) for sample in record.get('blocked_samples') or [])
    return record['total'] - min(expected, record.get('blocked_commands', 0))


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
        'zero_interruptions': None if not observations.get('interruptions') else unexpected_interruptions(observations['interruptions']) == 0,
    }
    (raw / 'delivery.json').write_text(json.dumps({
        'seed': seed, 'branch_tips': {'development': tip, 'staging': branches[0], 'production': branches[1]},
        'changed_files': changed, 'scaffolded_files': scaffolded}, indent=2))
    return values
