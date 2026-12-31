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


def skill_loaded(skill, output):
    """Whether the output shows the skill file being opened, or its text however the path was written."""
    return bool(re.search(rf'{skill}/SKILL\.md|name: {skill}(?![\w-])', output))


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
