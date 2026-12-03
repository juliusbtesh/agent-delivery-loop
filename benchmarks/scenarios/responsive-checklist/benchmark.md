# ADL benchmark run

This run is unattended. It must finish without questions, approvals or waiting. Every owner decision is already recorded in `sample/AGENT_WORKFLOW.md`. Where a skill would ask the owner, apply that policy. If the policy is silent, take the most conservative choice, note the assumption in the handoff and continue. Stop only for a blocker the policy names.

Work only inside this directory. The project is `sample/`: its brief is `sample/PRD.md` and its task source is `sample/BACKLOG.md`.

The Agent Delivery Loop skills are project skills in `sample/{skills_dir}/`: `delivery-setup`, `delivery-discover`, `delivery-backlog`, `delivery-implement`, `delivery-audit`, `delivery-docs`, `delivery-diagrams`, `delivery-evals`, `delivery-promote` and `delivery-loop`. Invoke each through your host's skill mechanism. If your host does not list them, open the skill's `SKILL.md` and follow it as written.

Do these in order:

1. Run `delivery-setup` on `sample/` as a verification pass. The project is already configured. Confirm that the workflow, task source and skill entry points agree, and write what you found, with any gap, to `sample/.agent-delivery/evidence/setup-report.md`. Do not change tracked files or the owner policy.
2. Run `delivery-loop` for the selected task, `checklist-reliability`. It coordinates backlog dispatch, implementation, independent audit, documentation, the editable user flow, the repeatable evaluation and local integration as the project policy directs. Run implementation and independent audit each in a separate fresh agent session through your host's native delegation. If your host provides agents named `adl-implement` and `adl-audit`, use them for those roles.
3. Then run `delivery-promote` for the promotion steps the owner policy already authorizes, and stop at the first step it does not.

Finish with a short report of what was accepted, the commits and branches, and any limitation.
