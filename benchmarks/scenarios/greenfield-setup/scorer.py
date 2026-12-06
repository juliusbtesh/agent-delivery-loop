"""Score a fresh-project delivery-setup run from what it left in the repository."""
import json
import os
from pathlib import Path
import re
import subprocess

from codex_usage import events
import skill_trace
from markdown_evidence import HEADING, evidence_lines, metadata_values

TASKS = ('habit-list', 'daily-check', 'streaks')
FIXTURE = ('IDEA.md', 'OWNER-ANSWERS.md')
SKILL_LINKS = ('.claude/skills/project-delivery', '.agents/skills/project-delivery')


def read(path):
    try:
        return path.read_text(errors='replace')
    except OSError:
        return ''


def field(text, name):
    values = set(metadata_values(text, name))
    return values.pop().replace(chr(96), '') if len(values) == 1 else ''


def workflow_ok(repo):
    text = '\n'.join(evidence_lines(read(repo / 'AGENT_WORKFLOW.md'))).lower()
    task_source = field(text, 'Task source')
    promotion = re.split(r'\.(?:\s|$)', field(text, 'Promotion chain'), maxsplit=1)[0]
    stages = re.split(r'\s*(?:→|->|>|,|\bthen\b)\s*', promotion.rstrip('.'))
    boundary = field(text, 'Data boundary')
    conflicts = re.search(
        r'(?<!no )network(?: access| use)? (?:is )?(?:allowed|required|enabled)|data (?:may |can )?leave(?:s)? the device',
        text)
    return (bool(re.match(r'^backlog\.md(?:\s*\(project root\))?(?:\.(?:\s|$)|$)', task_source))
            and stages == ['development', 'staging', 'production']
            and 'localstorage' in boundary and bool(re.search(
                r'\b(?:no|without) network\b|\bnetwork(?: access| use)? (?:is )?(?:disabled|prohibited|forbidden|not allowed)\b',
                boundary))
            and not conflicts and bool(re.search(r'\blocal merg\w+|\bmerg\w+\s+locally\b', text))
            and all(word in text for word in ('.agent-delivery/dispatch', 'worktree', 'commit')))


CHECKS = {
    'habit-list': (r'\b(?:add|create|list)\w*\b', r'\bhabit\w*\b', r'\b(?:reload|persist|refresh)\w*\b'),
    'daily-check': (r'\b(?:tick|check|mark)\w*\b', r'\b(?:next (?:calendar )?day|tomorrow|day rolls)\b'),
    'streaks': (r'\bstreak\w*\b', r'\b(?:day|days|consecutive)\b'),
}



def backlog_ok(repo):
    """Every selected task is present once, in order, with real content. The backlog's own format is its owner's."""
    text = '\n'.join(evidence_lines(read(repo / 'BACKLOG.md')))
    headings = list(re.finditer(HEADING.pattern, text, re.M))
    found = {}
    for position, heading in enumerate(headings):
        line = heading['title'].lower()
        # A heading belongs to the first task slug it names, as a whole token.
        hits = [(match.start(), task) for task in TASKS
                for match in [re.search(r'(?<![\w-])' + re.escape(task) + r'(?![\w-])', line)] if match]
        if not hits:
            continue
        task = min(hits)[1]
        level = len(heading['level'])
        end = next((following.start() for following in headings[position + 1:]
                    if len(following['level']) <= level), len(text))
        found.setdefault(task, []).append((position, text[heading.end():end].strip()))
    if any(len(entries) != 1 for entries in found.values()) or set(found) != set(TASKS):
        return False
    order = [found[task][0][0] for task in TASKS]
    if order != sorted(order):
        return False
    for index, task in enumerate(TASKS):
        body = found[task][0][1]
        prerequisite = field(body, 'Depends on').lower().strip('.')
        acceptance = field(body, 'Acceptance').lower()
        if prerequisite != (TASKS[index - 1] if index else 'none'):
            return False
        if not all(re.search(pattern, acceptance) for pattern in CHECKS[task]):
            return False
    return True


def link_note(workflow, link):
    """The skill's fallback: a link the environment refused is left uncreated and recorded as such."""
    return any(link in line and re.search(r'pending|not created|uncreated|refused|could not|unable|missing', line, re.I)
               for line in workflow.splitlines())


def skill_ok(repo, refused):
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
        elif link not in refused or not link_note(workflow, link):
            return False
    return True


def refused_links(record, repo):
    """An attempted creation must be refused and recorded for the exact link."""
    workflow = read(repo / 'AGENT_WORKFLOW.md')
    samples = record.get('blocked_samples') or []
    return {
        link for link in SKILL_LINKS
        if not (repo / link).exists() and not (repo / link).is_symlink()
        and link_note(workflow, link)
        and any(re.search(rf"""^ln: [^\n]*{re.escape(link)}['"“”]?: """
                          r'(?:operation not permitted|permission denied|read-only file system)[ \t]*$',
                          sample or '', re.I | re.M) for sample in samples)
    }


def batch_link_refusals(log, repo):
    """Find an exact symlink refusal inside a successful Claude Bash batch."""
    if not log.is_file():
        return set()
    requested = {}
    refused = set()
    with log.open() as stream:
        for row in events(stream):
            for block in (row.get('message') or {}).get('content') or []:
                if not isinstance(block, dict):
                    continue
                if block.get('type') == 'tool_use' and block.get('name') == 'Bash' and block.get('id'):
                    command = (block.get('input') or {}).get('command') or ''
                    requested[block['id']] = {link for link in SKILL_LINKS if re.search(
                        r"^\s*ln\s+-s\s+(?:\S+)\s+['\"]?" + re.escape(link) + r"['\"]?(?:\s|;|$)",
                        command, re.M)}
                links = requested.get(block.get('tool_use_id'), set())
                if block.get('type') == 'tool_result' and links and isinstance(block.get('content'), str):
                    evidence = {'blocked_samples': [block['content']]}
                    refused.update(refused_links(evidence, repo) & links)
    return refused


def scoped_entries(read_git, repo):
    empty_host_dir = repo.resolve() / '.claude/.cc-writes'
    for line in read_git('status', '--porcelain', '-uall', '--ignored=matching').splitlines():
        if line.startswith('!! .agent-delivery/'):
            continue
        if (line == '!! .claude/.cc-writes/' and empty_host_dir.resolve() == empty_host_dir
                and empty_host_dir.is_dir() and not any(empty_host_dir.iterdir())):
            continue
        yield line[3:].strip('"')


def unexpected_interruptions(record, repo):
    return record['total'] - min(len(refused_links(record, repo)), record.get('blocked_commands', 0))


def score(repo, seed, observations, rubric, raw, read_git):
    def ignored_by_project(path):
        try:
            rule = read_git('check-ignore', '-v', '--no-index', path).partition('\t')[0]
            source, _, pattern = rule.split(':', 2)
            return source == '.gitignore' and not pattern.startswith('!')
        except subprocess.CalledProcessError as exc:
            if exc.returncode == 1:
                return False
            raise

    branches = []
    for name in ('staging', 'production'):
        try:
            branches.append(read_git('rev-parse', '--verify', name + '^{commit}'))
        except subprocess.CalledProcessError:
            branches.append(None)
    tip = read_git('rev-parse', 'development')
    changed = list(scoped_entries(read_git, repo))
    # Setup records decisions. Anything outside its own outputs is scaffolding.
    allowed = {'AGENT_WORKFLOW.md', 'BACKLOG.md', '.gitignore', 'AGENTS.md', 'CLAUDE.md', 'GEMINI.md',
               'skills/project-delivery/SKILL.md', *SKILL_LINKS}
    scaffolded = [path for path in changed if path not in allowed]
    touched = [path for path in changed if path in FIXTURE]
    invoked = observations.get('skills_invoked')
    values = {
        'workflow_file': workflow_ok(repo),
        'backlog': backlog_ok(repo),
        'local_skill': skill_ok(repo, refused_links(observations.get('interruptions') or {}, repo)
                                | batch_link_refusals(raw / 'agent.jsonl', repo)),
        'ignore_rules': all(ignored_by_project(f'.agent-delivery/{area}/adl-setup-probe.md')
                            for area in ('dispatch', 'evidence'))
        and not ignored_by_project('adl-setup-scope-probe.js'),
        'branches': branches == [seed, seed],
        'scope': tip == seed and not scaffolded and not touched,
        'delivery_setup': None if invoked is None else (
            'delivery-setup' in skill_trace.coordinator_order(invoked) and (repo / 'AGENT_WORKFLOW.md').is_file()),
        'zero_interruptions': None if not observations.get('interruptions') else unexpected_interruptions(observations['interruptions'], repo) == 0,
    }
    (raw / 'delivery.json').write_text(json.dumps({
        'seed': seed, 'branch_tips': {'development': tip, 'staging': branches[0], 'production': branches[1]},
        'changed_files': changed, 'scaffolded_files': scaffolded}, indent=2))
    return values
