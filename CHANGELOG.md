# Changelog

## 5.0.1

Documents only. The skills, scripts, tests and benchmarks are those of 5.0.0.

- The release notes say on which commit each 5.0.0 result was obtained, and list what was not tested.
- The README says how a version is released: documents and evidence come before the tag.

## 5.0.0

### Changed

- **Breaking:** what ADL decides about a task comes from a small settings file beside the dispatch (`<slug>.json`: visual approval, task source, walkthrough), never from the dispatch's words. A task without it does not start. `delivery-backlog` writes it. `pin --task-source` is gone; `pin --visual` now also asks for approval on a task that has started. Finish tasks started by an earlier version with that version.
- **Breaking:** the reviewer's answer must be the JSON object and nothing else. An object inside other text is asked for again.
- **Breaking:** the builder marks the task done in its backlog as part of the work, so the review covers it. An accepted commit holds exactly the reviewed work, the backlog included; the reviewer may no longer change a status line.
- Builders are told, and reviewers check, that code decides from fields with fixed values and never from the wording of free text.
- Replies say `timed_out` as a field. `scripts/interface.json` numbers what callers may rely on.

### Fixed

- Provider settings folders are recognised by every name macOS would open them under, not only in another case.
- Benchmarks no longer read a request for approval out of a message. Only the host's own permission events count, and the delivery checks decide the rest. Earlier results with `coordinator_prose` can still be shown.
- The `checklist-audit` and `checklist-remediation` scenarios prepare their task with the launcher and read the result it saves, so they fit the current workflow again. This is checked by offline tests, not yet with real models. Scores from before are not comparable.

## 4.0.0

### Changed

- The reviewer answers in a set JSON shape and is asked again when the answer cannot be read. ADL fills in IDs, rounds and commits.
- The reviewer commits; ADL checks the commit against Git, so hooks and signing work.
- Projects list their checks in `ADL_CHECKS.json`; ADL runs them and saves the real output.
- Chat and native reviews save the same result file as delegated ones.
- The delivery loop ends with accepted work on its feature branch. It does not merge or promote.
- Split provider-specific launch, stream parsing, settings folders and Antigravity's sandbox guard out of
  `skills/delivery-loop/scripts/delegate.py` into plain-function add-ons under
  `skills/delivery-loop/scripts/providers/` (`claude.py`, `codex.py`, `antigravity.py`). Behaviour is unchanged.
- Added `docs/adr/0001-provider-add-ons.md` and pinned launcher sibling and provider files in benchmark
  `wrapper_sha256`.

### Removed

- The `delivery-promote` skill and its readiness check. `install.py --upgrade` removes ADL's links to it.
- Protected runtime, scheduler, result reuse, failure sorting, the check recorder, typed-field checks, quality gate risk levels, required test kinds and the fix-round plan step, with their tests and docs.

### Fixed

- Agent settings planted in a task worktree can no longer run when a later provider CLI starts.
- The launcher no longer needs `ps` or `lsof` on the caller's `PATH`.
- Delegated builders and reviewers are told not to ask to leave their sandbox, and to report a check that cannot run there.
- Antigravity is refused when it asks to leave its sandbox, so the session carries on. It runs with a config folder of its own (under `~/.config/adl-agy`, removed afterwards) that it cannot write, linked to your hooks and skills. Your other Antigravity settings are not passed on: saved permission grants can let a command leave the sandbox, and MCP servers, plugins and sidecars run outside it. The refused request is recorded without its command. A session that ran commands without that guard is not used.
- Git tidying up in the background during or after a session no longer holds the task, as a changed Git file or as a process left running. It is turned off for ADL's own Git commands and in sessions and checks; your Git settings are not changed.
- Project-check isolation was tightened for home-directory access, inherited environment and the macOS keychain. See the release notes for platform and caller-sandbox limitations. A check that needs a tool folder outside `PATH` must have that folder listed in `~/.config/check-folders`.
- Codex sessions run without `node_repl`, memories, computer use and the apps connected to your ChatGPT account, whatever your own Codex settings say. Your settings are not changed.
- Provider denial records (`denied_requests`) distinguish denied requests from other session output. Recorded command detail depends on the provider and request type.
- Antigravity can read, not write, the approved check folders.
- Refined session custody, Git integrity checks, skill-load evidence and attribution of launcher notes; ordinary Git housekeeping is distinguished from session changes.

### Also since 3.1.0

- The launcher stops detached processes a session started, not only its process group, and also when the launcher itself is interrupted. `--stop-with-parent` adds the caller exiting.
- Launcher records are written without following links.

## 3.1.0

- Fixed before release: the installer runs on Python 3.9 again, and an interrupted upgrade or rollback can be rolled back.
- Fixed before release: a skills folder that is itself a link to an earlier copy is upgraded.
- Fixed before release: such a folder is blocked when it also holds other skills, so they are not hidden.
- The upgrade now covers every agent: Antigravity's `skills.json` and skill folders, ADL links in other agents' skill folders, and `--skills-dir` for agents installed later.
- Added two offline previews of supplied handoff content and the optional `adl.handoff/1` format. See [Try a synthetic handoff](README.md#try-a-synthetic-handoff).
- Added an exact JSON form for the implementation summary `Worktree` line.
- Added `install.py --upgrade` and `--rollback`: every ADL-owned link and alias from an earlier install, including `~/.codex/skills`, moves to the new version and can be restored. Plain `--install` is unchanged. See [upgrade steps](README.md#upgrade-from-an-earlier-install).

## 3.1.0-rc.2 — draft, included in 3.1.0

- Added an optional, exact JSON representation for the implementation summary Worktree line. The reader rejects lossy legacy aliases. See [usage and limits](README.md).
- RC1’s offline previews remain separate. No PL adapter, authorization or closure change.

## 3.1.0-rc.1 — draft, included in 3.1.0

- Preview supplied content verdict, local closure, integration, review attempt and dispatch round as distinct fields. Missing observations remain unknown.
- Added the optional adl.handoff/1 JSON format and an offline stdin command with separate v1 and legacy 3.0.1 projection modes. See [Try a synthetic handoff](README.md#try-a-synthetic-handoff).
- Existing Markdown records, launch-time validation, skills and installation behavior remain unchanged. No automatic ingestion, verification, native workflow migration or new authority.

## v3.0.1 — bounded patch release

### Fixed

- Opt-in evidence reuse now compiles the exact measured colocated quality and scheduler-oracle source bytes, bypassing ordinary imports and stale unchecked Python bytecode caches. Source drift invalidates reuse; prior toolchain fingerprints require a fresh check. The trusted interpreter and standard library remain outside runtime bytecode attestation.
- The legacy scheduler defers SIGINT and SIGTERM through returned launcher registration and durable lease checkpoint. Repeated cooperative shutdown signals do not interrupt owned cleanup; prior handlers and ordinary child signal masks are preserved. Unknown custody after hard termination or an exception before a handle returns remains held for the owner.

### Compatibility

- No new provider, authorization, native protected capability, audit credit, automatic recovery, or promotion. The existing single-root cooperative scheduler contract and experimental protected-runtime boundaries remain unchanged.

## v3.0.0 — bounded release

The supported release scope is the documented legacy/manual workflow and validated opt-in core quality, evidence, bounded remediation and prepared scheduler features. The protected in-process runtime, guarded closure, structural comparison and native parallel scheduler remain experimental. A Git tag, installed version and marketplace listing version have distinct identities; verify those against their actual release records.

### Added (opt-in)

- Owner-reviewed, immutable quality policy and R0–R3 risk-floor acceptance matrix.
- Risk-scoped independent evidence; lean R1 multiple distinct observations from one pinned structured-output execution, without relaxing R2/R3 floors.
- Candidate/launch-bound typed receipts, exact artifact provenance and failure classification; separate missing evidence from demonstrated mandatory failure.
- Trusted host, synthetic fixed-check evidence reuse with conservative input and executable provenance checks, fresh check on drift, veto or uncertainty. No independent audit credit.
- Bounded failure-only corrective hooks with canonical phase/launch lineage; one scoped correction, immutable previous failure and no reissue on uncertain ownership.
- Recurring/structural alternative comparison against unchanged case, resource, latency, cost and optimization constraints.
- Approved prepared-task scheduler with private locks/leases, dependency ordering and bounded distinct-repository slots; same-repo mutating work stays serialized.
- Read-only release readiness checks and exact rollback/evidence requirements; readiness is not promotion authorization.
- Experimental owner-registered protected host/controller, typed checks, guarded local closure, data-only R3 structural comparison and parallel role scheduling source. External CLI remains fail-closed.

### Compatibility and limits

- Existing default legacy/manual workflow and ten skills retained. Ordinary external protected native `protected-v1` and strict native scheduler CLI requests refuse without authenticated host transport. No implicit downgrade.
- Opt-in project rules remain pinned, no new authorization or paid provider substitution. Provider CLI support/entitlement and real platform isolation require actual verification.
- Public-safe candidate source `3acac9a…` passed447/447 offline (228+219); restricted matched advanced ingestion both10/10 and83 observations each. Neither proves native full audit-to-promotion, stable release or workflow speedup. Generation overhead observed on that single matched pair, while lean R1 had specific earlier savings; see [RELEASE.md](RELEASE.md#verification-and-benchmark-limitations).
- Separate private prototype: actual native Sonnet5.5 Medium implementation, five independently host-observed R1 checks, distinct Opus5.5 Medium acceptance, and exact independently reviewed owner-authorized durable local closure without model/check replay. Only the approved feature ref and completed backlog changed; development unchanged; no promotion/release or machine audit credit. Reusable source is included in this candidate; the private supervisor, actual evidence and owner-specific recovery are excluded.
- Exact integrated preview 459/460 offline checks (237/238 core, 222/222 benchmark including offline Agy), only README platform heading contract failed. Corrected documentation-only successor passed the unchanged focused test, with all 226 other file blobs unchanged; not a fresh full suite.
- Private H7: two invented R1 tasks, four distinct native role sessions, actual process overlap 4.664505458s/stdout overlap 4.348809125s/peak two, ten passing registered checks and two independent acceptances. Blocked dependent never launched; no task closure.
- Private seeded R3: 8/12 initial to 12/12 for both strict alternatives, selected indexed synthetic total cost339 vs scan980 and initial1298; three genuine native calls including fresh acceptance. Final independent qualification review passed with all 12 case and four metric observations verified; no findings or owed requests, original refs/backlog unchanged. No structural/parallel closure, arbitrary native CLI support, promotion, stable-production claim or general speedup. Installation, release publication and marketplace updates remain separately authorized actions.

### Prior versions

Existing tagged/released version history is not reconstructed in this new changelog. Refer to the repository's existing Git history and published release notes for prior versions.
