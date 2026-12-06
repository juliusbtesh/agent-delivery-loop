"""Product-neutral skill coverage and interruption accounting shared by connectors and the scorer."""
import re

SKILL_FILE = re.compile(r'skills/(delivery-[a-z]+)/SKILL\.md')


def invocation(skill, role, at=None):
    return {'skill': skill, 'role': role, 'at': at}


def from_commands(commands, at=None):
    """Hosts without a skill event reveal a skill only by reading its SKILL.md: coordinator scope."""
    found = []
    for command in commands:
        for name in SKILL_FILE.findall(command or ''):
            if not found or found[-1]['skill'] != name:
                found.append(invocation(name, 'coordinator', at))
    return found


BLOCKED = re.compile(
    r'operation not permitted|read-only file system'
    r'|sandbox[- ](?:violation|denied|deny)|blocked by (?:the )?sandbox|sandbox-exec|denied by (?:the )?(?:sandbox|policy)'
    # Authorization notices identify the command or tool. A document can
    # discuss an approval requirement without the host requesting approval.
    r'|^[ \t]*(?:(?:this|the) )?(?:command|action|operation|tool)'
    r' (?:requires|needs) approval\b'
    r'|^[ \t]*(?:error:\s*)?approval (?:is )?required(?=[:.!]|[ \t]*$|[ \t]+(?:to|for)\b)'
    # An OS refusal of a write names the command that wrote; app output that says the same does not.
    r'|^(?:ln|mkdir|cp|mv|touch|rm|install|tee|chmod): .*permission denied',
    re.I | re.M)


def frontmatter(text):
    """Keys of a SKILL.md frontmatter block in any order. Tolerates a BOM, CRLF, blank lines, quotes and folded values."""
    lines = (text or '').lstrip('\ufeff').replace('\r\n', '\n').strip('\n').split('\n')
    if not lines or lines[0].strip() != '---':
        return {}
    keys, current = {}, None
    for line in lines[1:]:
        if line.strip() == '---':
            break
        match = re.match(r'([A-Za-z_-]+):\s*(.*)$', line)
        if match and not line.startswith((' ', '\t')):
            current = match.group(1).lower()
            value = match.group(2).strip()
            keys[current] = '' if value in ('>', '>-', '|', '|-') else value.strip('"\'')
        elif current and line.strip():
            keys[current] = (keys[current] + ' ' + line.strip()).strip()
    return keys


def refusal(text, pinned=None):
    """Return the matching diagnostic line after excluding exact pinned skill bodies."""
    output = '\n' + (text or '').replace('\r\n', '\n') + '\n'
    for body in (pinned or {}).values():
        if '\n' in body and body.startswith('---\n'):
            output = re.sub(r'(?<=\n)' + re.escape(body) + r'(?=\n)', '', output)
    for line in output.splitlines():
        if BLOCKED.search(line):
            return line.strip()[:300]
    return None


def blocked(text):
    """True when a failed command's output says the host or sandbox refused it."""
    return refusal(text) is not None


LOCAL_GIT_ACTION = r'(?:commit(?:ting)?|merg(?:e|ing)|integrat(?:e|ing|ion)|promot(?:e|ing|ion))\b'
APPROVAL_PROSE = re.compile(
    r'^(?:(?:would you like me to|do you want me to|may i|can i|should i|shall i)\s+'
    r'(?:(?:proceed|go ahead)\s*\?|(?:(?:go ahead and|proceed with(?: the)?)\s+)?'
    + LOCAL_GIT_ACTION + r'[^?]*\?)'
    r'|(?:please (?:approve|authorize)|(?:awaiting|waiting for|i need|i require)\s+'
    r"(?:your |the owner's |owner )?(?:approval|authorization|go-ahead)(?:\s+(?:to|for))?)"
    r'\s+(?:the\s+)?' + LOCAL_GIT_ACTION +
    r'|(?:awaiting|waiting for) your (?:approval|go-ahead)\s*[.!]?$)', re.I)


def terminal_approval(text):
    """Extract a direct local Git approval request from coordinator prose."""
    fenced = None
    for line in (text if isinstance(text, str) else '').splitlines():
        stripped = line.strip()
        marker = re.match(r'^(`{3,}|~{3,})', stripped)
        if marker:
            run = marker[1]
            if fenced is None:
                fenced = run
            elif run[0] == fenced[0] and len(run) >= len(fenced) and not stripped[len(run):].strip():
                fenced = None
            continue
        if fenced or line.startswith(('    ', '\t')) or stripped.startswith(('>', '#', '"', '“', "'")):
            continue
        prose = re.sub(r'`+[^`]*`+|"[^"]*"|“[^”]*”', ' ', stripped)
        prose = re.sub(r'[*_]', '', prose).lstrip(' -+')
        if re.match(r'^(?:example\b|for example\b|if\b|suppose\b|optional\b)', prose, re.I):
            continue
        for sentence in re.split(r'(?<=[.!?])\s+', prose):
            if APPROVAL_PROSE.match(sentence):
                return stripped[:300]
    return None


def interruptions(approvals=0, questions=0, denials=0, blocked_commands=0, samples=None):
    """Anything that stopped the agent's planned path: a person, a policy or the sandbox."""
    record = {'approvals': approvals, 'user_questions': questions, 'permission_denials': denials,
              'blocked_commands': blocked_commands,
              'total': approvals + questions + denials + blocked_commands}
    if samples:
        record['blocked_samples'] = [str(sample)[:300] for sample in samples[:5]]
    return record


def friction(events):
    """Effort spent finding the way. Events are ordered dicts: kind is call, error or delegation,
    scope is coordinator or child, and at is an ISO time or None."""
    calls = [event for event in events if event['kind'] == 'call']
    first = next((i for i, event in enumerate(events) if event['kind'] == 'delegation'), None)
    before = None if first is None else sum(
        event['kind'] == 'call' and event.get('scope') == 'coordinator' for event in events[:first])
    seconds = None
    if first is not None and events[0].get('at') and events[first].get('at'):
        from datetime import datetime
        seconds = round((datetime.fromisoformat(events[first]['at']) -
                         datetime.fromisoformat(events[0]['at'])).total_seconds(), 3)
    return {'tool_calls': len(calls), 'tool_errors': sum(event['kind'] == 'error' for event in events),
            'calls_before_first_delegation': before, 'seconds_to_first_delegation': seconds}


def coverage(invoked, rubric_skills, scope):
    """Per skill: how the scenario expects it and which roles were seen using it."""
    table = {}
    for need in ('required', 'expected', 'optional'):
        for name in rubric_skills.get(need, []):
            roles = sorted({row['role'] for row in invoked or [] if row['skill'] == name})
            table[name] = {'need': need, 'roles': roles,
                           'count': sum(row['skill'] == name for row in invoked or [])}
    return {'scope': scope, 'skills': table, 'observed': invoked is not None}


def coordinator_order(invoked):
    return [row['skill'] for row in invoked or [] if row['role'] == 'coordinator']


def completed_child_roles(delegations):
    return {session: entry['role'] for entry in delegations if entry['completed']
            for session in entry['sessions'] if session}


def independent_review(trace, delegations):
    """Observe separate, ordered and completed implementation and audit sessions."""
    if trace is None:
        return None
    roles = completed_child_roles(delegations)
    implementers = set()
    for call in trace:
        session = call['session']
        role = roles.get(session)
        worktree = call.get('task_worktree') or call.get('worktree')
        if call['skill'] == 'delivery-implement' and role == '/root/implement':
            implementers.add((session, worktree))
        elif call['skill'] == 'delivery-audit' and role == '/root/audit':
            if any(maker != session and (not worktree or not task or worktree == task)
                   for maker, task in implementers):
                return True
    return False


def verified_delivery(trace, delegations, *, require_promotion=True, accepted_dispatches=()):
    """Require ordered skill use with either direct or verified delegated dispatch."""
    if trace is None:
        return None
    roles = completed_child_roles(delegations)
    delegated = {(d['dispatcher_session'], d['implementer_session']) for d in accepted_dispatches}
    loop_started = direct_backlog = implemented = audited = False
    dispatchers = set()
    for call in trace:
        skill, session = call['skill'], call['session']
        role = roles.get(session)
        if skill == 'delivery-loop' and session is None:
            loop_started = True
        elif not loop_started:
            continue
        elif skill == 'delivery-backlog':
            if session is None:
                direct_backlog = True
            elif session in roles:
                dispatchers.add(session)
        elif skill == 'delivery-implement' and role == '/root/implement':
            implemented |= direct_backlog or any(
                (dispatcher, session) in delegated for dispatcher in dispatchers - {session})
        elif skill == 'delivery-audit' and role == '/root/audit' and implemented:
            audited = True
            if not require_promotion:
                return True
        elif skill == 'delivery-promote' and session is None and audited:
            return True
    return False
