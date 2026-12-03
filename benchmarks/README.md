# Agent Delivery Loop benchmark

The benchmark starts with one short invocation: `Read BENCHMARK.md in this directory and follow it.` Every product receives the same product-neutral `BENCHMARK.md` (from the scenario's `benchmark.md`), so it does not depend on a host auto-loading `AGENTS.md`, `CLAUDE.md` or any other instruction file. It tells the agent to run `delivery-setup` as a verification pass, then `delivery-loop` for the selected task, with implementation and audit in separate fresh agents, and to finish with no questions. The sample repository holds the product brief, the task source and its unattended local delivery policy. A pinned copy of the real ADL skills is available to the agent. ADL owns planning, delegation, audit, commit, integration and local promotion. The wrapper launches, measures and independently scores the outcome.

```sh
python3 benchmarks/runner.py rehearse
python3 benchmarks/runner.py preflight --product codex
python3 benchmarks/runner.py run --product codex --model gpt-6.1-sol --reasoning low
python3 benchmarks/runner.py run --product codex --profile sol-astra
python3 benchmarks/runner.py preflight --product claude
python3 benchmarks/runner.py run --product claude
python3 benchmarks/runner.py run --product claude --repeat 3
python3 benchmarks/runner.py run --product claude --scenario greenfield-setup
```

- **Rehearse** uses separate scripted implementation and audit processes, actual Git worktrees and merges, and actual browser measurements. It tests the scorer against the known broken seed and the known good result. This is verification of the wrapper, not a result for an AI product.
- **Preflight** checks the product launcher and Git permissions in the disposable workspace, plus the external browser scorer. It also verifies, from within the product's workspace restrictions, that the sample's browser-evidence command can render the intentionally broken seed and return evidence. It spends no model quota.
- **Run** repeats preflight, then gives the agent the scenario prompt byte for byte. One shared deadline covers the agent's full loop and external scoring. Calibration defaults to 900 seconds as a safety ceiling. Use `--wall-clock-seconds` to record an explicit budget, and use the same budget for runs in a comparison. The wrapper attempts one launch and never sends approvals, retries or remediation instructions. The test project permits one ADL remediation and documents the preauthorized local Git steps. Any unexpected approval request is a blocker.

## Scenarios and repeat trials

- **`responsive-checklist`** (default): a seeded checklist app. The agent runs `delivery-setup` as a verification pass, then `delivery-loop` and `delivery-promote`. It is scored by real browser checks, the handoff artifacts and local promotion.
- **`greenfield-setup`**: an empty project with an idea and scripted owner answers. The agent runs `delivery-setup` as a fresh project and is scored on what it leaves: `AGENT_WORKFLOW.md`, an ordered `BACKLOG.md`, the `project-delivery` skill (frontmatter read in any order) with relative links, or a recorded note for a link the host refused, ignore rules, the local `staging` and `production` branches, no scaffolded code and no commit. It has no browser stage and no scripted rehearsal.

A scenario's `scenario.json` states whether it needs the browser, which promotion branches the fixture creates, whether it starts with the project's discovery links (`project_links`, for a project that is already configured; Claude's sandbox protects the agent skill directories, so setup reconciles those links instead of creating them) and which scorer module reads the result. Add a scenario by supplying that file, `prompt.md`, `benchmark.md`, `rubric.json`, a fixture and, if it is not the checklist, a scorer returning each gate's result.

`--repeat N` runs N independent trials in sequence, each in a fresh repository, and prints the group's pass rate and the min, median and max pass time. A repeat is not a retry: every trial counts, and a blocked trial stops the rest because a harness problem would repeat. The dashboard shows each group's range. Trials take about six minutes each and leave tens of megabytes of captures.

## Open the dashboard

```sh
python3 benchmarks/dashboard.py
```

Open [the local dashboard](http://127.0.0.1:8730). The dashboard is read-only and uses Python's standard library. It refreshes when opened, when its window regains focus, or when you select **Refresh**. It reads the ignored raw run directory and optional local summaries. Preflight probes and scripted rehearsals stay out of the comparison view. Use the synthetic **Examples** tab to explore the dashboard before you have a measured run. Use **Overview** for the comparison chart and **Run history** for the paginated, filterable list. Select a bar for its summary or open a history row for evidence and role detail.

The dashboard server binds to loopback. Real measurements and evidence stay on the machine. Use `--port` to select another local port. Stop the server with Control+C.

## What a gate may require

The wrapper adds no workflow of its own. A gate may only require an artifact that an ADL skill defines (the dispatch, the implementation summary, the audit record, the project-delivery skill and workflow file that setup writes) or that the scenario's brief and recorded owner policy ask of the project (the README, the Mermaid flow, the walkthrough). If a gate needs something the skills do not define, the skills have a gap, and the fix belongs in the skills.

## What each run records

Beyond timing, tokens and gates, every run records, product-neutrally:

- **Skill coverage.** Which ADL skills ran, in what order and in which role (`skills_invoked`, `skill_coverage`). Claude Code reports every session. Codex exec exposes only coordinator `SKILL.md` reads, so the report states that scope and marks unseen skills as not exposed rather than skipped. The rubric requires `delivery-setup` before `delivery-loop` and treats the others as expected, with `delivery-discover` optional because the owner already selected the task. Invoking a skill is not enough: `delivery_loop` also needs a dispatch with a round header and audit depth, `setup_first` needs the `project-delivery` skill that `delivery-setup` writes (committed or on disk, since setup itself never commits), and `independent_review` needs two distinct sessions and an audit whose parsed verdict (a Verdict, Status, Outcome or Result label, with or without a round number) is accepted and that names a real commit or the diff it reviewed.
- **Interruptions.** Approvals, questions, permission denials and commands the sandbox or host blocked. A zero-interruption run is a gate. A command counts as blocked only when its failed output shows a host or OS refusal (`Operation not permitted`, a read-only file system, a sandbox violation, a required approval, or a refused write by `ln`, `mkdir`, `cp` and similar), not when an application prints similar words; the refused output is kept as `blocked_samples`. A scenario may declare a refusal expected: `greenfield-setup` tells the agent that a link under its skill directories may be refused and to record it as pending, and its scorer forgives exactly that refusal.
- **Friction.** Tool calls, tool errors, calls made before the first delegation and time to the first delegation, so an agent that wanders before it starts shows up in the report.
- **Context loaded.** Whether the host exposed the project skills. Preflight starts the real launch and stops at the host's init event, which lists the loaded skills and agents, so a missing skill fails before any run is started. A missing skill or an agent that ends without a tool call is recorded as `blocked`, a harness failure, not a failed product score.
- **Routing fingerprint.** The hash of the exact `BENCHMARK.md` the agent received.

The dashboard shows these under **Harness and interruptions** and **Skill coverage** in the run details. It compares runs only inside one comparison group (scenario, rubric, routing hash and ADL revision) and marks any run on uncommitted ADL files as not comparable. Commit skill and wrapper changes before a measured run.

Each run, rehearsal and preflight leaves tens of megabytes of browser captures under the ignored `.local/` folder. Delete runs you no longer need; the dashboard only reads what is there.

## Adding a product

A connector supplies the launch command, the skill discovery directory (`skill_directory`), an optional `instructions_filename`, and `read_observations` returning the shared fields: `skills_invoked`, `interruptions`, `tool_calls`, tokens and delegation. Do not add workflow wording to a connector. Anything the agent needs to know belongs in the scenario's `benchmark.md`.

## Shared rules for new scenarios and products

The runner loads the versioned [protocol](protocol.json) once and records its version and hash in every new report. Every benchmark launched through this runner inherits the same lifecycle, default safety ceiling, zero automatic retries, evidence format, and comparison rules. Keep the exact prompt, fixture, rubric, ADL skill revision, and time budget fixed when comparing products or role profiles on a scenario. Record observed model settings and coverage.

A new scenario supplies its own brief, fixture, unattended local policy, and acceptance checks. A new product connector maps its native timing, token, and quota evidence into the shared report. Where a product does not expose a measurement, leave it unknown. A scenario's browser checks and promotion requirements apply only when that scenario calls for them.

The common timing report records setup, the agent workflow, telemetry collection, external verification, and scoring. Codex role timing comes from its persisted lifecycle events. Role windows can overlap with each other and with the coordinator, so do not sum them into total runtime. An interrupted role has observed elapsed time where available and no claimed finish. Local Git milestones record the commit timestamp of each advanced branch. These timestamps show when the commits were made; walkthrough and audit evidence establish when their checks passed.

The common review quality report records the explicit first-round audit verdict, first-pass acceptance, completed remediation rounds, and the blocking findings that triggered a repair. The wrapper observes the existing ADL audit and handoff files and keeps local snapshots when a new round supersedes them. A repair request, a new implementation summary, and a conclusive re-audit are distinct evidence. A completed remediation is a distinct later round with a conclusive re-audit. Mutation tests and tool failures do not count as repairs. Missing or conflicting first-round evidence stays unknown. Quality metrics enrich the report without changing the scenario score.

Python 3.10+, Git, Node, and an existing Chromium browser are required. Use `ADL_CHROME` to select its executable if needed. The product launcher should be authenticated before the run. Run from a normal local shell so the product and browser can initialize their own security policies.

The sample's walkthrough command requests fixed browser checks for a disposable Git worktree. The shared runtime renders a bounded snapshot of the sample's HTML, CSS and JavaScript, returns the observed states and captures, and leaves the agent responsible for interpreting the results and making delivery decisions.

The `sol-astra` profile sets GPT-6.2 Sol / medium for coordination, GPT-6.2 Sol / low for implementation, and GPT-6.2 Astra / low for independent audit. The wrapper records each session’s observed model label and reasoning settings. An unverified profile cannot pass. The scenario prompt and rubric are shared.

The connector defines only launch, permission probing, skill discovery path, version and normalized observations. The shared wrapper owns lifecycle, rubric, evidence, and output. The Codex connector starts a fresh local session and allows Codex to persist its normal session records for delegation. The connector can verify successful child launches from the matching local parent rollout when the CLI event stream omits them. Configured model and reasoning are recorded separately from serving identity. The legacy `tokens` field is the coordinator's final CLI usage. Use `usage.totals` for comparisons. The connector follows local parent/child session links and reads the last cumulative usage per session, including nested agents. Unavailable fields stay null. Missing session records, quota failures, and timeouts preserve any observed counts as partial. Only passing runs with complete token coverage set `comparison_ready`. Rehearsals use no model quota.

## Claude Code on macOS

The Claude connector uses the existing Claude subscription sign-in. If the offline preflight reports that sign-in is unavailable, use `claude auth login` in Terminal and choose your Claude subscription account. Sign-in is checked before inference, and API keys or alternate providers inherited from the shell are excluded from the launch. The default model is `claude-sonnet-5` at low effort. Use `--model` and `--reasoning` to specify another supported configuration. You can launch the same local runner from the Claude Desktop Code tab.

The measured session loads only project and local settings (`--setting-sources project,local`, so your user-level skills and plugins stay out), applies Claude Code's native Bash sandbox and denies every unlisted permission, with the pinned ADL skills available in the disposable workspace. It delegates to separate native implementation and audit agents. The offline macOS probe exercises Git and the browser bridge with a local filesystem and network restriction. Claude's native tool sandbox and live model access are also required at run time.

Whole-run token totals come from Claude Code's final per-model usage, which includes subagents. Cache reads and writes are counted once in total input. Forwarded subagent messages support per-role observations; child output is unavailable unless the product provides a reliable final counter. Model and effort requests are recorded separately from what the runtime exposes. Rate-limit events are retained without assuming an account-window percentage or spending.

When Codex emits quota snapshots, reports include the first and last observed account percentages for each usage window. Quota deltas are reported in percentage points only when both snapshots are in the same window. They can include concurrent account activity. Keep setup-chat and smoke-probe usage separate when comparing trials.

Results are organized under ignored `.local/<provider>/<product>/<run-id>/` within this directory. Optional comparison summaries under `results/` are also ignored. Logs, screenshots and reports stay in that run directory. The isolated Git fixture is in a fresh temporary folder and its path is recorded in the result. Each trial gets a fresh repo and can preserve its artifacts regardless of outcome. Process group cleanup covers managed descendants. Detached jobs are prohibited.

The earlier proof of concept and its retained V1 reports are historical evidence. V2 removes the forced defect injection and owner callback loop. It verifies a clean end-to-end run with the actual skills; audit defect detection can be a separate scenario.
