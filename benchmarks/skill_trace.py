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


BLOCKED = re.compile(r'operation not permitted|sandbox|denied by|not allowed|permission denied|read-only file system', re.I)


def blocked(text):
    """True when a failed command's output says the host or sandbox refused it."""
    return bool(BLOCKED.search(text or ''))


def interruptions(approvals=0, questions=0, denials=0, blocked_commands=0):
    """Anything that stopped the agent's planned path: a person, a policy or the sandbox."""
    return {'approvals': approvals, 'user_questions': questions, 'permission_denials': denials,
            'blocked_commands': blocked_commands,
            'total': approvals + questions + denials + blocked_commands}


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
