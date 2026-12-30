# ADR 0001: Provider Add-ons

Status: Accepted (ADL 4.1.0)

## Why

`skills/delivery-loop/scripts/delegate.py` previously mixed generic delegation rules with provider-specific CLI
flags, event-stream parsing, settings folders, chat session variables and Antigravity's sandbox guard. Adding or
adjusting a provider meant editing conditionals across the core launcher. Splitting each provider into its own
small file keeps the launcher easy to read and audit without changing behaviour.

## The interface

Each file under `skills/delivery-loop/scripts/providers/` (`claude.py`, `codex.py`, `antigravity.py`) is loaded
directly by path beside `delegate.py`, like `checks.py` and `review.py`, sharing `providers/shared.py` for generic
helpers (JSON lines, mapping/list checks, session ID validation, one-line formatting) and the single `Blocked`
exception class. Each add-on exposes the same three module constants and seven plain functions:

- `SETTINGS_DIRS` — tuple of worktree/home folder names holding the provider's settings (e.g. `('.claude',)`).
- `SANDBOX_NOTE` — optional provider-specific clause appended to `SANDBOX_RULE`, or `''`.
- `CHAT_SESSION_ENV` — `(env_var_name, is_inner)` tuple identifying a chat review session.
- `guarded_paths()` — extra paths outside `SETTINGS_DIRS` that `--allow-write` may never expose.
- `skill_instruction(role)` — instruction telling the session how to load `delivery-<role>`.
- `prepare(state)` — per-role setup before launching an attempt, returning a provider context or `None`.
- `command(prompt, tree, writable, protected, model=None, effort=None, schema=None, schema_json=None, resume=None,
  context=None)` — argv list for a non-interactive CLI session.
- `observe(output, role)` — parses the CLI event stream into `{session, observed_model, skill_loaded,
  completed_turn, denied_actions, denied_requests, final_message, final_answer}`.
- `finish(context, output)` — post-session provider check returning `(blocked_requests, unguarded_reason)`.
- `cleanup(state)` — removes per-role temporary resources created by `prepare`.

There are no base classes, registries, plugin discovery, configuration flags or extra options. `delegate.py` maps
provider names to loaded modules once in `PROVIDERS` and holds no provider-specific branches afterwards.

## How to add a provider

1. Create `skills/delivery-loop/scripts/providers/<name>.py` with the three constants and seven functions above.
2. Add `'<name>'` to the `PROVIDERS` table in `skills/delivery-loop/scripts/delegate.py`.
3. Add stand-in CLI coverage in `tests/test_delegate.py` and verify the interface and core-isolation tests pass.

Because the benchmark copies the whole `skills/` tree and hashes `skills/delivery-loop/scripts/providers/*.py` in
`wrapper_sha256`, new provider files are copied and pinned automatically.

## What stays in the core

- Platform checks, task pinning, dispatch validation, round limits and fix-round bookkeeping.
- Git integrity checks, protected paths, branch/replace-ref checks and worktree agent-settings fingerprinting.
- Project checks (`ADL_CHECKS.json`) via `checks.py`.
- Verdict parsing, commit verification, audit documents and saved result records via `review.py`.
- Process custody, detached-process cleanup, timeouts, symlink-safe record writing and bridge routing.
- Prompt assembly, retry loop and CLI orchestration.
