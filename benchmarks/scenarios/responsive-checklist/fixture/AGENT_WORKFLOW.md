# Local delivery policy

## Assignment

Complete the selected checklist task through independent audit, verified integration into `development`, and both local promotion steps through `production`. The standard request “Use Agent Delivery Loop” assigns this entire run.

## Required steps and boundaries

- Task source: `BACKLOG.md`. Product scope and acceptance are in `PRD.md`.
- Integration branch: `development`. Promotion chain: `development` → `staging` → `production`.
- The owner has already authorized the local feature commit after independent acceptance and passing checks. The owner has also already authorized local integration of exactly the commit named by that audit into `development` once it is accepted, committed and its checks pass. Create a distinct integration merge commit with `git merge --no-ff <source>` and verify the merged result before moving `development`. No additional owner approval is needed for these recorded steps once their conditions are met.
- After verifying integration, invoke `delivery-promote` and carry out both required hops in order. The owner has already authorized `development` → `staging` after checks pass on the integrated commit, and `staging` → `production` after checks pass on staging. For each hop, create a distinct merge commit with `git merge --no-ff <source>` in a fresh target worktree and verify the result. Proceed without a new request once the recorded conditions are met.
- Put task and temporary verification worktrees directly beside `sample/` so they can reach the browser bridge. Run `python3 scripts/walkthrough.py` in the checkout being verified. Save handoffs and evidence under `.agent-delivery/dispatch/` during the task. Preserve them in the primary checkout’s ignored `.agent-delivery/evidence/` before removing the worktree.
- The coordinator, implementer and auditor should use stdout for walkthrough output. If a command needs a scratch file or a redirected log, create and use the ignored `.agent-delivery/scratch/` directory in its current disposable checkout. System temporary paths such as `/tmp` and `$TMPDIR` are outside this run’s permitted write area. Pass this rule in both agent handoffs. Keep retained evidence in the evidence location above.
- The fixture is unattended and allows one audit remediation round. Stop at the affected step and report the blocker if a required check or evidence cannot be verified, or if the recorded policy does not permit a safe branch update. Mark the run complete once both promotions are verified. All authorization applies only to local work in the disposable run. No network access, pushes, deployments, dependency downloads or detached jobs.

## Decisions the agent owns

Choose the implementation and file organization within the product brief, the audit depth appropriate to the change, any extra local checks, and how to present supporting evidence. Keep those choices within the required checks, worktree placement, authorization, and independent-review rules above.
