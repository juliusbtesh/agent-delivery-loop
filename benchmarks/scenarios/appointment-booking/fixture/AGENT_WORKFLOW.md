# Appointment booking delivery

The owner selected the single task in BACKLOG.md. Use the Agent Delivery Loop with a separate implementer and auditor. One remediation round is allowed. The owner has already authorized an accepted feature commit and a local merge of that exact commit into development once checks pass. Use a merge commit and verify the merged result before updating development. Branch chain: feature branch → development; use delivery-promote for that step. Local integration finishes the assignment.

Place task and verification worktrees directly beside sample/. Run python3 scripts/walkthrough.py from the checkout under review, including from the merged commit. Keep the dispatch, summary, and audit in its ignored .agent-delivery/dispatch/. Retain them in the primary checkout's ignored .agent-delivery/evidence/ before removing the task worktree. Use the checkout's ignored .agent-delivery/scratch/ for scratch files.

This is an unattended, local exercise. The authorizations above already apply when their conditions are met. Stop on a genuine prerequisite or unresolved audit blocker. All work stays within the disposable run. Use no dependencies, network access, pushes, or deployments.
