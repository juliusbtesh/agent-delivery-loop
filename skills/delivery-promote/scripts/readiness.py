#!/usr/bin/env python3
"""Read-only: what stands between a source branch and its next promotion step. Never authorizes or moves a ref.

    python3 readiness.py --repo . --source-ref refs/heads/development --target-ref refs/heads/staging

A step is ready only when the source commit lists project checks in ADL_CHECKS.json and every commit it would
add came through an accepted ADL review whose checks passed. Without listed checks, work stays where it is."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

CHECKS = "ADL_CHECKS.json"
COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
REF = re.compile(r"refs/heads/[a-zA-Z0-9][a-zA-Z0-9._/-]{0,254}\Z")
STATUS_LINE = re.compile(r"[\s>*+_-]*status[\s*_]*:", re.I)
CHECKBOX = re.compile(r"^(\s*(?:[-*+]|\d+\.)\s+\[)[ xX](\])")


class Blocked(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Blocked(message)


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

    def ancestor(self, old, new):
        return self.git("merge-base", "--is-ancestor", self.commit(old), self.commit(new),
                        allowed=(0, 1)) == 0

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

    def line_of_work(self, base, commit):
        """The commits from base to commit along first parents; empty when base is not on that line."""
        rows = self.git("rev-list", "--max-count=2001", "--first-parent", "--parents",
                        self.commit(base) + ".." + self.commit(commit)).splitlines()
        if not rows or len(rows) > 2000 or rows[-1].split()[1:2] != [base]:
            return set()
        return {row.split()[0] for row in rows}

    def revisions(self, start, end, *options):
        args = ["rev-list", "--max-count=2001", *options]
        rows = self.git(*args, self.commit(start) + ".." + self.commit(end)).splitlines()
        require(len(rows) <= 2000, "Commit verification scope too large; review a smaller step")
        require(all(COMMIT.fullmatch(v) for v in rows), "Unexpected commit list")
        return set(rows)

    def listed_checks(self, commit):
        """Names of the checks the commit lists; an unreadable list is an error, never an empty one."""
        if not self.git("ls-tree", self.commit(commit), "--", CHECKS):
            return []
        try:
            rows = json.loads(self.git("cat-file", "blob", f"{commit}:{CHECKS}", binary=True))["checks"]
            return [str(row["name"]) for row in rows]
        except (ValueError, KeyError, TypeError) as exc:
            raise Blocked(f"{CHECKS} at {commit[:12]} is unreadable") from exc

    def bookkeeping(self, commit, sources):
        """True when the commit only adds to a reviewed task's Markdown backlog or changes a status in it.
        Removing or rewriting a line, a new or deleted file, or a mode change needs a review."""
        raw = self.git("diff-tree", "-r", "-z", "--no-commit-id", "--no-renames", "--no-abbrev",
                       "--ignore-submodules=none",  # Repository settings must not hide a moved submodule.
                       self.commit(commit), binary=True)
        fields = raw.split(b"\0")[:-1]
        for meta, name in zip(fields[::2], fields[1::2]):
            old_mode, new_mode, old, new, kind = meta.decode().lstrip(":").split()
            path = os.fsdecode(name)
            if (path not in sources or not path.endswith(".md") or kind != "M"
                    or (old_mode, new_mode) != ("100644", "100644")):
                return False
            before, after = ([CHECKBOX.sub(r"\1 \2", line)
                              for line in self.git("cat-file", "blob", blob, binary=True)
                              .decode(errors="surrogateescape").splitlines()
                              if line.strip() and not STATUS_LINE.match(line)] for blob in (old, new))
            remaining = iter(after)
            if not all(line in remaining for line in before):
                return False
        return bool(fields)

    def present(self, value):
        return (type(value) is str and bool(COMMIT.fullmatch(value))
                and self.git("cat-file", "-e", value + "^{commit}", allowed=(0, 1, 128)) == 0)


def accepted_results(repo):
    """The launcher's accepted results, kept in the repository's shared info folder."""
    for path in sorted((repo.common / "info" / "adl-results").glob("*.json")):
        if path.is_symlink() or path.stat().st_size > 16 * 1024 * 1024:
            continue
        try:
            row = json.loads(path.read_bytes())
        except ValueError:
            continue
        if (type(row) is dict and row.get("format") == 1 and row.get("verdict") == "accepted"
                and repo.present(row.get("commit")) and repo.present(row.get("base"))):
            yield row


def verify(repo, source_ref, target_ref):
    source, target = repo.ref(source_ref), repo.ref(target_ref)
    report = {"source": source, "target": target, "authorization": "not_granted"}
    if repo.ancestor(source, target):
        return dict(report, status="nothing_to_promote")
    listed = repo.listed_checks(source)
    if not listed:
        return dict(report, status="keep_on_feature_branch",
                    reason=f"The source lists no checks in {CHECKS}, so ADL does not promote it")
    incoming = repo.revisions(target, source)
    covered, sources, tasks, weak = set(), set(), [], []
    for row in accepted_results(repo):
        commit = row["commit"]
        if commit not in incoming:
            continue
        if row.get("checks") != "passed":
            weak.append(commit)
            continue
        # Only the task's own line of work was reviewed as the task: what a merge brought in needs its own review.
        work = repo.line_of_work(row["base"], commit)
        if not work:
            continue
        covered |= work
        tasks.append(row.get("task"))
        if type(row.get("task_source")) is str:
            sources.add(row["task_source"])
    ordinary = repo.revisions(target, source, "--no-merges")
    bookkeeping = {commit for commit in ordinary - covered if repo.bookkeeping(commit, sources)}
    missing = sorted(ordinary - covered - bookkeeping)
    for merge in sorted(incoming - ordinary - covered):
        try:
            repo.clean_merge(merge)
        except Blocked:
            missing.append(merge)
    require(repo.ref(source_ref) == source and repo.ref(target_ref) == target,
            "Source or target changed during the check")
    report.update(checks=listed, tasks=sorted(set(filter(None, tasks))), bookkeeping=sorted(bookkeeping),
                  target_only=sorted(repo.revisions(source, target, "--no-merges")))
    if missing:
        return dict(report, status="needs_review", unreviewed=missing[:50],
                    accepted_without_passed_checks=sorted(weak),
                    reason="Commits without an accepted review with passed checks; audit them or ask the owner")
    return dict(report, status="ready_for_authorized_step")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--source-ref", required=True)
    parser.add_argument("--target-ref", required=True)
    args = parser.parse_args(argv)
    try:
        result = verify(Repo(args.repo), args.source_ref, args.target_ref)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        result = {"status": "blocked", "reason": str(exc), "authorization": "not_granted"}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] in ("ready_for_authorized_step", "nothing_to_promote") else 2


if __name__ == "__main__":
    sys.exit(main())
