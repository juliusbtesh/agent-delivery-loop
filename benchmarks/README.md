# Agent Delivery Loop benchmark

The benchmark starts with one short invocation. The sample repository holds the product brief and its unattended local delivery policy. A pinned copy of the real ADL skills is available to the agent. ADL owns planning, delegation, audit, commit, integration and local promotion. The wrapper launches, measures and independently scores the outcome.

```sh
python3 benchmarks/runner.py rehearse
python3 benchmarks/runner.py preflight --product codex
python3 benchmarks/runner.py run --product codex --model gpt-6.1-sol --reasoning low
python3 benchmarks/runner.py run --product codex --profile sol-astra
```

- **Rehearse** uses separate scripted implementation and audit processes, actual Git worktrees and merges, and actual browser measurements. It tests the scorer against the known broken seed and the known good result. This is verification of the wrapper, not a result for an AI product.
- **Preflight** checks the product launcher and Git permissions in the disposable workspace, plus the external browser scorer. It also verifies, from within the product's workspace restrictions, that the sample's browser-evidence command can render the intentionally broken seed and return evidence. It spends no model quota.
- **Run** repeats preflight, then gives the agent the scenario prompt byte for byte. One shared deadline covers the agent's full loop and external scoring. Calibration defaults to 900 seconds as a safety ceiling. Use `--wall-clock-seconds` to record an explicit budget, and use the same budget for runs in a comparison. The wrapper attempts one launch and never sends approvals, retries or remediation instructions. The test project permits one ADL remediation and documents the preauthorized local Git steps. Any unexpected approval request is a blocker.

## Open the dashboard

```sh
python3 benchmarks/dashboard.py
```

Open [the local dashboard](http://127.0.0.1:8730). The dashboard is read-only and uses Python's standard library. It refreshes when opened, when its window regains focus, or when you select **Refresh**. It reads the ignored raw run directory and optional local summaries. Preflight probes and scripted rehearsals stay out of the comparison view. Use the synthetic **Examples** tab to explore the dashboard before you have a measured run. Use **Overview** for the comparison chart and **Run history** for the paginated, filterable list. Select a bar for its summary or open a history row for evidence and role detail.

The dashboard server binds to loopback. Real measurements and evidence stay on the machine. Use `--port` to select another local port. Stop the server with Control+C.

## Shared rules for new scenarios and products

The runner loads the versioned [protocol](protocol.json) once and records its version and hash in every new report. Every benchmark launched through this runner inherits the same lifecycle, default safety ceiling, zero automatic retries, evidence format, and comparison rules. Keep the exact prompt, fixture, rubric, ADL skill revision, and time budget fixed when comparing products or role profiles on a scenario. Record observed model settings and coverage.

A new scenario supplies its own brief, fixture, unattended local policy, and acceptance checks. A new product connector maps its native timing, token, and quota evidence into the shared report. Where a product does not expose a measurement, leave it unknown. A scenario's browser checks and promotion requirements apply only when that scenario calls for them.

The common timing report records setup, the agent workflow, telemetry collection, external verification, and scoring. Codex role timing comes from its persisted lifecycle events. Role windows can overlap with each other and with the coordinator, so do not sum them into total runtime. An interrupted role has observed elapsed time where available and no claimed finish. Local Git milestones record the commit timestamp of each advanced branch. These timestamps show when the commits were made; walkthrough and audit evidence establish when their checks passed.

The common review quality report records the explicit first-round audit verdict, first-pass acceptance, completed remediation rounds, and the blocking findings that triggered a repair. The wrapper observes the existing ADL audit and handoff files and keeps local snapshots when a new round supersedes them. A repair request, a new implementation summary, and a conclusive re-audit are distinct evidence. A completed remediation is a distinct later round with a conclusive re-audit. Mutation tests and tool failures do not count as repairs. Missing or conflicting first-round evidence stays unknown. Quality metrics enrich the report without changing the scenario score.

Python 3.10+, Git, Node, and an existing Chromium browser are required. Use `ADL_CHROME` to select its executable if needed. The product launcher should be authenticated before the run. Run from a normal local shell so the product and browser can initialize their own security policies.

The sample's walkthrough command requests fixed browser checks for a disposable Git worktree. The shared runtime renders a bounded snapshot of the sample's HTML, CSS and JavaScript, returns the observed states and captures, and leaves the agent responsible for interpreting the results and making delivery decisions.

The `sol-astra` profile sets GPT-6.2 Sol / medium for coordination, GPT-6.2 Sol / low for implementation, and GPT-6.2 Astra / low for independent audit. The wrapper records each session’s observed model label and reasoning settings. An unverified profile cannot pass. The scenario prompt and rubric are shared.

The connector defines only launch, permission probing, skill discovery path, version and normalized observations. The shared wrapper owns lifecycle, rubric, evidence, and output. Only the Codex connector is implemented. It starts a fresh local session and allows Codex to persist its normal session records for delegation. The connector can verify successful child launches from the matching local parent rollout when the CLI event stream omits them. Configured model and reasoning are recorded separately from serving identity. The legacy `tokens` field is the coordinator's final CLI usage. Use `usage.totals` for comparisons. The connector follows local parent/child session links and reads the last cumulative usage per session, including nested agents. Unavailable fields stay null. Missing session records, quota failures, and timeouts preserve any observed counts as partial. Only passing runs with complete token coverage set `comparison_ready`. Rehearsals use no model quota.

When Codex emits quota snapshots, reports include the first and last observed account percentages for each usage window. Quota deltas are reported in percentage points only when both snapshots are in the same window. They can include concurrent account activity. Keep setup-chat and smoke-probe usage separate when comparing trials.

Results are organized under ignored `.local/<provider>/<product>/<run-id>/` within this directory. Optional comparison summaries under `results/` are also ignored. Logs, screenshots and reports stay in that run directory. The isolated Git fixture is in a fresh temporary folder and its path is recorded in the result. Each trial gets a fresh repo and can preserve its artifacts regardless of outcome. Process group cleanup covers managed descendants. Detached jobs are prohibited.

The earlier proof of concept and its retained V1 reports are historical evidence. V2 removes the forced defect injection and owner callback loop. It verifies a clean end-to-end run with the actual skills; audit defect detection can be a separate scenario.
