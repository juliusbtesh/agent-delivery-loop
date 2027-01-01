# Agent Delivery Loop

**5.0.1.** Hand over one task: a builder builds it, a fresh reviewer checks it, and passed work stays on its feature branch, ready for you. Models judge and code records, so nobody has to type an ID, round or commit exactly for reviewed work to count. See the [5.0 changes](CHANGELOG.md#500), [what 4.0 brought](#whats-new-in-40), and how to move from [4.0.0](RELEASE.md#coming-from-400) or [3.x](RELEASE.md#coming-from-3x).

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

The [v1 schema](benchmarks/handoff_v1/handoff-v1.schema.json) and [field guide](benchmarks/handoff_v1/README.md) describe the optional companion. The legacy view projects selected fields only. A reply missing its task slug is unsupported. A successful display cannot verify source bytes, reviewer identity or acceptance. Keep the original records unchanged. The launcher never reads this JSON companion; its own results are described under [handoff files](#handoff-files).

To supply invented values directly, see the [offline reporting example](benchmarks/README.md#preview-a-synthetic-delivery-report-offline). Neither preview grants permission to act. See the [release notes](RELEASE.md) for scope and limits.

## Release scope

**5.0.1** covers one task from dispatch to an accepted commit on its feature branch, with separate builder and reviewer agents, the project's own checks, and one saved result. Your project handles integration and promotion separately. See [what was tested](RELEASE.md#tested-platforms), the [known limits](RELEASE.md#known-limits) and the [changelog](CHANGELOG.md).

Nine portable [Agent Skills](https://agentskills.io/specification) for setting up a repository workflow, discovering worthwhile work, and moving a task from backlog to implementation to independent audit. An optional coordinator runs the handoff loop across separate agents.

```
setup → discover → backlog → dispatch → implement → audit → remediation or acceptance

delivery-loop coordinates dispatch → implement → audit → remediation or acceptance.
The accepted commit stays on its feature branch. ADL ends there.
```

The skills preserve a small handoff protocol. The backlog and repository are the durable sources of truth. Dispatch, implementation summaries and audit records are working files in `.agent-delivery/dispatch/` of the task worktree so separate agent sessions can coordinate without copying a prompt through chat. When you ask to clean up a merged task, the loop copies those files into the project's evidence directory (by default `.agent-delivery/evidence/` in the main checkout, ignored by Git) so the audit trail outlives the worktree.

## Skills

| Skill | Job |
| --- | --- |
| [`delivery-setup`](skills/delivery-setup/SKILL.md) | Reconcile an existing project's workflow, or define a fresh project's first tasks, then create its configuration and local skill. |
| [`delivery-discover`](skills/delivery-discover/SKILL.md) | Propose relevant, evidence-backed tasks for the user's selection without changing the backlog. |
| [`delivery-backlog`](skills/delivery-backlog/SKILL.md) | Read the live backlog, add or update a task when requested, and prepare a scoped dispatch. |
| [`delivery-implement`](skills/delivery-implement/SKILL.md) | Implement a dispatch, run the relevant checks, and write an evidence-based handoff. |
| [`delivery-audit`](skills/delivery-audit/SKILL.md) | Review the work as a senior maintainer would: question the dispatch against the project's rules, weigh which deeper reviews the change warrants (product logic; architecture, reuse and efficiency; security; contract drift), prove the tests would catch a regression, then commit accepted work locally by default or write a precise remediation round. |
| [`delivery-loop`](skills/delivery-loop/SKILL.md) | Run one builder and one fresh reviewer per round, at most two fix rounds, and leave accepted work on its feature branch with a saved result. |
| [`delivery-docs`](skills/delivery-docs/SKILL.md) | Create or update canonical repository documentation, with evidence-based verification. |
| [`delivery-diagrams`](skills/delivery-diagrams/SKILL.md) | Create or update editable architecture diagrams, process flowcharts and user flows, with rendering and semantic checks. |
| [`delivery-evals`](skills/delivery-evals/SKILL.md) | Define and run repeatable quality evaluations against a baseline. |

These are instruction-based skills: they use the agent's existing repository and shell tools. They do not require a particular model, vendor, language, or issue tracker. An agent must support the Agent Skills `SKILL.md` convention to discover them automatically; otherwise, point it at the relevant file explicitly.

## Structure, documentation and diagrams

Setup discovers or establishes project-specific module responsibilities, file placement, public interfaces, dependency boundaries and canonical artifact locations. `AGENT_WORKFLOW.md` records these decisions or points to the existing architecture source; the reusable skills do not impose a universal folder layout or copy project rules into multiple places.

`delivery-docs` and `delivery-diagrams` are on-demand methods. Invoke either directly for a focused request, or use them within an authorized task when its behavior affects documentation or a useful visual explanation. They do not run continuously. Maintenance comes from planning identifying affected artifacts, implementation updating them, and audit independently checking them against the final behavior. The coordinator keeps the existing stages; there is no additional mandatory documentation phase.

Dispatches record file placement and dependency decisions, canonical documents/diagrams to update, and checks—or a brief reason no artifact update is needed. Update existing artifacts rather than creating parallel descriptions. Documentation distinguishes verified behavior from proposed designs. Diagrams keep editable source in the project's chosen location, linked from the relevant docs; use architecture/dependency views, process flowcharts or user flows according to the question. Prefer Mermaid when supported, preserve established formats, and report unavailable rendering checks. Neither skill authorizes new tooling, external uploads, implementation, acceptance or publishing.

For existing adopting projects, rerun setup to reconcile these conventions with their current rules and refresh the project-local router to include the two new skills. Review the resulting changes before dispatching work; do not rewrite established architecture or generate missing artifacts wholesale. Existing active dispatches can continue: reconcile relevant placement and artifact obligations without discarding their branch, baseline or work.

## What's new in 4.0

- **The reviewer answers in a set shape.** Its verdict, findings and follow-ups are JSON, asked again if unreadable. ADL fills in IDs, rounds and commits, and checks the reviewer's own commit against Git, so your hooks and signing run.
- **Your checks, run by ADL.** List them in [`ADL_CHECKS.json`](skills/delivery-loop/SKILL.md#project-checks). ADL runs them on the exact work under review and saves their real output.
- **One result everywhere.** Delegated runs, native agents and chat reviews save the same plain accepted or rejected [result file](#handoff-files).
- **Minor gaps do not stop finished work.** They are follow-ups with a reason.
- **Finished work stays put.** ADL ends on the feature branch. Merging is up to you and your project; the promotion skill is gone.
- **Planted agent settings are caught.** A task whose session changed agent settings is held before any provider CLI starts.
- **Removed:** the protected runtime, the scheduler, result reuse, failure sorting and the check recorder, typed-field checks, quality gate risk levels, required test kinds and the fix-round plan step.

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

To require a human visual review, put the gate in the project workflow or ask for it with the task; it becomes `"visual_approval": true` in the task's settings file, which is the only thing ADL acts on. Say what you want to see in the dispatch, for example: “Show the audited empty and populated views at our mobile, tablet, and desktop breakpoints. Wait for my visual approval before committing.” The audit reports the technical verdict and evidence while the task remains open. The normal closure path applies when no visual gate was selected.

Keep evidence in the project’s designated location or, by default, under `.agent-delivery/dispatch/<task-slug>/evidence/round-<n>/` in the task worktree. Link clearly named captures from the handoff. Keep raw evidence local, commit selected artifacts only when the project calls for it, and preserve evidence still referenced before worktree cleanup; `delivery-loop` does this for the task's handoffs, its provider delegation records (`<slug>.delegation/`) and its evidence folder, and verifies the copies before it removes the worktree.

## Familiar commands

In Claude Code, the skill directory name becomes its slash command. After installing the nine skills, use their full names; the three shorter commands are optional personal aliases:

```text
/delivery-setup
/delivery-discover
/delivery-backlog <new task description>
/delivery-backlog prompt <slug>
/delivery-implement <slug>
/delivery-audit <slug>
/delivery-loop <slug>
/delivery-docs <documentation request>
/delivery-diagrams <diagram request>
/delivery-evals <evaluation request>
```

Install the nine reusable skills for each local agent, then use `/delivery-setup` to prepare a project's own workflow. The [Claude Code skills documentation](https://code.claude.com/docs/en/skills) confirms that symlinked skill folders are supported and that slash command names come from directory names. To keep this package agent-neutral, the repository holds the reusable skills in `skills/` and no agent-specific discovery folder. The installer creates personal links for supported local agents. Project-specific discovery links belong in each adopting project.

Codex invokes the core skills as `$delivery-setup`, `$delivery-discover`, `$delivery-backlog`, `$delivery-implement`, `$delivery-audit`, `$delivery-loop`, `$delivery-docs`, `$delivery-diagrams`, and `$delivery-evals`, or through a natural-language request. The slash command spelling is a Claude Code interface; the workflow and handoff files are shared.

## Use in a repository

Use Git and Python 3.10 or newer for the loop. The installer also works with Python 3.9. For delegated roles, install and sign in to the selected provider's CLI. See [supported platforms](#supported-platforms).

1. Obtain a local copy of this repository and keep it in place: the personal skill links point to it. From the `agent-delivery-loop` repository root, check the nine links for Codex and Claude Code, then install missing ones:

   ```sh
   python3 scripts/install.py
   python3 scripts/install.py --install
   ```

   Run `python3 scripts/install.py` again to verify all eighteen links. The check exits nonzero for missing or conflicting entries. Installation creates only missing links in `~/.agents/skills/` (Codex) and `~/.claude/skills/` (Claude Code); it never replaces an existing file, directory, or link. On Windows, where creating a symbolic link needs elevated rights or Developer Mode, the installer falls back to a directory junction and reports `INSTALLED (junction)`; the check accepts either. Use `--agent codex` or `--agent claude` to target one agent. Inspect any reported conflict before changing it. The personal Claude commands use their full names, such as `/delivery-backlog` and `/delivery-loop`. For another agent, use that agent's documented skills directory or supply the nine `SKILL.md` paths directly.

   To use the familiar `/backlog`, `/implement`, and `/audit` commands in Claude Code, install optional personal aliases. Each is a short command file in `~/.claude/commands/` that forwards to the full skill. If the checker reports a legacy alias, move the named link out of `~/.claude/skills/` before installing the command. Claude can otherwise let the short name shadow the full name when both link to the same file. The installer preserves existing entries.

   ```sh
   python3 scripts/install.py --agent claude --claude-aliases --install
   ```
2. Check the nine full skill names in each agent's skill inventory or in a fresh session. In Codex, check for the nine `delivery-*` skills. In Claude Code, check for the nine `/delivery-*` commands. The shorter `/backlog`, `/implement`, and `/audit` names require the optional aliases above. If discovery fails, point the agent at the relevant `skills/<name>/SKILL.md` file and check the installation path. Claude Code's personal skills apply to local projects on that machine; Claude cloud sessions do not load files from `~/.claude/skills`.
3. Run `$delivery-setup` (or `/delivery-setup` in Claude Code) in the target folder. In an existing project, it inspects workflow documents, agent rules, skills, commands, and checks; it merges compatible rules and asks you to resolve material conflicts. In an empty folder, it asks what you want to build and turns the first agreed outcomes into specific tasks in `BACKLOG.md`. In either case, it creates or refreshes `AGENT_WORKFLOW.md`, one thin project-local `skills/project-delivery/SKILL.md`, relative links at `.agents/skills/project-delivery` and `.claude/skills/project-delivery`, and the `.agent-delivery/dispatch/` ignore rule. It also checks that both agents can find the nine reusable skills. These relative project links can be committed and work after cloning; personal links to this checkout are machine-specific. The task skills still work without these project files: each dispatch carries scope and checks.
4. List required project checks in a committed [`ADL_CHECKS.json`](skills/delivery-loop/SKILL.md#project-checks) at the project root. Follow the quick start below for individual handoffs or a coordinated loop. Setup and backlog editing can begin in an empty folder; dispatch needs a Git repository with an initial commit for a reliable feature-branch base.

The skills respect repository instructions such as `AGENTS.md` and the user's current request. `AGENT_WORKFLOW.md` is the canonical project configuration; the project-local skill points to it. The project-local skill links serve Codex and Claude Code; other agents need their own documented discovery path or the skill file supplied explicitly. A successful audit authorizes the local task commit by default, but setup alone does not. Pushes, deployments, publication, and access changes remain separate actions.

### Supported platforms

The table describes intended platform compatibility, not a qualification claim. The recorded 5.0.0 tests used one Apple silicon Mac; Linux, WSL and native Windows remain unverified. See [RELEASE.md](RELEASE.md#tested-platforms) for the recorded test scope and [known limits](RELEASE.md#known-limits).

| Part | macOS, Linux, WSL | Native Windows |
| --- | --- | --- |
| The nine skills, with the host's own agents | Yes | Yes |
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

The audit is weighed, not uniform. Every audit runs a short set of core steps. The deeper reviews live in separate files under `skills/delivery-audit/references/` and are opened only when the change calls for them, at compact or full depth: the dispatch records the expected depth, and the auditor may raise it when the diff touches more than expected. The verdict states which reviews ran and which were skipped and why.

For manual handoffs, keep project planning in its own session. Open a fresh implementation session for each approved task and a separate fresh audit session for that task. Reuse them for remediation on the same task when available. Carry decisions and evidence through the dispatch, summary, and project files. See [manual session boundaries](skills/delivery-loop/SKILL.md#manual-session-boundaries). `delivery-implement` writes a summary; `delivery-audit` checks the actual work and either requests a bounded remediation round or accepts it. On acceptance, audit marks the task done and makes a **local** commit on its feature branch by default. You can opt out of that commit. Merging and pushing are separate actions.

For an ordered chain, ask: “Use `$delivery-loop` for `<first-slug>`, then `<second-slug>`. The second task depends on the first. Report both when finished.” Say when tasks are independent; order alone does not make the second branch depend on the first. The loop waits for independent audit, starts the next task only after closing the first, branches a dependent task from the accepted feature tip, and reports the whole chain. You can specify implementation and audit models if the agent launcher supports them. Automated coordination needs an environment that can launch and await separate agents; use the individual skills when it cannot.

To use different providers, assign a role when you start the loop: “Use `$delivery-loop` for `<slug>`; implement with Codex and review with Claude Code.” The loop launches each assigned role as a fresh non-interactive session of that provider's CLI (`claude`, `codex` or Antigravity's `agy`) through [`scripts/delegate.py`](skills/delivery-loop/scripts/delegate.py). The CLI must be installed and signed in. A missing capability is a blocker, not a reason to switch providers silently. Roles you do not assign use the host's own agents. See [provider assignments](skills/delivery-loop/SKILL.md#provider-assignments).

If you installed the optional Claude aliases, `/backlog`, `/implement`, and `/audit` work in place of their full `/delivery-*` names. `delivery-discover` only proposes tasks; choose one before adding it to the backlog.

For behavior changes, plan the material success, failure, recovery, and efficiency cases in the dispatch before implementation. State what should happen and how to verify it. A settlement retry, for example, should leave one payout, and a regression check should exercise the same request twice. The implementer exercises the planned paths before handoff. The auditor checks the evidence and returns the substantiated blockers together, with any paths that remain unverified.

For ambiguous or consequential tasks, opt into an [optional fresh-eyes review](skills/delivery-backlog/SKILL.md#optional-fresh-eyes-review) before finalizing dispatch. A fresh reviewer challenges the written requirements and acceptance checks using the referenced project material. Record resolved decisions before implementation and run the usual audit afterward.

## Handoff files

**Verification handoffs:** Reuse existing verification setup where it applies. When a check depends on extra setup, a temporary runner, or fixtures, preserve or link what the independent reviewer needs to rerun it. This adds no required checks.

Every task gets its own feature branch in its own new worktree, created directly beside the main checkout (for example `../<slug>`) unless the project's workflow names another place; the main checkout is never switched or used as the task tree. The integration branch is `development` unless the project's workflow names another. The backlog skill writes `.agent-delivery/dispatch/<slug>.md` with the branch, base commit, scope and checks, and beside it the task's settings in `<slug>.json`, without which ADL does not start the task. The implementer writes `<slug>.summary.md`. These working files stay local and ignored; accepted code, tests and backlog status are the durable record on the feature branch.

What ADL saves lives in the repository's Git folder, where delegated sessions cannot write: the task's state in `info/adl-tasks/` and each review's plain result in `info/adl-results/` under the common Git directory. A result records the task, base and reviewed commits, the verdict, findings, follow-ups with their reasons, the checks with their saved output, and the session IDs. Results are local to the clone.

Accepted work stays on its feature branch. ADL does not merge or promote it: you, or whatever tool or process your project uses, decide where it goes.

## Upgrade from an earlier install

Keep the earlier checkout where it is: rollback points the links back at it. Finish active tasks with the earlier version, put the new version in its own folder, and run these from that folder.

```sh
python3 scripts/install.py --upgrade
```

```sh
python3 scripts/install.py --upgrade --install
```

The first command only prints the plan. The second applies it, then prints the path of a rollback record in `~/.adl/`. Add `--claude-aliases` to also install any missing short commands. Start a new agent session afterwards and run the first command again; check for `OK` on the ADL entries and review any conflicts.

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

To roll back, run this with the record path the upgrade printed. Then repeat the command with `--install`.

```sh
python3 scripts/install.py --rollback ~/.adl/upgrade-TIMESTAMP.json
```

Rollback changes nothing if any of those entries was edited after the upgrade. If an upgrade or rollback is interrupted, `--upgrade` refuses until you run `--rollback` with that record.

## Uninstall

Remove the personal skill links and optional command files that came from ADL. Check their targets or contents first. If you used `--skills-dir`, check that folder too. For a Windows junction, remove the junction itself. If you registered ADL in Antigravity, also remove the entries pointing to this checkout from `~/.gemini/config/skills.json`. Remove the checkout after removing the links to it.

## Validate changes to this skill set

Run `python3 -B -m unittest discover -s tests -v` from this repository. Set a Git identity for the test commits. The installer tests use disposable home directories: they check that every source skill is installed, repeat installs are safe, agent selection and optional aliases work, and conflicting files, directories and links are preserved. Windows symlink-specific tests are skipped where privileges may be required; Windows junction behavior needs verification on Windows.

For skill instruction changes, validate frontmatter and relative references and exercise realistic requests in a disposable project. For benchmarks, use a clean skill revision or pass `--proposed-changes`. Run `python3 -B benchmarks/runner.py rehearse` with the [benchmark prerequisites](benchmarks/README.md). Include a small change that needs no new artifacts, an existing project with canonical docs, and unavailable diagram rendering. Report observed behavior and limits; valid Markdown alone does not establish that routing and scope decisions work.

## Release a new version

Finish the documents and the evidence before the tag, so that a download never says something else than the release page.

1. Write the changelog, README and [release notes](RELEASE.md) for the version. For every result, name the commit it ran on and what changed since. List what was not tested, and claim nothing else.
2. Run the tests on the commit to be released. A later commit may change only documents, and the notes name both commits.
3. Check the whole difference and the commit messages for private paths, names and keys.
4. Have the owner approve the version, the notes and the text of the release page.
5. Only then tag that commit, push it, and publish the release page with the same evidence and limits. Other listings are made from the tag.

A published tag is never moved. A mistake in its documents is corrected on the main branch and in a new patch version.

## Benchmark the delivery workflow

The [benchmark wrapper and local dashboard](benchmarks/README.md) measure an existing project delivery and a separate fresh-project setup. Some benchmark scenarios still ask for the retired promotion workflow. Use the guide for scenario requirements and the [release notes](RELEASE.md) for the tested scope. Verify the harness offline with the scripted rehearsal before spending model quota.

## Origin

This workflow is adapted from the backlog, implement, and audit commands used to develop Pulse and Pulse Trade. The public version removes product-specific file paths, model names, deployment assumptions, and security controls so each adopting project can state its own requirements.

## License

MIT. See [LICENSE](LICENSE).
