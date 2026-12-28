# Agent Delivery Loop

**3.1.0.** Preview a handoff offline before deciding whether its stated outcome makes sense. This version also adds [upgrade and rollback for earlier installs](#upgrade-from-an-earlier-install), and a narrow option for summary metadata.

For an implementation summary with literal Markdown markers in a checkout name, use one visible, undecorated line such as `Worktree: {"v":1,"path":"/tmp/garden__notes"}`. Follow the [exact encoding instructions](skills/delivery-implement/SKILL.md). The reader compares this value with the known checkout. It grants no authority and does not select a directory. Ordinary legacy summaries remain usable. Values that match only after deleting literal path markers are refused.

Malformed visible objects and duplicate recognized fields are refused. Existing Markdown visibility rules can ignore hidden or unusually decorated claims. Keep exactly one plain label outside examples and comments. Older readers may refuse the new form. PL's separate adapter is unchanged. This does not establish support for arbitrary paths or qualify live handoffs.

## Try a synthetic handoff

Use a trusted copy of this source folder and Python 3.10 with the standard library. From the folder containing this README, run the following in a POSIX shell. No installation, account or server is needed.

```sh
python3 -ISB benchmarks/handoff_report.py synthetic-v1 < benchmarks/handoff_v1/example.json
```

The example describes an audit that reports acceptance without a local commit. Review attempt 2 occurred in dispatch round 1. The input says nothing about integration.

```text
Synthetic preview only. No evidence verified or authority granted.
Input: adl.handoff/1 | Task: garden-intro | Role: audit
Content verdict (as supplied): accepted
Local closure: no-commit
Integration: unknown/unobserved
Review attempt: 2
Dispatch round: 1
Independently verified acceptance: unknown/unobserved
```

For the narrower 3.0.1 launcher-result view, try this invented example. The launcher status and local closure both say blocked even though the supplied content verdict says accepted.

```sh
printf '%s\n' '{"slug":"garden","role":"audit","status":"blocked","verdict":"accepted","closure":"blocked"}' | python3 -ISB benchmarks/handoff_report.py synthetic-legacy-301
```

Supply only one invented UTF-8 JSON object, up to 65,536 bytes, on standard input. The command takes no paths. Exit 0 means the selected view could be printed. Exit 2 means invalid arguments or unreadable, unsupported or malformed input. Check the input and chosen format. No automatic fallback occurs.

The [v1 schema](benchmarks/handoff_v1/handoff-v1.schema.json) and [field guide](benchmarks/handoff_v1/README.md) describe the optional companion. The legacy view projects selected fields only. A reply missing its task slug is unsupported. A successful display cannot verify source bytes, reviewer identity or acceptance. Keep the original records unchanged. **The launcher still requires its existing Markdown format and validation checks.** It never reads this JSON companion.

To supply invented values directly, see the [offline reporting example](benchmarks/README.md#preview-a-synthetic-delivery-report-offline). Neither preview grants permission to act. See the [release notes](RELEASE.md) for scope and limits.

## Release scope

**3.1.0** adds upgrade and rollback for earlier installs, two offline previews and a narrow summary option. It keeps the v3.0.x supported scope: the documented legacy/manual workflow and the validated opt-in quality, evidence, bounded remediation and prepared scheduler features. The protected in-process host/controller, guarded closure, structural comparison and native parallel scheduler source remain experimental, not stable supported execution paths. General native CLI activation, structural closure, parallel closure and promotion are not established. See [what was tested for 3.1.0](RELEASE.md#tested-platforms), the [known limits](RELEASE.md#known-limits) and the [changelog](CHANGELOG.md).

Ten portable [Agent Skills](https://agentskills.io/specification) for setting up a repository workflow, discovering worthwhile work, and moving a task from backlog to implementation to independent audit. An optional coordinator runs the handoff loop across separate agents.

```
setup → discover → backlog → dispatch → implement → audit → remediation or acceptance

delivery-loop coordinates dispatch → implement → audit → remediation or acceptance,
then, on your go-ahead (or your recorded authorization), integrates accepted work and hands off to promotion

delivery-promote moves integrated work along the branch chain (optional, per project)

backlog → implement → audit → integrate → promote, with a deliberate stop between stages
```

The skills preserve a small handoff protocol. The backlog and repository are the durable sources of truth. Dispatch, implementation summaries and audit records are working files in `.agent-delivery/dispatch/` of the task worktree so separate agent sessions can coordinate without copying a prompt through chat. Before a merged task's worktree is removed, the loop copies those files and the audit verdict into the project's evidence directory (by default `.agent-delivery/evidence/` in the main checkout, ignored by Git) so the audit trail outlives the worktree.

## Skills

| Skill | Job |
| --- | --- |
| [`delivery-setup`](skills/delivery-setup/SKILL.md) | Reconcile an existing project's workflow, or define a fresh project's first tasks, then create its configuration and local skill. |
| [`delivery-discover`](skills/delivery-discover/SKILL.md) | Propose relevant, evidence-backed tasks for the user's selection without changing the backlog. |
| [`delivery-backlog`](skills/delivery-backlog/SKILL.md) | Read the live backlog, add or update a task when requested, and prepare a scoped dispatch. |
| [`delivery-implement`](skills/delivery-implement/SKILL.md) | Implement a dispatch, run the relevant checks, and write an evidence-based handoff. |
| [`delivery-audit`](skills/delivery-audit/SKILL.md) | Review the work as a senior maintainer would: question the dispatch against the project's rules, weigh which deeper reviews the change warrants (product logic; architecture, reuse and efficiency; security; contract drift), prove the tests would catch a regression, then commit accepted work locally by default or write a precise remediation round. |
| [`delivery-loop`](skills/delivery-loop/SKILL.md) | Coordinate separate implementation and audit agents through bounded remediation rounds, verify accepted-task closure, integrate on your go-ahead, preserve each task's records, and hand off to promotion. |
| [`delivery-docs`](skills/delivery-docs/SKILL.md) | Create or update canonical repository documentation, with evidence-based verification. |
| [`delivery-diagrams`](skills/delivery-diagrams/SKILL.md) | Create or update editable architecture diagrams, process flowcharts and user flows, with rendering and semantic checks. |
| [`delivery-evals`](skills/delivery-evals/SKILL.md) | Define and run repeatable quality evaluations against a baseline. |
| [`delivery-promote`](skills/delivery-promote/SKILL.md) | Promote integrated work along the project's recorded branch chain, one step at a time, using the project’s release method, required checks on the exact source commit, a drift check, and authorization for each step. Applies only where the workflow records a chain. |

These are instruction-based skills: they use the agent's existing repository and shell tools. They do not require a particular model, vendor, language, or issue tracker. An agent must support the Agent Skills `SKILL.md` convention to discover them automatically; otherwise, point it at the relevant file explicitly.

## Structure, documentation and diagrams

Setup discovers or establishes project-specific module responsibilities, file placement, public interfaces, dependency boundaries and canonical artifact locations. `AGENT_WORKFLOW.md` records these decisions or points to the existing architecture source; the reusable skills do not impose a universal folder layout or copy project rules into multiple places.

`delivery-docs` and `delivery-diagrams` are on-demand methods. Invoke either directly for a focused request, or use them within an authorized task when its behavior affects documentation or a useful visual explanation. They do not run continuously. Maintenance comes from planning identifying affected artifacts, implementation updating them, and audit independently checking them against the final behavior. The coordinator keeps the existing stages; there is no additional mandatory documentation phase.

Dispatches record file placement and dependency decisions, canonical documents/diagrams to update, and checks—or a brief reason no artifact update is needed. Update existing artifacts rather than creating parallel descriptions. Documentation distinguishes verified behavior from proposed designs. Diagrams keep editable source in the project's chosen location, linked from the relevant docs; use architecture/dependency views, process flowcharts or user flows according to the question. Prefer Mermaid when supported, preserve established formats, and report unavailable rendering checks. Neither skill authorizes new tooling, external uploads, implementation, acceptance or publishing.

For existing adopting projects, rerun setup to reconcile these conventions with their current rules and refresh the project-local router to include the two new skills. Review the resulting changes before dispatching work; do not rewrite established architecture or generate missing artifacts wholesale. Existing active dispatches can continue: reconcile relevant placement and artifact obligations without discarding their branch, baseline or work.

## What's new in v3

ADL v3 improves the delivery mechanism, rather than adding a new mandatory loop for every task. The existing ten skills, handoff files, local commit behavior and independent review remain recognizable. The new enforcement and automation features are opt-in and must be used with the project's own rules.

| Improvement | What it does / how to enable it |
| --- | --- |
| 1. Project quality contract | [Commit `ADL_POLICY.json` and prepare a task quality matrix](QUALITY-POLICY.md#project-setup-and-dispatch) before pinning a task. Case IDs, policy and minimum risk floors stay pinned. |
| 2. Risk-based verification | Match the depth to R0–R3 and the actual changed behavior; use [lean R1 evidence projections](LEAN-R1-EVIDENCE.md) only for eligible, independently observed structured output. R2/R3 security, integration, concurrency and recovery checks remain mandatory. |
| 3. Semantic evidence | Candidate/launch-bound case receipts and unique actual artifact hashes; [read-only `quality.py check-receipts`](QUALITY-POLICY.md#independent-observed-evidence) separates failed mandatory checks from missing evidence without accepting a formatting-only repair. |
| 4. Scoped evidence reuse | [Host-observed evidence reuse](EVIDENCE-REUSE.md) covers two fixed, allowlisted synthetic checks (`json_scalar_equals`, `scheduler_oracle_v1`). Low-risk unchanged input only; fresh verification on relevant change, unknowns, raised risk or veto. Not automatic general-purpose caching or audit credit. |
| 5. Bounded remediation | [Failure triage and corrective transition](REMEDIATION-PREFLIGHT.md) separate runner, evidence, environment and actual product faults. Preserve correct evidence and perform one scoped correction under the opt-in hook; uncertain/repeated failure stops and replans. |
| 6. Compare alternatives | For recurring/structural faults, compare repair and alternative under the same pinned criteria and measured resource, latency, cost and optimization budgets; hold unknown or worse results. [Transition invariants](TRANSITION-INVARIANTS.md) bind consumed corrective authority. |
| 7. Prepared scheduling | [Local scheduler](SCHEDULER.md) validates a prepared queue through `--plan`. Only an authorized `--execute` and private `--state-root` permit launching approved roles. Same-repository mutating roles stay serial; distinct owned repositories can use bounded slots. Strict `--native-claude` remains held; the separately authorized in-process protected host route is experimental. |
| 8. Delivery and release states | [Read-only promotion readiness](skills/delivery-promote/references/readiness.md) binds the exact source, policy, rollback and evidence to the next allowed branch step; readiness is not authorization, promotion or deployment. |

Legacy projects without a committed quality policy keep their existing behavior. Never downgrade an opted-in project or bypass a refusal to make a task appear complete. The source includes an experimental [protected host runtime](PROTECTED-RUNTIME.md). Ordinary external `delegate.py --snapshot-runtime protected-v1` and protected scheduler CLI requests intentionally refuse without an authenticated host transport; the default is `legacy`. These are not interchangeable: a blocked protected role may not silently fall back to legacy. The separately trusted in-process route does not grant authority by its presence. See [release compatibility and limits](RELEASE.md#compatibility-and-known-limits) before using any provider or installing an upgrade.

The launcher validates candidate identity, required receipt metadata and bounded artifact bytes; it does not establish that every claim in a provider's output is true. Human/project authorization, independent auditor judgment, isolation and actual release checks still matter. Scheduling paths and declared slots are not OS isolation or measured resource guarantees.

## Regression, evals and live walkthroughs

Regression tests protect known behavior. Reuse existing coverage and add or extend tests for material gaps. Describe what changed tests protect and report their counts separately from suite totals when citing counts. Use `delivery-evals` for quality, balance, performance or outcomes that need a baseline and rubric. Plan representative cases and thresholds before implementation, report evidence in the existing handoff, and verify it in audit.

The [live walkthrough guide](skills/delivery-audit/references/live-walkthrough.md) gives the auditor three coverage choices based on the actual change and the project's acceptance criteria.

| Coverage | When to use it |
| --- | --- |
| Skip | The change affects no runtime interaction or rendered state, and the project does not require a walkthrough. |
| Focused | A specific screen, input, visual state or transition changed. Exercise the affected path through the running app, including recovery where relevant. |
| Full journey | Shared navigation, input handling, saved state or release criteria warrant an end-to-end check of the relevant primary journey. |

Record the choice and its rationale. If a prerequisite is unavailable, try at most one targeted recovery when there is a concrete, authorized fix. Then stop the walkthrough, finish independent checks and report the missing evidence. Optional gaps are limitations. A required gap returns **Cannot verify** unless project rules allow an owner waiver. Reproduced defects go through remediation, followed by a replay of the affected path and neighboring transitions.

### Screenshots and pre-commit visual review

For visible changes, the audit can attach screenshots of the running build. Responsive changes should show the affected state at each applicable standard breakpoint, with viewport dimensions and state labeled. Capture both sides of a changed breakpoint when the layout transition matters. Use a short GIF, recording, or sequence of frames for interactions that a still image cannot show.

To require a human visual review, put the gate in the project workflow or the task dispatch. For example, “Show the audited empty and populated views at our mobile, tablet, and desktop breakpoints. Wait for my visual approval before committing.” The audit reports the technical verdict and evidence while the task remains open. The normal closure path applies when no visual gate was selected.

Keep evidence in the project’s designated location or, by default, under `.agent-delivery/dispatch/<task-slug>/evidence/round-<n>/` in the task worktree. Link clearly named captures from the handoff. Keep raw evidence local, commit selected artifacts only when the project calls for it, and preserve evidence still referenced before worktree cleanup; `delivery-loop` does this for the task's handoffs, its provider delegation records (`<slug>.delegation/`) and its evidence folder, and verifies the copies before it removes the worktree.

## Familiar commands

In Claude Code, the skill directory name becomes its slash command. After installing the ten skills, use their full names; the three shorter commands are optional personal aliases:

```text
/delivery-setup
/delivery-discover
/delivery-backlog <new task description>
/delivery-backlog prompt <slug>
/delivery-implement <slug>
/delivery-audit <slug>
/delivery-loop <slug>
/delivery-promote
/delivery-docs <documentation request>
/delivery-diagrams <diagram request>
/delivery-evals <evaluation request>
```

Install the ten reusable skills for each local agent, then use `/delivery-setup` to prepare a project's own workflow. The [Claude Code skills documentation](https://code.claude.com/docs/en/skills) confirms that symlinked skill folders are supported and that slash command names come from directory names. To keep this package agent-neutral, the repository holds the reusable skills in `skills/` and no agent-specific discovery folder. The installer creates personal links for supported local agents. Project-specific discovery links belong in each adopting project.

Codex invokes the core skills as `$delivery-setup`, `$delivery-discover`, `$delivery-backlog`, `$delivery-implement`, `$delivery-audit`, `$delivery-loop`, `$delivery-promote`, `$delivery-docs`, `$delivery-diagrams`, and `$delivery-evals`, or through a natural-language request. The slash command spelling is a Claude Code interface; the workflow and handoff files are shared.

## Use in a repository

1. Obtain a local copy of this repository and keep it in place: the personal skill links point to it. From the `agent-delivery-loop` repository root, check the ten links for Codex and Claude Code, then install missing ones:

   ```sh
   python3 scripts/install.py
   python3 scripts/install.py --install
   ```

   Run `python3 scripts/install.py` again to verify all twenty links. The check exits nonzero for missing or conflicting entries. Installation creates only missing links in `~/.agents/skills/` (Codex) and `~/.claude/skills/` (Claude Code); it never replaces an existing file, directory, or link. On Windows, where creating a symbolic link needs elevated rights or Developer Mode, the installer falls back to a directory junction and reports `INSTALLED (junction)`; the check accepts either. Use `--agent codex` or `--agent claude` to target one agent. Inspect any reported conflict before changing it. The personal Claude commands use their full names, such as `/delivery-backlog` and `/delivery-loop`. For another agent, use that agent's documented skills directory or supply the ten `SKILL.md` paths directly.

   To use the familiar `/backlog`, `/implement`, and `/audit` commands in Claude Code, install optional personal aliases. Each is a short command file in `~/.claude/commands/` that forwards to the full skill. If the checker reports a legacy alias, move the named link out of `~/.claude/skills/` before installing the command. Claude can otherwise let the short name shadow the full name when both link to the same file. The installer preserves existing entries.

   ```sh
   python3 scripts/install.py --agent claude --claude-aliases --install
   ```
2. Check the ten full skill names in each agent's skill inventory or in a fresh session. In Codex, check for the ten `delivery-*` skills. In Claude Code, check for the ten `/delivery-*` commands. The shorter `/backlog`, `/implement`, and `/audit` names require the optional aliases above. If discovery fails, point the agent at the relevant `skills/<name>/SKILL.md` file and check the installation path. Claude Code's personal skills apply to local projects on that machine; Claude cloud sessions do not load files from `~/.claude/skills`.
3. Run `$delivery-setup` (or `/delivery-setup` in Claude Code) in the target folder. In an existing project, it inspects workflow documents, agent rules, skills, commands, and checks; it merges compatible rules and asks you to resolve material conflicts. In an empty folder, it asks what you want to build and turns the first agreed outcomes into specific tasks in `BACKLOG.md`. In either case, it creates or refreshes `AGENT_WORKFLOW.md`, one thin project-local `skills/project-delivery/SKILL.md`, relative links at `.agents/skills/project-delivery` and `.claude/skills/project-delivery`, and the `.agent-delivery/dispatch/` ignore rule. It also checks that both agents can find the ten reusable skills. These relative project links can be committed and work after cloning; personal links to this checkout are machine-specific. The task skills still work without these project files: each dispatch carries scope and checks.
4. Follow the quick start below for individual handoffs or a coordinated loop. Setup and backlog editing can begin in an empty folder; dispatch needs a Git repository with an initial commit for a reliable feature-branch base.

The skills respect repository instructions such as `AGENTS.md` and the user's current request. `AGENT_WORKFLOW.md` is the canonical project configuration; the project-local skill points to it. The project-local skill links serve Codex and Claude Code; other agents need their own documented discovery path or the skill file supplied explicitly. A successful audit authorizes the local task commit by default, but setup alone does not. Pushes, deployments, publication, and access changes remain separate actions.

### Upgrade from an earlier install

Keep the earlier checkout where it is: rollback points the links back at it. Finish or pause active tasks, put the new version in its own folder, and run these from that folder.

```sh
python3 scripts/install.py --upgrade
```

```sh
python3 scripts/install.py --upgrade --install
```

The first command only prints the plan. The second applies it, then prints the path of a rollback record in `~/.adl/`. Add `--claude-aliases` to also install any missing short commands. Start a new agent session afterwards and run the first command again; every line should read `OK` or `KEPT (custom)`.

The upgrade covers every agent:

- links in `~/.agents/skills/`, `~/.claude/skills/` and `$CODEX_HOME/skills/` (default `~/.codex/skills/`);
- Antigravity's `~/.gemini/config/skills.json` entries that point at an ADL copy, and links in its skill folders;
- links in any other agent's `~/.<agent>/skills/`, `~/.<agent>/<folder>/skills/` or `~/.config/<agent>/skills/`.

For an agent installed later, or one that keeps skills elsewhere, add `--skills-dir <folder>` to the install, check or upgrade commands. Naming `--agent` limits the upgrade to that agent.

It covers links that point into an Agent Delivery Loop copy, including links under your own names. A skills folder that is itself a link to an ADL copy is moved as one link (`REPOINT FOLDER`). If that folder also holds anything besides the ADL skills, it shows as `BLOCKED` so your own skills are not hidden. Old `backlog`, `implement` and `audit` skill links become command files. Unrelated skills and your own command files are kept.

| Plan line | Meaning |
| --- | --- |
| `REPOINT`, `INSTALL`, `REMOVE LEGACY ALIAS`, `REWRITE`, `REPOINT FOLDER` | Will change |
| `OK`, `KEPT (custom)`, `KEPT (not ADL)` | Left as is |
| `BLOCKED` | Something else, or a broken link, sits where a skill belongs. Nothing at all is changed until you move it |
| `UNVERIFIED` | An extra or alias entry that cannot be verified as ADL. The rest is upgraded, the entry stays, and the command exits nonzero |

To roll back, run this with the record path the upgrade printed, then again with `--install`:

```sh
python3 scripts/install.py --rollback ~/.adl/upgrade-TIMESTAMP.json
```

Rollback changes nothing if any of those entries was edited after the upgrade. If an upgrade or rollback is interrupted, `--upgrade` refuses until you run `--rollback` with that record.

### Supported platforms

How you start the loop is intended to be the same everywhere; the table describes supported legacy platform design, not fresh runtime proof on every platform. Protected native mode and the separate evidence-reuse pilot have narrower requirements in [RELEASE.md](RELEASE.md#compatibility-and-known-limits).

| Part | macOS, Linux, WSL | Native Windows |
| --- | --- | --- |
| The ten skills, with the host's own agents | Yes | Yes |
| `scripts/install.py` | Yes | Yes (directory junctions when symbolic links need elevated rights) |
| Assigning a role to a provider (`skills/delivery-loop/scripts/delegate.py`) | Yes | No: the launcher replies `blocked`. Run the loop from WSL |
| This repository's tests and benchmarks | Yes | No: run them from WSL |

On Windows, use WSL for the last two rows, with Git, Python 3 and the provider's CLI installed and signed in inside WSL. A Git identity must be configured there for the tests. The benchmark runner also needs Node.js and a Chromium-compatible browser; set `ADL_CHROME` to the browser's path when it is not found as `chromium` or `google-chrome`.

## Quick start after installation

Run these in the **project you want to work on**, not in this skillset repository. Replace `<slug>` with a task ID from that project's backlog.

| Goal | Codex | Claude Code |
| --- | --- | --- |
| Set up or reconcile the project workflow | `$delivery-setup` | `/delivery-setup` |
| Propose relevant next tasks without adding them | `$delivery-discover` | `/delivery-discover` |
| View the current backlog | `$delivery-backlog` | `/delivery-backlog` |
| Add a task | `$delivery-backlog add <description>` | `/delivery-backlog add <description>` |
| Prepare a task dispatch and feature branch | `$delivery-backlog prompt <slug>` | `/delivery-backlog prompt <slug>` |
| Implement the dispatch | `$delivery-implement <slug>` | `/delivery-implement <slug>` |
| Independently verify and close accepted work | `$delivery-audit <slug>` | `/delivery-audit <slug>` |
| Coordinate dispatch, implementation, and audit | `$delivery-loop <slug>` | `/delivery-loop <slug>` |
| Create or update documentation | `$delivery-docs <request>` | `/delivery-docs <request>` |
| Create or update diagrams | `$delivery-diagrams <request>` | `/delivery-diagrams <request>` |
| Design or run an evaluation | `$delivery-evals <request>` | `/delivery-evals <request>` |
| Promote integrated work to the next branch in the chain | `$delivery-promote` | `/delivery-promote` |

The audit is weighed, not uniform. Every audit runs a short set of core steps. The deeper reviews live in separate files under `skills/delivery-audit/references/` and are opened only when the change calls for them, at compact or full depth: the dispatch records the expected depth, and the auditor may raise it when the diff touches more than expected. The verdict states which reviews ran and which were skipped and why.

For manual handoffs, keep project planning in its own session. Open a fresh implementation session for each approved task and a separate fresh audit session for that task. Reuse them for remediation on the same task when available. Carry decisions and evidence through the dispatch, summary, and project files. See [manual session boundaries](skills/delivery-loop/SKILL.md#manual-session-boundaries). `delivery-implement` writes a summary; `delivery-audit` checks the actual work and either requests a bounded remediation round or accepts it. On acceptance, audit marks the task done and makes a detailed **local** commit on its feature branch by default. You can opt out of that commit. Merging and pushing are separate actions.

For an ordered chain, ask: “Use `$delivery-loop` for `<first-slug>`, then `<second-slug>`. The second task depends on the first. Report both when finished.” Say when tasks are independent; order alone does not make the second branch depend on the first. The loop waits for independent audit, starts the next task only after closing the first, and reports the whole chain. You can specify implementation and audit models if the agent launcher supports them. Automated coordination needs an environment that can launch and await separate agents; use the individual skills when it cannot.

For the existing legacy delegation route, assign a role when you start the loop: “Use `$delivery-loop` for `<slug>`; implement with Codex and review with Claude Code.” The loop launches each assigned role as a fresh non-interactive session of that provider's CLI (`claude`, `codex` or Antigravity's `agy`) through [`scripts/delegate.py`](skills/delivery-loop/scripts/delegate.py), waits for it and checks its handoff before continuing. The CLI must be installed and signed in, and the exact requested role/model must be available under that CLI's actual entitlement and sandbox. A missing or refused capability is a blocker, not a reason to switch providers or paid usage silently. Ordinary external protected native execution remains held, as described above. Roles you do not assign use the host's own agents, as before. See [provider assignments](skills/delivery-loop/SKILL.md#provider-assignments).

Older tasks can resume when the Markdown formatting of `Task source` changes, provided it still points unambiguously to the same pinned file and entry. If launch preflight fails, the launcher keeps the last valid delegation receipt.

If you installed the optional Claude aliases, `/backlog`, `/implement`, and `/audit` work in place of their full `/delivery-*` names. `delivery-discover` only proposes tasks; choose one before adding it to the backlog.

For behavior changes, plan the material success, failure, recovery, and efficiency cases in the dispatch before implementation. State what should happen and how to verify it. A settlement retry, for example, should leave one payout, and a regression check should exercise the same request twice. The implementer exercises the planned paths before handoff. The auditor checks the evidence and returns the substantiated blockers together, with any paths that remain unverified.

For ambiguous or consequential tasks, opt into an [optional fresh-eyes review](skills/delivery-backlog/SKILL.md#optional-fresh-eyes-review) before finalizing dispatch. A fresh reviewer challenges the written requirements and acceptance checks using the referenced project material. Record resolved decisions before implementation and run the usual audit afterward.

## Handoff files

**Verification handoffs:** Reuse existing verification setup where it applies. When a check depends on extra setup, a temporary runner, or fixtures, preserve or link what the independent reviewer needs to rerun it. This adds no required checks.

Every task gets its own feature branch in its own new worktree, created as a directory directly beside the main checkout (for example `../<slug>`) unless the project's workflow names another place; the main checkout is never switched or used as the task tree. The integration branch is `development` unless the project's workflow names another. For a task slug `<slug>`, the backlog skill creates that branch and worktree (or reuses the task's existing ones) and writes `.agent-delivery/dispatch/<slug>.md` in the worktree. It records the integration branch, parent branch, exact base commit, feature branch, worktree path, and any pre-existing changes. Independent tasks branch from the integration branch; a task depending on unmerged accepted work branches from its prerequisite feature tip. The implementer writes `.agent-delivery/dispatch/<slug>.summary.md`, and the auditor writes `.agent-delivery/dispatch/<slug>.audit.md` each round (verdict, what was reviewed, the independent reviewer, checks, findings, limitations and earlier rounds), so the dispatch stays the instruction the implementer reads and the audit file is the auditor's own record. A remediation round updates the dispatch and replaces the old summary. The coordinator launches one implementer and then one auditor per round; neither delegates the job again (an auditor may use read-only lens reviewers, but remains the single reviewer of record and writes the one audit file). Both files stay local and ignored in that worktree; accepted code, tests, and backlog/status updates become the durable record on the feature branch. When the task source or brief names documentation, a diagram or an evaluation as a deliverable, the dispatch names the specialist skill for each (`delivery-docs`, `delivery-diagrams`, `delivery-evals`) and the implementer uses it. The backlog skill also prepares the worktree so the project's checks can run there (dependencies installed, ignored local configuration copied) and records that on the dispatch. In a project that never ran setup, the handoff folder is hidden through the repository's local `.git/info/exclude`. Accepted work stays on its feature branch until you give the go-ahead to integrate, or until the project's workflow records your authorization for that merge and its condition is met. The loop then merges the accepted branches into the integration branch in dependency order by the project's method (a local merge is built in a detached temporary worktree, because Git will not check the integration branch out twice, and the branch is then fast-forwarded), runs the project's checks on the merged result, preserves each task's dispatch, summaries, audit verdict and evidence, removes each merged task's worktree and local branch, and, where the project has a promotion chain, reports what is integrated but not yet promoted. It never promotes on its own initiative. Where the workflow records that an agent may carry out a step and the owner's go-ahead for it is recorded or was given, it runs `delivery-promote` for exactly that step and stops at the first step without a go-ahead.

## Validate changes to this skill set

Run `python3 -m unittest discover -s tests -v` from this repository. The installer tests use disposable home directories: they check that every source skill is installed, repeat installs are safe, agent selection and optional aliases work, and conflicting files, directories and links are preserved. Windows symlink-specific tests are skipped where privileges may be required; Windows junction behavior needs verification on Windows.

For skill instruction changes, commit them before benchmarking (the runner refuses to pin skills with local changes), run `python3 benchmarks/runner.py rehearse`, and also validate frontmatter and relative references, and exercise realistic requests in a disposable project. Include a small change that needs no new artifacts, an existing project with canonical docs, and unavailable diagram rendering. Report observed behavior and limits; valid Markdown alone does not establish that routing and scope decisions work.

## Benchmark the delivery workflow

The [benchmark wrapper and local dashboard](benchmarks/README.md) measure an existing project delivery and a separate fresh-project setup. The checklist scenario gives every agent the same one-line ADL invocation and puts the task and unattended owner policy in the sample repo. The wrapper scores browser behavior, observed core skill use, handoffs, the repeatable evaluation and local promotion while it records interruptions, timing and usage. The checklist verifies the actual local promotions and reports observed use of the promotion skill separately. The dashboard groups comparable runs by scenario, rubric, routing and ADL revision. Verify the harness offline with the scripted rehearsal before spending model quota.

### Evidence from the v3.0.0 qualification

These results describe the earlier v3.0.0 source, not 3.1.0. For 3.1.0, see [RELEASE.md](RELEASE.md#tested-platforms).

The earlier public-safe source RC passed **447/447 offline checks** (228 core +219 benchmark regression, including the offline Antigravity connector). A restricted matched advanced-ingestion evaluation of two frozen proposals passed **10/10 cases, 83 literal observations each**, on both the old and new skill-role prompts. This was not a full native v3 delivery, an authorized release or a demonstration that v3 is faster. On that one matched generation pair the v3 role used 30.4% more elapsed time and 30.5% more output tokens, before scoring; both reached equal restricted case outcomes. A separate private R1 prototype also achieved an actual narrow native Sonnet implementation, five independent host-observed checks, fresh Opus acceptance, and explicitly authorized local feature-branch closure after an independently reviewed durable resume. No model or check rerun, no development ref change and no promotion. Reusable source from that prototype is included in this candidate, not its private supervisor, resume or evidence. R3 reject/select/apply and H7 independent scheduling each passed a focused linked-repository test using literal synthetic callbacks, not actual native qualification. The exact integrated preview ran 459/460 offline checks (237/238 core, 222/222 benchmark including offline Antigravity); the only failure was a README heading contract. That heading was corrected and the unchanged focused test passed, with all other 226 tracked file blobs unchanged. No full suite was rerun on the documentation-only successor. Two invented R1 tasks then completed four distinct native role sessions, ten passing registered checks and two independent acceptances; actual process overlap was 4.664505458 seconds, stdout overlap 4.348809125 seconds, peak two. Neither task was closed; the blocked dependent never launched. A seeded R3 private qualification went from 8/12 checks to 12/12 for both strict alternatives and selected the lower-cost indexed option, then received a fresh native audit acceptance and final independent verification. No general runtime speedup or production quality claim, structural/parallel closure, promotion or release follows. A separate lean R1 matched cohort had a measured elapsed-time benefit without changing mandatory gates. The deterministic synthetic evidence-reuse example was approximately 24.95× faster for one fixed check only, not for the whole workflow. More detail, exact scope, applicability and unresolved release gates are in [RELEASE.md](RELEASE.md#verification-and-benchmark-limitations).

## Origin

This workflow is adapted from the backlog, implement, and audit commands used to develop Pulse and Pulse Trade. The public version removes product-specific file paths, model names, deployment assumptions, and security controls so each adopting project can state its own requirements.

## License

MIT. See [LICENSE](LICENSE).
