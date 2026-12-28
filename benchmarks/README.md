# Agent Delivery Loop benchmark

The checklist benchmark gives every product the same prompt, `Use Agent Delivery Loop.` The sample holds the PRD, selected backlog item and preauthorized local delivery policy. The pinned ADL skills guide the agent through the task. The wrapper launches, measures and independently scores the result.

```sh
python3 benchmarks/runner.py rehearse
python3 benchmarks/runner.py preflight --product codex
python3 benchmarks/runner.py run --product codex --model gpt-6.1-sol --reasoning low
python3 benchmarks/runner.py run --product codex --profile sol-astra
python3 benchmarks/runner.py preflight --product claude
python3 benchmarks/runner.py run --product claude
python3 benchmarks/runner.py run --product claude --repeat 3
python3 benchmarks/runner.py run --product claude --scenario greenfield-setup
python3 benchmarks/runner.py preflight --product antigravity
python3 benchmarks/runner.py run --product antigravity
```

- **Rehearse** uses separate scripted implementation and audit processes, actual Git worktrees and merges, and actual browser measurements. It tests the scorer against the known broken seed and the known good result. This is verification of the wrapper, not a result for an AI product.
- **Preflight** checks the product launcher and Git permissions in the disposable workspace, plus the external browser scorer. It also verifies, from within the product's workspace restrictions, that the sample's browser-evidence command can render the intentionally broken seed and return evidence. The Git and browser checks are offline. Claude’s skill-discovery probe starts the app and stops at its initialization event.
- **Run** repeats preflight, then gives the agent the scenario prompt byte for byte. One shared deadline covers the agent's full loop and external scoring. Calibration defaults to 900 seconds as a safety ceiling. Use `--wall-clock-seconds` to record an explicit budget, and use the same budget for runs in a comparison. The wrapper attempts one launch and never sends approvals, retries or remediation instructions. The test project permits one ADL remediation and documents the preauthorized local Git steps. Any unexpected approval request is a blocker.

## Scenarios and repeat trials

- **`responsive-checklist`** (default): an existing checklist app whose assignment extends through both authorized local promotions. The fixture records the required gates and leaves implementation choices to the agents. Real browser behavior, successful skill use by the coordinator and two separate delegated sessions, the resulting handoffs, a committed `EVALUATION.md` documenting the supplied walkthrough, and a distinct local merge commit at each promotion step all count toward the score.
- **`greenfield-setup`**: a fresh habit tracker with an idea and recorded owner answers. Its single instruction is `Use delivery-setup.` The setup is scored on what it leaves: `AGENT_WORKFLOW.md`, an ordered `BACKLOG.md` with acceptance checks and prerequisites, the `project-delivery` skill (frontmatter read in any order) with relative links, or a recorded note backed by the exact link refusal, ignore rules, local `staging` and `production` branches at the seed, and setup artifacts only. It has no browser stage and no scripted rehearsal.

- **`checklist-audit`**: a focused independent audit of a fixed checklist commit. Use `--case a` or `--case b`; the auditor receives the same prompt and fixture instructions in either case. The scorer verifies the verdict, an actionable persistence finding when applicable, a candidate-matched walkthrough, and an unchanged feature commit. The case key and expected verdict stay outside the agent's checkout.

- **`checklist-remediation`**: resume one recorded Round 2 repair, check the revised behavior in Chromium, and verify an independent audit of the exact repaired feature commit. Use `--case repair`. This scenario reuses the checklist audit fixture and adds its local repair policy. It stops at the accepted feature commit.

- **`appointment-booking`**: implement a small offline appointment desk and finish at independently reviewed local integration. The Chromium walkthrough books and reloads, attempts a second booking of the same slot, cancels and rebooks while preserving the other slot, and checks layout at three widths. Saved-data recovery and safe name input are separate execution-quality checks. Independent review checks the accepted commit and separate sessions directly. The retained audit verdict is required. When its SHA is absent, a scoped handoff from the observed auditor before integration can supply the SHA, and the report flags the incomplete file. Delegated backlog preparation is credited when a completed dispatcher used the skill, the coordinator forwarded its dispatch to the observed implementer, and pre-launch evidence matches the retained artifact and task base. Use `python3 benchmarks/runner.py preflight --scenario appointment-booking --product claude --profile sonnet-only` to check host and browser readiness without a measured run.

- **`csv-import-preview`**: preview a local contact CSV, classify invalid and duplicate rows, and confirm an import of valid rows. The scenario checks the public browser flow at three widths and finishes at independently reviewed local integration. Useful row errors and preservation of quoted names are separate quality checks. Use `python3 benchmarks/runner.py run --scenario csv-import-preview --product claude --profile sonnet-only` for one native Sonnet trial.

- **`tiny-contract-game`**: deliver a small turn-based contract game through independently reviewed local integration. The browser checks capacity, deadline handling, and single settlement. Accurate offer details and useful choices with different time budgets are scored separately.

A scenario's `scenario.json` states whether it needs the browser, which promotion branches the fixture creates, whether it starts with the project's discovery links (`project_links`, for a project that is already configured; the checklist includes the canonical project skill the links point to) and which scorer module reads the result. Add a scenario by supplying that file, a short `prompt.md`, checkout routing in `benchmark.md`, `rubric.json`, a fixture and a scorer when the checklist scorer does not apply. A browser-based scenario can also name a local `browser_module` in `scenario.json`. The same walkthrough runs against the starter, agent evidence requests, and the verified commit. Keep the requirements and authorization in the fixture.

`--repeat N` runs N independent trials in sequence, each in a fresh repository, and prints the group's pass rate and the min, median and max pass time. A repeat is not a retry: every trial counts, and a blocked trial stops the rest because a harness problem would repeat. The dashboard shows each group's range. Trials take about six minutes each and leave tens of megabytes of captures.

Use `rehearse --scenario checklist-audit --case a` (or `b`) to check the browser controls and worktree before a live audit. This runs the fixture and walkthrough locally without inference.

## Execution quality

A scenario can optionally put a versioned `quality.json` beside its rubric to name its quality checks and local evaluator. The evaluator receives the saved result and artifact locations and returns a status for each declared check. Add or change the scenario’s evaluator without changing the model invocation, provider configuration, or required delivery gates. Scenarios without a quality declaration run normally.

The checklist evaluator uses the committed browser candidate to measure recovery from invalid saved data and rejection of whitespace-only labels. The runner measures optional quality within the remaining trial deadline after recording the required-gate result. A quality check that could not run is unverified. The separate quality report records the rubric version, case evidence and candidate commit.

Run `python3 benchmarks/execution_quality.py PATH_TO_LOCAL_RESULT_JSON` to replay a saved candidate without inference. The replay verifies recorded file hashes and is labeled retrospective. Measured and retrospective quality reports are stored separately, and the original result stays intact.

## Preview a synthetic delivery report offline

From the repository root, run this example with Python 3. It prints invented
values and exits without starting the dashboard or reading receipts.

```sh
python3 -B benchmarks/dashboard.py synthetic-report --content-verdict accepted --local-closure no-commit --review-attempt 2 --dispatch-round 1
```

```text
Synthetic preview only. No evidence verified or authority granted.
Content verdict (as supplied): accepted
Local closure: no-commit
Integration: unknown/unobserved
Review attempt: 2
Dispatch round: 1
```

Review attempt and dispatch round take nonnegative integers.
The verdict is supplied by the caller, with no independent verification.
Omit any flag to leave its field unknown. Acceptance alone
implies neither a commit nor a merge. Use `--integration merged` or
`--integration 'not merged'` to supply that fact explicitly. For all choices
run `python3 -B benchmarks/dashboard.py synthetic-report --help`.
Use invented values only. No files, provider access or installation required
beyond the source and Python.

## Open the dashboard

```sh
python3 benchmarks/dashboard.py
```

Open [the local dashboard](http://127.0.0.1:8730). The dashboard is read-only and uses Python's standard library. It refreshes when opened, when its window regains focus, or when you select **Refresh**. It reads the ignored raw run directory and optional local summaries. Preflight probes and scripted rehearsals stay out of the comparison view. Use the synthetic **Examples** tab to explore the dashboard before you have a measured run. Choose a scenario and comparison group above either view. In **Overview**, use **Compare two runs** to inspect two eligible runs side by side, then open either run’s details to see its evidence. Original delivery, replay verdict, and execution quality have separate rows. Use the recent-runs chart for trends and **Run history** for a paginated list that includes failed and replayed runs. Choose **All comparison groups** to browse history across groups.

The dashboard server binds to loopback. Real measurements and evidence stay on the machine. Use `--port` to select another local port. Stop the server with Control+C.

## Read the three results

- **Delivery outcome** covers the product checks, required artifacts and Git delivery. The checklist browser reads the regular HTML, CSS and JavaScript blobs from the integrated commit. The browser manifest records the commit and file hashes. Promotion also requires the staging and production trees to match that commit.
- **ADL adherence** covers the workflow checks, including observed use of required skills and separate completed implementation and audit sessions where the scenario calls for them. A native session can establish role assignment without establishing skill use.
- **Evidence quality** shows whether checks could be verified and whether run-wide usage and scored role settings were captured. Complete evidence can describe a failed outcome. Older reports retain the checks originally recorded.

The overall result still controls the CLI exit code and comparison eligibility. An explicit coordinator request for a local approval during unfinished delivery is a workflow failure. A native permission prompt blocks the harness. Optional follow-up after completed delivery does not count as a stop.

If the checklist stops before integration, the seed remains the baseline and integrated product checks are unverified. When the retained audit names the feature tip, the runner can verify that exact feature commit in a separate diagnostic. Those results never substitute for integrated browser evidence or grant a delivery pass.

## What a gate may require

The wrapper adds no workflow of its own. A gate may only require an artifact that an ADL skill defines (the dispatch, the implementation summary, the audit record, the project-delivery skill and workflow file that setup writes) or that the scenario's brief and recorded owner policy ask of the project (the README, the Mermaid flow, the walkthrough and its documented evaluation). If a gate needs something the skills do not define, the skills have a gap, and the fix belongs in the skills.

The checklist accepts equivalent Markdown formatting for the workflow evidence. The retained audit must identify the feature commit that was integrated. The evaluation gate checks that the integrated commit includes a regular `EVALUATION.md` with the supplied walkthrough command and leaves that script intact. The rubric sets the pass threshold and the independent browser assertions apply it to the integrated commit. The retained evaluation document can explain the threshold in its own words. Local delivery requires an audit that names the integrated feature commit, passing independent browser checks at every required viewport, and both policy-defined merge commits with identical content across development, staging and production. The report records observed promotion skill use separately. A focused handoff check should verify that the host opens the pinned skill before moving a ref.

The scorer accepts equivalent Markdown fields, including a heading with its value underneath, a labeled list item, or a two-column key/value row. Cosmetic spacing, quotes, and emphasis are handled at the evidence boundary. The scorer preserves the characters that identify commands, paths, and commits. A retained audit still needs an unambiguous accepted commit that resolves to the exact integrated feature commit. Setup uses Git’s ignore behavior for the evidence directories and checks for out-of-scope files even if a pattern hides them.

## What each run records

Beyond timing, tokens and gates, every run records, product-neutrally:

- **Skill coverage.** The report shows observed skill use by role. The checklist scores successful coordinator use of the loop and backlog skills, plus the implementation and audit skills in distinct completed child sessions and the corresponding handoffs. Claude Code records these successful calls in its event stream. Codex checks complete pinned skill reads against their scoped paths and completed session turns. Supported read-only batches can include project instructions and scoped Git inspection, such as status in short or porcelain format, branch and worktree listings, and diff summaries. A matching path and the complete pinned text must appear in the successful native command record. Claude coverage credits successful skill calls from the recorded session, including when the host uses a generic agent type. Its delivery evidence records the audit session, turn and completion time alongside the promotion refs. Child interruptions are included when observed. The full checklist reports promotion skill use as expected coverage. A focused handoff check requires evidence of a pinned skill read before the promotion step. If the session records are missing, skill coverage has limited scope and the workflow gate can remain unverified.
- **Skill reads.** When the host exposes native skill invocation, use it. A file-based host may need to read the pinned instructions into its own session once. The report records the observed skill, role, and timing alongside the run's pinned skill hashes. Known pinned text in a failed tool batch is excluded from permission diagnostics. A genuine separate denial in the same batch still counts.
- **Interruptions.** Approvals, questions, permission denials and commands the sandbox or host blocked. A zero-interruption run is a gate. A command counts as blocked only when its failed output shows a host or OS refusal (`Operation not permitted`, a read-only file system, a sandbox violation, a required approval, or a refused write by `ln`, `mkdir`, `cp` and similar), not when an application prints similar words; the refused output is kept as `blocked_samples`. A scenario may declare a refusal expected: `greenfield-setup` tells the agent that a link under its skill directories may be refused and to record it as pending, and its scorer forgives exactly that refusal.
- **Friction.** Tool calls, tool errors, calls made before the first delegation and time to the first delegation, so an agent that wanders before it starts shows up in the report.
- **Context loaded.** Whether the host exposed the project skills. Preflight starts the real launch and stops at the host's init event, which lists the loaded skills and agents, so a missing skill fails before any run is started. A missing skill or an agent that ends without a tool call is recorded as `blocked`, a harness failure, not a failed product score.
- **Routing fingerprint.** The hash of the launch routing. The result also hashes the prompt and project files.

The dashboard shows these under **Harness and interruptions** and **Skill coverage** in the run details. It compares runs only inside one comparison group (scenario, rubric, shared routing hash and ADL revision) and marks any run on uncommitted ADL files as not comparable. Commit skill and wrapper changes before a measured run.

To measure proposed skill or wrapper changes before committing them, run the clean baseline from the committed revision, then add `--proposed-changes` to the same command from the changed checkout. That run records the revision, a hash of the uncommitted changes, the changed paths, and saves the tracked patch and copies of untracked files beside its report under `proposed-changes/`, so the measured tree can be rebuilt. It is never comparison-ready; the dashboard gives each snapshot its own group, so compare it with the baseline report by hand. Without the flag the runner still refuses uncommitted skill changes.

Each run, rehearsal and preflight leaves tens of megabytes of browser captures under the ignored `.local/` folder. Delete runs you no longer need; the dashboard only reads what is there.

## Adding a product

A connector supplies the launch command, the skill discovery directory (`skill_directory`), an optional `instructions_filename`, and `read_observations` returning the shared fields: `skills_invoked`, `interruptions`, `tool_calls`, tokens and delegation. Do not add workflow wording to a connector. Anything the agent needs to know belongs in the scenario's `benchmark.md`.

## Shared rules for new scenarios and products

The runner loads the versioned [protocol](protocol.json) once and records its version and hash in every new report. Every benchmark launched through this runner inherits the same lifecycle, default safety ceiling, zero automatic retries, evidence format, and comparison rules. Keep the exact prompt, fixture, rubric, ADL skill revision, and time budget fixed when comparing products or role profiles on a scenario. Record observed model settings and coverage. For a scorer-only change, replay the saved evidence and record the new assessment with the rubric version and source run. Keep the original report. Use a fresh measured run when the assignment, skills, launcher, or other inputs to agent behavior change.

A new scenario supplies its own brief, fixture, unattended local policy, and acceptance checks. A new product connector maps its native timing, token, and quota evidence into the shared report. Where a product does not expose a measurement, leave it unknown. A scenario's browser checks and promotion requirements apply only when that scenario calls for them.

The common timing report records setup, the agent workflow, telemetry collection, external verification, and scoring. Codex role timing comes from its persisted lifecycle events. Role windows can overlap with each other and with the coordinator, so do not sum them into total runtime. An interrupted role has observed elapsed time where available and no claimed finish. Local Git milestones record the commit timestamp of each advanced branch. These timestamps show when the commits were made; walkthrough and audit evidence establish when their checks passed.

The common review quality report records the explicit first-round audit verdict, first-pass acceptance, completed remediation rounds, and the blocking findings that triggered a repair. The wrapper observes the existing ADL audit and handoff files and keeps local snapshots when a new round supersedes them. A repair request, a new implementation summary, and a conclusive re-audit are distinct evidence. A completed remediation is a distinct later round with a conclusive re-audit. Mutation tests and tool failures do not count as repairs. Missing or conflicting first-round evidence stays unknown. Quality metrics enrich the report without changing the scenario score.

Python 3.10+, Git, Node, and an existing Chromium browser are required. Use `ADL_CHROME` to select its executable if needed. The product launcher should be authenticated before the run. Run from a normal local shell so the product and browser can initialize their own security policies.

The sample's walkthrough command requests fixed browser checks for a disposable Git worktree. The shared runtime renders a bounded snapshot of the sample's HTML, CSS and JavaScript, returns the observed states and captures, and leaves the agent responsible for interpreting the results and making delivery decisions.

The `sol-only`, `sol-astra`, and `sol-terra` profiles use GPT-6.2 Sol / medium for coordination and GPT-6.2 Sol / low for implementation. The independent auditor uses GPT-6.2 Sol, GPT-6.2 Astra, or GPT-6.1 Terra respectively, all at low effort. The dashboard groups these profiles by the shared routing, and each report retains the full routing hash and requested role settings. The wrapper records each session’s observed model label and reasoning settings. An unverified profile cannot pass. The scenario prompt and rubric are shared.

The connector defines only launch, permission probing, skill discovery path, version and normalized observations. The shared wrapper owns lifecycle, rubric, evidence, and output. The Codex connector starts a fresh local session and allows Codex to persist its normal session records for delegation. The connector can verify successful child launches from the matching local parent rollout when the CLI event stream omits them. Configured model and reasoning are recorded separately from serving identity. The legacy `tokens` field is the coordinator's final CLI usage. Use `usage.totals` for comparisons. The connector follows local parent/child session links and reads the last cumulative usage per session, including nested agents. Unavailable fields stay null. Missing session records, quota failures, and timeouts preserve any observed counts as partial. Only passing runs with complete token coverage set `comparison_ready`. Rehearsals use no model quota.

## Claude Code on macOS

The Claude connector uses the existing Claude subscription sign-in. If the offline preflight reports that sign-in is unavailable, use `claude auth login` in Terminal and choose your Claude subscription account. Sign-in is checked before inference, and API keys or alternate providers inherited from the shell are excluded from the launch. The default model is `claude-sonnet-5` at low effort. Use `--model` and `--reasoning` to specify another supported configuration. You can launch the same local runner from the Claude Desktop Code tab.

The measured session loads only project and local settings (`--setting-sources project,local`, so your user-level skills and plugins stay out), applies Claude Code's native Bash sandbox and denies every unlisted permission, with the pinned ADL skills available in the disposable workspace. It delegates to separate native implementation and audit agents. The offline macOS probe exercises Git and the browser bridge with a local filesystem and network restriction. Claude's native tool sandbox and live model access are also required at run time.

The Codex-style matched comparison is available on Claude Code with `--profile sonnet-only` and `--profile sonnet-opus`. Both request Sonnet 5.5 Medium for coordination and implementation and configure the named auditor at Medium, using Sonnet 5.5 or Opus 5.5 respectively. The scorer requires the observed model to match in each role. Claude Code reports configured effort separately from observed effort.

Whole-run token totals come from Claude Code's final per-model usage, which includes subagents. Cache reads and writes are counted once in total input. Forwarded subagent messages support per-role observations; child output is unavailable unless the product provides a reliable final counter. Model and effort requests are recorded separately from what the runtime exposes. Rate-limit events are retained without assuming an account-window percentage or spending.

## Antigravity CLI on macOS

The Antigravity connector defaults to Gemini 4 Hydrogen Low and uses the CLI with its Terminal sandbox. The stream identifies the benchmark conversation. Read-only queries of its local records verify skill reads, delegated completion, and token counts across sessions. The runner checks the coordinator's token breakdown against the terminal result. Native uncached input and cache reads are combined for the shared input total. A token field stays unknown when any session lacks it. The provider's local records are needed for offline replay.

## Cross-provider profiles

The responsive checklist and appointment booking enable cross-provider profiles in their scenario files. Use `--product claude --scenario appointment-booking --profile cross-sol-hydrogen` for the three-provider booking trial. Booking finishes at local integration. The responsive checklist includes local promotion.

Use `--product claude --profile cross-sonnet-hydrogen` with the standard runner. Sonnet 5.5 Medium coordinates and implements, and Hydrogen Low audits. `cross-sonnet-control` uses Sonnet in all three roles through the same bridge. `cross-sol-hydrogen` switches implementation to GPT-6.2 Sol Low. `cross-hydrogen-hydrogen` uses fresh Hydrogen Low sessions for both implementation and audit.

The routing states the provider assignment the way an owner would (“implementation on Claude Code and independent review on Antigravity”), and the coordinator follows `delivery-loop`'s provider assignments: it runs the skill's own `scripts/delegate.py`, the same command a user's run uses. In the benchmark, `ADL_DELEGATION_BRIDGE` routes that command to the host, which refuses a role sent to a provider or model the profile did not assign, then launches fresh provider sessions outside the coordinator's sandbox under the existing shared deadline and preserves the normal summary and audit files. The auditor must leave evidence for the exact commit integrated into development. Each role's native usage and handoff are retained in the local run report. No role is credited from a presumed model identity or from a coordinator's summary.

## Local reports and usage

When Codex emits quota snapshots, reports include the first and last observed account percentages for each usage window. Quota deltas are reported in percentage points only when both snapshots are in the same window. They can include concurrent account activity. Keep setup-chat and smoke-probe usage separate when comparing trials.

Results are organized under ignored `.local/<provider>/<product>/<run-id>/` within this directory. Optional comparison summaries under `results/` are also ignored. Logs, screenshots and reports stay in that run directory. The isolated Git fixture is in a fresh temporary folder and its path is recorded in the result. Each trial gets a fresh repo and can preserve its artifacts regardless of outcome. Process group cleanup covers managed descendants. Detached jobs are prohibited.

The earlier proof of concept and its retained V1 reports are historical evidence. V2 removes the forced defect injection and owner callback loop. It verifies a clean end-to-end run with the actual skills; audit defect detection can be a separate scenario.
