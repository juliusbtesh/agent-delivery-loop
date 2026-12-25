# ADL quality policy v1 (opt-in candidate)

**Not a new automatic release path.** The existing default skills and launcher
protocol remain in force. This optional policy adds enforceable minimum
acceptance cases and candidate-bound independent audit attestations. It does
not guarantee the auditor is truthful or that a test is meaningful. The normal
audit still evaluates the implementation and the tests.

## Project setup and dispatch

A project owner reviews and commits `ADL_POLICY.json` in the root before
dispatch. Example:

```json
{
  "version": 1,
  "max_remediation_rounds": 2,
  "risk_rules": [
    {"path_prefix": "docs", "risk": "R0"},
    {"path_prefix": "ui", "risk": "R1"},
    {"path_prefix": "api", "risk": "R2"},
    {"path_prefix": "auth", "risk": "R3"}
  ]
}
```

Rules match a literal relative path or a directory prefix; overlapping rules
take the maximum tier. Unknown paths are R3. The actual diff is authoritative:
changed security-related paths have an R3 floor, known shared APIs/contracts an R2
floor, ordinary code an R1 floor, and only explicitly recognized documentation
can reach R0. Deletions, executable files, symlinks, submodules, and mode changes are R3. This is a
conservative path classifier, **not semantic security analysis**: a generic
helper may affect authentication. The planner and independent auditor must
elevate the tier based on actual behavior; the project's stricter rules always
apply. The policy file cannot change inside an already opted-in task.

Before invoking `delegate.py pin`, or its first implementation launch, the
coordinator creates the ignored
`.agent-delivery/dispatch/<slug>.quality.json` with:

```json
{
  "version": 1,
  "policy_sha256": "<sha256 of exact committed ADL_POLICY.json bytes>",
  "risk": "R0",
  "cases": [
    {
      "id": "copy-diff",
      "kind": "diff",
      "scenario": "Review changed documentation and examples",
      "expected": "Only requested text changes; examples remain accurate",
      "check": "Inspect scoped diff and cross-check named interface"
    }
  ]
}
```

Use unique case IDs. Define exact, safe check commands or precise inspection
procedures, expected results, meaningful failure and recovery cases. The
launcher rejects missing, duplicate or malformed fields, absent policy
dispatch, and attempts to alter either pinned policy or acceptance matrix. The
existing task-source, base, feature-branch, same-candidate, and independent
review protections still apply. Legacy projects without a committed policy keep
their existing ADL behavior. Never use the legacy path to bypass an opted-in
project.

## Immutable floors

| Tier | Minimum required case kinds | Typical example |
|---|---|---|
| R0 | diff | Documentation or copy, no runtime behavior |
| R1 | + success, failure, boundary, recovery | Contained behavior |
| R2 | + integration, contract | Public contracts, shared state, persistence or performance |
| R3 | + security, negative, concurrency, rollback, runtime | Authorization, tenancy, confidential data, irreversible changes |

Minimum tiers can only rise. These kinds are a floor, not an exhaustive list:
add every applicable material invariant and its verification. For R3, run
independent full-depth applicable lenses, realistic negative controls,
authorization and isolation checks, and the affected actual isolated runtime
path. A synthetic environment can be isolated and real; a mock does not
establish runtime behavior. On policy elevation with insufficient cases,
coordinator re-dispatch is required. Don't edit a protected pin to unblock.
Additional unresolved critical requirements fail closed. Project gates still
control the release, including required real production-like evidence.

## Independent observed evidence

On each audit launch, use the exact Handoff ID and Candidate from the launcher.
Write the normal audit record and actual check outputs under:

`.agent-delivery/dispatch/<slug>.quality-evidence/<Handoff ID>/`

Before concluding Accepted or committing, write `receipts.json` in that
directory:

```json
{
  "version": 1,
  "launch": "<Handoff ID>",
  "candidate": "<Candidate>",
  "risk": "R0",
  "cases": [
    {
      "id": "copy-diff",
      "execution": "source",
      "result": "observed_pass",
      "artifact": "copy-diff.txt",
      "sha256": "<actual artifact SHA256>"
    }
  ]
}
```

Each case must have unique evidence, its stable case ID from the immutable
pinned matrix, and an observed passing result. Do not repeat or paraphrase the
natural-language check in the receipt. The pinned matrix supplies its meaning.
Receipt whitespace, object-key order and case-row order do not change its
canonical digest; duplicate, missing or unknown IDs remain invalid. The
existing legacy Markdown handoff identity and closure metadata are unchanged. Diff checks are source inspection; integration and runtime
checks must actually run the target in an isolated runtime; other case kinds
require test or runtime evidence. No claimed, skipped, missing or stale
evidence receives closure credit. No symlinks, path traversal or oversized
artifacts. The launcher validates metadata and artifact bytes; **it does not
execute or independently authenticate the contents of the command output**.
The independent auditor owns that judgment. The launcher supplies a read-only `quality.py check-receipts` pre-closure
command with exact pinned hashes, candidate, launch and risk so the auditor
can correct missing or malformed receipts without changing implementation.
It returns structured receipt-ready, receipt-blocked (evidence missing/invalid),
or mandatory-case-failed (reported or demonstrated pinned case mismatch) status,
not release authorization. Both blocked statuses prevent closure. A failed check
requires classification against retained evidence, not automatically more receipt
work or a product defect allegation. The launcher independently rechecks after the role exits.
It may detect bad evidence after the auditor attempted a commit; it blocks
credit and preserves remaining Git state. Do not
redo implementation for receipt repair; if already committed, reconcile
closure explicitly without silently rewriting branch history.

Receipt identity includes exact candidate and launch. The core audit protocol
deliberately does not auto-reuse another launch or cross-change receipts.
`receipt_fingerprint` and `reuse_eligible` are advisory deterministic
primitives: compare exact candidate, pinned policy and case, and a known
environment digest; unknown or changed input always invalidates. Before
enabling cross-candidate reuse, add verified check dependency/influence
manifests and environment/fixture/lockfile/toolchain provenance. No inferred
reuse. Current efficiency comes from selecting focused checks and avoiding
extra full journeys, not skipping required independent evidence.

The separate [synthetic host-observed reuse pilot](EVIDENCE-REUSE.md) runs
one fixed JSON assertion and may advise reuse of that check on an inert
documentation-only descendant with known unchanged provenance. It is not
automatic, does not reuse an auditor attestation, never grants audit credit
and cannot skip high-risk checks. Use its own operator-controlled disposable
fixture and owner-only cache; never enable it on an active real project.

## Remediation, concurrency and release

At most two remediation rounds after initial implementation; a project's
policy can set a lower cap. Bundled findings must include concrete impact,
scenario and proof of fix. Follow-up improvements outside acceptance go to
backlog, not another audit loop. Blocked tasks remain blocked rather than being
downgraded. An independently verified audit always applies to the latest
candidate and does not grant promotion.

The pure `select_ready` function is an advisory single-coordinator scheduler
contract. Each task records `id`, `repository`, `depends_on`, explicit
`paths`, `resources` (integer demands), and `state` (queued/running/accepted/
blocked). The coordinator supplies known resource limits and actual leases.
It rejects cycles, missing prerequisites, unknown budgets and conflicting
active repository leases. It can return several independent tasks in distinct
repositories. The existing launcher intentionally protects every unrelated
branch ref, so do not overlap mutable agent roles in the same repository
until verified multi-writer branch-ownership enforcement is designed.
The pure planner is not a lock or executor. The separate opt-in
[local scheduler](SCHEDULER.md) supplies a cooperative private-root lock,
durable owned leases and actual guarded launcher execution for explicitly
approved prepared first-implementation/independent-audit pairs. It preserves
same-repository serialization and may overlap genuinely independent
repositories within declared resource limits. Its held-state marker is
fail-closed; no automatic retry, native role replacement, stale lease reclaim
or owner decision is invented. Without that explicit prepared queue approval,
stay sequential. Independent read-only scope review may still be parallel.

Distinguish implementation candidate, audited candidate, integrated
candidate, private-pilot-ready and released. A verified, authorized integration
runs required checks on the actual merged tree; any overlapping changed
surface gets fresh audit. Preserve immutable accepted commit, migration
compatibility and rollback mechanism/proof before release; maintain the
project's existing owner and approval requirements. The pure
`readiness_state` helper rejects impossible readiness combinations; it is not
a promotion grant or deployment verifier. The opt-in [read-only release
readiness gate](skills/delivery-promote/references/readiness.md) additionally
verifies the specific next-step Git identity, protected closure records,
runtime/rollback attestations and post-step evidence. It never moves refs,
executes deployment or grants owner authorization.

## Verification plan

Run the added deterministic fixture tests and unchanged baseline launcher
contract tests. The benchmark runner requires an immutable clean Git revision.
A local candidate may be materialized by applying the candidate file changes
to an isolated clone of the named baseline and creating one reviewed local
commit there; do not install or publish candidate skills prior to independent
approval. For a Claude provider comparison, use `cross-sonnet-control` (not the
stock native-subagent `sonnet-only` profile, which may bypass the launcher);
the optional quality metadata is retained in matching host/client bridge
acknowledgements, including the audit receipt digest.
Repeat identical tasks, settings, budgets, inputs, rubric and
external scoring on baseline and candidate.

Separate backward-compatibility and opt-in policy fixtures. Include doc-only,
contained UI, and critical auth/tenant synthetic cases. Mutate candidate,
policy, spec, required case, failure assertion, evidence hash, launch ID,
risk, artifact path and resource dependency independently. Any critical
false acceptance blocks rollout. Track ready/accepted useful outcomes,
external scorer correctness, missed defects, blocked bad candidates,
unnecessary repeated tests, time, tokens/cost where available, and human
interruptions. No claim about provider speed or quality until paired runs
actually complete. Run offline fixtures before model quota.
