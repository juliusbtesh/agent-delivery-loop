---
name: delivery-promote
description: Report or promote already-integrated work one step at a time in a recorded branch chain. Use when the delivery loop hands off after integration, or when the user asks to check a release or advance a branch.
---

# Delivery Promote

For a project with a committed opt-in quality policy at either exact source or
target, **run the read-only `scripts/readiness.py check` gate before a
promotion command**. Follow [the readiness contract](references/readiness.md)
for the owner-reviewed committed release policy, protected launcher closure
records, exact source/target/tree evidence and rollback proof. A missing,
stale or blocked receipt stops the step. Keep existing branch protections and
authorization unchanged: even `eligible_for_authorized_step` does not grant
authorization. After the authorized workflow advances the target, require
`verify-result` on the observed target and post-step evidence before claiming
private-pilot readiness or an attested release. Pending and failed results
remain pending/blocked; do not automatically roll back or rewrite a ref.
This verified evidence gate is mandatory in the opt-in local workflow, not a
remote enforcement mechanism. Legacy workflow is unchanged.

Read `AGENTS.md` and `AGENT_WORKFLOW.md`. Use the project's recorded branch order, responsibilities, checks and release method. If there is no recorded chain, report that promotion does not apply. If the request is for status or is ambiguous, report the next eligible step, outstanding changes and required checks. When the owner or a pipeline owns a step, report or prepare it within the authority already given.

## Verify and advance one step

1. Compare the current source and its immediate target. Use local refs for a local chain and refresh remote refs when the workflow allows it. If the target already contains the source, report that there is no new work to promote. If the target has diverged, check for equivalent changes under different commit IDs and report the differences. Stop on unresolved drift and let the owner decide how to reconcile it.
2. Verify the required checks passed on the exact source commit. Reuse current CI or recorded results for that commit when the workflow permits it. Run applicable checks when evidence is missing or stale. Stop if a required check fails or cannot be verified. Check release order when the workflow requires it or the change depends on a coordinated release.
3. Confirm authorization for this source, target and any attached conditions. A recorded owner go-ahead for this exact step is sufficient once its conditions are met. If the step lacks authorization, report the changes, check results and proposed method, then ask for the go-ahead. Recheck the refs and conditions if they change before execution.
4. Use the workflow's release method. When it requires a new local merge commit, use `git merge --no-ff <source>` on the target so an eligible fast-forward still creates the required commit. If no method is recorded, prefer a pull request where supported, otherwise use a merge commit that preserves history. Use a clean, isolated worktree for a local merge where required or where needed to protect the main checkout. Reuse a suitable worktree when the workflow permits it. Never force-push or rewrite shared history.
5. Verify that the target contains the source commit, that its resulting changes match the planned step and that any required post-merge checks passed. If a pull request or pipeline is still pending, report it as pending. Report the resulting commit or pull request, checks and any outstanding evidence. Remove any temporary worktree you created once it is safe to do so.

For the next step, compare the new pair and verify its distinct authorization and conditions. Stop at the first step you cannot verify or carry out. For a hotfix already made on a later branch, report the earlier branches that still need it and reconcile only as authorized.
