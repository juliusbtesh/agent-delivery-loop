# ADL evidence reuse v1 — isolated synthetic candidate

This separate pilot is **not** an automatic closure, deployment or promotion
path. It introduces actual host-observed, per-check caching rather than
auditor-authored output alone. ADL's existing opt-in independent audit receipt,
risk floors and release gates remain unchanged. No provider is invoked.

## Scope and threat model

* The owner/operator creates a disposable synthetic Git fixture (not an active
  or real project). The fixture commits a marker, policy and complete explicit
  influence manifest. Only regular non-executable Git blobs are read at an exact
  immutable commit. Any symlink, executable, submodule, unknown path, addition,
  deletion/rename, mode change, missing provenance or policy elevation means
  no reusable evidence. Worktree content is not read as check input or attested.
* The two fixed allowlisted checks, `json_scalar_equals` and
  `scheduler_oracle_v1`, run in the host Python process, not a project-supplied
  command, arbitrary script, model or shell. The scalar test names a tracked
  JSON source/fixture, key and exact scalar. The oracle test names only its
  exact committed fixed-suite fixture; it compares the actual colocated host
  planner (`quality.select_ready`) against an independently implemented finite
  feasibility model. No executable project tests, package resolution, network
  or external provider; no inference about arbitrary code's dependencies.
* This version conservatively treats **every non-inert file** as an input to each
  check. Every tree path must be listed, plus the implicit marker/manifest/policy.
  Inert files may only be safe `docs/` Markdown/text/reStructuredText and are
  rejected if security/contract-related by the base classifier. Actual diff risk
  is recomputed. Only unchanged inputs and unchanged low-risk policy with no
  elevated risk or auditor veto allow reuse. A high-risk check cannot produce a
  record in this pilot; high-risk audit/security checks are never skipped.
* The operator runs the script with the isolated interpreter (`python3 -I -B`).
  Fingerprints include exact input bytes, fixed check ID/operation/definition,
  tool source, interpreter, installed standard-library files, Git binary, runtime
  platform and fixed environment. The two colocated host check modules
  (`quality.py`, `scheduler_oracle.py`) are compiled directly from the exact
  measured source bytes, without ordinary imports or bytecode caches. A changed
  or unverified source is a fresh-check-required result. This closes the stale
  unchecked-`.pyc` mismatch for these host modules; trusted interpreter and
  standard-library installed-file fingerprints are not runtime bytecode
  attestation. Resolve the direct OS backend once per record/probe:
  Darwin permits only the installed canonical Command Line Tools `git` binary
  (`/Library/Developer/CommandLineTools/usr/bin/git`), never Apple's `/usr/bin/git`
  dispatcher, Xcode app bundles, `xcrun`, `PATH`, or `DEVELOPER_DIR`. Linux permits
  only direct `/usr/bin/git` (ELF). Absent, linked, ambiguous, non-native or
  insufficiently protected backend => fresh-check-required; no fallback/install.
  The fixed path is traversed descriptor-relative without following links; root-owned
  ancestors and ordinary single-link executable must not be group/world writable.
  Darwin adds descriptor-level `fgetattrlist` volume capability and `acl_get_fd_np`
  checks on every ancestor and the executable, before content access and on every
  execution identity recheck. Native APIs are loaded only from the fixed OS libc;
  ambient dynamic-loader overrides, unavailable/unknown API or volume ACL support,
  errors, changed/unlinked descriptors, and any present extended ACL (even an empty
  returned ACL object) all fail closed. Only the native absent-ACL ENOENT result on
  a stable linked descriptor with confirmed extended-security support is accepted.
  Linux POSIX named ACL permissions are bounded by the group-class mask reflected
  in mode bits, unlike Darwin extended ACLs; only this mode/group-mask design is
  proposed there, not established on a Linux host or non-POSIX ACL filesystem.
  Measure actual binary bytes, identity/path and direct version, verify identity
  around every invocation, and bind that proof to the existing provenance hash.
  The subprocess gets only the fixed, non-inherited Git environment; transport,
  hooks and optional locks remain disabled. Record/probe diagnostic output identifies
  the measured backend. Previous fingerprints invalidate safely. This trusts OS/root
  ownership and is not authentication against an administrator replacing the backend
  or shared-library compromise. Linux source path is supported by design; separately
  verify on an actual Linux host before making a cross-platform release claim.
* A pre-existing real owner-only (0700) cache directory **outside** the repo and
  outside its ancestor tree holds the machine-generated record and a private
  HMAC key (0600). Records are immutable, content-addressed, bound to the
  particular repository identity and original commit. Tampering with record
  bytes, missing or linked files and a different repository fail closed.
  This protects against accidental or untrusted receipt data; it is **not an
  isolation boundary from malicious code running as the same OS user**, which
  can read the secret. The cache/CLI are for a trusted owner or host runner, not
  agent-writable or remotely shared deployment. A future hardened coordinator
  needs separate OS ownership/isolated authority and protected executable and
  storage. No signatures are claimed as a remote attestation.
* A hit says only that the fixed check actually passed on an ancestor commit
  with the exact current influence set. It **does not execute** the assertion
  again or grant audit credit, independence, production runtime evidence or
  promote anything. The auditor can veto the reuse and must still satisfy the
  existing quality receipt. There is no automatic reuse of prior audit
  attestations, arbitrary test outputs, external resources or high-risk checks.
  The scalar check's provenance computation may take longer than simply
  rerunning its assertion. The scheduler oracle deliberately verifies a
  complete finite correctness matrix; the test logs report actual oracle
  execution vs full record/probe wall time for this one host and fixture.
  This is not a general speed/cost claim for ADL or arbitrary checks.

## Fixture contract

Commit `ADL_REUSE_SYNTHETIC` with exact bytes including trailing LF:
`ADL deterministic synthetic evidence reuse v1\n`. Commit a valid owner reviewed
`ADL_POLICY.json` as in QUALITY-POLICY.md, and `ADL_REUSE_MANIFEST.json`:

```json
{
  "version": 1,
  "files": {
    "src/value.json": "source",
    "checks/value.json": "test",
    "fixtures/input.json": "fixture",
    "dependencies.lock": "lock",
    "config.json": "config",
    "docs/note.md": "inert"
  },
  "checks": [{
    "id": "toggle",
    "operation": "json_scalar_equals",
    "risk": "R1",
    "test": "checks/value.json",
    "inputs": ["src/value.json", "checks/value.json", "fixtures/input.json",
               "dependencies.lock", "config.json"]
  }]
}
```

Example `checks/value.json`: `{"target":"src/value.json","key":"enabled","equals":true}`.
The `src/value.json` source `{"enabled":true}` passes by exact canonical scalar
equality; bools are not integers. The lock/config/fixture bytes are conservative
provenance, not arbitrary commands to execute or proofs of dependency resolution.

## Fixed scheduler correctness oracle (H4)

For this narrow synthetic check, replace the manifest operation with
`scheduler_oracle_v1`, retain R1, use `checks/value.json` containing
`{"target":"fixtures/input.json","suite":"four-task-dag-v1"}`, and explicitly
list `fixtures/input.json` as role `fixture`. Add an R1 policy path rule for
`fixtures`. Commit the exact fixture JSON (semantic key ordering is accepted;
all tracked byte changes still invalidate existing cache fingerprints):

```json
{
  "version": 1, "suite": "four-task-dag-v1", "task_count": 4,
  "states": ["queued", "running", "accepted", "blocked"],
  "dag_edges": "all-forward-subsets",
  "repository_profiles": ["distinct", "paired", "shared"],
  "budget_profiles": ["zero", "tight", "wide"],
  "orders": ["forward", "reverse"]
}
```

The fixture is an exact fixed-suite declaration, not user-selected graph size,
code, file, command, repetitions or arbitrary expected output. Any unknown
configuration or operation fails closed. The complete matrix comprises all 64
forward-edge DAG masks on four labelled tasks, 256 task-state vectors, 3
repository-sharing patterns, 3 two-resource budget pairs and 2 input priority
orders: 294,912 graph cases, plus 12 explicit malformed/invalid-lease controls.
The reference searches eligible subsets by lexicographic inclusion vector and
global feasibility, rather than implementing the planner's greedy algorithm.
Since constraints are downward closed, the maximal feasible vector independently
determines the specified priority selection. Invalid active leases must reject;
for feasible graphs the actual ordered selected IDs must match. Mutation of the
input graph or a wrong output type also fails. This covers a finite model, not all
task graphs, OS lease lifetime, worker execution, provider behavior or future
same-repo parallel writers. It tests the actual host planner, not the separate
scheduler runtime/process supervision.

`record` really executes every model/control case, returns the signed
`execution` counts and deterministic outcome digest, and reports measured
`check_seconds`. A mismatch returns `observed_failure` with its first
counterexample and no cache record. The committed policy, fixture, check
definition, all other explicit influences, actual planner and oracle source
bytes, interpreter, source-only host modules, installed standard-library files
and measured Git backend all bind the
fingerprint. The host toolchain fingerprint is rechecked after observation.
A successful `probe` checks that the signed execution was complete, compares
immutable provenance, returns the original execution summary with
`executed:false`, and never calls the oracle again; it still grants **no**
automatic audit credit or promotion. A locally altered planner must miss an old
record; a fresh run against a deliberately faulty planner must fail. The tests
measure full record time, direct oracle time, and three complete descendant
probe timings, and do not assert a wall-clock threshold.

## Commands for a disposable fixture

Use absolute canonical paths, full commit IDs, and a fresh owner-only cache
outside the fixture:

```sh
mkdir -m 700 /absolute/disposable-cache
python3 -I -B skills/delivery-loop/scripts/evidence_reuse.py record \
  --repo /absolute/disposable-fixture --cache /absolute/disposable-cache \
  --candidate BASE_COMMIT_SHA1 --check toggle
# After an explicitly inert docs-only descendant commit:
python3 -I -B skills/delivery-loop/scripts/evidence_reuse.py probe \
  --repo /absolute/disposable-fixture --cache /absolute/disposable-cache \
  --candidate DESCENDANT_COMMIT_SHA1 --check toggle --record RECORD_ID --risk R1
# Add --auditor-veto or raise risk to require a fresh check.
```

Exit 0 is a machine-observed passing check (record) or a cache-eligible result
(probe). Exit 2 is a failed check or fresh-check-required with specific reason.
Neither grants closure. `executed` distinguishes observed execution from a hit.
No record is produced for failed assertions.

## Focused proof

```sh
python3 -B -m unittest discover -s tests -p test_evidence_reuse.py -v
```

The tests run the real CLI on temporary Git repositories, exercise an actual
passing and failing assertion, prove same-commit and inert-doc descendant hits,
then deny source/test/fixture/lock/config/toolchain change, unknown paths, rename,
deletion, symlink, executable mode, policy change/risk, missing marker/inputs,
unknown operation, forged/missing/symlink cache objects, other repositories and
auditor veto. They do not run arbitrary project tests, remote models, actual
multi-provider acceptance or production workflows.
