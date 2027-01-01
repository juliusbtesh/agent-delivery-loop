"""Observe existing ADL handoffs and report audit outcomes without directing repairs."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re

from safe_read import HANDOFF_CAP, UnsafeRead, directory, read_regular, scoped_path, walk_markdown, write_snapshot
from markdown_evidence import HEADING, LIST_PREFIX, display_quotes, display_spaces, evidence_lines, metadata_values, undecorate

ROUND = re.compile(r'\bround\s*:?\s*(\d+)\b', re.I)
VERDICT = re.compile(r'^(?:[-*]\s+)?(?:(?:verdict|status|outcome|result)\s*:\s*)?'
                     r'(accepted\b|remediation needed\b|needs remediation\b|cannot verify\b|rejected\b)', re.I)
STATUSES = {'accepted': 'accepted', 'remediation needed': 'remediation_needed',
            'needs remediation': 'remediation_needed', 'cannot verify': 'cannot_verify',
            'rejected': 'rejected'}
# A provider's final reply can open "Audit round 1 complete:" or
# "Audit of `slug` (Round 1) is complete:" before the verdict.
AUDIT_COMPLETE = (r'audit(?:\s+of\s+[^:：\n]{1,120}?)?(?:\s+\(?round\s+\d+\)?)?'
                  r'\s+(?:is\s+)?complete[:：]\s*')


# A short SHA is valid, but its token must end at a real separator.
AUDIT_COMMIT_FIELDS = ('commit', 'commit sha', 'accepted commit', 'feature commit')

SHA_TOKEN = (r"(?P<wrapper>`{1,3}|\*{1,3}|_{1,3}|[\"'])?"
             r'(?P<sha>[0-9a-f]{7,64})(?(wrapper)(?P=wrapper))(?=$|[\s)]|[.,;:](?:\s|$))')


def named_audit_commit(text):
    commits = set()
    for value in metadata_values(text, *AUDIT_COMMIT_FIELDS):
        match = re.match(SHA_TOKEN, display_quotes(value), re.I)
        if not match:
            return None
        commits.add(match['sha'].lower())
    longest = max(commits, key=len, default=None)
    return longest if longest and all(longest.startswith(commit) for commit in commits) else None


def audit_verdict(text):
    """Prefer explicit verdict metadata and reject conflicting declarations."""
    stated = metadata_values(text, 'verdict', 'status', 'outcome', 'result')
    # Generic status fields can describe the task rather than the audit.
    # An explicit verdict that is malformed still cannot establish acceptance.
    verdicts = metadata_values(text, 'verdict')
    if any(not VERDICT.match(display_spaces(undecorate(value))) for value in verdicts):
        return None
    explicit = {STATUSES[m[1].lower()] for value in stated if (m := VERDICT.match(display_spaces(undecorate(value))))}
    # Provider final replies can put the verdict after a short sentence.
    plain = display_spaces('\n'.join(evidence_lines(text))).replace('**', '').replace('__', '')
    inline = re.findall(r'(?<=[.!?])\s+(?:verdict|outcome|result)[:：][ \t]*'
                        r'(accepted|rejected|remediation needed|needs remediation|cannot verify)\b', plain, re.I)
    explicit.update(STATUSES[value.lower()] for value in inline)
    if explicit:
        return explicit.pop() if len(explicit) == 1 else None
    openings = [line for line in evidence_lines(text) if line.strip()][:2]
    for index, opening in enumerate(openings):
        heading = HEADING.match(opening)
        opening = undecorate(LIST_PREFIX.sub('', heading['title'] if heading else opening))
        # Older handoffs place a bare verdict immediately under the audit title.
        if index == 0 and heading and re.match(r'^(?:independent )?audit\b', opening, re.I):
            if not re.match('^' + AUDIT_COMPLETE, opening, re.I):
                continue
        opening = re.sub('^' + AUDIT_COMPLETE, '', opening, flags=re.I)
        opening = display_spaces(opening).replace('**', '').replace('__', '')
        match = VERDICT.match(opening)
        if match:
            rest = opening[match.end():].strip()
            if not rest or rest[0] in '.:,—–-(' or re.match(r'^round\s+\d+\b', rest, re.I):
                return STATUSES[match[1].lower()]
        break
    return None


def audit_candidate(message):
    """Read the accepted commit from a completed audit turn or handoff."""
    if audit_verdict(message) != 'accepted':
        return None
    explicit = named_audit_commit(message)
    if explicit is None and metadata_values(message, *AUDIT_COMMIT_FIELDS):
        return None
    inline = []
    for line in evidence_lines(message):
        heading = HEADING.match(line)
        plain = LIST_PREFIX.sub('', heading['title'] if heading else line.strip())
        for sentence in re.split(r'(?<=[.!?])\s+', plain):
            match = re.match(
                r'^(?:' + AUDIT_COMPLETE + r')?'
                r'(?:[`*_]*(?:verdict|outcome|result|status)[`*_]*[:：][`*_]*\s*)?'
                r'[`*_]*accepted[`*_]*\s*(?:\(\s*|,\s*committed as\s+|commit\s+)'
                + SHA_TOKEN, display_quotes(sentence), re.I)
            if match:
                inline.append(match['sha'].lower())
    commits = inline + ([explicit] if explicit else [])
    longest = max(commits, key=len, default=None)
    return longest if longest and all(longest.startswith(sha) for sha in commits) else None


def read_handoff(path, *, root=None):
    path = Path(path)
    try:
        data, _, _ = read_regular(path, root=path.parent if root is None else root, cap=HANDOFF_CAP)
        return data
    except (OSError, UnsafeRead):
        return None


def saved_result(git_common_dir, slug):
    """The result ADL saved for the task's latest review, or None."""
    rows = [json.loads(data) for path in (Path(git_common_dir) / 'info/adl-results').glob(slug + '--*.json')
            if (data := read_handoff(path))]
    return max(rows, key=lambda row: row['round'], default=None)


class AuditHistory:
    """Keep a local copy of handoffs observed before they are superseded."""

    def __init__(self, root, snapshots):
        self.root = scoped_path(root, '/')
        with directory(self.root):
            pass
        self.snapshots = scoped_path(snapshots, self.root)
        self.seen = {}
        self.file_states = {}
        self.records = []
        self.capture_errors = set()

    def capture(self):
        try:
            self._capture()
        except (OSError, RuntimeError) as error:
            self.capture_errors.add(type(error).__name__)

    def _capture(self):
        for checkout in sorted(self.root.iterdir()):
            if checkout.is_symlink() or not (checkout / '.git').exists():
                continue
            for area in ('dispatch', 'evidence'):
                base = checkout / '.agent-delivery' / area
                try:
                    for path in walk_markdown(base, root=checkout):
                        kind = path.name.endswith(('.audit.md', '.summary.md'))
                        if not kind and (area != 'dispatch' or not re.fullmatch(r'[a-z0-9][a-z0-9-]*\.md', path.name)):
                            continue
                        try:
                            data, identity, _ = read_regular(path, root=checkout,
                                cap=HANDOFF_CAP, previous=self.file_states.get(path))
                        except (OSError, UnsafeRead) as error:
                            self.capture_errors.add(type(error).__name__)
                            continue
                        if data is None:
                            continue
                        digest = hashlib.sha256(data).hexdigest()
                        rel = str(path.relative_to(self.root))
                        if self.seen.get(rel) == digest:
                            self.file_states[path] = identity
                            continue
                        snapshot = self.snapshots / f'{digest}.md'
                        write_snapshot(snapshot, data, root=self.root)
                        self.file_states[path] = identity
                        self.seen[rel] = digest
                        self.records.append({
                            'path': rel, 'snapshot': str(snapshot.relative_to(self.snapshots.parent)),
                            'sha256': digest, 'observed_at': datetime.now(timezone.utc).isoformat(),
                        })
                except (OSError, UnsafeRead) as error:
                    self.capture_errors.add(type(error).__name__)

    def summarize(self):
        report = summarize(self.snapshots.parent, self.records)
        report['capture_errors'] = sorted(self.capture_errors)
        return report


def parse(path, record, *, root=None):
    data = read_handoff(path, root=root)
    if data is None:
        raise OSError('Snapshot is not an ordinary bounded handoff')
    contents = data.decode(errors='replace')
    lines = [line.replace('**', '').replace('__', '') for line in evidence_lines(contents)]
    name = Path(record['path']).name
    kind = 'audit' if name.endswith('.audit.md') else 'summary' if name.endswith('.summary.md') else 'dispatch'
    task = name.removesuffix('.md' if kind == 'dispatch' else f'.{kind}.md')
    # Round declarations belong in the heading or leading metadata. Prose
    # elsewhere may refer to a prior round or a hypothetical regression.
    round_number = next((int(match[1]) for line in lines[:16]
                         if (line.startswith('#') or line.lstrip('- ').lower().startswith('round:'))
                         and (match := ROUND.search(line))), None)
    if kind == 'summary':
        return task, kind, round_number, None, []
    outcome = audit_verdict(contents) if kind == 'audit' else None
    findings = []
    section = ''
    for line in lines:
        if line.startswith('#'):
            section = line.lstrip('# ').lower()
        text = line.strip().lstrip('#').strip()
        match = VERDICT.match(text)
        if kind == 'audit' and outcome == 'remediation_needed' and match:
            if STATUSES[match[1].lower()] == 'remediation_needed':
                details = text[match.end():].lstrip('.: —–-')
                if details:
                    findings.append(details)
        if text.startswith(('- ', '* ')) and (
            section.startswith(('blocking finding', 'required fix', 'remediation finding', 'required change'))
            or (section.startswith('finding') and re.match(r'^[-*]\s+(?:\[\s*)?(?:blocking|high|critical)\b', text, re.I))
        ):
            findings.append(text[2:])
    return task, kind, round_number, outcome, list(dict.fromkeys(findings))


def summarize(raw, records):
    tasks = {}
    seen = set()
    for record in records:
        try:
            task, kind, number, outcome, findings = parse(raw / record['snapshot'], record, root=raw)
        except OSError:
            continue
        key = (task, kind, record['sha256'])
        if key in seen:
            continue
        seen.add(key)
        entry = tasks.setdefault(task, {'audits': [], 'implementation_rounds': [], 'repair_handoffs': []})
        source = {k: record[k] for k in ('path', 'snapshot', 'observed_at')}
        if kind == 'audit' and outcome:
            entry['audits'].append({'round': number, 'verdict': outcome, 'findings': findings, 'evidence': source})
        elif kind == 'summary' and number is not None:
            entry['implementation_rounds'].append({'round': number, 'evidence': source})
        elif kind == 'dispatch' and number is not None and number > 1 and findings:
            entry['repair_handoffs'].append({'round': number, 'findings': findings, 'evidence': source})
    for entry in tasks.values():
        # An audit that does not declare its round is read in the order it was observed,
        # skipping rounds that other audits declared.
        declared = {audit['round'] for audit in entry['audits'] if audit['round'] is not None}
        counter = 0
        for audit in entry['audits']:
            if audit['round'] is None:
                counter += 1
                while counter in declared:
                    counter += 1
                audit['round'], audit['round_inferred'] = counter, True
        verdicts = {audit['verdict'] for audit in entry['audits'] if audit['round'] == 1}
        # An unverified snapshot can precede a conclusive verdict in the same
        # round. Conflicting conclusive verdicts leave this measure unknown.
        if verdicts - {'cannot_verify'}:
            verdicts.discard('cannot_verify')
        first = next(iter(verdicts)) if len(verdicts) == 1 else None
        repairs = {audit['round'] for audit in entry['audits']
                   if audit['round'] is not None and audit['round'] > 1
                   and audit['verdict'] != 'cannot_verify'}
        requested = [
            {**audit, 'next_round_findings': [repair for repair in entry['repair_handoffs']
                                            if audit['round'] is not None and repair['round'] == audit['round'] + 1]}
            for audit in entry['audits'] if audit['verdict'] == 'remediation_needed'
        ]
        entry.update({
            'first_audit_verdict': first,
            'first_pass_accepted': True if first == 'accepted' else False if first in
            ('remediation_needed', 'rejected') else None,
            'completed_remediation_count': len(repairs) if repairs or first == 'accepted' else None,
            'completed_remediation_rounds': sorted(repairs),
            'observed_remediation_requests': requested,
        })
    return {'tasks': tasks, 'snapshots_observed': len(records)}
