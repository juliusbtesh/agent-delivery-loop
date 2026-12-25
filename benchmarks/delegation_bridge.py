"""Delegate a delivery handoff across local providers under the runner's deadline."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
from threading import Event, Thread

import skill_delivery
import time

from audit_history import AUDIT_COMMIT_FIELDS, audit_candidate, audit_verdict, read_handoff
from safe_read import product_value
from claude_connector import pinned_read
from codex_usage import events
from markdown_evidence import metadata_values


SKILL_LAUNCHER = Path(__file__).resolve().parent.parent / 'skills/delivery-loop/scripts/delegate.py'
_spec = importlib.util.spec_from_file_location('adl_delegate', SKILL_LAUNCHER)
launcher = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launcher)
ROLES = launcher.ROLES
REQUEST_DIR = '.benchmark-delegation'

PROFILES = {
    'cross-sonnet-control': ('claude', 'claude'),
    'cross-sonnet-hydrogen': ('claude', 'antigravity'),
    'cross-sol-hydrogen': ('codex', 'antigravity'),
    'cross-hydrogen-hydrogen': ('antigravity', 'antigravity'),
}
TOKEN_FIELDS = ('input', 'output', 'uncached_input', 'cached', 'cache_write', 'reasoning')
TOKEN = re.compile(r'[a-z0-9][a-z0-9-]{0,63}')
WORKTREE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}')


def bounded_file(path, root):
    return read_handoff(path, root=root)


def verified_audit_commit(text, log, product, resolve_commit, *, closure_commit=None):
    """A completed provider verdict can supply a SHA omitted from its audit file."""
    declared = audit_candidate(text)
    if audit_verdict(text) != 'accepted' or (
            not declared and metadata_values(text, *AUDIT_COMMIT_FIELDS)):
        return None
    with log.open() as stream:
        rows = list(events(stream))
    if product == 'antigravity-cli':
        response = next((row.get('result', {}).get('response') for row in reversed(rows)
                         if row.get('event') == 'result'), None)
    elif product == 'claude-code':
        response = next((row.get('result') for row in reversed(rows) if row.get('type') == 'result'), None)
    else:
        response = None
    if not isinstance(response, str):
        response = ''
    candidate = audit_candidate(response)
    if ((verdict := audit_verdict(response)) and verdict != 'accepted'
            or (not candidate and metadata_values(response, *AUDIT_COMMIT_FIELDS))):
        return None
    commits = {resolve_commit(sha) for sha in (declared, candidate) if sha}
    if commits:
        return commits.pop() if len(commits) == 1 else None
    return closure_commit


def product_snapshot(tree, read_git):
    """Record candidate contents independent of the pre-audit Git index state."""
    paths = read_git(tree, 'ls-files', '-z', '--cached', '--others', '--exclude-standard', binary=True)
    snapshot = {}
    for name in sorted(set(paths.split(b'\0')) - {b'', b'BACKLOG.md'}):
        decoded = os.fsdecode(name)
        value = product_value(tree, decoded)
        if value is not None:
            snapshot[decoded] = hashlib.sha256(value).hexdigest()
    return snapshot


def combined_usage(items):
    usages = [item.get('usage') or {} for item in items]
    complete = len(items) >= 3 and all(usage.get('coverage') == 'complete' for usage in usages)
    def totals(partial):
        values = [{field: row.get(field) for field in TOKEN_FIELDS} for usage in usages
                  if (row := (usage.get('observed_totals') if partial else None) or usage.get('totals'))]
        return {field: sum(x[field] for x in values if x[field] is not None)
                if values and (any(x[field] is not None for x in values) if partial else
                               complete and all(x[field] is not None for x in values)) else None
                for field in TOKEN_FIELDS}
    observed = totals(True)
    sessions = []
    for item, usage in zip(items, usages):
        for session in usage.get('sessions', []):
            role = ('/root/' + item['role'] if item['role'] != 'coordinator'
                    and not session.get('parent_thread_id') else session['role'])
            sessions.append(dict(session, role=role, provider=item['provider'],
                                 product=item['product'], model=item.get('observed_model')))
    return {'coverage': 'complete' if complete else 'partial' if any(v is not None for v in observed.values())
            else 'unavailable', 'totals': totals(False), 'observed_totals': observed, 'sessions': sessions,
            'missing_session_refs': [ref for usage in usages for ref in usage.get('missing_session_refs', [])]}


class DelegationBridge:
    """Host-side dispatcher. Requests choose only a known ADL role and local dispatch."""

    def __init__(self, repo, raw, deadline, connectors, read_git, run_stage, collect,
                 *, promotion_branches=('staging', 'production'), assignments=None, expected_task=None,
                 host_skill_delivery=False, snapshot_runtime=launcher.SNAPSHOT_RUNTIME_LEGACY):
        self.repo = repo
        self.root = repo.parent
        self.raw = raw
        self.deadline = deadline
        self.connectors = connectors
        # The provider names a user assigns to each role, as delivery-loop's launcher accepts them.
        self.assignments = assignments or {}
        self.git = read_git
        self.run_stage = run_stage
        self.collect = collect
        self.protected_refs = ('development', *promotion_branches)
        self.stop = Event()
        self.thread = Thread(target=self.serve)
        self.seen = set()
        self.records = []
        self.expected_task = expected_task
        self.host_skill_delivery = host_skill_delivery
        self.snapshot_runtime = snapshot_runtime
        self.task = None
        self.next_role = 'implement'

    def __enter__(self):
        launcher.require_runtime_route(self.snapshot_runtime)
        directory = self.root / REQUEST_DIR
        directory.mkdir()
        self.fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()
        os.close(self.fd)

    def reply(self, base, result):
        pending, reply = base + '.response', base + '.reply'
        with os.fdopen(os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                               mode=0o600, dir_fd=self.fd), 'w') as stream:
            json.dump(result, stream)
        os.replace(pending, reply, src_dir_fd=self.fd, dst_dir_fd=self.fd)

    def confirm(self, base, identity):
        # A valid artifact is provisional until the caller has verified it and
        # saved its receipt. Check once even on shutdown to drain a timely ack.
        self.reply(base, {'status': 'provisional', 'identity': identity})
        while True:
            stopping = self.stop.is_set() or time.monotonic() >= self.deadline
            try:
                with os.fdopen(os.open(base + '.ack', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                       dir_fd=self.fd)) as stream:
                    if json.loads(stream.read(4096)) != identity:
                        raise ValueError('Mismatched launcher acknowledgement')
                    return
            except FileNotFoundError:
                if stopping:
                    raise ValueError('Missing launcher acknowledgement') from None
                self.stop.wait(.05)

    def serve(self):
        while not self.stop.is_set() and time.monotonic() < self.deadline:
            for name in sorted(os.listdir(self.fd)):
                if self.stop.is_set() or time.monotonic() >= self.deadline:
                    return
                if not re.fullmatch(r'[0-9a-f]{32}\.json', name) or name in self.seen:
                    continue
                self.seen.add(name)
                base = name.removesuffix('.json')
                try:
                    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                          dir_fd=self.fd)) as stream:
                        request = json.loads(stream.read(2048))
                    if not re.fullmatch('[0-9a-f]{32}', request['launch_id']):
                        raise ValueError('Invalid launcher identity')
                    self.dispatch(request, base)
                except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
                    try:
                        self.reply(base, {'status': 'blocked', 'reason': str(exc)})
                    except OSError:
                        continue
            self.stop.wait(.05)

    def resolve(self, request):
        # Host route is selected independently; an omitted/legacy request
        # cannot downgrade a protected host. Reject before Git or raw paths.
        launcher.require_runtime_route(self.snapshot_runtime, request.get('snapshot_runtime'))
        role, worktree, slug = (request[key] for key in ('role', 'worktree', 'slug'))
        if role not in ROLES or role != self.next_role:
            raise ValueError('The requested role is out of order or its run stopped')
        connector = self.connectors[role]
        if request.get('provider') != self.assignments.get(role):
            raise ValueError(f'The {role} role is assigned to {self.assignments.get(role)}, '
                             f'not {request.get("provider")}')
        for key, setting in (('model', 'model'), ('effort', 'reasoning')):
            if request.get(key) not in (None, connector.settings.get(setting)):
                raise ValueError(f'This run assigns {role} {setting} {connector.settings.get(setting)}')
        tree = Path(worktree) if isinstance(worktree, str) else None
        if (not tree or not tree.is_absolute() or tree.parent != self.root
                or not WORKTREE.fullmatch(tree.name) or not TOKEN.fullmatch(slug)):
            raise ValueError('Use the absolute task worktree beside the checkout and the dispatch slug')
        if tree == self.repo or tree.resolve() != tree or not tree.is_dir():
            raise ValueError('Delegate only in a distinct task worktree')
        common = Path(self.git(tree, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
        branch = self.git(tree, 'branch', '--show-current')
        if common != self.root / 'git-state' or not branch.startswith('feature/'):
            raise ValueError('The task must be on a feature branch in this disposable repository')
        task = (tree, branch, slug)
        if self.task is not None and self.task != task:
            raise ValueError('Keep both roles on the same task worktree, branch and dispatch')
        handoff = tree / '.agent-delivery/dispatch' / (slug + '.md')
        if not bounded_file(handoff, tree):
            raise ValueError('A current scoped dispatch is required')
        return role, task, handoff

    def dispatch(self, request, base=None):
        role, self.task, handoff = self.resolve(request)
        tree, branch, slug = self.task
        self.next_role = None  # Transport failures and unverifiable outcomes are terminal.
        connector = self.connectors[role]
        summary = handoff.with_name(slug + '.summary.md')
        audit = handoff.with_name(slug + '.audit.md')
        evidence_path = summary if role == 'implement' else audit
        previous = bounded_file(evidence_path, tree)
        refs = self.protected_refs
        tips = [self.git(self.repo, 'rev-parse', 'refs/heads/' + ref) for ref in refs]
        candidate = product_snapshot(tree, self.git) if role == 'audit' else None
        audit_base = self.git(tree, 'rev-parse', 'HEAD') if role == 'audit' else None
        if role == 'audit' and not bounded_file(summary, tree):
            raise ValueError('Audit requires the implementation summary')
        skill = 'delivery-' + role
        skill_file = tree / connector.skill_directory / skill / 'SKILL.md'
        pinned = bounded_file(skill_file, tree)
        canonical = Path(__file__).resolve().parent.parent / 'skills' / skill / 'SKILL.md'
        if not pinned or pinned != canonical.read_bytes():
            raise ValueError('The delegated skill must match the pinned source')
        skill_instruction = f'Use the pinned {skill} skill from {skill_file}'
        if connector.product == 'claude-code':
            skill_instruction = launcher.skill_instruction('claude', role)
        # Verify on the host before giving the benchmark any credit. The calling
        # launcher may reject a reply after the host has written its records.
        state = launcher.task_state(role, tree, slug, bridge_launch=request.get("launch_id") if base is not None else None)
        expected = self.expected_task or slug
        if slug != expected or launcher.pinned_source(state['pin']) != ('BACKLOG.md', expected):
            raise ValueError(f'Benchmark requires the pinned task BACKLOG.md#{expected}')
        if role == 'audit':
            launcher.prepare_closure(state, no_commit=request.get('no_commit') is True)
        if 'launch_id' in request:
            if base is None:
                raise ValueError('Launcher requests require an acknowledgement channel')
            if request.get('candidate') != state.get('candidate_id'):
                raise ValueError('Launcher and bridge disagree on the candidate')
            state['launch_id'] = request['launch_id']
        prompt = launcher.role_prompt(role, skill_instruction, handoff, tree, branch, state)
        delivery_manifest = None
        if self.host_skill_delivery:
            if connector.product != 'codex-cli':
                raise ValueError('host-pinned-v1 supports Codex bridge roles only')
            prompt, delivery_manifest = skill_delivery.build_prompt(
                prompt, {skill: pinned}, role=role,
                binding={'launch_id': state['launch_id'], 'slug': slug,
                         'candidate': state.get('candidate_id') if role == 'audit' else None})
        folder = self.raw / 'delegation' / f'{len(self.records) + 1:02d}-{role}'
        folder.mkdir(parents=True)
        (folder / 'agent-input.txt').write_text(prompt)
        log = folder / 'agent.jsonl'
        record = {'role': role, 'provider': connector.provider, 'product': connector.product,
                  'requested_settings': connector.settings, 'verified': False, 'worktree': str(tree)}
        self.records.append(record)
        try:
            launcher.claim_bridge_transition(state)
            command = connector.launch(self.repo, self.root, prompt)
            if delivery_manifest:
                skill_delivery.assert_actual_command(command, prompt, delivery_manifest)
            stage = self.run_stage(command, self.root, self.deadline, log, cancel=self.stop)
            record['stage'] = stage
            status = {'started_at': stage['started_at']}
            observed = self.collect(connector, log, stage, status)
            root = next((session for session in (status.get('usage') or {}).get('sessions', [])
                         if not session.get('parent_thread_id')), {})
            model = observed.get('model_id')
            if connector.product == 'codex-cli':
                settings = connector.recorded_roles(root.get('thread_id')).get('coordinator', [])
                if settings == [connector.settings]:
                    model = settings[0]['model']
            native_session = root.get('thread_id')
            calls = [call for call in observed.get('workflow_trace') or [] if not call.get('session')]
            if not any(call['skill'] == skill for call in calls) and connector.product == 'claude-code':
                read = pinned_read(log, skill_file, pinned.decode().strip())
                if read:
                    calls.append(read)
            calls = [dict(call, session=native_session, role='/root/' + role) for call in calls]
            record.update(observed_model=model, usage=status.get('usage'), calls=calls, session=native_session,
                          interruptions=observed.get('interruptions'), native_delegation=observed.get('delegation'),
                          observed_role_settings=observed.get('observed_role_settings'))
            host_delivered = False
            if delivery_manifest:
                delivered = skill_delivery.finish(delivery_manifest, command, prompt, stage, observed,
                                                  status.get('usage'))
                record['host_skill_delivery'] = delivered
                host_delivered = skill_delivery.receipt_agrees(delivered, role, native_session,
                                                               delivery_manifest['binding'])
            required_skill_evidence = (host_delivered if self.host_skill_delivery else
                                       any(call['skill'] == skill for call in calls))
            if (stage['status'] != 'passed' or observed.get('launcher_blocker')
                    or not observed.get('completed_agent_turn') or not native_session
                    or not required_skill_evidence
                    or observed.get('approval_requested') or observed.get('prose_approval_request')
                    or model != connector.settings['model']
                    or any(row.get('parent_thread_id') for row in (record['usage'] or {}).get('sessions', []))):
                raise ValueError(observed.get('launcher_blocker') or
                                 f'{role} completion, model or required skill could not be verified')
            launcher.check_protected(state)
            if tips != [self.git(self.repo, 'rev-parse', 'refs/heads/' + ref) for ref in refs]:
                raise ValueError('A delegated session moved an integration or promotion branch')
            if self.git(tree, 'branch', '--show-current') != branch:
                raise ValueError('A delegated session changed the task branch')
            outcome = bounded_file(evidence_path, tree)
            if not outcome or outcome == previous:
                raise ValueError(f'{role} did not leave a fresh handoff')
            (folder / evidence_path.name).write_bytes(outcome)
            commit = None
            if role == 'audit':
                text = outcome.decode(errors='replace')
                verdict = audit_verdict(text)
                head = self.git(tree, 'rev-parse', 'HEAD')
                if verdict == 'accepted' and (head != audit_base or audit_candidate(text)):
                    def resolve_commit(sha):
                        return self.git(tree, 'rev-parse', '--verify', sha + '^{commit}')

                    if self.git(tree, 'status', '--porcelain'):
                        raise ValueError('Accepted feature worktree still contains uncommitted changes')
                    after = product_snapshot(tree, self.git)
                    changed = sorted(path for path in candidate.keys() | after.keys()
                                     if candidate.get(path) != after.get(path))
                    if changed:
                        raise ValueError('Accepted audit changed the candidate: ' + ', '.join(changed))
                    parents = self.git(tree, 'rev-list', '--parents', '-n', '1', head).split()
                    closure = head if parents == [head, audit_base] else None
                    commit = verified_audit_commit(text, log, connector.product, resolve_commit,
                                                   closure_commit=closure)
                    if commit != head:
                        raise ValueError('Accepted audit did not identify the current feature commit')
            verified = launcher.verify_outcome(state)
            if state['outcome'] != outcome:
                raise ValueError('Handoff changed during verification')
            if role == 'audit' and (verified['verdict'] != verdict or verified.get('audited_commit') != commit):
                raise ValueError('Audit verdict or closure disagrees with the launcher')
            identity = launcher.bridge_acknowledgement(state, verified)
            if base is None:
                # Direct host runs use the launcher in process.
                launcher.save_verified(state, verified)
            else:
                self.confirm(base, identity)
            record.update(identity, acknowledgement=identity)
            if role == 'implement':
                self.next_role = 'audit'
            elif verified.get('audited_commit'):
                record['audit_sha256'] = identity['handoff_sha256']
            elif verdict == 'remediation_needed' and len(self.records) == 2:
                self.next_role = 'implement'
            record['verified'] = True
            return {'status': 'completed', 'role': role, 'provider': connector.provider,
                    'handoff': str(evidence_path), 'verdict': record.get('verdict'),
                    'audited_commit': record.get('audited_commit')}
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
            record['blocker'] = str(exc)
            raise
        finally:
            (folder / 'handoff.json').write_text(json.dumps(record, indent=2) + '\n')
