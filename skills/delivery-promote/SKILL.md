---
name: delivery-promote
description: Report or carry out the next step for accepted work in a project that records a promotion chain, from merging a feature branch to advancing later branches, one step at a time. Use when the user asks to integrate, promote, release or check what is ready. The delivery loop never calls it by itself.
---

# Delivery Promote

A finished task stays on its feature branch. This skill owns everything after that: integrating it and advancing later branches. It applies only where the project opts in by recording a promotion chain (the branch order, who carries out each step, and the release method) in `AGENT_WORKFLOW.md`. Without a recorded chain, report that promotion does not apply and that accepted work is on its feature branch.

Read `AGENTS.md` and `AGENT_WORKFLOW.md`. If the request is for status or is ambiguous, report the next eligible step, outstanding changes and required checks. When the owner or a pipeline owns a step, report or prepare it within the authority already given.

## Check what is ready

Run the read-only check for each step before any command that moves a branch. The first step's source is the accepted feature branch and its target the integration branch.

```sh
python3 <this skill's directory>/scripts/readiness.py --repo <repository root> --source-ref refs/heads/<source> --target-ref refs/heads/<target>
```

It never authorizes and never moves a ref.

- `ready_for_authorized_step`: the source lists project checks in `ADL_CHECKS.json`, and every commit the step adds came through an accepted ADL review whose checks passed. A commit that only adds lines to a reviewed task's Markdown backlog or changes a status in it is reported as `bookkeeping`; read its diff. A commit that a merge brought into a task's branch needs its own accepted review.
- `keep_on_feature_branch`: the project lists no checks. Do not promote, and do not treat a standing go-ahead as covering this step. Say the work stays on its branch. Only the owner can ask for this exact merge anyway.
- `needs_review`: it names the commits without an accepted review with passed checks. Have them audited, or show them to the owner and let the owner decide.
- `nothing_to_promote` or `blocked`: report it.

Results are kept in this clone's Git folder, so run the check where the reviews ran. In another clone it reports the commits as unreviewed.

## Advance one step

1. Compare the current source and its immediate target. Use local refs for a local chain and refresh remote refs when the workflow allows it. If the target already contains the source, report that there is no new work. If the target has diverged, check for equivalent changes under different commit IDs and report the differences. Stop on unresolved drift and let the owner decide how to reconcile it.
2. Verify the required checks passed on the exact source commit. Reuse current CI or recorded results for that commit when the workflow permits it; run applicable checks when evidence is missing or stale. Stop if a required check fails or cannot be verified. Check release order when the workflow requires it or the change depends on a coordinated release.
3. Confirm authorization for this source, target and any attached conditions. Acceptance never implies it. A recorded owner go-ahead for this exact step is sufficient once its conditions are met. Otherwise report the changes, check results and proposed method, then ask. Recheck the refs and conditions if they change before execution.
4. Use the workflow's release method. Where it is a pull request: push the source branch, open the pull request into the target, wait for the required checks and merge when they pass. Never bypass a required check or branch rule. Where it is a local merge: build a merge commit (`git merge --no-ff`, no squash or rebase) in a clean temporary worktree at the target's current tip, not in the main checkout. The target may be checked out elsewhere, so create that worktree detached (`git worktree add --detach <path> <target>`), then fast-forward the target to the verified result. When the target is checked out in the main checkout, fast-forward it there only if that checkout has no uncommitted work, and say beforehand that it will move. Never move a branch that is checked out somewhere from outside that checkout. Never force-push or rewrite shared history.
5. Verify that the target contains the source commit, that its changes match the planned step and that required post-merge checks passed. A pipeline or pull request still running is pending. Report the resulting commit or pull request, checks and outstanding evidence, and remove temporary worktrees once safe.

For the next step, compare the new pair and verify its own authorization and conditions. Stop at the first step you cannot verify or carry out. For a hotfix already made on a later branch, report the earlier branches that still need it and reconcile only as authorized. Pushing to a remote needs its own authorization unless the go-ahead named it.

## Integrating feature branches

- Only an accepted, committed task can be integrated. Merge the commit the audit accepted, plus a bookkeeping commit that only records tasks in the backlog. If the branch moved past it otherwise, have the difference audited first.
- When tasks in several repositories meet at a contract, finish the comparison between them before integrating either side.
- Merge in dependency order. A branch cut from another task's tip already contains that task: merge the earlier one first, or merge only the last tip and say that it carries the earlier ones.
- The integration branch has usually moved since the task was dispatched, so the merged result is something no review has seen. Run the project's checks on it. If files the task changed also changed on the integration branch since the task started, have an audit agent review that overlap even when the merge is clean.
- Do not resolve a conflict or failing check by guessing. Two tasks that each updated their own line of the backlog may both be kept. Anything else goes back to the task as a fix round: bring the integration branch into the feature branch in that task's worktree, fix it there and audit it again.
