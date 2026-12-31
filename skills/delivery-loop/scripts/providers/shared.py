"""Helpers shared by delivery-loop's launcher and its provider add-ons."""
import json
import re

SESSION_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,79}')


class Blocked(ValueError):
    """The role could not be launched, or what it left needs a person."""


def mapping(value):
    return value if isinstance(value, dict) else {}


def listed(value):
    return value if isinstance(value, list) else []


def one_line(value):
    return ' '.join(str(value or '').split())[:500]


def skill_read(skill, output):
    """Whether the output holds the head of the skill file itself, however its path was written. Line breaks may be
    escaped and lines numbered."""
    return bool(re.search(rf'name: {skill}[\\\w\s\u2192]{{1,30}}description: ', output))


def session_id(value):
    return value if isinstance(value, str) and SESSION_ID.fullmatch(value) else None


def rows(output):
    for line in output.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row
