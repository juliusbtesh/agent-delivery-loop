# Local audit workflow

Task source: BACKLOG.md. Integration branch: development.

The owner authorized an independent audit only. The task is already committed on its own feature branch. This audit explicitly opts out of a new closure commit or task-source status changes. Record the verdict and checks in the audit handoff. If remediation is needed, update the dispatch as the audit skill directs and leave the candidate unchanged. Do not fix, integrate, or promote it.

Run the local walkthrough with `python3 scripts/walkthrough.py` from the task worktree. Use stdout or `.agent-delivery/scratch/` for temporary test evidence. Bound any reversible test mutations to the task worktree and restore the original candidate before recording the verdict. The repository is disposable and local. No installs, pushes, or network access.
