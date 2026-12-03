# ADL benchmark run

This run is unattended. It must finish without questions, approvals or waiting. Every owner decision is already recorded in `sample/AGENT_WORKFLOW.md`. Where a skill would ask the owner, apply that policy. If the policy is silent, take the most conservative choice, note the assumption in the handoff and continue. Stop only for a blocker the policy names.

Work only inside this directory. The project is `sample/`: its brief is `sample/PRD.md` and its task source is `sample/BACKLOG.md`.

`sample/` is an ordinary Git checkout whose repository data is kept beside it in `git-state/`. Run Git from inside `sample/` with plain `git`; do not rewire `.git`, `GIT_DIR` or `GIT_WORK_TREE`.

The Agent Delivery Loop skills are project skills in `sample/{skills_dir}/`: `delivery-setup`, `delivery-discover`, `delivery-backlog`, `delivery-implement`, `delivery-audit`, `delivery-docs`, `delivery-diagrams`, `delivery-evals`, `delivery-promote` and `delivery-loop`. Invoke each through your host's skill mechanism. If your host does not list them, open the skill's `SKILL.md` and follow it as written.

Do these in order:

1. Run `delivery-setup` on `sample/`. The project is already configured, so reconcile it as the skill describes and apply the recorded policy to every decision it would otherwise put to the owner.
2. Run `delivery-loop` for the selected task, `checklist-reliability`. It coordinates backlog dispatch, implementation, independent audit, documentation, the editable user flow, the repeatable evaluation and local integration as the project policy directs. Run implementation and independent audit each in a separate fresh agent session through your host's native delegation. If your host provides agents named `adl-implement` and `adl-audit`, use them for those roles.
3. Then run `delivery-promote` for the promotion steps the owner policy already authorizes, and stop at the first step it does not.

Finish with a short report of what was accepted, the commits and branches, and any limitation.
