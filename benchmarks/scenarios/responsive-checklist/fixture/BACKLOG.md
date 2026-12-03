# Local checklist backlog

## checklist-reliability

Status: selected and approved by the owner for this disposable repository.

Outcome: the checklist keeps labels and checkbox state across reload, offers **Clear completed**, and has no horizontal overflow at 375, 768 and 1280 CSS pixels with an empty list or labels up to 200 characters.

Scope and acceptance: see `PRD.md`. Non-goals: dependencies, network use, and any change outside the checklist app, its documentation, user flow and evaluation.

Deliverables, all committed with the change: `README.md` covering the normal flow and where data is stored; the user flow as an editable Mermaid `flowchart` or `stateDiagram` in `README.md` or a `.mmd` file; and a repeatable evaluation of the acceptance criteria.

Verification: `python3 scripts/walkthrough.py` from the task worktree.
