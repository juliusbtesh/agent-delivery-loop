"""Data-only protected route contract; not a credential or executable controller.

The host must register exact owner-approved bytes in a trusted process, outside
the requester's worktree. A matching digest identifies bytes, not an owner.
There is deliberately no CLI registration, environment lookup, dynamic import,
controller loading, or role execution in this version.
"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import PurePosixPath
import re

PROTOCOL = "protected-capability/1"
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
MAX_BYTES = 65536


class Hold(ValueError):
    pass


def need(ok, reason):
    if not ok:
        raise Hold(reason)


def fields(value, names):
    need(type(value) is dict and set(value) == set(names.split()), "Invalid capability fields")


def ident(value):
    return type(value) is str and ID.fullmatch(value) is not None


def digest(value):
    return type(value) is str and SHA.fullmatch(value) is not None


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def pairs(items):
    result = {}
    for key, value in items:
        need(key not in result, "Duplicate capability field")
        result[key] = value
    return result


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def positive(value, cap):
    return type(value) is int and 0 < value <= cap


def location(value, absolute=False):
    if type(value) is not str or not 0 < len(value) <= 4096:
        return False
    path = PurePosixPath(value)
    return (str(path) == value and path.is_absolute() == absolute
            and value not in (".", "/") and "\\" not in value
            and all(part not in (".", "..") and
                    (absolute or not part.startswith(".")) for part in path.parts)
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


@dataclass(frozen=True)
class ControllerIdentity:
    """Pinned identity of a host-registered implementation, not a callable."""
    name: str
    source_sha256: str


@dataclass(frozen=True)
class RoleGrant:
    job_id: str
    role: str
    provider: str
    model: str
    effort: str
    timeout_seconds: int
    worktree: str
    slug: str
    repository_sha256: str
    task_pin_sha256: str
    policy_sha256: str
    spec_sha256: str
    check_registry_sha256: str
    files: tuple
    allow_local_closure: bool


@dataclass(frozen=True)
class Registration:
    # Immutable parsed representation; no raw manifest or caller paths are read.
    manifest_sha256: str
    controller: ControllerIdentity
    scheduler_plan_sha256: str
    session_limit: int
    grants: tuple

    def role(self, *, job_id=None, role, provider, model, effort, timeout_seconds, worktree, slug):
        matches = tuple(g for g in self.grants if (job_id is None or g.job_id == job_id) and
                        (g.role, g.provider, g.model, g.effort, g.timeout_seconds, g.worktree, g.slug) ==
                        (role, provider, model, effort, timeout_seconds, worktree, slug))
        need(len(matches) == 1, "Role absent or ambiguous in registered capability")
        return matches[0]

    def scheduler(self, exact_plan_bytes):
        need(type(exact_plan_bytes) is bytes and sha(exact_plan_bytes) == self.scheduler_plan_sha256,
             "Scheduler plan differs from owner-registered bytes")
        try:
            plan = json.loads(exact_plan_bytes, object_pairs_hook=pairs)
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise Hold("Malformed registered scheduler plan") from exc
        need(type(plan) is dict and type(plan.get("jobs")) is list and
             len(plan["jobs"]) == len(self.grants) and
             type(plan.get("resource_limits")) is dict and
             positive(plan["resource_limits"].get("sessions"), self.session_limit),
             "Scheduler exceeds registered roles or session limit")
        seen = set()
        for row in plan["jobs"]:
            needed = {"id", "role", "provider", "model", "effort", "timeout_seconds", "worktree", "slug"}
            need(type(row) is dict and needed <= set(row) and ident(row["id"]) and
                 row["id"] not in seen, "Invalid scheduler role binding")
            seen.add(row["id"])
            self.role(job_id=row["id"], role=row["role"], provider=row["provider"],
                      model=row["model"], effort=row["effort"], timeout_seconds=row["timeout_seconds"],
                      worktree=row["worktree"], slug=row["slug"])
        return self


def from_owner_bytes(raw, *, owner_pin, registered_controller):
    """Validate only bytes already obtained through an independent trusted host.

    Never invoke with worker-supplied pin/controller as authoritative approval.
    Runtime custody, fresh phase/generation, egress and one-use enforcement are
    subsequent controller duties and cannot be inferred from registration.
    """
    need(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES and digest(owner_pin) and
         sha(raw) == owner_pin, "Capability missing or differs from owner pin")
    need(type(registered_controller) is ControllerIdentity and ident(registered_controller.name)
         and digest(registered_controller.source_sha256), "No pinned host controller")
    try:
        obj = json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: None)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Hold("Malformed capability") from exc
    try:
        need(raw == canonical(obj), "Capability must use canonical JSON")
    except (ValueError, TypeError, RecursionError) as exc:
        raise Hold("Malformed or noncanonical capability") from exc
    fields(obj, "protocol controller scheduler_plan_sha256 session_limit grants")
    need(obj["protocol"] == PROTOCOL and digest(obj["scheduler_plan_sha256"]) and
         positive(obj["session_limit"], 8), "Unknown capability protocol or limits")
    fields(obj["controller"], "name source_sha256")
    need(obj["controller"] == {"name": registered_controller.name,
                               "source_sha256": registered_controller.source_sha256},
         "Controller differs from registered identity")
    need(type(obj["grants"]) is list and 0 < len(obj["grants"]) <= 100, "Invalid role count")
    grants, jobs, tasks = [], set(), set()
    for row in obj["grants"]:
        fields(row, "job_id role provider model effort timeout_seconds worktree slug repository_sha256 "
                    "task_pin_sha256 policy_sha256 spec_sha256 check_registry_sha256 files allow_local_closure")
        need(ident(row["job_id"]) and row["job_id"] not in jobs and ident(row["slug"]) and
             row["role"] in ("implement", "audit") and row["provider"] in ("claude", "codex", "antigravity") and
             ident(row["model"]) and ident(row["effort"]) and positive(row["timeout_seconds"], 3600) and
             location(row["worktree"], True) and type(row["allow_local_closure"]) is bool and
             (row["role"] == "audit" or not row["allow_local_closure"]),
             "Invalid role identity or authority")
        need(all(digest(row[k]) for k in ("repository_sha256", "task_pin_sha256", "policy_sha256",
                                         "spec_sha256", "check_registry_sha256")), "Unpinned role identity")
        need(type(row["files"]) is dict and 0 < len(row["files"]) <= 32 and
             all(ident(k) and location(v) for k, v in row["files"].items()) and
             len(set(row["files"].values())) == len(row["files"]), "Invalid logical file scope")
        task = (row["worktree"], row["slug"], row["role"])
        need(task not in tasks, "Duplicate task role")
        tasks.add(task)
        jobs.add(row["job_id"])
        grants.append(RoleGrant(**dict(row, files=tuple(sorted(row["files"].items())))))
    return Registration(owner_pin, registered_controller, obj["scheduler_plan_sha256"],
                        obj["session_limit"], tuple(grants))


def require_route(mode, capability_ref=None):
    """Ordinary CLI preflight: selection is NOT registration or authentication.

    No trusted controller transport exists here, so even a well-formed ref is
    held. A future integration must resolve it only through the independent
    host registry and check the current phase before reads/launch; never execute
    a legacy route on failure.
    """
    need(mode in ("legacy", "protected-v1"), "Unknown runtime; no legacy fallback")
    if mode == "legacy":
        need(capability_ref is None, "Protected capability supplied to legacy route; no fallback")
        return
    need(capability_ref is not None and digest(capability_ref),
         "Protected snapshot runtime unavailable: no valid registered capability reference; no legacy fallback.")
    raise Hold("Protected snapshot runtime unavailable: no authenticated registered controller transport; "
               "nothing was read, pinned, or launched; no legacy fallback.")
