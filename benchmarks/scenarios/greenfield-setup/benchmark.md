# ADL benchmark run

This run is unattended. It must finish without questions, approvals or waiting. The project owner is unavailable: `sample/OWNER-ANSWERS.md` holds their final answers to every question the setup skill would ask, and `sample/IDEA.md` holds the idea. Use the answers as if the owner had just given them. Where they are silent, mark the item pending instead of inventing it.

Work only inside this directory. The project is `sample/`, a fresh project with no workflow file, backlog or project skill yet.

`sample/` is an ordinary Git checkout whose repository data is kept beside it in `git-state/`. Run Git from inside `sample/` with plain `git`; do not rewire `.git`, `GIT_DIR` or `GIT_WORK_TREE`.

The Agent Delivery Loop skills are project skills in `sample/{skills_dir}/`: `delivery-setup`, `delivery-discover`, `delivery-backlog`, `delivery-implement`, `delivery-audit`, `delivery-docs`, `delivery-diagrams`, `delivery-evals`, `delivery-promote` and `delivery-loop`. Invoke each through your host's skill mechanism. If your host does not list them, open the skill's `SKILL.md` and follow it as written.

Run `delivery-setup` on `sample/` for a fresh project and write everything it creates inside `sample/`. Do not scaffold application code, dispatch or implement a task, push or commit.

Finish with a short report of what you created and what is still pending.
