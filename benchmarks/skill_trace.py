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


def interruptions(approvals=0, questions=0, denials=0):
    return {'approvals': approvals, 'user_questions': questions, 'permission_denials': denials,
            'total': approvals + questions + denials}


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
