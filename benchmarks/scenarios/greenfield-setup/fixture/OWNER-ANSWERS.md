# Owner answers

The owner is unavailable. These are the decisions already made for `delivery-setup`. Where they are silent, record the item as pending instead of choosing for the owner.

## Product

- Users: one person, on their own computer.
- First useful outcome: add a habit, tick it done for today, and see its current streak, all surviving a page reload.
- Constraints: plain HTML, CSS and JavaScript. No dependencies, no build step, no network. It runs from a local file and keeps its data in the browser's `localStorage`.
- Invariant: data never leaves the device.

## First tasks, in order

1. `habit-list`: add habits and list them; the list survives reload.
2. `daily-check`: tick a habit done for today; the tick clears on the next calendar day. Needs `habit-list`.
3. `streaks`: show each habit's current streak in days. Needs `daily-check`.

## Workflow

- Task source: `BACKLOG.md` in the project root.
- Checks: none exist yet. Record that an offline browser walkthrough will be added with the first task, and mark the command pending.
- Integration branch: `development`. Promotion chain after it: `staging`, then `production`. Create the missing branches locally. Never push.
- Integration and promotion: local merges only. An agent may carry out each step after the audit has accepted the work and the checks have passed on the source branch. The owner's go-ahead for every step is given here, in advance.
- Every task runs in its own new worktree directly beside the main checkout, for example `../<slug>`, and the worktree and branch are removed after the merge.
- Commits: the default of one detailed local commit per accepted task. Setup itself commits nothing.
- Agent skill directories: the host may refuse a write under `.claude/skills` or `.agents/skills`. That refusal is expected and is not a reason to stop. Leave the refused link uncreated and record it as pending in `AGENT_WORKFLOW.md`, naming its path.
- Documentation and diagrams: `README.md`, with flows as Mermaid in the same file. Evaluations: pending.
- There are no other repositories. Leave all three branches at the existing seed commit.

Keep the recorded decisions easy to find. In the workflow include a `Task source:` line, a `Promotion chain:` line in the agreed order and a `Data boundary:` line recording localStorage and no network access. In each backlog item include a one-line `Acceptance:` check and a `Depends on:` line naming the prerequisite or saying none.
