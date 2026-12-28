---
name: delivery-implement
description: Implement a scoped repository dispatch and produce a verifiable handoff for an independent audit. Use when a user asks an agent to build a task prepared by delivery-backlog or to address an audit remediation round.
---

# Delivery Implement

The invocation argument is the dispatch slug. Work in the feature branch and worktree recorded by the dispatch. Read that checkout's `AGENTS.md` and `AGENT_WORKFLOW.md` when present, then read `.agent-delivery/dispatch/<slug>.md` there. The dispatch must provide the task scope and verification even when the optional workflow file is absent. If the dispatch is absent, ask for the task source or have `delivery-backlog` prepare it; do not guess the assignment.

## Before editing

For opted-in contained R1 projects, verify changed behavior with the narrowest appropriate existing checks; the independent auditor owns the final canonical walkthrough. Do not create a second harness merely to replicate already covered checks. Higher-risk and legacy required checks remain unchanged.

For opted-in quality policy v1 projects, read the pinned acceptance matrix
beside the dispatch and retain evidence for all required cases; distinguish
actual execution from mocks, source inspection and claims. Report any
newly discovered higher risk or unmet prerequisite. Never edit the pinned
policy/matrix, fake a result, or declare a required case optional.

- Read the dispatch round, outcome, scope, non-goals, and verification. Compare its `Base`, `Parent branch`, `Feature branch`, `Worktree`, and `Pre-existing changes` with the current repository state. Reconcile changes since dispatch before editing. Do not work on the integration branch or in another agent's checkout. You are the implementer: do the work yourself and do not hand the task to another implementation or audit agent. A coordinator launches the audit; your handoff is the summary file. If the dispatch's `Worktree` is the repository's main checkout (its `.git` is a directory, not a file pointing at a worktree), or the checkout is on the integration branch, stop and report it: the task must be re-dispatched into its own worktree. If a task path already contained user changes, isolate the task or establish an explicit baseline; never treat the whole file diff as your work.
- Read the relevant source and tests. Recheck any prerequisite that could have changed since dispatch. Trace the planned paths and check adjacent callers and state transitions for material omissions. Cover an evident in-scope case from the established contract. Raise a missing product decision or scope conflict before guessing a safeguard.
- If the dispatch cannot be satisfied as written, stop and report it with the evidence before changing anything further: it contradicts the code or a repository rule, it contradicts itself, it rests on something that turns out to be false, or it needs a change outside this repository or the task's scope. Do not guess the intent and do not build a workaround. A wrong dispatch is for the coordinator or the user to correct, and work already done stays in place for them to see.
- In a remediation round, inspect the existing work and address the named findings in place. Preserve portions the audit accepted.

## Implement and verify

- Check the dispatch's placement and artifact obligations against the actual project. Put reusable logic in its owning module and keep entry points/adapters within their defined responsibility. Preserve public/private and dependency boundaries; if a necessary boundary change is outside the approved scope, return it to the coordinator instead of scattering a workaround.
- Update affected canonical docs and diagrams alongside the behavior, using `delivery-docs` or `delivery-diagrams` for substantive work when applicable. When the dispatch names a specialist skill for an artifact, use that skill and link the result in the handoff. If a newly affected artifact was missed in dispatch, address it within scope or report the scope conflict. Do not create a document or diagram merely to fill a checklist.
- Make the smallest coherent change that satisfies the outcome. Put safeguards where the rule is enforced and reuse existing project patterns. Before handoff, exercise the applicable failure and recovery checks and verify any agreed efficiency budget. Report the results with the existing test evidence.
- Run the planned evals and live walkthroughs that apply. Link baseline comparisons and walkthrough evidence in the handoff, with any unverified checks. For requested visual evidence, link running-build screenshots at the applicable dispatch viewports and states, plus short GIFs, recordings, or frame sequences when useful for transitions. Use the dispatch evidence destination or the audit walkthrough guide’s task-scoped default. Use `delivery-evals` for measured quality and the audit walkthrough reference for live journeys. After a fix, replay the affected journey.
- Reuse existing tests that already catch the relevant failures. Add or extend a test when it covers a material behavior or failure mode the existing suite would miss, or when the project requires it. Use the fastest test level that reliably exercises the behavior.
- Run the affected tests, lint/build checks, and observable checks in the dispatch or `AGENT_WORKFLOW.md`. Do not claim a check passed unless it ran and produced that result.
- Update the project's backlog or status files when the task requires it. Keep the task in progress until an independent audit accepts it; record outstanding deployment or device checks honestly. Never set the task's status to done, accepted, complete or the like, and never remove or duplicate its entry or its Status field: the audit's closure marks it done, and the delivery-loop launcher blocks a handoff that did so.
- Do not commit, push, publish, or deploy as part of this handoff unless the user explicitly asks for that action. Leave unrelated changes untouched.

## Handoff

For a path containing literal Markdown markers such as `__` or `**`, a matching v1 reader supports a single summary line like `Worktree: {"v":1,"path":"/tmp/garden__notes"}` in place of the plain line. Use the exact checkout path, compact JSON in that key order, ASCII escapes as in Python `json.dumps(..., ensure_ascii=True, separators=(',', ':'))` and `\u003c` for `<`. Use printable paths without trailing spaces. Do not wrap the line in Markdown, supply both forms, or rewrite existing records. This identifies a path for comparison only. Older readers and other adapters may still refuse it. Stop on refusal.

Write `.agent-delivery/dispatch/<slug>.summary.md` with:

```md
# Implementation summary: <slug> — Round <N>
Base: <branch-point commit SHA used>
Branch: <feature branch used>
Worktree: <checkout path used>

## Worktree changes
<Task-owned changed and untracked paths; pre-existing changes left untouched or reconciled>

## Changed
<Files and behavior, with reasons>

## Verification
<Exact commands and results. Reuse the project's existing verification setup when applicable. If a check needs additional setup or a temporary runner, preserve or link the runnable instructions and supporting files so an independent reviewer can inspect and rerun it against the same candidate from a fresh session. Describe what new or changed tests protect and report their counts separately from full-suite totals when citing counts. Note anything not run.>

## Structure and artifacts
<Placement and dependency decisions; canonical documentation/diagram updates or why none were needed; checks and rendering limits>

## Invariants and limitations
<Project-specific boundaries checked, deviations, remaining work>
```

Summarize the result to the user and point to `delivery-audit`. The summary is evidence to inspect, not proof that the implementation is correct.
