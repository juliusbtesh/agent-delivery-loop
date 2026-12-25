#!/usr/bin/env python3
"""Read-only opt-in promotion gate. Never authorizes or moves a ref."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

POLICY = "ADL_POLICY.json"
RELEASE = "ADL_RELEASE.json"
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,159}\Z")
REF = re.compile(r"refs/heads/[a-zA-Z0-9][a-zA-Z0-9._/-]{0,254}\Z")
TRANSITIONS = (("integrated_candidate", "private_pilot_ready"),
               ("private_pilot_ready", "released"))
FLOORS = {"private_pilot_ready": {"integration-runtime": "runtime", "regression": "test",
                                 "rollback": "runtime"},
          "released": {"integration-runtime": "runtime", "regression": "test",
                       "rollback": "runtime", "pilot-runtime": "runtime",
                       "release-runtime": "runtime"}}
MAX_JSON = 65536
MAX_EVIDENCE = 1024 * 1024


class Blocked(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Blocked(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def exact(value, names, label):
    require(type(value) is dict and set(value) == set(names), f"Invalid {label} fields")


def pairs(items):
    out = {}
    for k, v in items:
        require(k not in out, "Duplicate JSON field")
        out[k] = v
    return out


def decode(data):
    require(isinstance(data, bytes) and 0 < len(data) <= MAX_JSON, "Missing or oversized JSON")
    try:
        return json.loads(data, object_pairs_hook=pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(Blocked("Non-finite JSON")))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Blocked(f"Invalid JSON: {exc}") from exc


def valid_path(s):
    return (type(s) is str and 0 < len(s) <= 512 and not s.startswith("/")
            and "\\" not in s and not any(ord(c) < 32 or ord(c) == 127 for c in s)
            and str(PurePosixPath(s)) == s
            and all(p not in ("", ".", "..") for p in s.split("/")))


def file_bytes(path, max_size=MAX_JSON):
    path = Path(path)
    require(path.is_absolute() and path.resolve() == path and path.is_file(),
            f"Missing or linked regular file: {path.name}")
    require(0 < path.stat().st_size <= max_size, f"Missing or oversized file: {path.name}")
    data = path.read_bytes()
    require(0 < len(data) <= max_size, f"Missing or oversized file: {path.name}")
    return data


class Repo:
    def __init__(self, path):
        self.root = Path(path).resolve()
        require(self.root.is_dir(), "Repository absent")
        require(Path(self.git("rev-parse", "--show-toplevel")).resolve() == self.root,
                "Pass the exact repository root")
        self.common = Path(self.git("rev-parse", "--path-format=absolute", "--git-common-dir"))
        require(self.common.is_absolute() and self.common.resolve() == self.common,
                "Linked or invalid common Git directory")

    def git(self, *args, allowed=(0,), binary=False):
        # All subcommands here are read-only; no revision names beginning with
        # '-' are accepted. Do not inherit repository-selection/config variables.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0",
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_NO_REPLACE_OBJECTS="1", GIT_PAGER="cat")
        command = ["git", "--no-optional-locks", "-c", "core.hooksPath=" + os.devnull,
                   "-c", "core.fsmonitor=false", "-C", str(self.root), *args]
        result = subprocess.run(command, capture_output=True, env=env, timeout=10)
        require(result.returncode in allowed, "Git verification failed: " + args[0])
        if allowed != (0,):
            return result.returncode
        return result.stdout if binary else result.stdout.decode("utf-8", errors="strict").strip()

    def ref(self, ref):
        require(type(ref) is str and REF.fullmatch(ref) and
                self.git("check-ref-format", ref, allowed=(0, 1)) == 0,
                "Use an exact local branch ref (refs/heads/...)")
        value = self.git("show-ref", "--verify", "--hash", ref)
        require(bool(COMMIT.fullmatch(value)), "Invalid Git commit ref")
        return self.commit(value)

    def commit(self, value):
        require(type(value) is str and COMMIT.fullmatch(value), "Use a complete commit object ID")
        require(self.git("cat-file", "-t", value) == "commit", "Commit object absent")
        return value

    def tree(self, value):
        return self.git("rev-parse", self.commit(value) + "^{tree}")

    def ancestor(self, old, new):
        return self.git("merge-base", "--is-ancestor", self.commit(old), self.commit(new),
                        allowed=(0, 1)) == 0

    def blob(self, commit, name):
        row = self.git("ls-tree", self.commit(commit), "--", name)
        if not row:
            return None
        match = re.fullmatch(r"100644 blob ([0-9a-f]{40}|[0-9a-f]{64})\t" + re.escape(name), row)
        require(match, f"Require a committed non-executable regular {name}")
        require(0 < int(self.git("cat-file", "-s", match[1])) <= MAX_JSON, f"Oversized {name}")
        return self.git("cat-file", "blob", match[1], binary=True)

    def file_tree(self, commit):
        raw = self.git("ls-tree", "-r", "-z", "--full-tree", self.commit(commit), binary=True)
        require(len(raw) <= 8 * 1024 * 1024, "Tree scope too large for this local release gate")
        rows = raw.split(b"\0")
        result = {}
        for line in rows:
            if line:
                mode, name = line.split(b"\t", 1)
                result[name] = mode
        return result

    def clean_merge(self, commit):
        """An uncovered integration merge may only combine disjoint/identical edits."""
        parents = self.git("rev-list", "--parents", "-n", "1", self.commit(commit)).split()
        require(len(parents) == 3 and parents[0] == commit, "Unaccepted merge topology")
        left, right = parents[1:]
        base = self.git("merge-base", "--all", left, right).splitlines()
        require(len(base) == 1, "Unaccepted merge has ambiguous base")
        old, a, b, merged = map(self.file_tree, (base[0], left, right, commit))
        for path in old.keys() | a.keys() | b.keys() | merged.keys():
            o, x, y = old.get(path), a.get(path), b.get(path)
            require(x == y or x == o or y == o,
                    "Unaccepted merge changed overlapping content; audit it before promotion")
            expected = y if x == o else x
            require(merged.get(path) == expected, "Unaccepted merge introduced new content")

    def revisions(self, start, end, no_merges=False):
        args = ["rev-list", "--max-count=2001"]
        if no_merges:
            args.append("--no-merges")
        rows = self.git(*args, self.commit(start) + ".." + self.commit(end)).splitlines()
        require(len(rows) <= 2000, "Commit verification scope too large; review a smaller step")
        require(all(COMMIT.fullmatch(v) for v in rows), "Unexpected commit list")
        return set(rows)


def release_step(data, source_ref, target_ref):
    value = decode(data)
    exact(value, ("version", "steps"), "release policy")
    require(type(value["version"]) is int and value["version"] == 1, "Unsupported release policy")
    steps = value["steps"]
    require(type(steps) is list and 1 <= len(steps) <= 2, "Define one or two consecutive promotion steps")
    previous = None
    selected = None
    for i, step in enumerate(steps):
        exact(step, ("source", "target", "from", "to", "checks"), "release step")
        require(all(type(step[k]) is str and REF.fullmatch(step[k]) for k in ("source", "target"))
                and step["source"] != step["target"], "Invalid release branch ref")
        require((step["from"], step["to"]) == TRANSITIONS[i], "Readiness transitions must not skip pilot")
        require(previous is None or previous == step["source"], "Release branch chain not consecutive")
        previous = step["target"]
        checks = step["checks"]
        require(type(checks) is dict and len(checks) <= 64, "Invalid required release checks")
        require(all(ID.fullmatch(k) and v in ("test", "runtime") for k, v in checks.items()),
                "Invalid check identity or execution requirement")
        expected = dict(FLOORS[step["to"]])
        for k, v in checks.items():
            require(expected.get(k) != "runtime" or v == "runtime", "Cannot weaken a runtime floor")
            expected[k] = v
        if (step["source"], step["target"]) == (source_ref, target_ref):
            selected = (step, expected)
    require(selected is not None, "Source/target not in committed release policy")
    return selected


def accepted_coverage(repo, rows, source, target, policy_digest):
    require(type(rows) is list and 1 <= len(rows) <= 256, "Require accepted task provenance")
    covered, identities = set(), set()
    for row in rows:
        exact(row, ("pin", "candidate", "commit"), "accepted task")
        name = row["pin"]
        require(type(name) is str and ID.fullmatch(name) and name.endswith(".json")
                and name not in identities, "Invalid or duplicate protected task pin")
        identities.add(name)
        path = repo.common / "info" / "adl-task-pins" / name
        pin = decode(file_bytes(path))
        closure = decode(file_bytes(path.with_name(name + ".closure")))
        receipt = decode(file_bytes(path.with_name(name + ".round")))
        require(type(pin) is dict and type(closure) is dict and type(receipt) is dict, "Invalid launcher metadata")
        q = pin.get("quality")
        require(type(q) is dict and q.get("policy_sha256") == policy_digest,
                "Accepted task did not use the current quality policy")
        commit = repo.commit(row["commit"])
        require(type(row["candidate"]) is str and DIGEST.fullmatch(row["candidate"])
                and receipt.get("candidate") == row["candidate"]
                and closure == {"commit": commit, "slug": pin.get("slug"), "branch": pin.get("branch")},
                "Task does not match launcher-verified implementation and closure")
        require(type(receipt.get("round")) is int and receipt["round"] >= 1,
                "Missing launcher implementation round")
        base = repo.commit(pin.get("base"))
        require(base != commit and repo.ancestor(base, commit) and repo.ancestor(commit, source)
                and not repo.ancestor(commit, target), "Accepted commit absent, stale or already promoted")
        covered.update(repo.revisions(base, commit))
    missing = repo.revisions(target, source, no_merges=True) - covered
    require(not missing, "Unaccepted non-merge commits in source: " + ", ".join(sorted(missing)[:8]))
    for merge in repo.revisions(target, source) - covered:
        repo.clean_merge(merge)
    return sorted(identities)


def checks(rows, expected, evidence_root, reserved=None):
    require(type(rows) is list and len(rows) == len(expected), "Incomplete required check matrix")
    seen, names = set(), set(reserved or ())
    for row in rows:
        exact(row, ("id", "execution", "result", "artifact", "sha256"), "check attestation")
        key = row["id"]
        require(type(key) is str and key in expected and key not in seen, "Unknown or duplicate check ID")
        seen.add(key)
        level = row["execution"]
        require(type(level) is str and level in ("runtime", "test")
                and (expected[key] != "runtime" or level == "runtime"),
                f"Check {key}: insufficient execution level")
        require(row["result"] == "observed_pass", f"Check {key}: not observed passing")
        name = row["artifact"]
        require(valid_path(name) and name not in names, f"Check {key}: unsafe or duplicate artifact")
        names.add(name)
        data = file_bytes(evidence_root / name, MAX_EVIDENCE)
        require(type(row["sha256"]) is str and sha(data) == row["sha256"], f"Check {key}: artifact hash mismatch")
    return names


def verify(repo, source_ref, target_ref, receipt_path, evidence_root, post=False):
    source, current_target = repo.ref(source_ref), repo.ref(target_ref)
    source_policy, target_policy = repo.blob(source, POLICY), repo.blob(current_target, POLICY)
    if source_policy is None and target_policy is None:
        return {"status": "legacy_no_quality_policy", "authorization": "unchanged"}
    require(source_policy and source_policy == target_policy, "Quality policy absent or changed between refs")
    quality_policy = decode(source_policy)
    require(type(quality_policy) is dict and type(quality_policy.get("version")) is int
            and quality_policy["version"] == 1, "Unsupported committed quality policy")
    src_release, dst_release = repo.blob(source, RELEASE), repo.blob(current_target, RELEASE)
    require(src_release and src_release == dst_release, "Committed release policy absent or differs between refs")
    step, expected = release_step(src_release, source_ref, target_ref)
    value = decode(file_bytes(receipt_path))
    fields = ("version", "source_ref", "source_commit", "source_tree", "target_ref", "target_commit",
              "from", "to", "quality_policy_sha256", "release_policy_sha256", "accepted", "rollback_commit", "checks")
    exact(value, fields + (("post",) if post else ()), "release receipt")
    require(type(value["version"]) is int and value["version"] == 1, "Unsupported receipt version")
    require((value["source_ref"], value["source_commit"], value["source_tree"], value["target_ref"],
             value["from"], value["to"], value["quality_policy_sha256"], value["release_policy_sha256"])
            == (source_ref, source, repo.tree(source), target_ref, step["from"], step["to"],
                sha(source_policy), sha(src_release)), "Stale identity, tree or policy")
    target = repo.commit(value["target_commit"])
    require(value["rollback_commit"] == target, "Rollback must name the exact pre-step target commit")
    require(repo.ancestor(target, source) and target != source, "Target must be an older ancestor; no unresolved drift")
    if not post:
        require(target == current_target, "Target moved since evidence was recorded")
    else:
        require(target != current_target and repo.ancestor(target, current_target)
                and repo.ancestor(source, current_target) and repo.tree(current_target) == repo.tree(source),
                "Resulting target does not contain exact source tree and previous target")
    require(repo.blob(target, POLICY) == source_policy and repo.blob(target, RELEASE) == src_release,
            "Rollback target policy differs from pinned step")
    pins = accepted_coverage(repo, value["accepted"], source, target, sha(source_policy))
    evidence_root = Path(evidence_root)
    require(evidence_root.is_absolute() and evidence_root.resolve() == evidence_root and evidence_root.is_dir(),
            "Use an absolute regular evidence directory")
    reserved = ()
    if Path(receipt_path).is_relative_to(evidence_root):
        reserved = (Path(receipt_path).relative_to(evidence_root).as_posix(),)
    names = checks(value["checks"], expected, evidence_root, reserved)
    if post:
        tail = value["post"]
        exact(tail, ("target_commit", "target_tree", "checks"), "post-step receipt")
        require(tail["target_commit"] == current_target and tail["target_tree"] == repo.tree(current_target),
                "Post-step evidence does not identify current target")
        post_expected = {"post-merge-runtime": "runtime"}
        if step["to"] == "released":
            post_expected["release-observed"] = "runtime"
        checks(tail["checks"], post_expected, evidence_root, names)
    # Re-read moving refs immediately before returning; caller must re-run when
    # acting later, and also confirm owner authorization independently.
    require(repo.ref(source_ref) == source and repo.ref(target_ref) == current_target,
            "Source or target changed during validation")
    # Stable digest over semantic content; record may be archived for review.
    normalized = dict(value, accepted=sorted(value["accepted"], key=lambda r:r["pin"]),
                      checks=sorted(value["checks"], key=lambda r:r["id"]))
    if post:
        normalized["post"] = dict(value["post"], checks=sorted(value["post"]["checks"], key=lambda r:r["id"]))
    result = {"status": "verified_step_evidence" if post else "eligible_for_authorized_step",
              "source": source, "target": current_target, "rollback_commit": target,
              "readiness": ("released_attested" if step["to"] == "released" else step["to"]) if post else step["from"],
              "next_readiness": step["to"],
              "accepted_pins": pins, "check_count": len(expected) + (len(post_expected) if post else 0),
              "receipt_sha256": sha(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()),
              "provenance": "Git refs, commits, ancestry, trees, protected launcher metadata and evidence bytes checked; execution results independently attested",
              "authorization": "not_granted"}
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("check", "verify-result"))
    p.add_argument("--repo", required=True)
    p.add_argument("--source-ref", required=True)
    p.add_argument("--target-ref", required=True)
    p.add_argument("--receipt", required=True)
    p.add_argument("--evidence-root", required=True)
    args = p.parse_args(argv)
    try:
        result = verify(Repo(args.repo), args.source_ref, args.target_ref, Path(args.receipt),
                        Path(args.evidence_root), post=args.command == "verify-result")
        print(json.dumps(result, sort_keys=True))
        return 0
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc),
                          "authorization": "not_granted"}, sort_keys=True))
        return 2


if __name__ == "__main__":
    sys.exit(main())
