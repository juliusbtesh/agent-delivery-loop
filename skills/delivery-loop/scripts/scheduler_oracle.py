"""Host-owned fixed finite-model oracle for quality.select_ready, never a worker launcher.

The oracle is deliberately not another greedy implementation: it enumerates
all eligible subsets and picks the lexicographically maximal feasible set.
This is equivalent to input-priority greedy when conflict and resource
constraints are downward closed; the independent representation detects
selection, ordering, invalid-lease and dependency mistakes.
"""
from itertools import combinations, product
import hashlib
import json

SUITE = "four-task-dag-v1"
FIXTURE = {
    "version": 1, "suite": SUITE, "task_count": 4,
    "states": ["queued", "running", "accepted", "blocked"],
    "dag_edges": "all-forward-subsets", "repository_profiles": ["distinct", "paired", "shared"],
    "budget_profiles": ["zero", "tight", "wide"], "orders": ["forward", "reverse"],
}
NAMES = ("a", "b", "c", "d")
STATES = tuple(FIXTURE["states"])
EDGES = tuple(combinations(range(len(NAMES)), 2))
REPOS = (("ra", "rb", "rc", "rd"), ("ra", "rb", "ra", "rb"), ("ra",) * 4)
BUDGETS = ((0, 0), (2, 2), (4, 3))
DEMANDS = ((2, 0), (1, 1), (0, 2), (1, 2))
MODEL_COUNT = (2 ** len(EDGES)) * (len(STATES) ** len(NAMES)) * len(REPOS) * len(BUDGETS) * 2


def stable(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def valid_fixture(value):
    # Exact canonical value, including JSON scalar types (True != 1).
    return stable(value) == stable(FIXTURE)


def graph_cases():
    """All acyclic forward-edge masks, state vectors, lease profiles, budgets, priorities."""
    for edge_mask in range(1 << len(EDGES)):
        deps = [[] for _ in NAMES]
        for bit, (p, q) in enumerate(EDGES):
            if edge_mask & (1 << bit):
                deps[q].append(NAMES[p])
        for states in product(STATES, repeat=len(NAMES)):
            for repos in REPOS:
                tasks = [{
                    "id": name, "repository": repos[i],
                    "depends_on": list(deps[i]), "paths": [name + ".txt"],
                    "resources": {"cpu": DEMANDS[i][0], "io": DEMANDS[i][1]},
                    "state": states[i],
                } for i, name in enumerate(NAMES)]
                for cpu, io in BUDGETS:
                    limits = {"cpu": cpu, "io": io}
                    yield tasks, limits
                    yield list(reversed(tasks)), limits


def controls():
    """Specific malformed graphs outside the valid-forward-DAG model."""
    def task(name, deps=(), state="queued", repository=None, resources=None):
        return {"id": name, "repository": repository or name, "depends_on": list(deps),
                "paths": [name + ".txt"], "resources": resources if resources is not None else {"cpu": 1},
                "state": state}
    limits = {"cpu": 3}
    yield "unknown-dependency", [task("a", ("z",))], limits
    yield "self-cycle", [task("a", ("a",))], limits
    yield "two-cycle", [task("a", ("b",)), task("b", ("a",))], limits
    yield "duplicate-id", [task("a"), task("a")], limits
    yield "duplicate-dependency", [task("a"), task("b", ("a", "a"))], limits
    yield "unknown-demand", [task("a", resources={"gpu": 1})], limits
    yield "negative-demand", [task("a", resources={"cpu": -1})], limits
    yield "invalid-state", [task("a", state="done")], limits
    yield "empty-paths", [dict(task("a"), paths=[])], limits
    yield "duplicate-running-lease", [task("a", state="running", repository="r"),
                                       task("b", state="running", repository="r")], limits
    yield "running-with-unaccepted-dep", [task("a", state="blocked"), task("b", ("a",), state="running")], limits
    yield "running-over-budget", [task("a", state="running", resources={"cpu": 4})], limits


CONTROL_COUNT = 12


def expected_for_valid_graph(tasks, limits):
    """Finite exhaustive feasibility reference; None represents an invalid running lease."""
    accepted = {t["id"] for t in tasks if t["state"] == "accepted"}
    running = [t for t in tasks if t["state"] == "running"]
    def feasible(group):
        return (len({t["repository"] for t in group}) == len(group)
                and all(sum(t["resources"].get(resource, 0) for t in group) <= cap
                        for resource, cap in limits.items()))
    if any(set(t["depends_on"]) - accepted for t in running) or not feasible(running):
        return None
    eligible = [t for t in tasks if t["state"] == "queued" and set(t["depends_on"]) <= accepted]
    # Lexicographic ordering over inclusion bit vectors in input order.
    for bits in product((True, False), repeat=len(eligible)):
        chosen = [t for t, bit in zip(eligible, bits) if bit]
        if feasible(running + chosen):
            return [t["id"] for t in chosen]
    raise AssertionError("running set alone was feasible")


def observe(planner, invalid_type):
    """Run the actual host planner over the complete finite fixture, not sleeps or replay."""
    digest = hashlib.sha256()
    valid = invalid = 0
    def check(tasks, limits, expected, case):
        nonlocal valid, invalid
        # Copy only the simple bounded host graph (planner must not mutate input).
        before = stable([tasks, limits])
        try:
            offered = planner(tasks, limits)
            rejected = False
        except invalid_type:
            offered = None
            rejected = True
        except Exception as exc:
            return {"passed": False, "case": case, "reason": "unexpected planner exception " + type(exc).__name__}
        try:
            mutated = stable([tasks, limits]) != before
        except (TypeError, ValueError, RecursionError):
            mutated = True
        if mutated:
            return {"passed": False, "case": case, "reason": "planner mutated a graph"}
        if not rejected and (type(offered) is not list or any(type(t) is not str for t in offered)):
            return {"passed": False, "case": case, "reason": "planner returned an invalid selection type"}
        if (expected is None) != rejected or stable(offered) != stable(expected):
            return {"passed": False, "case": case, "reason": "planner differs from finite feasibility oracle",
                    "expected": expected, "actual": offered, "rejected": rejected}
        if expected is None:
            invalid += 1
        else:
            valid += 1
        # Distinguish invalid rejection from a valid empty selection.
        digest.update(stable([case, expected]))
        digest.update(b"\n")
        return None
    # Malformed controls first; a broken gate need not waste a full exhaustive pass.
    for name, tasks, limits in controls():
        failure = check(tasks, limits, None, name)
        if failure is not None:
            return failure
    for index, (tasks, limits) in enumerate(graph_cases()):
        failure = check(tasks, limits, expected_for_valid_graph(tasks, limits), index)
        if failure is not None:
            return failure
    if valid + invalid != MODEL_COUNT + CONTROL_COUNT:
        raise AssertionError("incomplete fixture matrix")
    return {"passed": True, "suite": SUITE, "graphs": MODEL_COUNT,
            "controls": CONTROL_COUNT, "valid": valid, "invalid": invalid,
            "outcome_sha256": digest.hexdigest()}
