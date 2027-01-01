---
name: delivery-loop
description: Coordinate a bounded implementation and independent audit loop for one or more selected backlog tasks using separate agents when delegation is available. Use when the user asks to run the delivery workflow end to end.
---

# Delivery Loop

Coordinate the existing `delivery-backlog`, `delivery-implement`, and `delivery-audit` skills: one builder builds a task, a fresh reviewer checks it, and passed work keeps moving. The coordinator owns task selection, handoffs, stopping conditions and final status; it does not substitute its own verdict for the audit. A finished task stays on its feature branch. ADL ends there: it never merges or promotes. Where accepted work goes next is up to the user and the project.

The rule behind every step: models judge, code records. Nobody has to type an ID, round, commit or status exactly for reviewed work to count. A gap in bookkeeping is a note with a reason, not a stop.

## Configure

Load each skill you use once per session. Use native skill invocation when the host offers it. Otherwise read the source file in a dedicated call. Give each delegated agent the skill name and source path so it can load its own instructions.

Use the task slug or ordered task list the user selected, and preserve that order. Distinguish an ordered chain from a code dependency: the next task branches from the previous feature only when its implementation needs that unmerged work; otherwise from the project's integration branch. When the user authorizes processing the backlog generally, select only ready tasks whose prerequisites are met. Accept implementation and audit models when the user names them, pass supported choices to the launcher, and claim a model was used only when the launcher reports it. Use separate implementation and audit agents on the same task worktree and dispatch. Launch exactly one implementer and then one reviewer per round, from the coordinator only, and tell each it must not launch another. If the environment cannot launch or await independent agents, say the automated loop is unavailable and leave a clear handoff.

### Project checks

A project lists its checks in `ADL_CHECKS.json` at the repository root, committed:

```json
{"checks": [{"name": "tests", "run": "npm test", "timeout": 900, "network": false}]}
```

ADL runs them itself on the exact work being reviewed and saves their real output. The list is read from the commit the task started on, so a task cannot change what it must pass. A failed check starts a fix round without spending a review. A check that cannot start or finish is a setup problem, not a fix round. Checks are confined: they write only to the task worktree and temporary folders and reach only this machine's network unless the entry says `"network": true`. They get an empty home folder of their own and a short list of environment variables. They cannot read the rest of your home folder, only the task worktree, the repository's Git data, the tools on your `PATH` and the folders you list in `~/.config/check-folders`, one per line, such as `~/.rustup`. Listed folders are read-only and appear at the same place in the check's home. On macOS the keychain, other programs' environments and starting an app are closed too. They must not change the work they check. Without the file the reviewer verifies behavior and the result says no checks ran.

### Provider assignments

The user may assign a provider to implementation, to review, or to both, for example "implement with Codex, review with Claude Code". Supported providers are `claude` (Claude Code), `codex` (Codex CLI) and `antigravity` (Antigravity CLI). A role without an assignment runs as a native agent. For an assigned role, `scripts/delegate.py` beside this file is the launcher:

```sh
python3 <this skill's directory>/scripts/delegate.py implement --provider codex --worktree <task worktree> --slug <slug> [--model <id>] [--effort <level>]
python3 <this skill's directory>/scripts/delegate.py audit --provider claude --worktree <task worktree> --slug <slug>
```

It starts a fresh non-interactive session of that provider's CLI in the task worktree, waits, checks what it left and prints one JSON line: `completed`, or `blocked` with the reason. The reviewer answers in a set JSON shape and is asked again when the answer cannot be read. It makes the commit, so hooks and signing run, and the launcher checks that commit against Git: one commit on the reviewed state holding exactly the reviewed work, apart from the task's backlog. Running `audit` again returns the saved result without another review. A review that stayed unreadable is run again without rebuilding.

The launcher holds a task, and says why, when a session changed another branch, the repository's Git config or hooks, or agent settings in the worktree (`.claude`, `.codex`, `.gemini`, `.agents`, `.mcp.json` and the like): a provider CLI runs hooks from those files outside its sandbox, so none is started after such a change. It never restores anything itself. It also stops processes a session leaves behind.

The session writes only to the task worktree and the Git data a commit on its branch needs. Add `--allow-write <dir>` for another folder the checks need, such as a tool cache, and name it in the report. Task state and results are kept in the repository's Git folder, where delegated sessions cannot write. The launcher runs on macOS, Linux and WSL. On native Windows it launches nothing and replies `blocked`; ask whether to run the loop from WSL or use native agents. A missing or signed-out CLI is a blocker; never substitute another provider or a native agent without asking.

The call blocks for up to 30 minutes by default (`--timeout`). Run it so your host does not cut it short, and start the next role only after it returns. When something is blocked, read the session's records in `<slug>.delegation/` beside the dispatch.

### Native agents

Pin the task before a native implementer starts, so ADL knows where it began:

```sh
python3 <this skill's directory>/scripts/delegate.py pin --worktree <task worktree> --slug <slug>
```

A native or chat reviewer then saves the same result as a delegated one:

```sh
python3 <this skill's directory>/scripts/delegate.py begin-review --worktree <task worktree> --slug <slug>
python3 <this skill's directory>/scripts/delegate.py record --worktree <task worktree> --slug <slug> --candidate <id> --verdict <file>
```

`begin-review` runs the checks and prints the candidate ID, what the reviewer may commit, which walkthrough to do and the answer shape; give the reviewer all of it. The reviewer reviews, commits if accepting, writes its JSON answer to a file outside the worktree, and `record` checks it against Git. Where `pin` was missed, `begin-review` starts the task late and the result says so; no provider CLI is launched for such a task afterwards, because ADL cannot tell which agent settings were there before it. Where the launcher cannot run (native Windows), coordinate the roles directly and report that no ADL result was saved.

## Run one task

1. Use an existing current dispatch, or invoke `delivery-backlog` to prepare one on a task-specific feature branch in its own new worktree, never the main checkout. Do not write the dispatch yourself. Give all agents that worktree path, and keep implementation and audit sequential on a task.
2. Send the slug and dispatch path to a fresh implementer that loads `delivery-implement`. Await it. A missing result stops the round.
3. Send the same slug to a separate reviewer that loads `delivery-audit`.
4. On **remediation needed**, the findings are added to the dispatch. Send the round back to the implementer, then to the reviewer. There are two fix rounds; after a third rejection the owner replans. On **cannot verify**, stop for the named prerequisite. A tool failure, missing access or material scope change also stops the task and returns it to the user. Never turn a failed or unverified review into acceptance.
5. On **accepted**, report the commit, the checks and the follow-ups with their reasons. Follow-ups never stop the task. When a follow-up is work still owed (something that could not be verified yet), offer to add it to the backlog in a commit that changes only the backlog.

When the owner must approve a task visually, the settings file beside the dispatch, `<slug>.json`, has `"visual_approval": true`; carry a gate from the project's workflow or the user's request into it before implementation. ADL decides from that file only, never from the dispatch's words, and does not start a task without it. For a task that has already started, run `pin --visual`. An accepting review then reports `pending_visual` and a `candidate` without committing. Show the owner the evidence. Only after their explicit approval, finish with that candidate: for a delegated reviewer run `audit --provider <provider> --approve-visual <candidate>`; for a native or chat reviewer run `begin-review --approve-visual <candidate>`, let the reviewer commit and answer, then `record`. The approval applies only to exactly that work. Pass `--no-commit` only for a project or owner opt-out.

The coordinator owns the dispatch. When the user decides something during a run, write it into the dispatch, dated, before telling the agent. When an agent reports the dispatch is wrong, correct it and say what changed. A task never changes another repository: stop, tell the user, and run that change as its own task there on their go-ahead. What makes it usable is read from that project's workflow or asked, never inferred from a passing pipeline.

For an approved queue, move on only after closing the current task. Re-read the task source and repository state, confirm prerequisites and choose the branch base: the accepted feature tip for a dependent task, otherwise the integration branch tip. Passed work keeps moving: the next task does not wait for a merge. Stop the queue on a blocked task unless the user authorized skipping it.

After the queue ends, report in task order: outcome and verdict, fix rounds, checks and limits, follow-ups, feature branch and its parent, commit or recorded no-commit choice, and unfinished tasks with their exact blocker. Say that accepted work is on its feature branch and not merged.

Documentation and diagram work stays inside each task's dispatch, implementation and review.

## Manual session boundaries

Keep a project planning session for task selection and owner decisions. For each approved dispatch, open a fresh implementation session in the recorded worktree and a separate fresh review session. Reuse them for fix rounds of the same task. Record decisions in the project and handoff files so a new session can work without the prior chat.

## Tasks that meet at a contract

When a run includes tasks in more than one repository that depend on each other, write the shared contract into every affected dispatch before implementation, word for word: the route or message, request and response shapes, status codes and who may call it. Once both sides are accepted, have an audit agent run the contract-drift lens of `delivery-audit` across both worktrees. Do not report the run complete until it passes. A mismatch is a fix round for the task that departs from the contract.

## Clean up

A task's worktree and feature branch are the only copy of its records until the work is merged. After a feature branch has been merged, and when the user wants it cleaned up, first preserve the task's records: the dispatch, summary, audit record, `<slug>.delegation/` folder and any evidence in the ignored `.agent-delivery/` directory of the worktree. Copy them into the project's recorded evidence directory, or `.agent-delivery/evidence/` of the main checkout, keep that out of commits, and compare checksums before removing anything. Never discard files nobody reviewed: copy untracked, non-ignored files and reported `unexpected_files` into `<slug>.unexpected/` in the same archive and report them. Then remove the worktree with `git worktree remove` and delete the merged branch, after checking there are no uncommitted or unarchived files. Never use `git worktree remove --force`. Never remove a worktree for unmerged, unreviewed or blocked work. If a worktree contains a link to an outside folder, remove the link first.
