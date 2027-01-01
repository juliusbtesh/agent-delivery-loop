---
name: delivery-audit
description: Independently audit a repository implementation against its dispatch and actual diff as a senior maintainer would, at a depth weighed for the change, rerun relevant checks, and give an acceptance or precise remediation verdict. Use when a user asks to verify work produced through an agent handoff.
---

# Delivery Audit

The invocation argument is the dispatch slug. Audit in the feature-branch worktree recorded by the dispatch. Read that checkout's `AGENTS.md` and `AGENT_WORKFLOW.md` when present, then the task source, `.agent-delivery/dispatch/<slug>.md`, and the implementation summary if present. The dispatch carries the scope and checks when no workflow file exists. Treat the summary as a set of claims. Inspect the actual working tree, including untracked files; do not infer the result from the summary alone.

Review as a senior maintainer deciding whether this is ready to ship, not as a checker ticking the dispatch's list. Stay read-only until the verdict: do not fix what you find.

## Settle what the task really requires

The dispatch is the assignment, not the final word on what is correct. Before judging the work, build a short decision ledger: the task source and its acceptance criteria, the dispatch, the repository's own rules and invariants (`AGENTS.md`, `AGENT_WORKFLOW.md`, feature documents, any project skill that covers the changed surface), and later decisions by the owner that the dispatch records. Authority matters more than recency. When the dispatch contradicts a repository rule, omits one that plainly applies, or rests on an assumption the code disproves, that is a finding against the dispatch: name the contradiction and the behavior it affects, and do not accept work merely because it did what a mistaken dispatch asked. Keep unresolved product decisions separate from confirmed defects, and do not invent requirements from preference.

## Plan the audit

Weigh the change before reviewing it. Every audit runs the core steps below. Each lens is a deeper review kept in its own file under `references/`; open a lens only when the change calls for it, and at the depth it calls for. Applying every lens to every change wastes the audit and buries the findings that matter.

| Lens | Apply when the change… | File |
| --- | --- | --- |
| Product logic | alters a business rule, a workflow, a default, validation, or what a user can do or see | `references/product-logic.md` |
| Architecture, reuse and efficiency | changes module ownership, file placement or dependency boundaries; adds a service, endpoint, helper, query, component, state store or loading path; or changes the work done per request or per item | `references/architecture-reuse-efficiency.md` |
| Security | touches a trust boundary (authentication, roles and permissions, tokens, input parsing, file or URL handling, messages between windows or services, configuration, a new dependency), or reads, stores, returns, logs, exports or sends onward sensitive data: personal, financial, health or confidential business data, credentials, or anything the project restricts to some audiences | `references/security.md` |
| Contract drift | changes something another repository, service or deployed client calls or consumes, or consumes something another repository is changing | `references/contract-drift.md` |

Start from the `Audit depth` the dispatch records, then read the diff and adjust. You may raise the depth or add a lens when the diff touches more than the dispatch expected, and must say so. You may lower or drop one only with a stated reason tied to the diff. A copy change, a style fix or a version bump usually needs the core steps only; a new endpoint or a change to who may do what usually needs most lenses. Write the plan down before reviewing: the lenses chosen, the depth of each, and the lenses skipped with the reason. The plan appears in the verdict.

## Core steps (every audit)

1. Compare the dispatch outcome, scope, non-goals, and current task state with `git status`, staged and unstaged diffs, untracked files, and the relevant source. Verify the recorded feature branch, worktree, parent branch, base commit, and pre-existing changes against the current tree. If the task was implemented in the repository's main checkout or on the integration branch instead of its own worktree and feature branch, report **cannot verify** with that reason rather than auditing or committing there. Review task changes against the branch-point `Base`, especially when this branch inherits a prior accepted feature; do not attribute inherited commits to the current task. If a path had prior edits and no reliable baseline exists, do not attribute its whole diff to the task; isolate the change or report the limit. Check for missing work and unrequested scope.
2. Follow the requested behavior through the affected entry point, state changes, outputs, and failure paths, reading the unchanged code the change depends on: immediate callers and callees, shared helpers, types and nearby tests. A passing unit test or plausible-looking UI does not establish that the whole flow works. Check the relevant correctness cases: null, empty and error states, boundaries, stale state, races, partial responses, and anything that fails open. A decision that new code takes from the wording of free text or of a message, where a field could carry it, is a finding.
3. Check the change against the project's stated invariants and conventions, and search for every call site and symmetric case of a changed signature, enum, contract or state transition. Do not rely on compilation alone.
4. Test the tests. For each rule the task introduces or protects, confirm a test would fail if the rule were removed: make the smallest breaking edit, run the relevant tests, record which fail, and restore the file. A rule no test notices is a verification gap whatever the pass count says. Check what distinct coverage the new or changed tests provide and flag duplication when it adds meaningful maintenance or runtime cost. Record content hashes of the task's files before the first experiment and confirm they match afterwards, so the tree you judge is the tree the implementer left.
5. Rerun the checks needed to substantiate the verdict, sized to the change's real blast radius. In an ADL run the project's listed checks have already been run on this exact work and their saved output is named in your assignment: read it rather than repeating them, and spend your effort on what they do not cover. Start with the narrowest command that could disprove a suspected problem, then widen to everything the change can affect: a changed shared validator, type, default or transport helper reaches every caller and their tests, not only the tests named after the changed file. Before running a command, know what it does: read-only, local output, external calls, data changes, messages sent, or a deploy. A command called test, verify or dry-run is not thereby harmless. State which checks ran, which did not, and why. Compare claimed counts with observed results when counts matter.
6. For secret exposure, inspect changed content and use established repository scanners when available; a pattern search alone cannot prove a diff is secret-free.
7. Independently check eval evidence against the agreed cases, baseline and thresholds. Reproduce material results as needed with `delivery-evals`. Record live walkthrough coverage as skipped, focused, or full journey with a reason based on the actual diff and project gates. When applicable, follow the [live walkthrough guide](references/live-walkthrough.md), including its stop rule for missing prerequisites. Report actual coverage and distinguish a product defect from blocked verification. Check that documentation and backlog status reflect what was actually verified. Compare affected canonical docs and diagrams with the final behavior, including relevant error paths; verify their placement, links and any required rendering checks. Reassess the dispatch's claim that no artifact update was needed. Use `delivery-docs` and `delivery-diagrams` as verification guidance only when relevant, remaining read-only; return corrections as findings rather than fixing them during audit. Distinguish proposed design from shipped behavior and report unverified rendering honestly.
8. Before the verdict, recheck the worktree against what you reviewed. If the content changed during the audit, review the difference or say what the verdict does and does not cover.

## Lenses

Run the lenses in your plan, each from its file, at the planned depth. They are independent of one another; when separate agents are available and a full-depth audit selects several, they may run as parallel read-only reviews that report to you, and you reconcile their findings against the same tree and remove duplicates. Each such reviewer takes exactly one lens, reads and runs checks but changes nothing, writes no audit record, and does not delegate again. Never hand the audit itself to another agent, and never start a second auditor for the same round: you are the auditor, you reconcile the findings, and you write the one record. Prefer doing the lenses yourself in sequence unless the change is large enough that parallel lens reviews clearly save time.

A lens finding must be anchored the same way as any other: the file and line, the triggering scenario, the consequence, and the smallest reasonable direction for correction. Do not report a hypothetical that reading the code or running a deterministic check resolves, and do not list generic best practices.

## Verdict

Complete the planned review before requesting remediation and report all substantiated blockers together. If a prerequisite prevents checking a path, record that gap and finish the review you can verify. In a later round, check the fixes and the paths they affect. If another blocker surfaces, say whether it came from a new change, newly available evidence, or a gap in the earlier review.

- **accepted:** the work does what was asked and no defect that matters remains. A minor gap is a follow-up with its reason, not a rejection.
- **remediation_needed:** list each thing that must change, with the affected location, evidence, impact and the check that would show it fixed. When the fault is in the dispatch, say so, so the implementer is not asked to repeat it.
- **cannot_verify:** name the missing prerequisite or access and what was already reviewed.

Classify findings by consequence, not by whether the dispatch named the case or how many tests passed.

- **Blocking defect:** reproducible incorrect in-scope behavior, race, material regression, security or invariant breach, or material efficiency or reuse cost. Reproduce it once with the narrowest decisive evidence. An exploitable cross-audience data exposure, authorization bypass or repository secret is blocking unless proven unreachable. Only an explicit recorded owner decision changes scope.
- **Failed required check:** never accept it. Decide whether it shows a product defect (remediation_needed) or a broken prerequisite (cannot_verify), and never relabel it a pass.
- **Verification gap:** missing evidence is not proof of a defect. A required test that is a task deliverable and missing is remediation_needed; an unavailable prerequisite that acceptance depends on is cannot_verify; otherwise record a follow-up.
- **Follow-up:** a non-blocking improvement, often pre-existing, or something acceptance leaves unproven against the real thing (a real sign-in, a deployed provider, a contract met only by a fake). Start the latter with `Owed verification:` and say what it waits for. Do not add follow-ups to the backlog yourself.

Report a finding only when the code or observed behavior supports it. Identify pre-existing problems separately and preserve unrelated work.

## The answer

You judge; ADL records. Your final message is the verdict as one JSON object, with no other text before or after it; an answer with more around it is asked for again:

```json
{"verdict": "accepted", "summary": "...", "findings": [], "follow_ups": [{"what": "...", "reason": "..."}]}
```

`verdict` is `accepted`, `remediation_needed` or `cannot_verify`. Put blocking findings in `findings`, one string each, and non-blocking gaps in `follow_ups`. In `summary`, say briefly: the lenses run and skipped with reasons, what each found, the behaviors you verified as sound, which evidence you observed and which is the implementer's claim, and the smallest step that would settle anything unverified. A passing build, mocked test or source read does not prove deployed behavior. Do not type task names, rounds or commit IDs, and do not write the audit record or the next dispatch round: ADL writes both from your answer.

In a delegated run your assignment already says what you may commit. In a chat or native review, run `delegate.py begin-review` (beside the `delivery-loop` skill) first, review, commit as below if accepting, write the JSON to a file outside the worktree and run `delegate.py record` with the candidate ID it printed. That saves the same result as a delegated run. Where the launcher cannot run, say the verdict in the chat and that no ADL result was saved.

## Accepted-task closure

Only an accepted review commits. Do not commit, or change any file, when rejecting, when unable to verify, while [owner visual approval](references/live-walkthrough.md#rendered-evidence-and-owner-review) is still pending, or when the owner or project opted out of committing. When the owner approves pending work in a chat review, run `begin-review --approve-visual <candidate>`, then commit and `record` your answer.

Otherwise mark the task's status done in its backlog if it has one, then commit all of the reviewed work, unchanged, in one new commit on the feature branch, following the project's commit rules so hooks and signing run. If the work is already committed and nothing is left, do not make another commit. Stage only task-owned changes and check that unrelated files are excluded. Write a subject naming the task and outcome, and a body explaining the behavior changed, important choices and verification results. Never merge, push or touch another branch. If Git cannot commit, say why instead of claiming completion.
