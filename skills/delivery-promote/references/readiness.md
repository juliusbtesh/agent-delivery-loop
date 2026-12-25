# Opt-in local release readiness gate

This is a **read-only gate**, not a deployer or source of authorization. The
normal delivery/promote branch checks, project quality invariants, owner go-ahead,
and approval restrictions still apply. Existing projects without a committed
`ADL_POLICY.json` at either selected branch retain their legacy workflow.

## Owner-reviewed release policy

Projects using ADL quality policy must have a separately reviewed, committed,
identical `ADL_RELEASE.json` and `ADL_POLICY.json` at both source and target.
The gate refuses to silently introduce/change either policy during promotion.
Example `ADL_RELEASE.json`:

```json
{
  "version": 1,
  "steps": [
    {
      "source": "refs/heads/development", "target": "refs/heads/staging",
      "from": "integrated_candidate", "to": "private_pilot_ready",
      "checks": {"site-smoke": "runtime"}
    },
    {
      "source": "refs/heads/staging", "target": "refs/heads/main",
      "from": "private_pilot_ready", "to": "released", "checks": {}
    }
  ]
}
```

Declare actual branch names; one pilot step or two consecutive steps are
supported. A pilot cannot be skipped. Minimum checks are integration-runtime,
regression, and rollback for pilot; release additionally needs pilot-runtime
and release-runtime. Project-specific check IDs may add stricter cases. A
runtime floor cannot be weakened to a source/test-only check.

## Exact evidence

Use a new coordinator-owned evidence directory and one JSON receipt per step.
Example, with real identifiers/digests substituted and every check included:

```json
{
  "version": 1,
  "source_ref": "refs/heads/development",
  "source_commit": "<full source commit ID>",
  "source_tree": "<full source tree ID>",
  "target_ref": "refs/heads/staging",
  "target_commit": "<full old target commit ID>",
  "from": "integrated_candidate",
  "to": "private_pilot_ready",
  "quality_policy_sha256": "<exact committed bytes digest>",
  "release_policy_sha256": "<exact committed bytes digest>",
  "accepted": [
    {
      "pin": "<worktree-name>--<slug>.json",
      "candidate": "<launcher candidate ID>",
      "commit": "<launcher-verified closure commit>"
    }
  ],
  "rollback_commit": "<full old target commit ID>",
  "checks": [
    {
      "id": "rollback", "execution": "runtime", "result": "observed_pass",
      "artifact": "rollback.txt", "sha256": "<actual output bytes digest>"
    }
  ]
}
```

The example shows one check only; an incomplete check matrix is blocked.
Use the stable case IDs defined by policy/floors, not repeated narrative.
Include every independently observed check and its own bounded, regular,
non-linked file. All checks concern the exact source commit and tree above;
rollback evidence must actually demonstrate recovery to the exact previous
target commit in an isolated runtime. Merely naming a rollback commit does not
constitute rollback proof.

The gate reads protected launcher task pins, round receipts and closure records
directly from the repository's shared Git metadata. A record copied into user
prose does not count. Each listed acceptance must match the current committed
quality policy, verified candidate ID and exact closure commit, and be in the
source but not already in the old target. Every non-merge commit in the
promotion delta must be covered by the accepted task's base-to-closure range.
Uncovered integration merges may combine disjoint or identical edits only;
overlap, new merge-only contents, octopus merges, and ambiguous merge bases
block this prototype rather than permit unverified source changes. A scoped
new audit is required to credit otherwise unaccepted content or bookkeeping
commits. Never rewrite old closure records to bypass this check.

The launcher files are locally coordinator-controlled evidence, not globally
authenticated signatures. The gate checks the Git objects, refs, ancestry,
tree contents, recorded candidate identity, metadata and artifact bytes.
Actual runtime pass/fail and rollback behavior are **independent reviewer
attestations**, not execution independently observed by this command.

## Before promotion

Run from the source repo using the actual skill reference location:

```sh
python3 /path/to/delivery-promote/scripts/readiness.py check \
  --repo "$repo" --source-ref refs/heads/development \
  --target-ref refs/heads/staging --receipt "$receipt" \
  --evidence-root "$evidence"
```

Paths to the receipt and evidence root must be absolute and non-symlinked.
A zero exit and `eligible_for_authorized_step` proves only that the pinned
step and recorded evidence pass this gate. The JSON always says
`authorization: not_granted` for opt-in steps. The owner authorization and
normal project checks are separate. Run it again after any source/target
movement or before executing if evidence has changed. A blocked gate stops
the step; repair/re-run only the relevant evidence. A previously failed or
unobserved check must not be edited into a pass without actual verification.

## After promotion

If the authorized workflow has actually advanced the target, extend the same
receipt with a `post` object binding the observed exact new target commit and
tree, plus distinct evidence for `post-merge-runtime`:

```json
{
  "post": {
    "target_commit": "<observed new target commit ID>",
    "target_tree": "<observed new target tree ID>",
    "checks": [
      {"id": "post-merge-runtime", "execution": "runtime", "result": "observed_pass",
       "artifact": "post-merge.txt", "sha256": "<actual output digest>"}
    ]
  }
}
```

For a final release also require independent `release-observed` runtime
evidence of the actual project release (not just a branch name or a queued
pipeline). Call the same command with `verify-result`. The target must contain
both the original target and source, and its tree must equal the exact source
tree; a moved source, unresolved branch divergence or post-check mismatch
blocks credit. This conservative local prototype only supports an older target
that is an ancestor of the source. Report `private_pilot_ready` or
`released_attested` only after the corresponding verified-result gate;
a pending deployment remains pending and an external release is never
independently established by Git.

The gate cannot move refs, merge, deploy, push, retrieve remote state,
execute project checks, or obtain owner approval. It accesses no credentials.
It is an opt-in skill-enforced local coordinator command, not a server-side
hook or mandatory remote branch protection. Local-only benchmarking must
use throwaway fixture repos, never perform actual release actions.
