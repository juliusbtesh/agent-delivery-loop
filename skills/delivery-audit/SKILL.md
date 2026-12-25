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
2. Follow the requested behavior through the affected entry point, state changes, outputs, and failure paths, reading the unchanged code the change depends on: immediate callers and callees, shared helpers, types and nearby tests. A passing unit test or plausible-looking UI does not establish that the whole flow works. Check the relevant correctness cases: null, empty and error states, boundaries, stale state, races, partial responses, and anything that fails open.
3. Check the change against the project's stated invariants and conventions, and search for every call site and symmetric case of a changed signature, enum, contract or state transition. Do not rely on compilation alone.
4. Test the tests. For opted-in contained R1 changes, establish distinct fault-family sensitivity using the existing harness and only targeted missing or novel cases; one actual independent execution may cover multiple distinct criteria with explicit evidence. Keep all pinned negative/boundary/recovery requirements. For all other changes (including legacy and R2/R3), for each rule the task introduces or protects, confirm a test would fail if the rule were removed: make the smallest breaking edit, run the relevant tests, record which fail, and restore the file. A rule no test notices is a verification gap whatever the pass count says. Check what distinct coverage the new or changed tests provide and flag duplication when it adds meaningful maintenance or runtime cost. Record content hashes of the task's files before the first experiment and confirm they match afterwards, so the tree you judge is the tree the implementer left.
5. Rerun the checks needed to substantiate the verdict, sized to the change's real blast radius. Start with the narrowest command that could disprove a suspected problem, then widen to everything the change can affect: a changed shared validator, type, default or transport helper reaches every caller and their tests, not only the tests named after the changed file. Before running a command, know what it does: read-only, local output, external calls, data changes, messages sent, or a deploy. A command called test, verify or dry-run is not thereby harmless. State which checks ran, which did not, and why. Compare claimed counts with observed results when counts matter.
6. For secret exposure, inspect changed content and use established repository scanners when available; a pattern search alone cannot prove a diff is secret-free.
7. Independently check eval evidence against the agreed cases, baseline and thresholds. Reproduce material results as needed with `delivery-evals`. Record live walkthrough coverage as skipped, focused, or full journey with a reason based on the actual diff and project gates. When applicable, follow the [live walkthrough guide](references/live-walkthrough.md), including its stop rule for missing prerequisites. Report actual coverage and distinguish a product defect from blocked verification. Check that documentation and backlog status reflect what was actually verified. Compare affected canonical docs and diagrams with the final behavior, including relevant error paths; verify their placement, links and any required rendering checks. Reassess the dispatch's claim that no artifact update was needed. Use `delivery-docs` and `delivery-diagrams` as verification guidance only when relevant, remaining read-only; return corrections as findings rather than fixing them during audit. Distinguish proposed design from shipped behavior and report unverified rendering honestly.
8. Before the verdict, recheck the worktree against what you reviewed. If the content changed during the audit, review the difference or say what the verdict does and does not cover.

## Lenses

Run the lenses in your plan, each from its file, at the planned depth. They are independent of one another; when separate agents are available and a full-depth audit selects several, they may run as parallel read-only reviews that report to you, and you reconcile their findings against the same tree and remove duplicates. Each such reviewer takes exactly one lens, reads and runs checks but changes nothing, writes no audit record, and does not delegate again. Never hand the audit itself to another agent, and never start a second auditor for the same round: you are the auditor, you reconcile the findings, and you write the one record. Prefer doing the lenses yourself in sequence unless the change is large enough that parallel lens reviews clearly save time.

A lens finding must be anchored the same way as any other: the file and line, the triggering scenario, the consequence, and the smallest reasonable direction for correction. Do not report a hypothetical that reading the code or running a deterministic check resolves, and do not list generic best practices.

## Quality policy v1 (opt-in)

When the launcher requests quality evidence, honor the immutable pinned
acceptance-case floor and the actual risk. A semantic concern that the
path classifier misses still raises the audit depth. Record independent
observed output for every required case, as specified by the launcher and
ADL's `QUALITY-POLICY.md`. Check the actual candidate and runtime evidence
before writing `receipts.json`. Missing, stale, claimed or insufficient
evidence cannot be Accepted. If elevated risk needs unpinned cases, return
Cannot verify and name the re-dispatch required. Never edit the policy or
matrix. At R1, one independently executed canonical walkthrough on the exact candidate may support distinct case-specific artifacts; use the optional pinned structured recorder/projection only when exact distinct observations exist. Audit gaps with focused checks, not a second full harness. Implementer output alone never establishes independent evidence. Higher-risk rules unchanged. Existing independent audit, test-the-tests and project rules still
apply; a receipt alone is not correctness evidence. No automatic audit
receipt reuse. The optional owner-controlled synthetic `evidence_reuse.py`
pilot documented in `EVIDENCE-REUSE.md` observes one allowlisted JSON assertion
and may advise check reuse under unchanged known inputs; it cannot substitute
for required independent evidence or high-risk checks. Produce all required
receipts before acceptance or commit.

## Verdict

Complete the planned review before requesting remediation and send all substantiated blockers together in the same dispatch. If a prerequisite prevents checking a path, record that gap and finish the remaining review you can verify. In a later round, check the fixes and the paths they affect. If another blocker surfaces, say whether it came from a new change, newly available evidence, or a gap in the earlier review.

- **Accepted:** no blocking finding remains and required checks have produced enough evidence for the requested outcome. Complete the accepted-task closure below, then report the evidence, limitations, commit result, and task status. Push or deploy only with authorization for that destination and action.
- **Remediation needed:** leave the implementation in place. Update `.agent-delivery/dispatch/<slug>.md` to Round `<N+1>` with specific findings, affected locations, expected corrections, and checks that will prove them fixed. Remove or supersede the old summary so the next implementer cannot mistake it for the new round. Do not silently widen the task. When the fault is in the dispatch, say so in the round and correct the instruction, so the implementer is not asked to repeat it.
- **Cannot verify:** report the concrete missing prerequisite or access and the portion already audited. Do not mark the task complete.

Whatever the verdict, record it in `.agent-delivery/dispatch/<slug>.audit.md` in the task worktree, beside the dispatch and the implementation summary, replacing the previous round's file. It is the auditor's own record; the dispatch stays the instruction the implementer reads, so remediation findings still go into the dispatch's next round as above. Start with `# Audit: <slug> — Round <N>`, then one line each for `Verdict:` (exactly Accepted, Remediation needed or Cannot verify), `Reviewed:` (the working-tree diff against the base SHA, or the commit SHA), `Reviewer:` (your own session or agent identity, which must not be the implementer's) and `Depth:` (the lenses run). Then list the checks with each marked as observed by you or claimed by the implementer, the findings (each blocking one with path, evidence, impact and the check that would show a fix, or `None`), the limitations, and one line per earlier round with its verdict. Add `Commit:` with the SHA once the closure commit exists. For an accepted task, add one `Owed verification: <what is owed> — waits for <what>` line per follow-up that acceptance leaves unproven against the real thing, or a single `Owed verification: None`. Keep the file local with the other handoffs.

Classify findings by consequence, not by whether the case was named in the dispatch or how many tests passed.

- **Blocking defect:** a reproducible in-scope incorrect behavior, race, material regression, security/invariant breach, or material efficiency/reuse cost. Return Remediation needed; reproduce once with the narrowest decisive source or runtime evidence, preserve it, and require correction and focused regression evidence. Do not silently relabel it a minor follow-up because other gates passed. An exploitable cross-audience data exposure, authorization bypass, or repository secret is blocking unless proven unreachable. A scope disagreement requires an explicit recorded owner decision and re-dispatch; no exception overrides mandatory policy, security or project invariants.
- **Failed mandatory check:** never accept on a failed required check, regardless of the remaining pass count. Inspect the retained result to distinguish a confirmed product defect (Remediation needed) from a broken/missing verification prerequisite (Cannot verify). Preserve the actual failure; never relabel it as a pass, conceal it, or repeat the full harness simply to obtain a passing receipt.
- **Verification gap:** missing evidence or a test that cannot detect removal of a required rule is not proof the product is broken. If the required test itself is a task deliverable, return Remediation needed for the missing test; if the prerequisite is unavailable, return Cannot verify until established. If no mandatory acceptance criterion or applicable invariant depends on the evidence, record the limited coverage as a follow-up without inventing a defect or audit credit.
- **Follow-up:** a genuinely non-blocking, often pre-existing improvement that does not undermine scope, acceptance, or applicable invariants. Report it separately; do not silently expand the task.

Report a finding only when it is supported by the code or observed behavior and relevant to the task. For each blocking finding, name the affected path, evidence, impact, and a check that would demonstrate a fix. Identify pre-existing problems separately from what the task introduced. Preserve unrelated work and avoid automatic retries without a defined stopping point.

Keep the verdict short, and always include, even when there are no findings:

- the audit plan as run: lenses applied and their depth, lenses skipped and why, and any change from the dispatch's `Audit depth`;
- one line per applied lens saying what was checked and what was found or not found;
- the controls and behaviors you verified as sound, so the owner knows what was covered;
- what could not be verified from here (a real sign-in, deployed configuration, production data, runtime-only behavior) and the smallest next step that would settle it;
- which evidence you observed yourself and which is the implementer's claim. A passing build, a mocked test or a source read does not prove deployed behavior.

## Accepted-task closure

By default, an accepted task receives one detailed local commit before it is marked done. If the project or dispatch requires [pre-commit visual approval](references/live-walkthrough.md#rendered-evidence-and-owner-review), report the technical verdict and evidence as awaiting owner visual approval, and defer both status closure and commit. Resume closure after the approval is recorded for the current audited state. An explicit user instruction or project workflow may opt out of committing for that task. This default does not override a current instruction to leave a repository uncommitted. When opted out, record `Closure: no-commit` and leave HEAD and the entire task source unchanged. The task remains open and ineligible for integration. Keep `Verdict: Accepted` separate from `Closure: pending visual approval`, `Closure: committed` or `Closure: blocked`. A provider handoff cannot grant owner approval.

Identify task-owned paths and hunks against the dispatch baseline. Prepare the existing task source's accepted or done status for inclusion in the task commit; that status line is the only task-source change the closure makes. When acceptance leaves something unproven against the real thing (a real sign-in, a deployed provider, a contract met only by a fake), do not add it to the task source yourself: record it in the audit record's `Owed verification:` lines, saying what is owed and what it waits for. The coordinator adds it to the task source after verifying the closure. Stage only task-owned changes; inspect the staged diff and check that unrelated staged or untracked work is excluded. Do not use an all-files stage or commit command. Run the checks as their own step and commit only after seeing them pass; never chain a commit behind a check in a way that continues past a failure. If the task cannot be isolated from pre-existing work, or Git cannot commit, report **accepted but closure blocked** with the precise reason. Keep or restore the task's open status where it can be done without disturbing user edits, and do not claim completion.

Write a commit subject naming the task slug and outcome. The body should explain the behavior changed, important implementation choices, verification commands and results, and the audit verdict or known limits. Commit on the recorded feature branch and report its SHA. If a suitable task-only commit already exists for this accepted round, verify its contents and SHA instead of creating a duplicate. Never merge or push as part of this default.
