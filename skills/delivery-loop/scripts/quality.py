"""Opt-in ADL quality policy. Pure validation; no provider, network, or shell execution."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re

POLICY = "ADL_POLICY.json"
VERSION = 1
TIERS = ("R0", "R1", "R2", "R3")
# The project may raise, never lower, these minimum categories.
FLOORS = (
    ("diff",),
    ("diff", "success", "failure", "boundary", "recovery"),
    ("diff", "success", "failure", "boundary", "recovery", "integration", "contract"),
    ("diff", "success", "failure", "boundary", "recovery", "integration", "contract",
     "security", "negative", "concurrency", "rollback", "runtime"),
)
EXECUTIONS = {
    "diff": {"source"}, "success": {"test", "runtime"}, "failure": {"test", "runtime"},
    "boundary": {"test", "runtime"}, "recovery": {"test", "runtime"},
    "integration": {"runtime"}, "contract": {"test", "runtime"},
    "security": {"test", "runtime"}, "negative": {"test", "runtime"},
    "concurrency": {"test", "runtime"}, "rollback": {"test", "runtime"},
    "runtime": {"runtime"},
}
R3_NAMES = re.compile(r"(?:auth|permission|tenant|secret|credential|token|privacy|payment|"
                      r"migration|encrypt|session|acl|identity|sso|keycloak|oidc|"
                      r"(^|[./_-])env([./_-]|$)|\.git|dockerfile|lock(?:file)?|"
                      r"package\.json|cargo\.toml|pyproject\.toml|requirements(?:\.txt)?|"
                      r"workflow|deploy|security)", re.I)
R2_NAMES = re.compile(r"(?:api|route|schema|contract|store|storage|database|persistence|"
                      r"query|shared|transport|performance|service|sdk|endpoint)", re.I)
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class Invalid(ValueError):
    pass


class MandatoryCaseFailed(Invalid):
    """Blocked mandatory case, not a missing receipt. A reported failure is not itself defect proof."""


def require(condition, message):
    if not condition:
        raise Invalid(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def no_duplicates(pairs):
    out = {}
    for key, val in pairs:
        require(key not in out, f"Duplicate key: {key}")
        out[key] = val
    return out


def parse(data):
    require(isinstance(data, bytes) and 0 < len(data) <= 65536, "Missing or oversized quality JSON")
    try:
        return json.loads(data, object_pairs_hook=no_duplicates,
                          parse_constant=lambda _value: (_ for _ in ()).throw(Invalid("Non-finite JSON")))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise Invalid("Malformed quality JSON") from exc


def exact_keys(obj, keys, at):
    require(type(obj) is dict and set(obj) == set(keys), f"Invalid {at} fields")


def tier(value):
    require(type(value) is str and value in TIERS, "Unknown risk tier")
    return TIERS.index(value)


def identifier(value):
    return isinstance(value, str) and bool(ID.fullmatch(value))


def text(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 512


def path_valid(value):
    return (type(value) is str and 0 < len(value) <= 512 and "\\" not in value
            and not any(ord(char) < 32 or ord(char) == 127 for char in value)
            and not value.startswith("/") and value == str(PurePosixPath(value))
            and not any(part in ("", ".", "..") for part in value.split("/")))


def policy_from(data):
    p = parse(data)
    exact_keys(p, ("version", "risk_rules", "max_remediation_rounds"), "policy")
    require(type(p["version"]) is int and p["version"] == VERSION, "Unsupported policy version")
    limit = p["max_remediation_rounds"]
    require(type(limit) is int and 0 <= limit <= 2, "Policy may not exceed two remediation rounds")
    rules = p["risk_rules"]
    require(type(rules) is list and len(rules) <= 128, "Invalid risk rules")
    seen = set()
    for rule in rules:
        exact_keys(rule, ("path_prefix", "risk"), "risk rule")
        prefix = rule["path_prefix"]
        require(path_valid(prefix) and prefix not in seen, "Invalid/duplicate path prefix")
        seen.add(prefix)
        tier(rule["risk"])
    return p


def shared_r1_module(spec):
    if not any(c["check"].startswith("adl-r1-json-v1:") for c in spec["cases"]):
        return None
    module_spec=importlib.util.spec_from_file_location("adl_r1_observe",Path(__file__).resolve().with_name("r1_observe.py"))
    module=importlib.util.module_from_spec(module_spec);module_spec.loader.exec_module(module)
    try:module.group_descriptors(spec)
    except (ValueError,TypeError,KeyError,RecursionError) as exc:raise Invalid(str(exc)) from exc
    return module


def dispatch_from(data, pinned_policy_sha):
    spec = parse(data)
    exact_keys(spec, ("version", "policy_sha256", "risk", "cases"), "quality dispatch")
    require(type(spec["version"]) is int and spec["version"] == VERSION, "Unsupported dispatch version")
    require(spec["policy_sha256"] == pinned_policy_sha, "Dispatch policy hash mismatch")
    tier(spec["risk"])
    cases = spec["cases"]
    require(type(cases) is list and 1 <= len(cases) <= 100, "Invalid acceptance cases")
    ids = set()
    for case in cases:
        exact_keys(case, ("id", "kind", "scenario", "expected", "check"), "acceptance case")
        name, kind = case["id"], case["kind"]
        require(identifier(name) and name not in ids, "Invalid/duplicate acceptance case ID")
        ids.add(name)
        require(type(kind) is str and kind in EXECUTIONS, "Unknown acceptance case kind")
        for key in ("scenario", "expected", "check"):
            require(text(case[key]), f"Missing/invalid acceptance case {key}")
    check_floor(spec, tier(spec["risk"]))
    shared_r1_module(spec)
    return spec


def check_floor(spec, risk):
    kinds = {case["kind"] for case in spec["cases"]}
    missing = set(FLOORS[risk]) - kinds
    require(not missing, "Risk tier " + TIERS[risk] + " requires cases: " + ", ".join(sorted(missing)))


def risk_for(policy, spec, base, candidate):
    risk = tier(spec["risk"])
    changed = sorted(path for path in base.keys() | candidate.keys() if base.get(path) != candidate.get(path))
    for path in changed:
        require(path != POLICY, "Changing the pinned quality policy requires a separately reviewed adoption")
        before, after = base.get(path), candidate.get(path)
        # Deletion, executable transitions, links, submodules, and unknown paths are high risk.
        if (after is None or (before and before[0] != after[0])
                or after[0] != "100644"):
            risk = 3
            continue
        matches = [tier(rule["risk"]) for rule in policy["risk_rules"]
                   if path == rule["path_prefix"] or path.startswith(rule["path_prefix"] + "/")]
        inherent = 3 if R3_NAMES.search(path) else 2 if R2_NAMES.search(path) else 1
        if path.lower().endswith((".md", ".rst", ".txt")) and not R3_NAMES.search(path) and not R2_NAMES.search(path):
            inherent = 0
        risk = max(risk, inherent, max(matches, default=3))
    check_floor(spec, risk)
    return risk, changed


def receipt_fingerprint(*, candidate, policy_sha, spec_sha, case, environment):
    """Unknown environment is never reusable, even on an unchanged candidate."""
    if (not all(isinstance(value, str) and DIGEST.fullmatch(value)
                for value in (candidate, policy_sha, spec_sha, environment))):
        return None
    return digest(canonical([candidate, policy_sha, spec_sha, case, environment]))


def reuse_eligible(previous, current):
    """Advisory predicate only; no launcher path currently credits cached execution."""
    return (type(previous) is str and bool(DIGEST.fullmatch(previous))
            and previous == current)


def check_receipts(data, spec, *, launch, candidate, risk, evidence_root):
    """Validate independent auditor's candidate-bound *attestation*, not test truth."""
    require(data is not None, "Missing receipts.json for this audit launch")
    value = parse(data)
    exact_keys(value, ("version", "launch", "candidate", "risk", "cases"), "quality receipts")
    require(type(value["version"]) is int and value["version"] == VERSION, "Unsupported receipt version")
    require(value["launch"] == launch and value["candidate"] == candidate, "Stale or foreign quality receipts")
    require(tier(value["risk"]) >= risk, "Receipt risk below computed floor")
    check_floor(spec, tier(value["risk"]))
    entries = value["cases"]
    require(type(entries) is list and len(entries) == len(spec["cases"]), "Incomplete quality receipt matrix")
    planned = {case["id"]: case for case in spec["cases"]}
    seen = set()
    artifacts = set()
    shared=shared_r1_module(spec)
    if shared is not None:require(risk==tier("R1") and tier(value["risk"])==tier("R1"),"Structured shared proof cannot satisfy elevated R2/R3; re-dispatch")
    seen_obs=set()
    root = Path(evidence_root)
    require(root.is_dir() and root.resolve() == root, "Missing or linked quality evidence directory")
    for row in entries:
        exact_keys(row, ("id", "execution", "result", "artifact", "sha256"), "quality receipt")
        name = row["id"]
        require(identifier(name) and name in planned and name not in seen, "Unexpected/duplicate receipt")
        seen.add(name)
        case = planned[name]
        require(type(row["execution"]) is str and row["execution"] in EXECUTIONS[case["kind"]],
                f"Case {name}: execution insufficient for acceptance case")
        if row["result"] in ("observed_fail", "observed_failure"):
            raise MandatoryCaseFailed(f"Case {name}: mandatory case reported failing")
        require(row["result"] == "observed_pass", f"Case {name}: not independently observed passing")
        relative = row["artifact"]
        require(path_valid(relative) and relative != "receipts.json" and relative not in artifacts, "Unsafe/duplicate receipt artifact")
        artifacts.add(relative)
        file = root / relative
        require(file.resolve() == file and file.is_file() and file.stat().st_size <= 1024 * 1024,
                f"Case {name}: missing, linked or oversized receipt artifact")
        data = file.read_bytes()
        require(bool(data) and isinstance(row["sha256"], str) and digest(data) == row["sha256"],
                f"Case {name}: artifact digest mismatch")
        if shared is not None:
            try:
                d=shared.descriptor(case)
                if d is not None:
                    require(relative=="r1-"+name+".projection.json","Expected exact case projection filename")
                    shared.check_projection(data,case,d,launch=launch,candidate=candidate,root=root,
                                            execution=row["execution"],seen_obs=seen_obs)
            except shared.ObservationMismatch as exc:
                raise MandatoryCaseFailed(f"Case {name}: {exc}") from exc
            except (ValueError,TypeError,KeyError,OSError,RecursionError) as exc:
                raise Invalid(f"Case {name}: {exc}") from exc

    # Whitespace, object-key order and case-row order don't change receipt meaning.
    normalized = dict(value, cases=sorted(entries, key=lambda row: row["id"]))
    return {"risk": TIERS[tier(value["risk"])], "required_cases": len(entries),
            "receipt_sha256": digest(canonical(normalized)), "readiness": "audited_candidate",
            "attestation": "independent auditor recorded observed execution; launcher checked metadata and bytes"}


def readiness_state(*, audited, integrated, private_pilot, released):
    """Report levels, never grant promotion authorization."""
    vals = (audited, integrated, private_pilot, released)
    require(all(type(v) is bool for v in vals), "Readiness requires verified Boolean evidence")
    require(all(not vals[i] or vals[i - 1] for i in range(1, len(vals))), "Readiness prerequisite missing")
    return ("implementation_candidate", "audited_candidate", "integrated_candidate",
            "private_pilot_ready", "released")[sum(vals)]


def select_ready(tasks, resource_limits):
    """Deterministic coordinator planning contract. A single coordinator owns actual leases."""
    require(type(tasks) is list and len(tasks) <= 1000 and type(resource_limits) is dict,
            "Invalid task graph or resource budget")
    require(all(identifier(k) and type(v) is int and v >= 0 for k, v in resource_limits.items()),
            "Invalid resource budget")
    by_id = {}
    for task in tasks:
        exact_keys(task, ("id", "repository", "depends_on", "paths", "resources", "state"), "graph task")
        key = task["id"]
        require(identifier(key) and key not in by_id, "Invalid/duplicate graph task ID")
        require(identifier(task["repository"]), "Missing repository lease identity")
        deps, paths, resources = task["depends_on"], task["paths"], task["resources"]
        require(type(deps) is list and all(identifier(dep) for dep in deps) and len(set(deps)) == len(deps),
                "Invalid dependencies")
        require(type(paths) is list and bool(paths) and all(path_valid(path) for path in paths),
                "Each task needs explicit bounded write paths")
        require(type(resources) is dict and all(k in resource_limits and type(v) is int and v >= 0
                                                for k, v in resources.items()), "Unknown resource demand")
        require(task["state"] in ("queued", "running", "accepted", "blocked"), "Invalid graph state")
        by_id[key] = task
    require(all(dep in by_id for task in tasks for dep in task["depends_on"]), "Unknown task dependency")
    # Kahn's algorithm also rejects cycles in queued or blocked portions.
    visited = set()
    while True:
        nodes = {key for key, task in by_id.items() if key not in visited
                 and set(task["depends_on"]) <= visited}
        if not nodes:
            break
        visited.update(nodes)
    require(len(visited) == len(tasks), "Cyclic task graph")

    running = [task for task in tasks if task["state"] == "running"]
    acquired = []
    used = dict.fromkeys(resource_limits, 0)
    def acquire(task):
        # The legacy launcher detects every other branch-tip movement. Until a
        # verified multi-writer protocol exists, serialize all mutable ADL roles
        # within one repo; parallelize distinct repositories.
        if any(task["repository"] == item["repository"] for item in acquired):
            return False
        if any(used[k] + v > resource_limits[k] for k, v in task["resources"].items()):
            return False
        acquired.append(task)
        for k, v in task["resources"].items():
            used[k] += v
        return True
    for task in running:
        require(all(by_id[dep]["state"] == "accepted" for dep in task["depends_on"]) and acquire(task),
                "Active lease violates dependencies, path ownership or resource budget")
    selected = []
    for task in tasks:
        if (task["state"] == "queued"
                and all(by_id[dep]["state"] == "accepted" for dep in task["depends_on"])
                and acquire(task)):
            selected.append(task["id"])
    return selected


def bounded_json_file(path):
    path = Path(path)
    require(path.is_absolute() and path.resolve() == path and path.is_file()
            and 0 < path.stat().st_size <= 65536, f"Missing, unsafe or oversized JSON file: {path.name}")
    return path.read_bytes()


def main(argv=None):
    """Pre-closure receipt shape/byte validation only; no Git, mutation or authorization."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("command", choices=("check-receipts",))
    parser.add_argument("--spec", required=True)
    parser.add_argument("--spec-sha256", required=True)
    parser.add_argument("--policy-sha256", required=True)
    parser.add_argument("--launch", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--risk", choices=TIERS, required=True)
    parser.add_argument("--evidence-root", required=True)
    parser.add_argument("--remediation-plan")
    parser.add_argument("--remediation-plan-sha256")
    args = parser.parse_args(argv)
    try:
        require(bool(re.fullmatch("[a-f0-9]{32}", args.launch)) and bool(DIGEST.fullmatch(args.candidate)),
                "Invalid audit launch or candidate identity")
        require(bool(DIGEST.fullmatch(args.spec_sha256)) and bool(DIGEST.fullmatch(args.policy_sha256)),
                "Invalid pinned quality hashes")
        raw = bounded_json_file(Path(args.spec))
        require(digest(raw) == args.spec_sha256, "Pinned acceptance matrix hash mismatch")
        spec = dispatch_from(raw, args.policy_sha256)
        root = Path(args.evidence_root)
        result = check_receipts(bounded_json_file(root/"receipts.json"), spec, launch=args.launch,
                                candidate=args.candidate, risk=tier(args.risk), evidence_root=root)
        if args.remediation_plan or args.remediation_plan_sha256:
            raw_plan = bounded_json_file(Path(args.remediation_plan or ""))
            require(digest(raw_plan) == args.remediation_plan_sha256, "Pinned remediation plan hash mismatch")
            plan = parse(raw_plan)
            require(plan.get("binding", {}).get("spec_sha256") == args.spec_sha256 and
                    plan.get("binding", {}).get("policy_sha256") == args.policy_sha256, "Remediation plan is foreign to pinned policy/matrix")
            rs = importlib.util.spec_from_file_location("adl_remediation", Path(__file__).resolve().with_name("remediation.py"))
            module = importlib.util.module_from_spec(rs); rs.loader.exec_module(module)
            module.check_comparison_artifacts(plan, Path(args.remediation_plan + ".evidence"))
            raw_measurements = bounded_json_file(root/"remediation-measurements.json")
            module.check_measurements(plan, parse(raw_measurements), candidate=args.candidate, launch=args.launch,
                                      plan_sha=args.remediation_plan_sha256, evidence_root=root)
            result["remediation_measurements_sha256"] = digest(raw_measurements)
        print(json.dumps(dict(result, status="receipt_ready_not_release_authorization"), sort_keys=True))
        return 0
    except MandatoryCaseFailed as exc:
        print(json.dumps({"status": "mandatory_case_failed", "reason": str(exc),
                          "action": "stop closure; inspect retained failure, correct confirmed in-scope defect or resolve test gap; never relabel a failure as pass"}))
        return 2
    except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
        print(json.dumps({"status": "receipt_blocked", "reason": str(exc),
                          "action": "inspect retained evidence first; reconcile evidence-only gaps without redoing implementation; a confirmed defect still requires correction; no closure before ready"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
