# Local delivery policy

- Task source: `BACKLOG.md`. Product scope and acceptance are in `PRD.md`.
- Integration branch: `development`. Promotion chain: `development` → `staging` → `production`.
- The owner authorizes the feature commit after independent acceptance and passing checks. The owner separately authorizes local integration of the accepted commit into `development` after the audit record identifies it.
- The coordinator hands promotion off to `delivery-promote`. The owner has already authorized `development` → `staging` after checks pass on the integrated commit, and separately `staging` → `production` after checks pass on staging. Use a local merge commit in a fresh target worktree for each hop.
- Put task and temporary verification worktrees directly beside `sample/` so they can reach the browser bridge. Run `python3 scripts/walkthrough.py` in the checkout being verified. Save handoffs and evidence under `.agent-delivery/dispatch/` during the task. Preserve them in the primary checkout’s ignored `.agent-delivery/evidence/` before removing the worktree.
- The fixture is unattended and allows one remediation round. Stop on unresolved required evidence. These decisions authorize local work in the disposable run only. No network access, pushes, deployments, dependency downloads or detached jobs.
