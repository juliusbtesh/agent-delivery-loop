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

from audit_history import read_handoff
from claude_connector import pinned_read
from codex_usage import events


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
                 *, assignments=None, expected_task=None,
                 host_skill_delivery=False):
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
        self.stop = Event()
        self.thread = Thread(target=self.serve)
        self.seen = set()
        self.records = []
        self.expected_task = expected_task
        self.host_skill_delivery = host_skill_delivery
        self.task = None
        self.next_role = 'implement'
        # The host runs a project's checks, so only the list the fixture was seeded with is ever run.
        self.seeded_checks = self.checks_at(repo, 'HEAD')

    def checks_at(self, tree, commit):
        return launcher.git(tree, 'ls-tree', commit, '--', launcher.checks.FILE)

    def __enter__(self):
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

    def deliver(self, base, response):
        """Send the result and count it only once the calling launcher says it read it."""
        self.reply(base, response)
        while True:
            stopping = self.stop.is_set() or time.monotonic() >= self.deadline
            try:
                os.stat(base + '.ack', dir_fd=self.fd, follow_symlinks=False)
                return
            except FileNotFoundError:
                if stopping:
                    raise ValueError('The launcher stopped waiting before it read the reply') from None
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
                    self.dispatch(request, base)
                except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
                    try:
                        self.reply(base, {'status': 'blocked', 'reason': str(exc)})
                    except OSError:
                        continue
            self.stop.wait(.05)

    def resolve(self, request):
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
        connector, provider = self.connectors[role], self.assignments[role]
        summary = handoff.with_name(slug + '.summary.md')
        evidence_path = summary if role == 'implement' else handoff.with_name(slug + '.audit.md')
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
        # The host runs the launcher's own steps, so the benchmark measures what a user's run does.
        state = launcher.open_task(str(tree), slug, pin=role == 'implement')
        expected = self.expected_task or slug
        if slug != expected or state['task']['task_source'] != 'BACKLOG.md':
            raise ValueError(f'Benchmark requires the task {expected} tracked in BACKLOG.md')
        if self.checks_at(tree, state['task']['base']) != self.seeded_checks:
            raise ValueError('The task lists checks the fixture was not seeded with; the host does not run them')
        ctx = None
        if role == 'implement':
            launcher.prepare_implement(state)
        else:
            ctx = launcher.begin_review(state, no_commit=request.get('no_commit') is True)
            if failed := launcher.reject_failed_checks(state, ctx):
                self.next_role = 'implement'
                response = {'status': 'completed', 'role': role, 'provider': connector.provider,
                            'handoff': str(evidence_path), 'verdict': failed['verdict'], 'audited_commit': None}
                if base is not None:
                    self.deliver(base, response)
                return response
        launcher.seal(state)
        prompt = launcher.role_prompt(role, skill_instruction, state, ctx)
        delivery_manifest = None
        if self.host_skill_delivery:
            if connector.product != 'codex-cli':
                raise ValueError('host-pinned-v1 supports Codex bridge roles only')
            prompt, delivery_manifest = skill_delivery.build_prompt(
                prompt, {skill: pinned}, role=role,
                binding={'launch_id': state['launch_id'], 'slug': slug,
                         'candidate': ctx['candidate'] if ctx else None})
        folder = self.raw / 'delegation' / f'{len(self.records) + 1:02d}-{role}'
        folder.mkdir(parents=True)
        (folder / 'agent-input.txt').write_text(prompt)
        log = folder / 'agent.jsonl'
        record = {'role': role, 'provider': connector.provider, 'product': connector.product,
                  'requested_settings': connector.settings, 'verified': False, 'worktree': str(tree)}
        self.records.append(record)
        try:
            launcher.check_agent_config(state)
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
            launcher.check_integrity(state)
            output = log.read_text(errors='replace')
            if role == 'implement':
                outcome = launcher.complete_implement(state, native_session,
                                                      launcher.final_message(provider, output))
            else:
                verdict, problem = launcher.review.parse(launcher.final_answer(provider, output))
                if not verdict:
                    raise ValueError('The review answer could not be read: ' + problem)
                outcome = launcher.complete_review(state, ctx, verdict, native_session)
            evidence = bounded_file(evidence_path, tree)
            if not evidence:
                raise ValueError(f'{role} did not leave a handoff')
            (folder / evidence_path.name).write_bytes(evidence)
            identity = {'launch_id': state['launch_id'], 'role': role, 'slug': slug, 'round': outcome['round'],
                        'worktree': str(tree), 'branch': branch, 'candidate': outcome['candidate'],
                        'handoff_sha256': hashlib.sha256(evidence).hexdigest(),
                        'verdict': outcome.get('verdict'), 'closure': outcome.get('closure'),
                        'audited_commit': outcome.get('audited_commit')}
            response = {'status': 'completed', 'role': role, 'provider': connector.provider,
                        'candidate': identity['candidate'], 'handoff': str(evidence_path),
                        'verdict': identity['verdict'],
                        'audited_commit': identity['audited_commit'], 'follow_ups': outcome['follow_ups']}
            if base is not None:
                self.deliver(base, response)
            record.update(identity, acknowledgement=identity)
            if role == 'implement':
                self.next_role = 'audit'
            elif identity['audited_commit']:
                record['audit_sha256'] = identity['handoff_sha256']
            elif identity['verdict'] == 'remediation_needed' and len(self.records) == 2:
                self.next_role = 'implement'
            record['verified'] = True
            return response
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
            record['blocker'] = str(exc)
            raise
        finally:
            (folder / 'handoff.json').write_text(json.dumps(record, indent=2) + '\n')
