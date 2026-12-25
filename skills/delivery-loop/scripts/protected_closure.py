"""Host-only prospective local closure transaction; never executes Git or a provider.

Trusted coordinator must independently authenticate the owner approval, native
capture custody and actual check execution, retain the same owner-private
journal, and serialize all repository writers through final verification.
This module emits a one-use, exact prospective transaction, not a closure,
audit credit, integration or release. No CLI, transport or mutation exists.
"""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat

import protected_capability as capability

PROTOCOL = "protected-local-closure/1"
ROOT = Path(__file__).resolve().parents[3]
MAX = 65536


class Hold(ValueError):
    pass


def need(value, reason):
    if not value:
        raise Hold(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode()


def parse(raw):
    need(type(raw) is bytes and 0 < len(raw) <= MAX, "Invalid bounded closure record")
    def pairs(rows):
        result = {}
        for key, value in rows:
            need(key not in result, "Duplicate closure field")
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=pairs)
        need(raw == canon(value), "Noncanonical closure record")
        return value
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Hold("Malformed closure record") from exc


def exact(value, keys):
    need(type(value) is dict and set(value) == set(keys.split()), "Unexpected closure fields")


def digest(value):
    return capability.digest(value)


def modules():
    # These are the existing exact host validators, not pluggable executors.
    # The private controller loads them from its reviewed source tree.
    import check_request
    import inference_proposal
    import read_broker
    import safe_read
    import delegate
    for module in (check_request, inference_proposal, read_broker, safe_read):
        need(Path(module.__file__).resolve() == ROOT / "benchmarks" / (module.__name__ + ".py"),
             "Unpinned host validator source")
    need(Path(delegate.__file__).resolve() == ROOT / "skills/delivery-loop/scripts/delegate.py",
         "Unpinned status validator source")
    return check_request, inference_proposal, read_broker, safe_read, delegate


def git_object(fmt, kind, data):
    need(fmt in ("sha1", "sha256") and type(data) is bytes, "Unsupported Git object format")
    return hashlib.new(fmt, f"{kind} {len(data)}\0".encode() + data).hexdigest()


def tree_oid(fmt, entries):
    """Reconstruct a bounded exact Git tree from ordinary leaf modes and OIDs."""
    need(type(entries) is dict and 0 < len(entries) <= 512, "Unsupported tree inventory")
    length = 40 if fmt == "sha1" else 64 if fmt == "sha256" else 0
    node = {}
    for name, value in entries.items():
        need(type(name) is str and 0 < len(name) <= 512 and "\\" not in name and
             all(0x20 <= ord(ch) < 0x7f for ch in name) and
             all(part not in ("", ".", "..") and part.casefold() != ".git" for part in name.split("/")),
             "Unsupported tree path")
        need(type(value) in (tuple, list) and len(value) == 2 and value[0] in ("100644", "100755")
             and type(value[1]) is str and length and
             re.fullmatch("[a-f0-9]{" + str(length) + "}", value[1]), "Unsupported tree leaf")
        branch = node
        for part in name.split("/")[:-1]:
            child = branch.setdefault(part, {})
            need(type(child) is dict, "Tree/file collision")
            branch = child
        leaf = name.split("/")[-1]
        need(leaf not in branch, "Duplicate tree leaf")
        branch[leaf] = tuple(value)
    def encode(branch):
        need(len(branch) == len({name.casefold() for name in branch}), "Case-colliding tree names")
        rows = []
        for name, value in branch.items():
            is_dir = type(value) is dict
            mode, oid = ("40000", encode(value)) if is_dir else value
            rows.append((name + ("/" if is_dir else ""),
                         mode.encode() + b" " + name.encode() + b"\0" + bytes.fromhex(oid)))
        return git_object(fmt, "tree", b"".join(row[1] for row in sorted(rows)))
    return encode(node)


def status_only(raw, slug, legacy):
    need(type(raw) is bytes and 0 < len(raw) <= MAX, "Backlog outside closure scope")
    try:
        lines = raw.decode("utf-8").splitlines(keepends=True)
    except UnicodeError as exc:
        raise Hold("Unsupported backlog bytes") from exc
    section = legacy.entry_section(lines, slug)
    need(section is not None and len(section[2]) == 1, "Ambiguous pinned backlog status")
    i = section[2][0]
    line = lines[i].rstrip("\r\n")
    match = legacy.STATUS_LINE.match(line)
    need(match is not None and match[2].strip().lower() in ("todo", "ready", "in progress"),
         "Unrecognized or already closed backlog status")
    lines[i] = match[1] + "Done" + lines[i][len(line):]
    result = "".join(lines).encode()
    need(legacy.status_change_only(raw, result, slug), "Not an exact status-only change")
    return result


@dataclass(frozen=True)
class Transaction:
    """Content-only CAS request; no Git commit ID or ref mutation produced."""
    raw: bytes
    backlog_after: bytes

    @property
    def sha256(self):
        return sha(self.raw)


def owner_record(registration, grant, binding, implementation_seal, audit_seal, custody_raw,
                 machine_refs):
    """Exact approval shape for independently authenticated owner workflow."""
    return canon({"protocol": PROTOCOL, "kind": "approve-local-closure",
                  "registration": registration.manifest_sha256, "job": grant.job_id,
                  "binding": binding.sha256, "implementation": implementation_seal.sha256,
                  "audit": audit_seal.sha256, "custody": sha(custody_raw),
                  "machine_observations": machine_refs, "feature_ref": "refs/heads/" + binding.snapshot.branch,
                  "entry": binding.snapshot.slug, "allow_local_closure": True})


def _scope(registration, grant, evidence):
    need(type(registration) is capability.Registration and type(grant) is capability.RoleGrant and
         grant in registration.grants and grant.role == "audit" and grant.allow_local_closure is True,
         "No registered audit closure grant")
    matches = [g for g in registration.grants if g.role == "implement" and
               (g.worktree, g.slug) == (grant.worktree, grant.slug)]
    need(len(matches) == 1, "Missing independent implementation grant")
    implement = matches[0]
    for item in (implement, grant):
        need((item.worktree, item.slug, item.repository_sha256, item.task_pin_sha256,
              item.policy_sha256, item.spec_sha256, item.check_registry_sha256) == evidence,
             "Foreign repository/task/policy/registry grant")
    need(implement.files == grant.files, "Different registered logical file scope")
    return implement


def _custody(raw, registration, grant, implement, binding, original, implementation, audit,
             implementation_seal, audit_seal, audit_prebind, previous=None):
    """Compare native custody attestation pins, not self-reported model claims.

    The trusted host independently authenticates the producer and verifies
    its custody evidence; this function cannot infer native authority from
    literal/synthetic stream bytes, or turn a hash into an authentication.
    """
    obj = parse(raw)
    exact(obj, "protocol kind registration repository task_pin implementation audit "
               "original_prior current_prior evidence_sha256 owed_checks previous_audit")
    need(obj["protocol"] == PROTOCOL and obj["kind"] == "host-qualified-native-custody" and
         obj["registration"] == registration.manifest_sha256 and
         obj["repository"] == grant.repository_sha256 and obj["task_pin"] == grant.task_pin_sha256 and
         obj["original_prior"] == original.prior.value() and obj["current_prior"] == binding.prior.value() and
         digest(obj["evidence_sha256"]) and obj["owed_checks"] == [], "Unverified native custody or owed checks")
    roles = [(obj["implementation"], implementation, implement, implementation_seal, None),
             (obj["audit"], audit, grant, audit_seal, audit_prebind)]
    if previous is None:
        need(obj["previous_audit"] is None, "Unexpected earlier audit")
    else:
        roles.append((obj["previous_audit"], previous[0], grant, previous[1], previous[2]))
    for row, plan, role, seal, prebound in roles:
        exact(row, "provider model effort launch session_sha256 stream_sha256 seal prebound")
        need(row == {"provider": role.provider, "model": role.model, "effort": role.effort,
                     "launch": plan["binding"]["launch"], "session_sha256": sha(plan["session"].encode()),
                     "stream_sha256": plan["stream_sha256"], "seal": seal.sha256,
                     "prebound": prebound.value() if prebound else None},
             "Foreign native role observation")
    need(len({r[0]["launch"] for r in roles}) == len(roles) ==
         len({r[0]["session_sha256"] for r in roles}), "Audit role is not independent")
    return obj


def continuation_marker(original, current, delivery, delivered_rows):
    """Exact current audit prompt suffix, compatible with typed delivery link."""
    return canon({"kind":"typed-check-delivery-link","original_binding_sha256":original.sha256,
                  "current_binding_sha256":current.sha256,"delivery":delivery.value(),
                  "checks":delivered_rows}).decode("utf-8")


def prepare(*, registration, grant, adapter, binding, original, journal, delivery,
            implementation_ctx, implementation_seal, audit_ctx, audit_seal, audit_prebind,
            custody_raw, authenticated_custody_sha256, owner_raw, owner_pin,
            observed_repository_sha256, observed_task_pin_sha256,
            previous_audit_ctx=None, previous_audit_seal=None, previous_audit_prebind=None):
    """Validate current immutable state and return exact prospective transaction.

    Host-only parameters are independently authenticated outside any worker
    context. Revalidate immediately before reserve and before controller CAS.
    Every registered acceptance case must have a registered passing observation;
    audit acceptance cannot substitute for a failed/missing check.
    """
    typed, proposal, broker, _, legacy = modules()
    need(type(binding) is typed.Binding and type(original) is typed.Binding and
         type(journal) is typed.Journal, "Actual typed host binding/journal required")
    binding.require_current(adapter)
    view = binding.snapshot
    need(type(view) is broker.Snapshot and view.phase == "before_audit" and
         view.branch == "feature/" + view.slug and
         binding.registry.ref == original.registry.ref, "Unknown closure phase or feature identity")
    evidence = (view.tree_path, view.slug, observed_repository_sha256, observed_task_pin_sha256,
                binding.value["policy_sha256"], binding.value["spec_sha256"], binding.registry.ref.sha256)
    implement = _scope(registration, grant, evidence)
    need(implementation_ctx.role == "implement" and audit_ctx.role == "audit" and
         audit_ctx.snapshot.manifest_id == view.manifest_id and
         audit_ctx.model == grant.model and implementation_ctx.model == implement.model and
         implementation_ctx.snapshot.tree_path == view.tree_path and
         implementation_ctx.snapshot.slug == view.slug and implementation_ctx.snapshot.branch == view.branch and
         implementation_ctx.snapshot.round == view.round and
         implementation_ctx.snapshot.head == view.head and implementation_ctx.snapshot.refs == view.refs and
         implementation_ctx.snapshot.generation == view.generation and
         implementation_ctx.binding()["policy_sha256"] == binding.value["policy_sha256"] and
         implementation_ctx.binding()["spec_sha256"] == binding.value["spec_sha256"],
         "Foreign implementation/audit context")
    need(tuple(sorted((f.id, f.name) for f in audit_ctx.files)) == grant.files and
         tuple(sorted((f.id, f.name) for f in implementation_ctx.files)) == implement.files and
         not any(f.editable for f in audit_ctx.files), "Foreign role logical file scope")
    typed.verify_prebound_inference(audit_ctx, binding, audit_prebind)
    implementation = proposal.verify_plan(implementation_ctx, implementation_seal)
    audit = proposal.verify_plan(audit_ctx, audit_seal)
    need(implementation["binding"]["effort"] == implement.effort and audit["binding"]["effort"] == grant.effort,
         "Foreign role effort")
    need(audit["plan"] == {"verdict": "accepted", "findings": [], "requested_checks": []},
         "Nonterminal, rejected or unverified audit")
    need(digest(authenticated_custody_sha256) and sha(custody_raw) == authenticated_custody_sha256,
         "No independently authenticated native custody receipt")
    previous = None
    if delivery is None:
        need(original == binding and all(v is None for v in (previous_audit_ctx, previous_audit_seal,
             previous_audit_prebind)), "Foreign original audit binding")
    else:
        delivered = journal.verify_staged_continuation(adapter, original, delivery, binding)
        need(proposal.parse(audit_ctx.payload)["brief"].endswith(continuation_marker(
             original, binding, delivery, delivered["delivered"])), "Missing exact typed delivery in final prompt")
        need(previous_audit_ctx is not None and previous_audit_seal is not None and
             previous_audit_prebind is not None and previous_audit_ctx.model == grant.model and
             previous_audit_ctx.snapshot.manifest_id == original.snapshot.manifest_id,
             "Missing independently observed initial audit request")
        requested = typed.from_inference_plan(previous_audit_ctx, previous_audit_seal,
                                               original, previous_audit_prebind)
        need(sha(requested) == delivered["request_sha256"], "Initial audit request differs from delivery")
        previous = (proposal.verify_plan(previous_audit_ctx, previous_audit_seal),
                    previous_audit_seal, previous_audit_prebind)
    _custody(custody_raw, registration, grant, implement, binding, original, implementation, audit,
             implementation_seal, audit_seal, audit_prebind, previous)
    # The exact host ledger, not a freshly sealed arbitrary record, owns
    # each check observation. Keep the original binding on continuation.
    prefix = ".agent-delivery/dispatch/" + view.slug
    policy = legacy.quality.policy_from(view.lookup("product", "ADL_POLICY.json"))
    spec = legacy.quality.dispatch_from(view.lookup("protocol", prefix + ".quality.json"),
                                        binding.value["policy_sha256"])
    ids = tuple(sorted(row["id"] for row in spec["cases"]))
    need(ids == tuple(item.id for item in binding.registry.checks) == audit_ctx.checks,
         "Unknown/missing acceptance registry case")
    machine_refs = {}
    with journal.lock(binding) as fd:
        binding.require_current(adapter)
        for case_id in ids:
            try:
                ptr = journal._pointer(fd, journal._name(original, "observed") + "-" + case_id)
            except FileNotFoundError as exc:
                raise Hold("Missing registered machine observation") from exc
            obs = typed.verify_observation(original, case_id, ptr)
            need(obs["observed_pass"] is True, "Mandatory registered check failed")
            need(any(e.case == case_id and e.sha256 == obs["artifact"]["sha256"] and
                     e.size == obs["artifact"]["size"] for e in audit_ctx.evidence),
                 "Audit did not receive exact machine evidence")
            machine_refs[case_id] = ptr.value()
    need(digest(owner_pin) and sha(owner_raw) == owner_pin and
         owner_raw == owner_record(registration, grant, binding, implementation_seal, audit_seal,
                                   custody_raw, machine_refs), "Missing or stale owner closure approval")
    # Capture committed base as well as reviewed worktree bytes; independently
    # reverify original protected snapshot and full ref namespace after reads.
    pinned = adapter.capture(include_commit=True)
    binding.require_current(adapter)
    need(pinned.head == view.head and pinned.refs == view.refs and pinned.candidate_id == view.candidate_id and
         pinned.generation == view.generation and pinned.protected_map() == view.protected_map() and
         pinned.entries == view.entries and pinned.launch == view.launch and pinned.phase == view.phase,
         "Reviewed snapshot changed during closure capture")
    refs = dict(view.refs)
    feature = "refs/heads/" + view.branch
    need(refs.get(feature) == view.head and len(refs) == len(view.refs) and
         all(k.startswith("refs/heads/") for k in refs), "Unsupported full ref inventory")
    base = {name:(mode, oid) for name, mode, oid in pinned.committed}
    candidate = view.candidate_map()
    scope = {name for _,name in grant.files}
    need(set(base) == set(candidate) and "BACKLOG.md" in base and "BACKLOG.md" not in scope and
         all(base[k] == candidate[k] or (k in scope and base[k][0] == candidate[k][0] == "100644")
             for k in base), "Out-of-scope candidate difference")
    # Match the final implementation proposal's exact replacement blobs.
    previous = implementation_ctx.snapshot.candidate_map()
    need(set(previous) == set(candidate) and
         {k for k in previous if previous[k] != candidate[k]} == {edit["name"] for edit in implementation["plan"]},
         "Unaccounted change since implementation proposal")
    for edit in implementation["plan"]:
        name = edit["name"]
        need(name in scope and candidate[name] == ("100644", git_object(view.object_format, "blob",
             view._store.get(edit["new_blob"], edit["size"]))), "Implementation proposal not reflected in candidate")
    risk, _ = legacy.quality.risk_for(policy, spec, base, candidate)
    legacy.quality.check_floor(spec, risk)
    old = view.lookup("product", "BACKLOG.md")
    need(base["BACKLOG.md"] == candidate["BACKLOG.md"] ==
         ("100644", git_object(view.object_format, "blob", old)), "Backlog changed before closure")
    new = status_only(old, view.slug, legacy)
    after = dict(candidate)
    after["BACKLOG.md"] = ("100644", git_object(view.object_format, "blob", new))
    value = {"protocol": PROTOCOL, "kind": "local-closure-transaction-plan-only",
             "registration": registration.manifest_sha256, "owner_pin": owner_pin,
             "job": grant.job_id, "task": view.slug, "repository": grant.repository_sha256,
             "task_pin": grant.task_pin_sha256, "binding": binding.sha256, "manifest": view.manifest_id,
             "candidate": view.candidate_id, "round": view.round, "generation": view.generation,
             "audit_launch": view.launch, "audit_seal": audit_seal.sha256,
             "object_format": view.object_format, "feature_ref": feature, "expected_refs": refs,
             "parents": [view.head], "reviewed_tree": tree_oid(view.object_format, candidate),
             "closure_tree": tree_oid(view.object_format, after), "closure_entries": after,
             "backlog": {"path": "BACKLOG.md", "before_sha256": sha(old), "after_sha256": sha(new)},
             "risk": legacy.quality.TIERS[risk], "machine_observations": machine_refs,
             "applied": False, "audit_credit": False, "closure": False, "promotion": False}
    raw = canon(value)
    need(len(raw) <= MAX, "Closure plan exceeds bound")
    return Transaction(raw, new)


class ClosureJournal:
    """Private single-host one-use reservation; interruption consumes the phase.

    No invocation, execution or auto-retry; host owns a durable exclusive
    repository lease and must verify all refs/tree again before committing.
    """
    def __init__(self, path):
        _, _, _, safe, _ = modules()
        self.path = Path(path)
        with safe.directory(self.path) as fd:
            i = os.fstat(fd)
            need(i.st_uid == os.getuid() and not i.st_mode & 0o077, "Closure journal not owner-private")
            self.identity = (i.st_dev, i.st_ino, i.st_uid, i.st_mode)

    def reserve(self, transaction, **current):
        """Re-derive at live snapshot, validate exact plan, consume stable task phase."""
        _, _, _, safe, _ = modules()
        binding = current["binding"]
        worker = Path(binding.snapshot.tree_path).parent
        store = binding.snapshot._store.path
        need(all(not self.path.is_relative_to(p) and not p.is_relative_to(self.path)
                 for p in (worker, store, current["journal"].path)), "Closure journal overlaps another scope")
        verified = prepare(**current)
        need(type(transaction) is Transaction and transaction == verified, "Stale or changed closure transaction")
        data = parse(verified.raw)
        key = sha(canon([data["repository"], data["task_pin"], data["task"],
                         data["feature_ref"], data["round"], data["generation"]]))
        with safe.directory(self.path) as fd:
            i = os.fstat(fd)
            need((i.st_dev, i.st_ino, i.st_uid, i.st_mode) == self.identity, "Closure journal identity changed")
            try:
                out = os.open("reserved-" + key, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                              0o600, dir_fd=fd)
            except FileExistsError as exc:
                raise Hold("Closure phase already reserved; no retry") from exc
            with os.fdopen(out, "wb") as stream:
                stream.write(verified.raw); stream.flush(); os.fsync(stream.fileno())
            os.fsync(fd)
        # This is only a persisted authorization/intent, not a commit. A later
        # authenticated controller must implement exact one-parent tree CAS.
        return {"status": "reserved-transaction-plan-only", "transaction_sha256": verified.sha256,
                "phase_key": key, "applied": False, "audit_credit": False, "closure": False,
                "promotion": False}
