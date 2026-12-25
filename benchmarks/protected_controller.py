"""Private host-mediated bounded controller. No direct CLI authentication.

Only a trusted owner coordinator may construct this object. Host hooks are
registered, independently reviewed native-capture and fixed-check implementations,
never selected by a model or manifest path. This module does not supply an
authenticated cross-process transport or claim native skill/audit/closure credit.
"""
from dataclasses import dataclass, replace
from contextlib import contextmanager
from pathlib import Path
import fcntl
import hashlib
import inspect
import os
import stat
import time
import threading
from uuid import uuid4

import check_request as checks
import inference_proposal as proposal
import read_broker as broker
import role_snapshot_adapter as roles
import safe_read as safe

PROTOCOL = "protected-host-role/1"
CONTROLLER = "protected-host-role-v1"


def require(ok, message):
    broker.need(ok, "Changed", message)


def sha(raw):
    return broker.sha(raw)


def canon(value):
    return broker.canon(value)


def repo_identity(adapter):
    """Descriptor-checked current linked metadata identity, not a caller label."""
    b = adapter.broker
    with safe.directory(b.common) as fd:
        st = os.fstat(fd)
        return sha(canon([str(b.common), st.st_dev, st.st_ino]))


def snapshot_key(view):
    return (view.manifest_id, view.semantic_id, view.generation, view.candidate_id,
            view.head, view.refs, view.launch, view.phase, view.round)


@dataclass(frozen=True)
class NativeCapture:
    """Trusted host supervisor's observation, not a provider-supplied receipt."""
    raw: bytes
    exit_code: int
    custody_complete: bool
    launch: str
    prompt_sha256: str
    duration_ns: int
    custody_evidence_sha256: str | None = None


@dataclass(frozen=True)
class HostRuntime:
    """Host-only reviewed callables. A pin is not proof of runtime confinement.

    capture receives only a sealed proposal context and a finite timeout.
    check receives a registered ID and bounded immutable data bytes, never a
    model command or checkout path. The owner host must pin and inspect actual
    implementations, prove subscription/no-overage/no-tool execution and
    descendant custody, and authorize data egress before calling run_role.
    """
    native_source_sha256: str
    check_source_sha256: str
    capture: object
    check: object
    native_profile_sha256: str | None = None


@dataclass(frozen=True)
class Task:
    adapter: roles.StagedRoleAdapter
    registry: checks.Registry
    journal: Path
    typed_journal: Path
    initial_manifest: str
    structural_budget_seconds: int | None = None


@dataclass(frozen=True)
class Prepared:
    grant: object
    task: Task
    context: proposal.ProposalContext
    prior: checks.Ref | None


class RoleJournal:
    """Single owner-coordinator, conservative unresolved marker; no replay/reclaim."""
    def __init__(self, path):
        self.path = broker.canonical_dir(path)
        with safe.directory(self.path) as fd:
            s = os.fstat(fd)
            require(s.st_uid == os.getuid() and not s.st_mode & 0o077, "nonprivate role journal")
            self.identity = safe.fingerprint(s)[:2] + (s.st_uid, s.st_mode)

    @contextmanager
    def lock(self):
        with safe.directory(self.path) as fd:
            s = os.fstat(fd)
            require(self.identity == safe.fingerprint(s)[:2] + (s.st_uid, s.st_mode),
                    "role journal replaced")
            lock = os.open("coordinator.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                st = os.fstat(lock)
                require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid()
                        and not st.st_mode & 0o077, "unsafe role journal lock")
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                yield fd
            finally:
                os.close(lock)

    def reserve(self, fd, prepared):
        v = prepared.context.snapshot
        key = sha(canon([v.tree_path, v.slug, v.phase, v.round]))
        require(not checks._exists(fd, "active") and not checks._exists(fd, "phase-" + key)
                and not checks._exists(fd, "launch-" + v.launch), "unresolved or consumed role")
        raw = canon({"protocol": PROTOCOL, "kind": "role-reserved", "job": prepared.grant.job_id,
                     "manifest": v.manifest_id, "generation": v.generation, "launch": v.launch,
                     "round": v.round, "phase": v.phase,
                     "binding": sha(prepared.context.binding_bytes)})
        for name in ("active", "phase-" + key, "launch-" + v.launch):
            checks._new(fd, name, raw)
        return key

    def finish(self, fd, key, store, result):
        ref = checks.seal(store, result)
        checks._new(fd, "result-" + key, canon(ref.value()))
        os.unlink("active", dir_fd=fd); os.fsync(fd)
        return ref


def atomic_replace(tree, name, before_sha, data):
    """Exact existing single nonexecutable file; never a created/deleted file."""
    require(type(data) is bytes and 0 < len(data) <= proposal.MAX_FILE, "replacement budget")
    # FileRef validation denies dot/control paths. This controller supports data only.
    require(name.endswith((".txt", ".json")), "only ordinary text data supported")
    path = tree / name
    prior, identity, mode = safe.read_regular(path, root=tree, cap=proposal.MAX_FILE)
    require(mode == "100644" and sha(prior) == before_sha, "stale source")
    with safe.directory(path.parent) as fd:
        require(safe.fingerprint(os.stat(path.name, dir_fd=fd, follow_symlinks=False)) == identity,
                "source identity drift")
        tmp = ".adl-protected-" + uuid4().hex
        handle = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(handle, "wb") as stream:
                os.fchmod(stream.fileno(), stat.S_IMODE(identity[5]))
                stream.write(data); stream.flush(); os.fsync(stream.fileno())
            require(safe.fingerprint(os.stat(path.name, dir_fd=fd, follow_symlinks=False)) == identity,
                    "source changed before replace")
            os.replace(tmp, path.name, src_dir_fd=fd, dst_dir_fd=fd); os.fsync(fd)
        finally:
            if checks._exists(fd, tmp):
                os.unlink(tmp, dir_fd=fd)
    actual, _, mode = safe.read_regular(path, root=tree, cap=proposal.MAX_FILE)
    require(actual == data and mode == "100644", "post-replacement verification failed")


class ProtectedController:
    """Trusted in-process narrow executable adapter; external CLI remains held."""
    def __init__(self, registration, tasks, runtime, *, owner_runtime_pin, manifest_ref):
        # Import exact launcher sibling contract through the existing trusted
        # benchmark loader, keeping one class identity shared with ordinary entry.
        from delegate import protected_capability as cap
        require(type(registration) is cap.Registration and manifest_ref == registration.manifest_sha256,
                "unregistered capability")
        require(registration.controller.name == CONTROLLER and
                registration.controller.source_sha256 == sha(Path(__file__).read_bytes()),
                "controller source differs from owner pin")
        require(type(runtime) is HostRuntime and callable(runtime.capture) and callable(runtime.check)
                and all(checks.digest(s) for s in (runtime.native_source_sha256, runtime.check_source_sha256)),
                "unregistered trusted host runtime")
        require(type(tasks) is dict and set(tasks) == {g.worktree for g in registration.grants},
                "unregistered or missing task adapters")
        for hook, expected in ((runtime.capture, runtime.native_source_sha256),
                               (runtime.check, runtime.check_source_sha256)):
            source = inspect.getsourcefile(hook)
            require(source is not None, "no reviewed host hook source")
            path = Path(source).resolve(strict=True)
            raw, _, _ = safe.read_regular(path, root=path.parent, cap=1_000_000)
            require(sha(raw) == expected, "host hook source differs from reviewed pin")
        require(runtime.native_profile_sha256 is None or checks.digest(runtime.native_profile_sha256),
                "invalid native profile pin")
        if runtime.native_profile_sha256 is not None:
            require(getattr(getattr(runtime.capture,"__self__",None),"profile_sha256",None) ==
                    runtime.native_profile_sha256, "native driver profile differs from owner pin")
        owner_fields=[manifest_ref, runtime.native_source_sha256, runtime.check_source_sha256,
                      runtime.native_profile_sha256, sorted((k,t.initial_manifest) for k,t in tasks.items()),
                      "owner-authorized-bounded-native-egress"]
        structural={k:t.structural_budget_seconds for k,t in tasks.items() if t.structural_budget_seconds is not None}
        require(all(type(v) is int and 0<v<=3600 for v in structural.values()),
                "invalid cumulative structural budget")
        if structural:
            require(checks.digest(runtime.native_profile_sha256),"explicit protected native profile required for R3")
            owner_fields.append(["explicit-r3-data-only",sorted(structural.items())])
        require(owner_runtime_pin == sha(canon(owner_fields)), "owner runtime/snapshot pin mismatch")
        # Host-supplied adapters already constructed from reviewed owner paths.
        for path, task in tasks.items():
            pair = [g for g in registration.grants if g.worktree == path]
            fields = ("slug","repository_sha256","task_pin_sha256","policy_sha256",
                      "spec_sha256","check_registry_sha256","files")
            require(len(pair)==2 and {g.role for g in pair}=={"implement","audit"} and
                    all(getattr(pair[0],k)==getattr(pair[1],k) for k in fields),
                    "implementation/audit registration scope differs")
            require(type(task) is Task and type(task.adapter) is roles.StagedRoleAdapter and
                    type(task.registry) is checks.Registry and str(task.adapter.broker.tree) == path,
                    "foreign or unsupported adapter")
            b = task.adapter.broker
            for target in (task.journal, task.typed_journal):
                p = broker.canonical_dir(target)
                require(all(not p.is_relative_to(x) and not x.is_relative_to(p)
                            for x in (b.worker, b.store.path)), "journal overlaps worker or evidence")
            require(task.journal != task.typed_journal, "overlapping role and typed journal")
        require(len({p for t in tasks.values() for p in (t.journal,t.typed_journal)}) == 2*len(tasks),
                "shared task journal")
        self.registration, self.tasks, self.runtime = registration, dict(tasks), runtime
        self.manifest_ref = manifest_ref
        self.owner_runtime_pin = owner_runtime_pin
        self.priors = {}
        self.sessions = set()
        self.audit_records = {}
        self.native_captures = {}
        self._lease = None
        self._state_lock = threading.RLock()
        self._parallel_abort = None
        self._parallel_cap = 1
        self.structural_deadlines={k:time.monotonic()+v for k,v in structural.items()}
        self.structural_in_progress=set()
        self.structural_records={}

    def structural_remaining(self, tree):
        require(self._parallel_abort is None and tree in self.structural_deadlines,
                "R3 structural operation requires its separate serial owner host")
        value=self.structural_deadlines[tree]-time.monotonic()
        require(value>0,"original cumulative R3 budget exhausted")
        return value

    def enable_parallel(self, cap):
        """Trusted scheduler only; explicit owner plan/pin checked upstream."""
        with self._state_lock:
            require(self._lease is None and self._parallel_abort is None and not self.structural_deadlines and
                    type(cap) is int and 2<=cap<=self.registration.session_limit,
                    "parallel host already used, structural scope present, or exceeds registration")
            self._parallel_cap = cap
            self._parallel_abort = threading.Event()
            return self._parallel_abort

    def halt_parallel(self):
        if self._parallel_abort is not None:
            self._parallel_abort.set()

    def _owns_lease(self, grant, lease, run):
        with self._state_lock:
            expected=(grant,lease,run)
            if self._parallel_abort is None:
                return self._lease == expected
            return type(self._lease) is dict and self._lease.get(grant.repository_sha256)==expected

    def claim(self, grant, lease, run):
        with self._state_lock:
            require(grant in self.registration.grants and type(lease) is str and len(lease)==32 and
                    type(run) is str and len(run)==32, "no exclusive scheduler lease")
            if self._parallel_abort is None:
                require(self._lease is None,"no exclusive scheduler lease")
                self._lease = (grant, lease, run)
                return
            require(not self._parallel_abort.is_set(),"parallel custody halted")
            active={} if self._lease is None else self._lease
            require(type(active) is dict and len(active)<self._parallel_cap and
                    grant.repository_sha256 not in active,"repository/global session lease unavailable")
            active[grant.repository_sha256]=(grant,lease,run)
            self._lease=active

    def release(self, grant, lease, run):
        with self._state_lock:
            require(self._owns_lease(grant,lease,run),"foreign scheduler lease")
            if self._parallel_abort is None:
                self._lease=None
            else:
                del self._lease[grant.repository_sha256]
                if not self._lease:self._lease=None

    def _current(self, grant, task, *, phase=None):
        adapter = task.adapter
        view = adapter.capture()
        full = checks.all_refs(adapter)
        confirm = adapter.capture()
        require(snapshot_key(view) == snapshot_key(confirm) and full == view.refs == checks.all_refs(adapter),
                "full-ref or live snapshot drift")
        view.verify(phase=phase) if phase else view.verify()
        require(view.tree_path == grant.worktree and view.slug == grant.slug and
                repo_identity(adapter) == grant.repository_sha256 and adapter.profile.quality_opt_in,
                "wrong task/repository identity")
        p = ".agent-delivery/dispatch/" + view.slug
        pin = "info/adl-task-pins/" + adapter.broker.own.name + "--" + view.slug + ".json"
        pinraw = view.lookup("common", pin)
        pinobj = proposal.quality.parse(pinraw)
        require(sha(pinraw) == grant.task_pin_sha256 and type(pinobj) is dict and
                (pinobj.get("worktree"), pinobj.get("branch"), pinobj.get("slug")) ==
                (view.tree_path, view.branch, view.slug), "task source pin differs from owner registration")
        policy = view.lookup("product", "ADL_POLICY.json")
        spec = view.lookup("protocol", p + ".quality.json")
        require(sha(policy) == grant.policy_sha256 and sha(spec) == grant.spec_sha256 and
                task.registry.ref.sha256 == grant.check_registry_sha256, "policy/spec/registry drift")
        proposal.quality.policy_from(policy)
        matrix = proposal.quality.dispatch_from(spec, sha(policy))
        cases = {c["id"]: c for c in matrix["cases"]}
        task.registry.verify(view._store, cases)
        require(set(cases) == {x.id for x in task.registry.checks} and
                all(x.executor_sha256 == self.runtime.check_source_sha256 for x in task.registry.checks),
                "registered case executor mismatch")
        # R3 is opt-in for a pinned one-file data-only owner scope. R2 and
        # code execution remain unsupported. Round two is host-selected only.
        if matrix["risk"]=="R3":
            self.structural_remaining(grant.worktree)
            require((view.round==1 and not adapter.profile.structural) or
                    (view.round==2 and adapter.profile.structural and grant.worktree in self.structural_in_progress),
                    "unapproved R3 round/transition")
        else:
            require(matrix["risk"] in ("R0","R1") and view.round==1 and not adapter.profile.structural,
                    "unsupported risk, round or structural remediation")
        require(len(grant.files) == 1 and all(n.endswith((".txt", ".json")) for _, n in grant.files),
                "only one existing ordinary data file is supported")
        return view, matrix

    def topology(self, tree):
        """Full scheduler validation may call only this pinned host resolver."""
        grants = [g for g in self.registration.grants if g.worktree == str(tree)]
        require(grants and str(tree) in self.tasks, "unregistered worktree")
        task = self.tasks[str(tree)]
        view, _ = self._current(grants[0], task)
        require(all(g.repository_sha256 == grants[0].repository_sha256 and g.slug == view.slug for g in grants),
                "conflicting repository scope")
        b = task.adapter.broker
        return {"repository": "r-" + grants[0].repository_sha256[:40],
                "common_dir": str(b.common), "git_dir": str(b.own)}

    def _prepare(self, grant, *, evidence=(), prior=None):
        task = self.tasks[grant.worktree]
        phase = proposal.PHASE[grant.role]
        view, matrix = self._current(grant, task, phase=phase)
        require(grant.provider == "claude" and grant.model in proposal.MODELS and grant.effort == "medium",
                "unsupported verified provider/model/effort")
        if grant.role == "implement":
            require(view.manifest_id == task.initial_manifest, "initial source differs from owner snapshot")
        files = tuple(proposal.FileRef(i, n, grant.role == "implement") for i, n in grant.files)
        skill_path = Path(proposal.__file__).resolve().parent.parent / "skills" / ("delivery-" + grant.role) / "SKILL.md"
        ctx = proposal.prepare(view, grant.role, grant.model, files, tuple(sorted(c["id"] for c in matrix["cases"])),
                               brief="Owner-registered bounded data task. Follow exact acceptance cases and scope.",
                               skill=skill_path.read_bytes(), evidence=evidence)
        return Prepared(grant, task, ctx, prior)

    def _observe(self, prepared, fd, *, max_timeout=None):
        grant, ctx = prepared.grant, prepared.context
        current, _ = self._current(grant, prepared.task, phase=ctx.snapshot.phase)
        require(snapshot_key(current) == snapshot_key(ctx.snapshot), "stale role before native call")
        cap = grant.timeout_seconds if max_timeout is None else min(grant.timeout_seconds, max_timeout)
        if grant.worktree in self.structural_deadlines:cap=min(cap,int(self.structural_remaining(grant.worktree)))
        require(type(cap) is int and 0 < cap <= 3600, "invalid native timeout")
        require(self._parallel_abort is None or not self._parallel_abort.is_set(),
                "parallel custody halted before native call")
        started = time.monotonic_ns()
        observed = self.runtime.capture(ctx, cap)
        elapsed = time.monotonic_ns() - started
        require(type(observed) is NativeCapture and type(observed.exit_code) is int and observed.exit_code == 0
                and observed.custody_complete is True and observed.launch == ctx.snapshot.launch
                and observed.prompt_sha256 == ctx.payload_sha256 and
                type(observed.duration_ns) is int and 0 < observed.duration_ns <= elapsed <= (cap + 2)*10**9,
                "unknown native capture/custody or deadline")
        current, _ = self._current(grant, prepared.task, phase=ctx.snapshot.phase)
        require(snapshot_key(current) == snapshot_key(ctx.snapshot), "role mutated protected state")
        sealed = proposal.seal_plan(ctx, observed.raw)
        plan = proposal.verify_plan(ctx, sealed)
        with self._state_lock:
            require(plan["session"] not in self.sessions, "reused native session")
            # Persistent launch/session name also refuses replay within task journal.
            checks._new(fd, "session-" + sha(plan["session"].encode()), canon({"session": plan["session"],
                        "launch": ctx.snapshot.launch, "proposal": sealed.sha256}))
            self.sessions.add(plan["session"])
            if self.runtime.native_profile_sha256 is not None:
                require(checks.digest(observed.custody_evidence_sha256), "missing host capture custody evidence")
            self.native_captures[ctx.snapshot.launch] = observed
        return sealed, plan

    def _facts(self, prepared, after, matrix):
        grant, task = prepared.grant, prepared.task
        file_id, name = grant.files[0]
        data = after.lookup("product", name, cap=proposal.MAX_FILE)
        facts = []
        for case in sorted(matrix["cases"], key=lambda x:x["id"]):
            registered = task.registry.one(case["id"])
            # No check command, paths, or executable supplied by provider. The
            # owner-registered trusted check implementation knows exact IDs.
            if grant.worktree in self.structural_deadlines:self.structural_remaining(grant.worktree)
            start = time.monotonic_ns()
            result = self.runtime.check(registered.id, file_id, data)
            duration = time.monotonic_ns() - start
            if grant.worktree in self.structural_deadlines:self.structural_remaining(grant.worktree)
            require(type(result) is bool, "registered check lacks finite boolean result")
            raw = canon({"protocol": PROTOCOL, "kind": "host-registered-check-observation",
                         "case": registered.id, "executor_sha256": registered.executor_sha256,
                         "registry": task.registry.ref.value(), "candidate": after.candidate_id,
                         "manifest": after.manifest_id, "source": sha(data), "passed": result,
                         "duration_ns": duration})
            ref = checks.Ref(after._store.put(raw), len(raw))
            facts.append((registered.id, result, ref, sha(canon([after.launch, registered.id, ref.value()]))))
        return tuple(facts)

    def run_role(self, grant, *, lease, run, max_timeout=None):
        """Actual host-mediated observed proposal, bounded single data apply/check.

        The trusted runtime enforces real native process isolation and no-overage;
        no provider is launched by registration/plan validation. No Git closure.
        """
        require(grant in self.registration.grants and self._owns_lease(grant,lease,run),
                "foreign or unleased role grant")
        task = self.tasks[grant.worktree]
        journal = RoleJournal(task.journal)
        adapter = task.adapter
        require(adapter.profile.round==1,"round-two selected correction only through owner structural adapter")
        with journal.lock() as fd:
            require(not checks._exists(fd, "active"), "unresolved prior role")
            if grant.role == "implement":
                prepared = self._prepare(grant)
                key = journal.reserve(fd, prepared)
                sealed, plan = self._observe(prepared, fd, max_timeout=max_timeout)
                ctx = prepared.context; before = ctx.snapshot
                require(len(plan["plan"]) == 1, "only one data replacement supported")
                edit = plan["plan"][0]
                data = before._store.get(edit["new_blob"], edit["size"])
                current, matrix = self._current(grant, task, phase="before_implement")
                require(snapshot_key(current) == snapshot_key(before), "stale implementation before apply")
                base_map = before.candidate_map()
                proposed_map = dict(base_map)
                blob = hashlib.new(before.object_format, f"blob {len(data)}\0".encode()+data).hexdigest()
                proposed_map[edit["name"]] = ("100644", blob)
                policy = proposal.quality.policy_from(before.lookup("product", "ADL_POLICY.json"))
                risk, changed = proposal.quality.risk_for(policy, matrix, base_map, proposed_map)
                require((risk<=1 or risk==3 and matrix["risk"]=="R3" and grant.worktree in self.structural_deadlines)
                        and changed==[edit["name"]],"raised or unsupported risk floor")
                atomic_replace(adapter.broker.tree, edit["name"], edit["before_sha256"], data)
                with safe.directory(adapter.broker.tree / ".agent-delivery" / "dispatch") as note:
                    checks._new(note, grant.slug+".summary.md",
                                ("# Protected host implementation observation\nHandoff ID: "+before.launch+
                                 "\nNo native skill, audit or closure authority.\n").encode())
                adapter.use_profile(replace(adapter.profile, phase="after_implement"))
                after, _ = self._current(grant, task, phase="after_implement")
                a,b=before.candidate_map(),after.candidate_map()
                require({n for n in a.keys()|b.keys() if a.get(n)!=b.get(n)} == {edit["name"]}
                        and after.refs == before.refs and after.generation == before.generation
                        and after.head == before.head and after.lookup("product", edit["name"]) == data,
                        "post-apply product/refs drift")
                facts = self._facts(prepared, after, matrix)
                confirm, _ = self._current(grant, task, phase="after_implement")
                require(snapshot_key(confirm) == snapshot_key(after), "check changed source")
                result = {"protocol": PROTOCOL, "kind": "implementation-observation",
                          "candidate": after.candidate_id, "semantic": after.semantic_id,
                          "manifest": after.manifest_id, "generation": after.generation, "head": after.head,
                          "refs": sha(canon(after.refs)), "proposal": sealed.sha256,
                          "session": plan["session"], "facts": [[i,p,r.value(),e] for i,p,r,e in facts],
                          "authority": False, "closure": False}
                ref = journal.finish(fd, key, after._store, result)
                self.priors[grant.worktree] = (ref, after, facts, key, ctx, sealed)
                # Fresh audit context only after exact observed implementation.
                adapter.use_profile(replace(adapter.profile, phase="before_audit", launch=uuid4().hex))
                audit_view, _ = self._current(grant, task, phase="before_audit")
                require(audit_view.semantic_id == after.semantic_id and audit_view.refs == after.refs,
                        "audit transition changed source")
                return {"status":"implementation_candidate","receipt":ref.value(),"authority":False}
            # Only current in-process prior; restart/unknown state deliberately holds.
            require(grant.worktree in self.priors, "missing current implementation observation")
            prior, after, facts, prior_key, impl_ctx, impl_seal = self.priors[grant.worktree]
            pointer, _, _ = safe.read_regular(journal.path/("result-"+prior_key),root=journal.path,cap=65536)
            require(pointer == canon(prior.value()), "implementation journal pointer drift")
            view, _ = self._current(grant, task, phase="before_audit")
            require(view.semantic_id == after.semantic_id and view.candidate_id == after.candidate_id
                    and view.refs == after.refs and view.generation == after.generation,
                    "audit source differs from implementation observation")
            evidence = tuple(proposal.EvidenceRef("obs-"+i, i, r.sha256, r.size) for i, _, r, _ in facts)
            prepared = self._prepare(grant, evidence=evidence, prior=prior)
            binding = checks.capture(adapter, task.registry, prior)
            link = checks.prebind_inference(prepared.context, binding)
            key = journal.reserve(fd, prepared)
            journal2 = checks.Journal(task.typed_journal)
            by_id = {i:(passed,ref,execution) for i,passed,ref,execution in facts}
            for i, (passed, ref, execution) in by_id.items():
                obs = checks.seal(view._store, checks.observation_value(binding, i, ref, passed, execution))
                journal2.register_observed(adapter, binding, i, obs)
            audit_ctx = prepared.context
            audit_started = time.monotonic()
            sealed, plan = self._observe(prepared, fd, max_timeout=max_timeout)
            initial_proposal = sealed.sha256
            initial_session = plan["session"]
            initial_ctx, initial_seal, initial_prebind = prepared.context, sealed, link
            current_binding, current_prebind = binding, link
            verdict = plan["plan"]["verdict"]
            delivery_ref = None
            if verdict == "request_checks":
                request = checks.from_inference_plan(prepared.context, sealed, binding, link)
                requested = plan["plan"]["requested_checks"]
                delivery_ref, delivered = journal2.resolve(adapter, binding, request)
                fresh, delivery = journal2.continue_audit(adapter, binding, delivery_ref)
                # Deliver actual typed receipt, retaining original observations.
                require(fresh.prior == delivery_ref, "typed continuation prior changed")
                extra = tuple(proposal.EvidenceRef("delivery-"+i, i, delivery_ref.sha256, delivery_ref.size)
                              for i in requested)
                follow = self._prepare(grant, evidence=evidence+extra, prior=delivery_ref)
                require(snapshot_key(follow.context.snapshot) == snapshot_key(fresh.snapshot),
                        "fresh audit context differs from typed continuation")
                from protected_closure import continuation_marker
                delivered_record = journal2.verify_staged_continuation(adapter,binding,delivery_ref,fresh)
                follow = replace(follow,context=proposal.prepare(follow.context.snapshot,grant.role,grant.model,
                    follow.context.files,follow.context.checks,
                    brief="Owner-registered bounded data task. Fresh host evidence: "+
                          continuation_marker(binding,fresh,delivery_ref,delivered_record["delivered"]),
                    skill=(Path(proposal.__file__).resolve().parent.parent/"skills/delivery-audit/SKILL.md").read_bytes(),
                    evidence=evidence+extra))
                current_binding = fresh
                current_prebind = checks.prebind_inference(follow.context,fresh)
                checks._new(fd, "launch-"+fresh.snapshot.launch,
                            canon({"prior": prior.value(), "delivery": delivery_ref.value(),
                                   "manifest": fresh.snapshot.manifest_id}))
                remaining = int(min(grant.timeout_seconds, max_timeout or grant.timeout_seconds) -
                                (time.monotonic()-audit_started))
                require(remaining > 0, "no remaining audit timeout")
                sealed, plan = self._observe(follow, fd, max_timeout=remaining)
                audit_ctx = follow.context
                verdict = plan["plan"]["verdict"]
            # No authority/closure. A closure module must independently consume
            # exact originating audits + observed facts, not this status.
            all_pass = all(passed for _, passed, _, _ in facts)
            agreement = verdict == "accepted" and all_pass
            result = {"protocol": PROTOCOL, "kind": "independent-audit-observation",
                      "prior": prior.value(), "delivery": None if delivery_ref is None else delivery_ref.value(),
                      "candidate": view.candidate_id, "semantic": view.semantic_id,
                      "initial_proposal":initial_proposal, "initial_session":initial_session,
                      "proposal": sealed.sha256, "session":plan["session"], "verdict":verdict,
                      "machine_all_pass":all_pass, "consistent_pass":agreement,
                      "authority":False, "closure":False}
            ref = journal.finish(fd,key,view._store,result)
            self.audit_records[grant.worktree] = {"implementation_ctx":impl_ctx,"implementation_seal":impl_seal,
                "original_binding":binding,"binding":current_binding,"typed_journal":journal2,"delivery":delivery_ref,
                "audit_ctx":audit_ctx,"audit_seal":sealed,"audit_prebind":current_prebind,
                "previous_audit_ctx":initial_ctx if delivery_ref else None,
                "previous_audit_seal":initial_seal if delivery_ref else None,
                "previous_audit_prebind":initial_prebind if delivery_ref else None,"observation":ref}
            return {"status":"held_closure_required" if agreement else "held_review_required",
                    "receipt":ref.value(),"authority":False}
