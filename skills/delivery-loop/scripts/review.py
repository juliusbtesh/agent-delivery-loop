"""The reviewer's answer and the records made from it. Models judge; code records.

The reviewer only decides: a verdict, what it found and what can follow later. Task names, rounds, candidate
and commit IDs are filled in by the launcher, which observes them itself."""
import json

VERDICTS = ('accepted', 'remediation_needed', 'cannot_verify')


def _strings(value):
    return {'type': 'array', 'items': {'type': 'string'}, 'description': value}


# Every field is required and no other is allowed, which is what each provider's strict schema mode accepts.
SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['verdict', 'summary', 'findings', 'follow_ups'],
    'properties': {
        'verdict': {'type': 'string', 'enum': list(VERDICTS)},
        'summary': {'type': 'string', 'description': 'One or two sentences.'},
        'findings': _strings('What must change before this passes. Empty when accepted.'),
        'follow_ups': {'type': 'array', 'description': 'Minor gaps that do not stop an accepted task.', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['what', 'reason'],
            'properties': {'what': {'type': 'string'}, 'reason': {'type': 'string'}}}}}}


def shape():
    return json.dumps({'verdict': ' | '.join(VERDICTS), 'summary': '...', 'findings': ['...'],
                       'follow_ups': [{'what': '...', 'reason': '...'}]})


def objects(text):
    """Every top-level JSON object in the text, whatever surrounds it."""
    decoder, at = json.JSONDecoder(), text.find('{')
    while at >= 0:
        try:
            value, end = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            at = text.find('{', at + 1)
            continue
        yield value
        at = text.find('{', end)


def _clean(value):
    # Lone surrogates cannot be written to a UTF-8 record.
    return str(value).encode('utf-8', 'replace').decode('utf-8').strip()


def _listed(value):
    values = value if isinstance(value, list) else [value] if value else []
    return [text for text in (_clean(v if isinstance(v, str) else json.dumps(v)) for v in values)
            if text.strip('. ').lower() not in ('', 'none', 'n/a')]


def parse(answer):
    """(verdict record, None) or (None, what is wrong). `answer` is the provider's structured output or the
    reviewer's text. Only the verdict is required; missing prose never stops a finished review."""
    if isinstance(answer, dict):
        found = [answer]
    else:
        found = [v for v in objects(str(answer or '')) if isinstance(v, dict) and 'verdict' in v]
    if not found:
        return None, 'there is no JSON object with a "verdict"'
    said = {_clean(v.get('verdict', '')).lower().replace(' ', '_') for v in found}
    if len(said) != 1 or not said <= set(VERDICTS):
        return None, '"verdict" must be exactly one of ' + ', '.join(VERDICTS)
    value, verdict = found[-1], said.pop()
    follow_ups = []
    for item in value.get('follow_ups') if isinstance(value.get('follow_ups'), list) else []:
        row = item if isinstance(item, dict) else {'what': item}
        what, reason = _clean(row.get('what') or ''), _clean(row.get('reason') or '')
        if what:
            follow_ups.append({'what': what, 'reason': reason or 'no reason given'})
    findings = _listed(value.get('findings'))
    if verdict == 'accepted':
        # A finding on passed work is a gap to follow up, not a stop.
        follow_ups += [{'what': item, 'reason': 'listed by the reviewer on accepted work'} for item in findings]
        findings = []
    summary = _clean(value.get('summary') or '')
    if verdict == 'remediation_needed' and not findings:
        findings = [summary or 'The reviewer asked for changes without listing them.']
    return {'verdict': verdict, 'summary': summary, 'findings': findings, 'follow_ups': follow_ups}, None


def quoted(text):
    """Model and command text as an indented block, so none of it reads as a heading or a field."""
    return ''.join('    ' + line + '\n' for line in (text or '').splitlines()) or '    (none)\n'


def audit_document(slug, number, record, candidate, commit):
    """The record written for people. Nothing in ADL reads it back."""
    words = {'accepted': 'Accepted', 'remediation_needed': 'Remediation needed', 'cannot_verify': 'Cannot verify'}
    lines = [f'# Audit: {slug} — Round {number}', '', f'Verdict: {words[record["verdict"]]}',
             f'Candidate: {candidate}', *([f'Commit: `{commit}`'] if commit else []), '', '## Summary', '',
             quoted(record['summary']), '## Findings', '']
    lines += [quoted(item).rstrip() for item in record['findings']] or ['- none']
    lines += ['', '## Follow-ups', '']
    lines += [quoted(f'{item["what"]} ({item["reason"]})').rstrip() for item in record['follow_ups']] or ['- none']
    return '\n'.join(lines) + '\n'


def findings_section(number, findings):
    """What the next round's dispatch gains."""
    return f'\n\n## Findings from review round {number}\n\n' + '\n'.join(quoted(item) for item in findings)
