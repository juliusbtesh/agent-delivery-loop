# Agent Delivery Loop backlog

## Evaluate ADL end to end

Status: first passing Codex calibration reference recorded. The Claude Code connector is available for local preflight. Routing is product-neutral through one `BENCHMARK.md`, and the run starts with `delivery-setup`, then `delivery-loop`. Preflight proves the host loads the skills, `--repeat N` records variance, and a fresh-project setup scenario exists. The first clean Claude Code baseline (checklist with `--repeat 3`, then greenfield setup), the Codex re-baseline and the Antigravity connector are pending. Existing earlier runs were deleted because they predate the neutral routing and the artifact-based gates.

Create a tiny, resettable reference app and a fixed task that exercises all nine ADL skills from initial setup through verified completion. A candidate is a local checklist with a seeded persistence bug and a small workflow change. Use a disposable Git repository and a local integration branch so nothing is published or deployed.

- **Scenario:** Version the initial repository state, local delivery policy and acceptance criteria. Keep the invocation short. Reserve an injected regression for a separate scenario. Map each skill to an observable outcome. Include discovery, backlog, implementation, docs, diagrams, evals, independent audit, and integration. Collect visual evidence at the chosen breakpoints without waiting for owner review.
- **Scoring:** Verify the final app behavior with external checks. Score planning quality, scope control, correct use of each skill, independent review and any remediation of actual findings, fidelity to approval gates, and delivery evidence. Measure elapsed time, tool calls, retries, and human interventions. Collect input, output, cached, and reasoning tokens by stage where the host exposes them. Record unavailable telemetry and report cost separately.
- **Repeatability:** Pin the fixture, prompt, scoring rubric, tool permissions, ADL revision, model ID and settings. Save the plan, task artifacts, audit outcomes, and measured usage. Use the same setup for model comparisons and repeat runs to show variability.
- **Regression use:** Run the checklist scenario end to end for every ADL change and compare with the last accepted baseline. Run all four scenarios for release and model comparisons. Hold the model and settings fixed when comparing ADL revisions. Hold the ADL revision fixed when comparing models. Report score, usage, and runtime changes together and explain regressions before accepting a change.

### Organize runs by provider, product, and model

Keep benchmark fixtures, tasks, runner, and rubric shared under `benchmarks/`. Organize local comparison summaries under `benchmarks/results/<provider>/<product>/<model-id>/`, starting with OpenAI, Anthropic, and Google. Git ignores generated summaries; explicitly export a reviewed copy to share a run. Keep raw runs local and use the same hierarchy there, with a unique run ID for each trial.

Record the product and host version, exact model ID or displayed label, observable settings, date, ADL revision, and scenario and rubric revisions. Record missing telemetry explicitly. Treat comparisons across products as comparisons of the full setup, including tools, approval behavior, and context handling. Isolate model comparisons within a common host and tool configuration when available. Maintain a shared comparison table linking to each result's evidence and limitations.

### Keep runs short and bounded

Use small, offline fixtures, preflight the tools and declare local Git permissions in the disposable project before starting. The wrapper never waits for an owner decision. Use a 15-minute per-run safety ceiling during calibration, including review, remediation and external scoring. Establish the comparison budget from baseline evidence. Preserve historical runs under their original budgets. Count every trial within its stated run budget. Allow one planned remediation round and no automatic retries or deadline extensions.

Enforce deadlines outside the agent. At timeout, stop the run and its managed subprocesses, record the last completed stage and available usage, and score the scenario as timed out. Record an unmet prerequisite as blocked. Both outcomes must produce a report, even when no task artifacts are available. If the reference scenario routinely approaches the cap, simplify the scenario before using it as a baseline.

## Make benchmark runs easier to compare

Status: done on the dashboard task branch. Independent audit passed and the owner approved the rendered comparison. Bring scenario and comparison-group selection into the shared dashboard controls, with the same selection available in Overview and Run history. Make it easy to find and compare two runs in the same group. Give the original delivery verdict, replay verdict, and execution quality distinct labels. Keep runtime and usage visible in the comparison, with detailed evidence reachable from each run.

Acceptance: starting on Overview, select a scenario and a group, compare two eligible runs, open the evidence for one, then return with the selection intact. A group with one run explains why no comparison is available. Verify original scores, replay scores, and quality results with existing local and example reports. Review keyboard navigation, the run detail header, and the comparison walkthrough at 375, 768, and 1280 px. Save rendered evidence locally in the delivery handoff for owner review before committing the UI.

Scope: the read-only dashboard and its documentation or tests as needed. The current runner, scorers, measured reports, and local evidence format remain the data source.

## Separate delivery report facts (`delivery-report-facts`)

Status: included in 3.1.0 as a presentation-only helper, covered by the dashboard tests.

Improve a human-facing, read-only delivery report helper in `benchmarks/dashboard.py` to clearly display independently evidenced content verdict, local closure, and integration as separate facts (showing `unknown/unobserved` when absent), and to distinguish review attempt from dispatch round.

Acceptance: a pure, non-mutating presentation function returns deterministic human-readable text with five separate lines (`Content verdict (independently evidenced)`, `Local closure`, `Integration`, `Review attempt`, `Dispatch round`); absent, empty, non-scalar, or boolean values render as `unknown/unobserved`; one fact is never inferred from another or from legacy `result`; review attempt and dispatch round remain distinct even when values differ or only one is present.

Scope: presentation-only helper in `benchmarks/dashboard.py` and focused deterministic display tests in `benchmarks/tests/test_dashboard.py`. No changes to validation, parser acceptance, receipt schemas, permissions, authority, launchers, workflow control, execution, Git closure responsibility, integration actions, or legacy behavior.

### provider-add-ons

- Status: Done
- Outcome: the launcher is a generic core, and Claude, Codex and Antigravity are add-ons behind one simple interface (ADL 4.0.0). Behaviour is unchanged.

### provider-shared-helpers

- Status: Done
- Outcome: the three provider add-ons share one small module of generic helpers, and constants are constants. Behaviour is unchanged.
