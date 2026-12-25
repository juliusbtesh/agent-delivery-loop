"""Trusted host-only, provider-neutral nonterminal check-request lifecycle.

No executor, model, arbitrary command or role acceptance exists here. A host
must independently authenticate the registered machine-observation producer.
Sealed bytes and a private single-writer journal are not native authority.
"""
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
import fcntl
import json
import os
import re
import stat
from uuid import uuid4

import safe_read as safe
from read_broker import SnapshotFailure, need, sha, canon, canonical_dir, backend_api
from role_snapshot_adapter import StagedRoleAdapter

PROTOCOL = "adl-check-request-v1"
MAX = 65536
HEX = re.compile(r"[0-9a-f]{64}\Z")
LAUNCH = re.compile(r"[0-9a-f]{32}\Z")
ID = re.compile(r"[a-z][a-z0-9-]{0,47}\Z")


class Hold(SnapshotFailure):
    def __init__(self, reason):
        super().__init__("Changed", "check request HOLD: " + reason)


def require(condition, reason):
    if not condition:
        raise Hold(reason)


def digest(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def identifier(value):
    return type(value) is str and ID.fullmatch(value) is not None


def parse(raw):
    require(type(raw) is bytes and 0 < len(raw) <= MAX, "invalid bounded typed input")
    def pairs(items):
        out = {}
        for key, value in items:
            require(key not in out, "duplicate JSON key")
            out[key] = value
        return out
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(Hold("nonfinite JSON")))
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, Hold): raise
        raise Hold("malformed typed JSON") from exc


def exact(value, keys):
    require(type(value) is dict and set(value) == set(keys), "unexpected typed fields")


@dataclass(frozen=True)
class Ref:
    sha256: str
    size: int

    def __post_init__(self):
        require(digest(self.sha256) and type(self.size) is int and 0 < self.size <= MAX,
                "invalid immutable object reference")

    def value(self):
        return {"sha256": self.sha256, "size": self.size}

    @staticmethod
    def read(value):
        exact(value, ("sha256", "size"))
        return Ref(value["sha256"], value["size"])

    def load(self, store):
        return store.get(self.sha256, self.size)


def seal(store, value):
    data = canon(value)
    require(0 < len(data) <= MAX, "typed object exceeds bound")
    return Ref(store.put(data), len(data))


def sealed_value(store, ref):
    raw = ref.load(store)
    value = parse(raw)
    require(raw == canon(value), "stored typed object is not canonical")
    return value


@dataclass(frozen=True)
class RegisteredCheck:
    id: str
    acceptance_sha256: str
    executor_id: str
    executor_sha256: str

    def __post_init__(self):
        require(identifier(self.id) and identifier(self.executor_id) and
                digest(self.acceptance_sha256) and digest(self.executor_sha256),
                "invalid approved registered check identity")

    def value(self):
        return {"id": self.id, "acceptance_sha256": self.acceptance_sha256,
                "executor_id": self.executor_id, "executor_sha256": self.executor_sha256}


@dataclass(frozen=True)
class Registry:
    checks: tuple
    ref: Ref

    @staticmethod
    def create(store, checks):
        """Trusted host registers exact case and trusted executor digests; no command field."""
        require(type(checks) is tuple and 0 < len(checks) <= 64 and
                all(type(c) is RegisteredCheck for c in checks) and
                len({c.id for c in checks}) == len(checks), "invalid registry inventory")
        checks = tuple(sorted(checks, key=lambda c: c.id))
        return Registry(checks, seal(store, Registry.value_for(checks)))

    @staticmethod
    def value_for(checks):
        return {"protocol": PROTOCOL, "kind": "approved-check-registry",
                "checks": [c.value() for c in checks]}

    def verify(self, store, cases):
        require(type(self.ref) is Ref and type(self.checks) is tuple and 0 < len(self.checks) <= 64 and
                all(type(c) is RegisteredCheck for c in self.checks) and
                tuple(c.id for c in self.checks) == tuple(sorted({c.id for c in self.checks})),
                "invalid registry")
        require(self.ref.load(store) == canon(self.value_for(self.checks)), "registry bytes changed")
        for item in self.checks:
            require(item.id in cases and item.acceptance_sha256 == sha(canon(cases[item.id])),
                    "registered case differs from pinned acceptance")

    def one(self, check_id):
        matches = [c for c in self.checks if c.id == check_id]
        require(len(matches) == 1, "unknown or unapproved check")
        return matches[0]


def all_refs(adapter):
    # Existing immutable broker only supports branch refs. Observe every
    # namespace with its trusted direct backend; unknown refs fail closed.
    raw = backend_api.git(adapter.broker.backend, adapter.broker.tree,
                          "for-each-ref", "--format=%(refname) %(objectname)")
    try:
        rows = tuple(sorted(tuple(line.split(" ", 1)) for line in raw.decode("ascii").splitlines()))
    except UnicodeError as exc:
        raise Hold("unrecognized complete ref inventory") from exc
    require(len(rows) > 0 and len(rows) <= 256 and all(len(row) == 2 for row in rows) and
            len({row[0] for row in rows}) == len(rows), "invalid complete ref inventory")
    return rows


@dataclass(frozen=True)
class Binding:
    snapshot: object
    registry: Registry
    prior: Ref
    raw: bytes

    @property
    def value(self):
        return parse(self.raw)

    @property
    def sha256(self):
        return sha(self.raw)

    @property
    def generation_key(self):
        v = self.value
        return sha(canon([v["tree_sha256"], v["task"], v["branch"], v["round"], v["generation"]]))

    @property
    def source_sha256(self):
        # Same source and authority pins across fresh audit launch. Prior
        # receipt is bound separately so continuation can cite delivery.
        v = self.value
        for key in ("launch", "manifest", "prior_receipt"):
            v.pop(key)
        return sha(canon(v))

    @property
    def evidence_scope_sha256(self):
        return sha(canon([self.source_sha256, self.prior.value()]))

    def require_current(self, adapter):
        current = capture(adapter, self.registry, self.prior)
        require(current.raw == self.raw and current.snapshot._store == self.snapshot._store and
                current.snapshot.manifest_id == self.snapshot.manifest_id,
                "task/source/launch/prior receipt drift")


def capture(adapter, registry, prior):
    """Host-only live capture, not a supplied model claim."""
    require(type(adapter) is StagedRoleAdapter and type(registry) is Registry and type(prior) is Ref,
            "actual trusted staged adapter/registry/prior receipt required")
    require(adapter.profile.phase == "before_audit" and adapter.profile.quality_opt_in,
            "only an opted-in current audit may request checks")
    # Establish the broker's protected snapshot before any additional raw Git
    # read. Re-observe after the full-ref read; this is a trusted single-writer
    # host capture, not a concurrent hostile-worker containment boundary.
    view = adapter.capture()
    before = all_refs(adapter)
    confirm = adapter.capture()
    require(confirm.manifest_id == view.manifest_id and
            all_refs(adapter) == before == view.refs, "all-ref namespace or identity drift")
    view.verify(launch=adapter.profile.launch, phase="before_audit")
    require(digest(view.generation) and digest(view.manifest_id) and digest(view.semantic_id) and
            digest(view.candidate_id) and LAUNCH.fullmatch(view.launch) is not None and
            type(view.round) is int and 1 <= view.round <= 2, "unknown audit identity")
    prefix = ".agent-delivery/dispatch/" + view.slug
    policy = view.lookup("product", "ADL_POLICY.json")
    spec = view.lookup("protocol", prefix + ".quality.json")
    # Existing pinned quality validator, no new interpretation of risk gates.
    backend_api.quality.policy_from(policy)
    matrix = backend_api.quality.dispatch_from(spec, sha(policy))
    cases = {c["id"]: c for c in matrix["cases"]}
    registry.verify(view._store, cases)
    prior.load(view._store)  # exact prior bytes; host authenticates their authority separately
    body = {"protocol": PROTOCOL, "role": "audit", "task": view.slug, "branch": view.branch,
            "tree_sha256": sha(view.tree_path.encode()), "round": view.round,
            "launch": view.launch, "generation": view.generation, "candidate": view.candidate_id,
            "manifest": view.manifest_id, "semantic": view.semantic_id, "head": view.head,
            "all_refs_sha256": sha(canon(before)), "policy_sha256": sha(policy),
            "spec_sha256": sha(spec), "dispatch_sha256": sha(view.lookup("protocol", prefix + ".md")),
            "prior_receipt": prior.value(), "registry": registry.ref.value()}
    return Binding(view, registry, prior, canon(body))


def request_for(binding, requested):
    """Provider-neutral typed conversion. No paths, commands or findings discarded."""
    require(type(requested) in (list, tuple) and 0 < len(requested) <= 64 and
            all(identifier(i) for i in requested) and len(set(requested)) == len(requested),
            "invalid or duplicate requested IDs")
    for i in requested:
        binding.registry.one(i)
    v = binding.value
    return {"protocol": PROTOCOL, "kind": "request_checks", "binding_sha256": binding.sha256,
            "launch": v["launch"], "candidate": v["candidate"], "requested_checks": sorted(requested)}


def parse_request(binding, raw):
    obj = parse(raw)
    exact(obj, ("protocol", "kind", "binding_sha256", "launch", "candidate", "requested_checks"))
    expected = request_for(binding, obj["requested_checks"])
    require(canon(dict(obj, requested_checks=sorted(obj["requested_checks"]))) == canon(expected),
            "foreign request binding or launch")
    return expected


def _inference_link(context, binding):
    # Host attaches the stronger typed binding before the existing proposal
    # turn. Do not claim that the existing model prompt itself contained or
    # authenticated the separate registry/prior receipt fields.
    context.verify()
    require(context.role == "audit" and context.snapshot.manifest_id == binding.snapshot.manifest_id and
            context.snapshot._store == binding.snapshot._store and
            all(c.id in context.checks for c in binding.registry.checks), "foreign inference context")
    return {"protocol":PROTOCOL,"kind":"host-prebound-inference-check-request",
            "inference_binding_sha256":sha(context.binding_bytes),"prompt_sha256":context.payload_sha256,
            "check_request_binding_sha256":binding.sha256,"launch":binding.value["launch"]}


def prebind_inference(context, binding):
    """Trusted host seals linkage before dispatching the existing inference turn."""
    return seal(binding.snapshot._store, _inference_link(context,binding))


def verify_prebound_inference(context,binding,prebound):
    require(type(prebound) is Ref and prebound.load(binding.snapshot._store)==
            canon(_inference_link(context,binding)), "missing or changed prebound inference registry/prior")
    return True


def from_inference_plan(context, sealed, binding, prebound):
    """Optional adapter for existing proposal-plan-only path, not provider authority."""
    from inference_proposal import verify_plan
    verify_prebound_inference(context,binding,prebound)
    plan = verify_plan(context, sealed)
    require(plan["plan"]["verdict"] == "request_checks", "not a matching nonterminal audit proposal")
    require(plan["plan"]["findings"] == [], "cannot discard blocking findings into a check request")
    return canon(request_for(binding, plan["plan"]["requested_checks"]))


def observation_value(binding, check_id, artifact, passed, execution_id):
    """Trusted observer constructs machine result after actual registered execution.

    This does NOT execute or authenticate the producer. Only owner-side
    registered observations can be delivered by Journal; model input cannot
    register evidence or select an executor, path or command.
    """
    case = binding.registry.one(check_id)
    require(type(artifact) is Ref and type(passed) is bool and digest(execution_id),
            "invalid machine observation identity")
    artifact.load(binding.snapshot._store)
    return {"protocol": PROTOCOL, "kind": "registered-machine-observation",
            "scope_sha256": binding.evidence_scope_sha256, "registry": binding.registry.ref.value(),
            "check_id": check_id, "executor_id": case.executor_id, "executor_sha256": case.executor_sha256,
            "execution_id": execution_id, "artifact": artifact.value(), "observed_pass": passed,
            "executed": True, "authority": False, "audit_credit": False}


def verify_observation(binding, check_id, ref):
    require(type(ref) is Ref, "invalid machine observation reference")
    value = sealed_value(binding.snapshot._store, ref)
    exact(value, ("protocol", "kind", "scope_sha256", "registry", "check_id", "executor_id",
                  "executor_sha256", "execution_id", "artifact", "observed_pass", "executed",
                  "authority", "audit_credit"))
    expected = observation_value(binding, check_id, Ref.read(value["artifact"]),
                                 value["observed_pass"], value["execution_id"])
    require(ref.load(binding.snapshot._store) == canon(expected), "stale or mismatched machine observation")
    return expected


def _exists(fd, name):
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


def _new(fd, name, data):
    require(type(data) is bytes and 0 < len(data) <= MAX, "journal record size")
    out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    with os.fdopen(out, "wb") as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    os.fsync(fd)


class Journal:
    """Trusted owner-private single-writer host journal; interrupted state never reclaims."""

    def __init__(self, path):
        self.path = canonical_dir(path)
        with safe.directory(self.path) as fd:
            i = os.fstat(fd)
            require(i.st_uid == os.getuid() and not i.st_mode & 0o077, "journal not owner-private")
            self.identity = (i.st_dev, i.st_ino, i.st_uid, i.st_mode)

    @contextmanager
    def lock(self, binding):
        store = binding.snapshot._store
        worker = Path(binding.snapshot.tree_path).parent
        require(all(not self.path.is_relative_to(p) and not p.is_relative_to(self.path)
                    for p in (store.path, worker)), "journal overlaps worker or evidence store")
        with safe.directory(self.path) as fd:
            i = os.fstat(fd)
            require((i.st_dev, i.st_ino, i.st_uid, i.st_mode) == self.identity, "journal identity changed")
            lock = os.open("coordinator.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                info = os.fstat(lock)
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                        info.st_uid == os.getuid() and not info.st_mode & 0o077, "unsafe journal lock")
                try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc: raise Hold("another host owns journal") from exc
                yield fd
            finally:
                os.close(lock)

    def _read(self, fd, name):
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                info.st_uid == os.getuid() and not info.st_mode & 0o077, "unsafe journal record")
        data, identity, _ = safe.read_regular(self.path / name, root=self.path, cap=MAX)
        require(safe.fingerprint(info) == identity, "journal record changed")
        return data

    def _pointer(self, fd, name):
        raw = self._read(fd, name)
        ref = Ref.read(parse(raw))
        require(raw == canon(ref.value()), "noncanonical journal pointer")
        return ref

    def _name(self, binding, kind):
        return kind + "-" + binding.generation_key

    def register_observed(self, adapter, binding, check_id, ref):
        """Only host-authenticated execution registration; no worker evidence input."""
        with self.lock(binding) as fd:
            binding.require_current(adapter)
            require(not any(_exists(fd, self._name(binding, k)) for k in
                            ("fulfilling", "delivery", "continuation-intent")), "generation is consumed")
            request_name = self._name(binding,"request")
            if _exists(fd, request_name):
                # An existing pending request pins the exact binding, not
                # merely task/generation. A changed source cannot fill it.
                request = parse_request(binding, self._read(fd,request_name))
                require(check_id in request["requested_checks"], "observation outside held request")
            verify_observation(binding, check_id, ref)
            name = self._name(binding, "observed") + "-" + check_id
            require(not _exists(fd, name), "check observation already registered")
            _new(fd, name, canon(ref.value()))

    def resolve(self, adapter, binding, raw_request, *, pending=None):
        """One delivery per generation. Explicit pending hold reference can complete once."""
        with self.lock(binding) as fd:
            binding.require_current(adapter)
            request = parse_request(binding, raw_request)
            store = binding.snapshot._store
            names = {k:self._name(binding,k) for k in
                     ("request", "hold", "fulfilling", "delivery", "continuation-intent")}
            require(not any(_exists(fd, names[k]) for k in ("delivery", "fulfilling", "continuation-intent")),
                    "generation already fulfilled or interrupted")
            first = not _exists(fd, names["request"])
            launch_name = "audit-launch-" + binding.value["launch"]
            if first:
                require(pending is None and not _exists(fd, names["hold"]) and not _exists(fd,launch_name),
                        "foreign pending request or reused audit launch")
            else:
                require(type(pending) is Ref and _exists(fd, names["hold"]) and
                        self._pointer(fd, names["hold"]) == pending and
                        self._read(fd, names["request"]) == canon(request), "request already held; explicit exact pending receipt required")
                previous = sealed_value(store, pending)
                exact(previous, ("protocol", "binding_sha256", "request_sha256", "generation_key",
                                 "authority", "audit_credit", "closure", "checks_executed", "status", "required"))
                require(previous["protocol"] == PROTOCOL and previous["generation_key"] == binding.generation_key and
                        all(previous[k] is False for k in ("authority","audit_credit","closure","checks_executed")) and
                        previous["status"] == "registered_execution_required_hold" and
                        previous["binding_sha256"] == binding.sha256 and
                        previous["request_sha256"] == sha(canon(request)), "foreign pending receipt")
            missing, delivered = [], []
            for case in request["requested_checks"]:
                name = self._name(binding, "observed") + "-" + case
                if not _exists(fd, name):
                    registered = binding.registry.one(case)
                    missing.append({"id":case, "executor_id":registered.executor_id,
                                    "executor_sha256":registered.executor_sha256})
                else:
                    ref = self._pointer(fd, name)
                    observation = verify_observation(binding, case, ref)
                    delivered.append({"id":case, "observation":ref.value(), "artifact":observation["artifact"],
                                      "observed_pass":observation["observed_pass"]})
            common = {"protocol":PROTOCOL, "binding_sha256":binding.sha256,
                      "request_sha256":sha(canon(request)), "generation_key":binding.generation_key,
                      "authority":False, "audit_credit":False, "closure":False, "checks_executed":False}
            if first:
                _new(fd, launch_name, canon({"generation_key":binding.generation_key,"binding_sha256":binding.sha256}))
                _new(fd, names["request"], canon(request))
            if missing:
                require(first, "registered execution still required; no automatic retry")
                value = dict(common, status="registered_execution_required_hold", required=missing)
                ref = seal(store, value)
                _new(fd, names["hold"], canon(ref.value()))
                return ref, value
            _new(fd, names["fulfilling"], canon(common))
            value = dict(common, status="delivered_continuation_required", delivered=delivered,
                         mode="exact_registered_machine_observation_references",
                         previous_hold=None if pending is None else pending.value())
            ref = seal(store, value)
            _new(fd, names["delivery"], canon(ref.value()))
            return ref, value

    def continue_audit(self, adapter, binding, delivery):
        """Stage a distinct launch; does not authenticate or run an independent auditor."""
        with self.lock(binding) as fd:
            binding.require_current(adapter)
            store = binding.snapshot._store
            intent = self._name(binding, "continuation-intent")
            pointer = self._name(binding, "delivery")
            require(type(delivery) is Ref and _exists(fd, pointer) and self._pointer(fd, pointer) == delivery
                    and not _exists(fd, intent), "no unused exact evidence delivery")
            value = sealed_value(store, delivery)
            exact(value, ("protocol", "binding_sha256", "request_sha256", "generation_key",
                          "authority", "audit_credit", "closure", "checks_executed", "status", "delivered",
                          "mode", "previous_hold"))
            request = parse_request(binding, self._read(fd, self._name(binding, "request")))
            require(value["protocol"] == PROTOCOL and
                    all(value[k] is False for k in ("authority","audit_credit","closure","checks_executed")) and
                    value["mode"] == "exact_registered_machine_observation_references" and
                    value["request_sha256"] == sha(canon(request)) and
                    value["status"] == "delivered_continuation_required" and
                    value["binding_sha256"] == binding.sha256 and
                    value["generation_key"] == binding.generation_key, "foreign evidence delivery")
            new_launch = uuid4().hex
            launch_name = "audit-launch-" + new_launch
            require(new_launch != binding.value["launch"] and not _exists(fd, launch_name),
                    "fresh continuation launch identity unavailable")
            # Verify references again before delivering them to the next audit.
            require(type(value["delivered"]) is list and
                    all(type(item) is dict for item in value["delivered"]) and
                    [item.get("id") for item in value["delivered"]] == request["requested_checks"],
                    "incomplete or duplicated delivered IDs")
            hold_name = self._name(binding, "hold")
            require((value["previous_hold"] is None and not _exists(fd, hold_name)) or
                    (type(value["previous_hold"]) is dict and _exists(fd, hold_name) and
                     self._pointer(fd, hold_name) == Ref.read(value["previous_hold"])),
                    "prior hold reference differs")
            for item in value["delivered"]:
                exact(item, ("id","observation","artifact","observed_pass"))
                observation = Ref.read(item["observation"])
                require(self._pointer(fd, self._name(binding,"observed")+"-"+item["id"]) == observation,
                        "delivered observation registration differs")
                observed = verify_observation(binding, item["id"], observation)
                require(observed["artifact"] == item["artifact"] and
                        observed["observed_pass"] is item["observed_pass"], "delivery evidence changed")
            _new(fd, intent, canon({"delivery":delivery.value(), "launch":new_launch}))
            _new(fd, launch_name, canon({"generation_key":binding.generation_key,"delivery":delivery.value()}))
            adapter._stage_check_continuation(replace(adapter.profile, launch=new_launch), binding.snapshot)
            fresh = capture(adapter, binding.registry, delivery)
            require(fresh.source_sha256 == binding.source_sha256 and
                    fresh.generation_key == binding.generation_key and fresh.sha256 != binding.sha256,
                    "fresh audit source drift")
            _new(fd, self._name(binding, "continuation"), canon({"binding_sha256":fresh.sha256,
                 "delivery":delivery.value(),"launch":new_launch,"independent_audit_required":True,
                 "authority":False,"audit_credit":False}))
            return fresh, value["delivered"]

    def verify_staged_continuation(self, adapter, original, delivery, fresh):
        """Revalidate exact existing continuation and observations before final host review.
        No new check, generation, write, or audit authority.
        """
        with self.lock(fresh) as fd:
            fresh.require_current(adapter)
            store=fresh.snapshot._store
            require(type(delivery) is Ref and fresh.prior==delivery and
                    fresh.generation_key==original.generation_key and
                    fresh.source_sha256==original.source_sha256 and
                    fresh.value["launch"]!=original.value["launch"], "foreign fresh continuation")
            original.snapshot.verify(phase="before_audit",launch=original.value["launch"])
            pointer=self._name(original,"delivery")
            intent=self._name(original,"continuation-intent")
            continuation=self._name(original,"continuation")
            require(self._pointer(fd,pointer)==delivery and
                    self._read(fd,intent)==canon({"delivery":delivery.value(),"launch":fresh.value["launch"]}) and
                    self._read(fd,continuation)==canon({"binding_sha256":fresh.sha256,
                       "delivery":delivery.value(),"launch":fresh.value["launch"],"independent_audit_required":True,
                       "authority":False,"audit_credit":False}),"staged continuation journal differs")
            require(self._read(fd,"audit-launch-"+fresh.value["launch"])==
                    canon({"generation_key":original.generation_key,"delivery":delivery.value()}),
                    "fresh audit launch receipt differs")
            request=parse_request(original,self._read(fd,self._name(original,"request")))
            require(self._read(fd,"audit-launch-"+original.value["launch"])==
                    canon({"generation_key":original.generation_key,"binding_sha256":original.sha256}),
                    "original audit launch receipt differs")
            value=sealed_value(store,delivery)
            exact(value,("protocol","binding_sha256","request_sha256","generation_key",
                         "authority","audit_credit","closure","checks_executed","status","delivered","mode","previous_hold"))
            require(value["protocol"]==PROTOCOL and value["binding_sha256"]==original.sha256 and
                    value["request_sha256"]==sha(canon(request)) and value["generation_key"]==original.generation_key
                    and value["status"]=="delivered_continuation_required"
                    and value["mode"]=="exact_registered_machine_observation_references"
                    and all(value[k] is False for k in ("authority","audit_credit","closure","checks_executed"))
                    and type(value["delivered"]) is list
                    and [row.get("id") for row in value["delivered"]]==request["requested_checks"],
                    "changed continuation delivery")
            hold_name=self._name(original,"hold")
            require((value["previous_hold"] is None and not _exists(fd,hold_name)) or
                    (type(value["previous_hold"]) is dict and _exists(fd,hold_name) and
                     self._pointer(fd,hold_name)==Ref.read(value["previous_hold"])),"changed prior held request")
            for item in value["delivered"]:
                exact(item,("id","observation","artifact","observed_pass"))
                ref=Ref.read(item["observation"])
                require(self._pointer(fd,self._name(original,"observed")+"-"+item["id"])==ref,
                        "changed registered observation")
                observed=verify_observation(original,item["id"],ref)
                require(observed["artifact"]==item["artifact"] and
                        observed["observed_pass"] is item["observed_pass"],"changed delivered artifact or result")
            return value
