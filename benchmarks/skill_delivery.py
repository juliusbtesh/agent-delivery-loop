"""Bounded host-delivered skill evidence for opt-in benchmark protocol.

Instruction bytes are supplied in the actual launched prompt; this is not
evidence of model attention or obedience. Behavioral gates remain separate.
"""
import hashlib
import re
from pathlib import Path

PROTOCOL = 'host-pinned-v1'
COORDINATOR = ('delivery-loop', 'delivery-backlog', 'delivery-promote')
ROLE_SKILLS = {'coordinator': COORDINATOR, 'implement': ('delivery-implement',),
               'audit': ('delivery-audit',)}
MAX_SKILL = 65536
MAX_TOTAL = 120000


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical_skill_bytes(snapshot, canonical, skill):
    """Snapshot and canonical source must be regular, exact pinned files."""
    if not re.fullmatch(r'delivery-[a-z]+', skill):
        raise ValueError('Unrecognized host-delivered skill')
    path = Path(snapshot) / skill / 'SKILL.md'
    expected = Path(canonical) / skill / 'SKILL.md'
    for file in (path, expected):
        if not file.is_file() or file.is_symlink() or file.resolve() != file or not 0 < file.stat().st_size <= MAX_SKILL:
            raise ValueError('Unsafe or missing pinned host-delivery skill')
    contents = expected.read_bytes()
    if path.read_bytes() != contents:
        raise ValueError('Host-delivery snapshot differs from canonical pinned skill')
    return contents


def build_prompt(prompt, files, *, role, binding):
    """Append exact UTF-8 bytes, hash actual final argv payload and context."""
    if role not in ROLE_SKILLS or tuple(files) != ROLE_SKILLS[role] or not isinstance(binding, dict):
        raise ValueError('Host-delivery role/skill set does not match protocol')
    if sum(len(raw) for raw in files.values()) > MAX_TOTAL:
        raise ValueError('Host-delivery payload exceeds budget')
    chunks = [prompt, '\n\n## Host-delivered pinned ADL instructions\n'
              'These are the exact approved skill files for your role. Follow the instructions; '
              'the host independently checks your actual work. You need not reread them solely '
              'to produce evidence of instruction delivery. Read any needed project-specific files.\n']
    skills = []
    for name, raw in files.items():
        if type(raw) is not bytes or not 0 < len(raw) <= MAX_SKILL or b'\x00' in raw:
            raise ValueError('Invalid pinned skill content')
        sha = digest(raw)
        text = raw.decode('utf-8')
        chunks.extend((f'\n<ADL_HOST_PIN skill="{name}" sha256="{sha}" bytes="{len(raw)}">\n',
                       text, '\n</ADL_HOST_PIN>\n'))
        skills.append({'skill': name, 'sha256': sha, 'bytes': len(raw)})
    full = ''.join(chunks)
    if len(full.encode()) > MAX_TOTAL:
        raise ValueError('Host-delivery actual argv payload exceeds budget')
    return full, {'protocol': PROTOCOL, 'role': role, 'binding': dict(binding),
                  'skills': skills, 'prompt_sha256': digest(full.encode()),
                  'prompt_bytes': len(full.encode()), 'status': 'prepared_not_delivered'}


def assert_actual_command(command, prompt, manifest):
    """Observe exact Popen argv, not an agent-created shell receipt."""
    if (not isinstance(command, list) or not all(isinstance(arg, str) for arg in command)
            or command.count(prompt) != 1 or command[-1] != prompt
            or digest(prompt.encode()) != manifest['prompt_sha256']
            or len(prompt.encode()) != manifest['prompt_bytes']):
        raise ValueError('Host-delivery prompt is not exact launched Codex argv payload')


def finish(manifest, command, prompt, stage, observed, usage):
    assert_actual_command(command, prompt, manifest)
    sessions = (usage or {}).get('sessions', [])
    completed = (stage.get('status') == 'passed' and stage.get('exit_code') == 0
                 and observed.get('completed_agent_turn') is True and not observed.get('launcher_blocker')
                 and not observed.get('approval_requested') and len(sessions) == 1
                 and not sessions[0].get('parent_thread_id') and bool(sessions[0].get('thread_id')))
    return dict(manifest, status='content_delivered_completed_turn' if completed else 'unverified_delivery',
                session=sessions[0]['thread_id'] if completed else None,
                started_at=stage.get('started_at'), ended_at=stage.get('ended_at'),
                evidence_kind='exact host argv containing pinned content; observed completed provider turn; not skill obedience')


def receipt_agrees(receipt, role, session, binding=None):
    if (not isinstance(receipt, dict) or receipt.get('protocol') != PROTOCOL
            or receipt.get('status') != 'content_delivered_completed_turn'
            or receipt.get('role') != role or not session or receipt.get('session') != session
            or binding is not None and receipt.get('binding') != binding
            or not re.fullmatch(r'[a-f0-9]{64}', str(receipt.get('prompt_sha256', '')))
            or type(receipt.get('prompt_bytes')) is not int or receipt['prompt_bytes'] <= 0
            or not receipt.get('started_at') or not receipt.get('ended_at')):
        return False
    rows = receipt.get('skills')
    return (isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
            and tuple(row.get('skill') for row in rows) == ROLE_SKILLS.get(role)
            and all(re.fullmatch(r'[a-f0-9]{64}', str(row.get('sha256', '')))
                    and type(row.get('bytes')) is int and 0 < row['bytes'] <= MAX_SKILL for row in rows)
            and sum(row['bytes'] for row in rows) <= MAX_TOTAL)


def verified_flow(coordinator, records, *, coordinator_session, run_id, bridge_verified):
    """Host evidence PLUS actual independent, ordered, verified committed workflow.

    Does not fabricate skill invocation trace or grant product acceptance.
    """
    if not bridge_verified or not receipt_agrees(coordinator, 'coordinator', coordinator_session,
                                                {'run_id': run_id}):
        return False
    if not records or len(records) % 2:
        return False
    sessions = {coordinator_session}
    for index, row in enumerate(records):
        role = 'implement' if index % 2 == 0 else 'audit'
        session = row.get('session')
        if (row.get('role') != role or not row.get('verified') or not row.get('acknowledged')
                or not session or session in sessions or not row.get('launch_id') or not row.get('slug')):
            return False
        binding = {'launch_id': row['launch_id'], 'slug': row['slug'],
                   'candidate': row.get('candidate') if role == 'audit' else None}
        if not receipt_agrees(row.get('host_skill_delivery'), role, session, binding):
            return False
        sessions.add(session)
    last = records[-1]
    return (last.get('verdict') == 'accepted' and last.get('closure') == 'committed'
            and bool(last.get('audited_commit')))
