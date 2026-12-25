# ADL local scheduler v1 (opt-in)

This is a local execution engine for an **already approved and prepared queue** of ADL task-worktree roles, not a replacement for backlog selection, dispatch creation, the existing quality contract, the guarded launcher, or independent audit. It never selects work, grants permission, creates a feature branch, integrates, promotes, pushes, or deploys. The previous sequential workflow remains supported.

The entry point is `skills/delivery-loop/scripts/scheduler.py`, next to the existing guarded `delegate.py`. It invokes that exact launcher with fixed, tokenized arguments (only `implement` and `audit`, named provider/model/effort, task worktree, slug, timeout). There is no arbitrary-command, shell, allow-write, bridge, approval, or provider-substitution option. A plan-only call validates the plan and does **not** launch anything:

```sh
python3 skills/delivery-loop/scripts/scheduler.py --plan /absolute/path/plan.json
# Only if the owner has approved exactly these prepared jobs:
python3 skills/delivery-loop/scripts/scheduler.py --plan /absolute/path/plan.json \
  --state-root /absolute/path/private-adl-scheduler-state --execute
```

Both roles use the existing launcher; its task-source pin, exact candidate, other-branch ref integrity, independent audit, risk policy, acceptance/receipt, visual-approval and closure checks remain intact. A successful implementation receipt only authorizes **its own** audit. It is not acceptance. A successful audit only releases scheduling dependencies if it verifies the exact paired implementation candidate, an accepted committed closure, and explicitly records no owed verification. Pending visual approval, no-commit, remediation, cannot-verify, owed verification, or a blocked launcher stop that repository's lane. No automatic redo, additional provider/session, owner approval, or closure bookkeeping is invented; the coordinator keeps existing worktrees/evidence, resolves the specific blocker, and prepares a subsequent explicitly approved plan if needed. A dependency represents an accepted **local** prerequisite, not an integration/promotion or an automatically usable cross-repository contract. If the next task needs integration or verified cross-repo contract comparison first, do not include it as an automatic dependent job until that gate is separately satisfied.

## Versioned plan

The coordinator must obtain approval for the specific task queue, provider assignments and continuation of independent jobs when another lane is blocked. Only use dispatched linked worktrees, never a main checkout. This intentionally conservative first executor is for *first implementation and independent audit* pairs; it does not automatically schedule remediation or owner-assisted audit closure. Those remain governed by the existing bounded delivery loop.

Example (fictional disposable paths, not ready to run):

```json
{
  "version": 1,
  "continue_independent": true,
  "run_timeout_seconds": 2400,
  "resource_limits": {"sessions": 2, "heavy_build": 1},
  "jobs": [
    {
      "id": "feature-impl", "worktree": "/example/task-worktree",
      "slug": "feature", "role": "implement", "provider": "claude",
      "model": null, "effort": null, "timeout_seconds": 900,
      "depends_on": [], "paths": ["src/example.py"],
      "resources": {"sessions": 1, "heavy_build": 1}
    },
    {
      "id": "feature-audit", "worktree": "/example/task-worktree",
      "slug": "feature", "role": "audit", "provider": "codex",
      "model": null, "effort": null, "timeout_seconds": 900,
      "depends_on": ["feature-impl"], "paths": ["src/example.py"],
      "resources": {"sessions": 1, "heavy_build": 1}
    }
  ]
}
```

For another project, append its independently prepared pair. Jobs may depend on other **audit** jobs. Only the audit of a matching task may depend on its implementation job. Cycles, duplicate roles/IDs, missing dependencies, resource overcommit, unsupported providers, unknown fields and main checkouts fail before any execution. Plans declare no more than 100 role jobs, 1–8 session slots, one session slot per running role, and a bounded total run timeout (1–21,600 seconds; 1–3,600 per role, never greater than the run budget). `paths` are the coordinator's bounded dispatch intent, not an extra OS sandbox. Resource keys reserve *declared scheduling slots*, not measured CPU/RAM guarantees. The existing provider sandbox and launcher remain authoritative.

## Actual ownership and locking

- Each run acquires an exclusive advisory local filesystem lock in the **same configured private state root**. Use a single root for all scheduler invocations on this host, outside task worktrees and their Git common directories. Its absolute canonical path must be real, owner-owned and private (0700); parent exists. Do not use a synced/network/externally writable directory.
- Repository identity comes from the actual Git shared common directory (canonical path plus filesystem device/inode), not a task-provided label. Before launching, the identity is rechecked. Roles in the same shared repository are **serialized**, even different task branches or paths. Distinct private repository identities may really overlap within the declared slots. This preserves the existing launcher check that prevents other branch-tip movement during a guarded role. Cross-repo writes and external/manual launcher invocations are not made safe by this scheduler; do not run them concurrently on owned repositories.
- Before any process starts, the run's owner ID and a unique lease ID, repository, worktree, role, declared resources and timing are fsynced into `runs/<run-id>/state.json` with atomic replacement. The active marker survives interruption. Pid/exit and verification outcomes are subsequently recorded; owned stdout/stderr for each role stay beside the state file. The report identifies the semantic plan hash, candidate and audit closure commit. Files do not move out of the approved state tree.
- A verified blocked role conservatively quarantines that repository for the rest of this run. Dependency descendants cannot start; genuine independent repositories can proceed if their resource demand fits. We do not declare acceptance to keep the queue moving. A malformed or indeterminate launcher reply, outer timeout, interruption or other unknown lifecycle leaves an **unresolved lease and durable active marker**, stops further launches and blocks future runs on that state root. Never delete that marker or reuse a lease merely because its process is no longer visible. The owner must investigate the exact run records and process/worktree state; this version intentionally has no automatic reclaim, force-unlock, or resume.
- A successful, fully observed or legitimately blocked run releases leases and clears the active marker only after persisting the terminal report. A crash may leave a finished run held; this deliberately fails closed rather than guessing. A single configured root is a cooperative requirement; it does not claim to prevent other tools or deliberately different roots from bypassing the protocol.

## Process lifecycle and limitations

The engine launches a direct child in a new owned process group, never globally scans/kills provider processes or acts on a recorded PID. During legacy scheduling, SIGINT and SIGTERM set a pending shutdown flag rather than raising inside child creation. Shutdown is checked before new launches and after the returned direct handle and PID are registered and the lease snapshot is persisted; the existing owned cleanup then runs without another shutdown exception interrupting it. The child inherits its normal signal mask, and the coordinator restores its previous handlers. Hard termination or a launch failure before a handle is returned can still leave unknown custody and an unresolved marker; this is not crash-proof descendant tracking. It asks the existing launcher to enforce the inner provider timeout and cleanup; the outer grace is 30 seconds. On unresolved outer timeouts/shutdown it signals only an owned, currently live direct launcher group and bounds the reap wait. If the provider started nested sessions/groups, their cleanup is **not** independently established by the outer scheduler; the unresolved marker remains. The original launcher also documents that a process deliberately leaving its session group may outlive it; its sandbox is still required. Only a normal verified launcher response permits reuse of declared slots. A full-run budget limits new dispatches; timeout cleanup/short identity probes may take additional bounded time. Native Windows is unsupported; use macOS/Linux/WSL. On hard termination durable state is fail-closed, not proof descendants ended.

Provider results remain launcher-verified records, not direct test truth. This executor does not make reviewer attestations into machine-observed evidence, implement automated cross-candidate evidence reuse, or authorize integration or promotion. Existing same-repo parallel mutating tasks remain unsupported until a separately safe ref-ownership protocol is verified.

## Evidence

`python3 -m unittest discover -s tests -p test_scheduler.py -v` exercises actual temporary Git repositories/linked worktrees and OS subprocesses: independent overlap, same-repo serialization, resource limits, audit dependencies, known blockers, unresolved/stale evidence, owned timeout process-group cleanup, owner-private lock contention, invalid plans, and the exact public scheduler/guarded launcher CLI with the existing isolated fake Claude binary and opted-in quality receipts. The inner timeout also uses a local stand-in; no provider prompts, network, external infrastructure, full product test or deployment is performed. These tests alone do not establish actual native provider concurrency, multi-host coordination, stale-lease recovery or real production workloads. A separate private R1 native local closure was observed; see [protected runtime](PROTECTED-RUNTIME.md) for the restricted experimental source and evidence limits.

## Strict external native Claude route (held)

The prior corrected native Claude benchmark connector now exposes a shared
strict direct-role command/environment preparation and root telemetry gate.
These are source-only boundary components; they do not authenticate an
executor or grant a role any authority. `--execute --native-claude` refuses
before reading a plan, discovering Git topology, or launching a provider
because the external authenticated host transport is not available. It never downgrades to
the legacy direct launcher. The legacy mode remains separate; a failed/timed
out provider is now conservatively unresolved rather than releasing a lease.
A known pre-launch refusal remains blocked, not unresolved.

The separately owner-registered in-process host can use a bounded protected parallel scheduler. A distinct-repository literal synthetic integration check passed. A separate private H7 qualification then observed actual native process overlap of 4.664505458 seconds (stdout overlap 4.348809125 seconds, peak two) across two invented independent R1 tasks, four distinct first-party sessions, ten passing registered checks and two independent acceptances. The blocked dependent never started and neither task closed. No general parallel speedup, throughput or ordinary external CLI claim follows. R3 structural operations require a separate serial host; ordinary local closure cannot consume structural lineage yet. See [protected runtime](PROTECTED-RUNTIME.md). No automatic acceptance, promotion or CLI downgrade.
