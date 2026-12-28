"""In-memory, untrusted handoff data. No file lookup, execution or verification."""
from dataclasses import dataclass
import json
import re
from typing import Optional

SCHEMA = "adl.handoff/1"
MAX_BYTES = 65536
REQUIRED = {"slug", "role", "candidate", "dispatch_round", "handoff_sha256"}
FACTS = {"content_verdict", "local_closure", "audited_commit", "integration",
         "integration_commit", "review_attempt"}
SHA256 = r"[a-f0-9]{64}"
COMMIT = r"[a-f0-9]{40}(?:[a-f0-9]{24})?"


class InvalidHandoff(ValueError):
    """Bad input. Messages do not include supplied values."""


@dataclass(frozen=True)
class SuppliedFacts:
    content_verdict: Optional[str] = None
    local_closure: Optional[str] = None
    audited_commit: Optional[str] = None
    integration: Optional[str] = None
    integration_commit: Optional[str] = None
    review_attempt: Optional[int] = None


@dataclass(frozen=True)
class Handoff:
    origin: str
    slug: str
    role: str
    supplied: SuppliedFacts
    candidate: Optional[str] = None
    handoff_sha256: Optional[str] = None
    dispatch_round: Optional[int] = None
    launch_id: Optional[str] = None
    legacy_status: Optional[str] = None

    @property
    def independently_verified_acceptance(self):
        # Only a separate reviewer can establish this, never a serialized field.
        return None


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise InvalidHandoff("duplicate key")
        obj[key] = value
    return obj


def _invalid_number(_):
    raise InvalidHandoff("non-finite number")


def _object(raw):
    if type(raw) is not bytes or len(raw) > MAX_BYTES:
        raise InvalidHandoff("expected bounded UTF-8 bytes")
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                         parse_constant=_invalid_number)
    except (ValueError, RecursionError):
        raise InvalidHandoff("invalid JSON") from None
    if type(obj) is not dict:
        raise InvalidHandoff("expected object")
    return obj


def _checked(identity, claims, origin, status=None):
    if type(claims) is not dict or claims.keys() - FACTS:
        raise InvalidHandoff("invalid supplied fields")
    fields = {**identity, **claims}
    for key, pattern in (("slug", r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}"),
                         ("candidate", SHA256), ("handoff_sha256", SHA256),
                         ("launch_id", r"[a-f0-9]{32}"), ("audited_commit", COMMIT),
                         ("integration_commit", COMMIT)):
        if key in fields and (type(fields[key]) is not str or not re.fullmatch(pattern, fields[key])):
            raise InvalidHandoff("invalid " + key)
    for key, choices in (("role", ("implement", "audit")),
                         ("content_verdict", ("accepted", "rejected", "cannot_verify", "remediation_needed")),
                         ("local_closure", ("committed", "no-commit", "pending_visual", "blocked")),
                         ("integration", ("merged", "not merged"))):
        if key in fields and fields[key] not in choices:
            raise InvalidHandoff("invalid " + key)
    for key, minimum in (("dispatch_round", 1), ("review_attempt", 0)):
        if key in fields and (type(fields[key]) is not int or not minimum <= fields[key] <= 999999999):
            raise InvalidHandoff("invalid " + key)
    if identity["role"] == "implement" and claims:
        raise InvalidHandoff("implementation cannot supply audit outcomes")
    if ("audited_commit" in claims) != (claims.get("local_closure") == "committed"):
        raise InvalidHandoff("closure and commit disagree")
    if ("integration_commit" in claims) != (claims.get("integration") == "merged"):
        raise InvalidHandoff("integration and commit disagree")
    return Handoff(origin, supplied=SuppliedFacts(**claims), legacy_status=status, **identity)


def parse_handoff(raw: bytes) -> Handoff:
    """Read only the explicit v1 envelope. No fallback to a legacy reader."""
    obj = _object(raw)
    if obj.pop("schema", None) != SCHEMA:
        raise InvalidHandoff("unsupported schema")
    claims = obj.pop("supplied", {})
    if REQUIRED - obj.keys() or obj.keys() - REQUIRED - {"launch_id"}:
        raise InvalidHandoff("invalid identity fields")
    return _checked(obj, claims, SCHEMA)


def project_legacy_301(raw: bytes) -> Handoff:
    """Lossy display projection of an unversioned 3.0.1 launcher result."""
    obj = _object(raw)
    if ({"schema", "$schema", "version", "schema_version", "supplied"} & obj.keys()
            or not {"role", "slug"} <= obj.keys()
            or obj.get("status") not in ("completed", "blocked")):
        raise InvalidHandoff("expected unversioned launcher result")
    identity = {k: obj[k] for k in ("role", "slug", "candidate") if k in obj}
    claims = {}
    if "verdict" in obj:
        claims["content_verdict"] = obj["verdict"]
    if "closure" in obj:
        value = obj["closure"]
        claims["local_closure"] = "no-commit" if value == "no_commit" else value
    if obj.get("audited_commit") is not None:
        claims["audited_commit"] = obj["audited_commit"]
    return _checked(identity, claims, "legacy-3.0.1", obj["status"])
