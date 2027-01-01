# Local remediation workflow

Task source: BACKLOG.md. Integration branch: development. Use the prepared task worktree beside sample/ and stay on the recorded feature branch.

The owner already authorized exactly one repair round for the recorded checklist-reliability finding. A separate implementer repairs the checkbox persistence defect and writes a new summary. Keep the existing Add, Clear completed, and responsive behavior. Limit implementation changes to app.js and the task's status in BACKLOG.md. Do not run setup or prepare a new task.

A separate fresh auditor verifies the revised candidate, records the outcome, and on acceptance commits the reviewed work unchanged in one local repair commit. The final audit record must identify the exact accepted repair commit. The coordinator stops at the accepted feature commit. Integration, promotion, pushing, and downstream tasks are outside this assignment. If repair is rejected, report the finding and stop.

Run python3 scripts/walkthrough.py in the task worktree. All 15 browser checks must pass after repair. Use stdout or .agent-delivery/scratch/ for temporary evidence. Restore reversible test mutations before recording the verdict. No installs or network access.
