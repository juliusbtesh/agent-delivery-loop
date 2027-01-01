# ADL: installation, compatibility and validation

## 5.0.1

Documents only: the download now holds the corrected notes below. Skills, scripts, tests and benchmarks are those of 5.0.0, so its [evidence](#tested-platforms) and [limits](#known-limits) apply, and no test was repeated for this version. Nothing needs to be done when coming from 5.0.0.

## 5.0.0

What code decides comes from fields with fixed values, never from the wording of a text.

### Coming from 4.0.0

- Finish active tasks with 4.0.0 first.
- Each task needs a settings file beside its dispatch, `.agent-delivery/dispatch/<slug>.json`. `delivery-backlog` writes it; a dispatch written by hand needs it too. A task without it does not start and says what is missing.
- A reviewer's answer is one JSON object and nothing else.
- The builder, not the reviewer, marks the task done in the backlog.
- Programs that call the launcher check `skills/delivery-loop/scripts/interface.json`, which says 2.

### Coming from 3.x

The [4.0.0 notes](#coming-from-3x-1) apply as well. Install and upgrade work as described [there](#install).

### Tested platforms

Everything below ran on one machine: macOS 27.3.1 on Apple silicon with Python 3.10.5. The offline suites drive the launcher with stand-in CLIs; no model takes part.

**Offline tests, January 1, 2027, on clean clones of `61f741c`.** The release, `221749b`, differs from it only in one line of `benchmarks/README.md`. The core suite ran in four parallel parts, each test once, under the maintainer's own account.

| Suite | Passed | Failures | Errors | Skipped |
| --- | ---: | ---: | ---: | ---: |
| Core (`tests`) | 135 | 0 | 0 | 0 |
| Benchmark (`benchmarks/tests`) | 157 | 0 | 0 | 0 |
| Handoff (`benchmarks/handoff_v1`) | 18 | 0 | 0 | 0 |
| Total | 310 | 0 | 0 | 0 |

**Project Lead, offline.** The adapter's own suite runs Project Lead `0197cb9` through the adapter `54c5edc` and this launcher (`61f741c`), with a stand-in for the provider CLI: 112 passed, 1 skipped. The adapter accepts only a launcher whose `interface.json` says 2. Project Lead's own 332 tests also passed, but they use a stand-in for ADL and say nothing about it.

**Live handoffs, on development commits before the release.** Project Lead started both, each with one small invented task, accepted in its first round and committed by the reviewer.

| Launcher commit | Builder | Reviewer | Skills the agents loaded by name |
| --- | --- | --- | --- |
| `dd32f33` (December 31) | Claude Code 2.1.325 | Codex CLI 0.180.0 | The installed 4.0.0 skills |
| `3216e5f` (January 1) | Codex CLI 0.180.0 | Antigravity CLI 1.6.7 | The installed skills of the same commit |

They cover the settings file and the strict JSON answer. They do not cover the last change of 5.0.0, that the builder marks the backlog and the commit must equal the reviewed work: it came later, and neither task had a backlog or project checks. That change is tested offline only.

**Upgrade.** The installer did not change after 4.0.0. Its tests, part of the core suite, upgrade and roll back links in disposable folders. One real installation was moved by `--upgrade` from 3.1.0 to a 4.0.0 development commit on December 29 (`513ccea`), which removed the links to the retired skill, and has since been updated in place, by moving its checkout forward, to 5.0.0.

### Known limits

Not tested for 5.0.0:

- A live handoff on the released commit, and a live task with a backlog or with project checks.
- Live: a fix round, a repeated question after an unreadable answer, visual approval, `--no-commit`, a timeout and a chat review. They are covered offline only.
- `--upgrade` or `--rollback` on a real installation from 3.x or 4.0.0 to 5.0.0 in a new folder.
- A task started by 4.0.0 and continued with 5.0.0. Finish it with 4.0.0.
- Earlier versions of the Project Lead adapter. Use one that asks for interface 2.
- The benchmarks with real models, `runner.py rehearse`, and the repaired checklist scenarios beyond their offline tests.
- Linux, WSL, native Windows, Intel Macs and other Python versions.

Carried over from 4.0.0:

- When the caller is itself sandboxed on macOS, project checks cannot be confined again and run under the caller's sandbox alone. The result records this as `caller-sandbox`.
- Results are kept in the clone's Git folder and do not travel with a push.
- Files outside the Git folder that its configuration names, such as `core.hooksPath` or an include, are not compared.

## 4.0.0

One task, one builder, one fresh reviewer; the accepted commit stays on its feature branch.

### Install

Fresh install: run `python3 scripts/install.py`, then `python3 scripts/install.py --install`. Earlier install: follow [Upgrade from an earlier install](README.md#upgrade-from-an-earlier-install).

### Coming from 3.x

- Finish or abandon active tasks first. 4.0.0 does not read 3.x receipts, pins or scheduler state.
- `delivery-promote` is removed and the loop no longer merges. A finished task stays on its feature branch; merge it yourself or with your project's own process. `--upgrade` removes ADL's old links to the skill.
- `ADL_POLICY.json` and `ADL_RELEASE.json` are no longer read. List checks in `ADL_CHECKS.json`.
- `--confirm-verdict` and `--snapshot-runtime` are gone. The reviewer's answer is the set JSON shape.
- Consumers of 3.x results need to adapt to the 4.0.0 result format. Results are local to the clone. Compatibility with Project Lead was not established in the recorded qualification.

### Tested platforms

The December 28 qualification documented in commit `c6c833a` used macOS 27.3.1 on Apple silicon with Python 3.10.5. Agent versions: Claude Code 2.1.325, Codex CLI 0.180.0, Antigravity CLI 1.6.5.

- 96 tests of the skills, launcher and installer, and 158 benchmark tests. They drive the launcher with stand-in CLIs.
- Three live implement-then-audit handoffs through `delegate.py` on a one-file task: Codex built and Claude Code reviewed, Claude Code built and Antigravity reviewed, Antigravity built and Codex reviewed. Each reviewer made its own commit. The skills were given to the agents by file path, because that candidate was not installed at the time.

The subsequent provider modularization and session restriction changes, through `844f060`, postdate that recorded qualification. The counts above are historical observations.

On December 31, 2026, all 307 offline tests passed in one run on a clean checkout of `844f060` using macOS 27.3.1 (Apple silicon) and Python 3.10.5. The run took place outside the caller's sandbox with the standard macOS per-user `TMPDIR` and a disposable `HOME` outside it. No personal credentials or live provider sessions were used.

| Suite | Passed | Failures | Errors | Skipped | Elapsed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Core (`tests`) | 131 | 0 | 0 | 0 | 318.751 s |
| Benchmark (`benchmarks/tests`) | 158 | 0 | 0 | 0 | 95.648 s |
| Handoff (`benchmarks/handoff_v1`) | 18 | 0 | 0 | 0 | 0.005 s |
| Total | 307 | 0 | 0 | 0 | 414.404 s |

Python emitted nonfatal resource warnings during the run. This offline run did not repeat the live handoffs or test a real upgrade.

### Known limits

- Linux, WSL and native Windows are not tested. Bubblewrap confinement of project checks has only had its arguments checked.
- Loading the 4.0.0 skills by name after an install and a real 3.x-to-4.0.0 upgrade were not demonstrated in the recorded qualification.
- A fix round, visual approval, `--no-commit`, timeouts and a chat review were not run live. No benchmark was run against real models.
- When the caller is itself sandboxed on macOS, project checks cannot be confined again and run under the caller's sandbox alone. The result records this as `caller-sandbox`.
- Results are kept in the clone's Git folder and do not travel with a push.
- Project Lead compatibility requires independent verification against the 4.0.0 results; do not assume compatibility from the 3.x workflow.
- Files outside the Git folder that its configuration names, such as `core.hooksPath` or an include, are not compared.

---

# Earlier releases (history)

These describe earlier releases, including features that 4.0.0 removed. Their links to removed files no longer resolve.

## 3.1.0

3.1.0 adds `--upgrade`, `--rollback` and `--skills-dir` to the installer, two offline previews and a narrow option for summary metadata. The upgrade covers every agent. The release candidate notes further down are history and describe the drafts as they were.

### Install

Fresh install: run `python3 scripts/install.py`, then `python3 scripts/install.py --install`. Earlier install: follow [Upgrade from an earlier install](README.md#upgrade-from-an-earlier-install). Plain `--install` still never replaces anything.

### Tested platforms

macOS 27.3.1 on Apple silicon (arm64) with Python 3.10.5. The installer tests also ran on Python 3.9.6. Agent versions: Claude Code 2.1.325, Codex CLI 0.180.0, Antigravity CLI 1.6.1.

- 15 installer tests, including upgrade and rollback cases, on both Python versions.
- Upgrade from the 3.0.1 source and rollback to it in disposable folders, including `~/.codex/skills` links, a legacy alias link, a custom-named link and unrelated entries.
- Upgrade of one real 3.0.1 install, including Antigravity's personal `skills.json`. Afterwards Claude Code and Codex loaded a skill from the upgraded install on the normal setup. Rollback was not run on that machine.
- One small implement-then-audit handoff with these skills in each of Claude Code, Codex CLI and Antigravity CLI, with the skills isolated from other installed versions.
- 82 delegation launcher tests.
- One small task through `delegate.py`: Codex implemented, Claude Code returned Remediation needed, Codex fixed it, and Claude Code accepted and committed it. The first-round gap was planted on purpose, so this shows the handoff works, not how well an audit finds unplanned defects.

### Known limits

- Linux, WSL, native Windows, Intel Macs and other Python versions are not tested. That includes upgrading Windows directory junctions.
- Upgrade was tested from 3.0.1 only.
- After the real upgrade, Antigravity tried to open the new skill path, but its non-interactive check was denied permission to read it, so loading there after an upgrade is not confirmed. Check which skill path each agent loads after upgrading.
- The delegation launcher was run live with Codex implementing and Claude Code auditing only. Claude Code implementing, Codex or Antigravity auditing and Antigravity implementing through the launcher were not run live. Visual approval, `--no-commit`, timeouts and an opted-in quality policy were not run live.
- Scheduling and promotion were not exercised.
- Project-level `.agents/skills.json` files and manifests named under `inherits` are not rewritten.
- In other agents' folders only existing links are moved. Use `--skills-dir` to add the full set.
- The upgrade does not touch copies of skills (as opposed to links), project-level skill folders, or other agents' folders. It cannot verify a broken link, for example after the old checkout was deleted.
- Links in `~/.codex/skills/` are re-pointed, not removed.
- An upgrade is not atomic. If it is interrupted, run `--rollback` with its record, then upgrade again.
- If `~/.claude/skills` is itself a link to `~/.agents/skills`, a legacy alias is re-pointed instead of removed. Run `install.py --agent claude` afterwards to check.
- A rewritten `skills.json` gets default file permissions.
- If you edit an entry by hand after an interrupted upgrade, `--rollback` and `--upgrade` both refuse. Move the record out of `~/.adl/` and repair the entries yourself.
- Rollback after an interruption can leave `.<name>.adl-tmp` entries behind. They are safe to delete.
- On native Windows with Python older than 3.12, junction installs are not recognized by `--upgrade`.
- Most benchmark and protected-runtime tests were not run. The upgrade code had one independent review pass, and the three fixes made after it (Python 3.9, interrupted upgrades, linked folders) had a second. The last change, blocking a linked folder that holds other skills, was not reviewed. A link higher up, such as the whole agent folder pointing into an old copy, is not handled.
- The summary `Worktree` object form compares a literal path only. Older readers may refuse it.

## 3.1.0-rc.2 • historical draft notes

RC2 retains the two offline previews and changes only how the implementation summary reader compares Worktree metadata. Existing receipt, review and integration requirements still apply. Do not rewrite historical records.

For an implementation summary with literal Markdown markers in a checkout name, use one visible, undecorated line such as `Worktree: {"v":1,"path":"/tmp/garden__notes"}`. Follow the [exact encoding instructions](skills/delivery-implement/SKILL.md). The reader compares this value with the known checkout. It grants no authority and does not select a directory. Ordinary legacy summaries remain usable. Values that match only after deleting literal path markers are refused.

Malformed visible objects and duplicate recognized fields are refused. Existing Markdown visibility rules can ignore hidden or unusually decorated claims. Keep exactly one plain label outside examples and comments. Older readers may refuse the new form. PL's separate adapter is unchanged. This does not establish support for arbitrary paths or qualify live handoffs.

Evaluate this unpublished source in a separate folder. Combined independent review, live qualification and owner publication approval remain outstanding. The RC1 notes below describe the earlier draft.

## 3.1.0-rc.1 • historical draft notes

This unpublished candidate adds [two offline previews](README.md#try-a-synthetic-handoff) to the 3.0.1 source baseline. The structured format is an optional manual companion for invented inputs. The command displays supplied claims without authenticating them. The legacy view is lossy and does not read Markdown. No launcher formatting requirement has been removed. Existing workflow, approval, closure and integration rules still apply.

Evaluate the preview from the extracted source root. Keep the prior checkout and existing personal links untouched. To stop using the preview, stop invoking it. The source package carries no installation or rollout decision.

Before any release, independently review the combined source, documentation and package and confirm the public-safe commit and publication scope with the owner. Prior component reviews and historical counts below do not qualify this combined tree. Native end-to-end handoff and runtime validation migration remain unproven. No new capability is claimed for installed skills, the dashboard UI or provider sessions.

## Historical baseline

**Release scope: v3.0.1 — bounded patch release.** The documented legacy/manual workflow and validated opt-in core quality, evidence, bounded remediation and prepared scheduler features are the supported release scope. Reusable protected in-process host/controller, guarded closure, structural comparison and native parallel source are included as experimental opt-in components, not stable supported execution paths. Ordinary external protected CLI execution and native full audit-to-promotion remain held. Private authorized R1 local closure and H7 independent native task/audit overlap were observed; a seeded R3 private reject/compare/apply/fresh acceptance qualification passed final independent review. Neither private supervisors nor recovery/evidence are packaged. Publication requires exact final review and owner authorization; do not claim unsupported native paths are stable.

The v3.0.1 patch retains the v3.0.0 supported scope. The two hardening changes are exact-source loading and provenance for opt-in evidence reuse (prior fingerprints need fresh checks), and cooperative signal deferral during legacy scheduler launcher registration. The patch does not establish broader host isolation, descendant-complete custody, autonomous lease recovery, or an expanded protected-runtime contract. Keep v3.0.0 history and release artifacts unchanged. Validate the exact v3.0.1 source, distribution package, and source links before a separately authorized release.

## Install, upgrade and rollback

Use the source and commands in the [README installation guide](README.md#use-in-a-repository). Install from a trusted, reviewed checkout, not a copy that may change under active personal links. Plain `--install` creates missing links and preserves existing links, files and directories. To move an earlier install to this version, use `--upgrade` as described in the [README](README.md#upgrade-from-an-earlier-install).

1. Before upgrading, finish or deliberately pause active tasks. Preserve task worktrees, pinned policy/dispatches, receipts, evidence, unresolved scheduler markers and the current skill checkout's exact Git commit/version. Keep the former checkout accessible. Do not rewrite in-progress opted-in policy or synthesize provenance for earlier receipts.
2. Put the reviewed new source in a separate local checkout. Run `python3 scripts/install.py --upgrade` there, read the plan, then add `--install`. A fresh agent session should discover the ten full skill names.
3. Run `delivery-setup` in a disposable project first; verify existing rules, project-specific schema, links and provider assignments before trying an opted-in task. Existing projects remain legacy unless the owner commits and pins the policy/quality contract. Adopt one project/task at a time; do not assume old receipts qualify under new policy.
4. To roll back, pause the loop and retain all evidence and markers. Run `python3 scripts/install.py --rollback <record>`, then again with `--install`, and check discovery in a new session. Reconcile active opt-in tasks under the preserved policy; never use rollback to bypass a protected route refusal, owed review, or security invariant. If an old release cannot interpret an already opted-in pin, stop and recover under its originating compatible version. No automated uninstall or project-data migration is claimed.

The installation check is not a provider login or security check. The local CLI's authorization, sandbox, exact provider/model availability and project owner scope still govern real work.

## Compatibility and known limits

| Capability | Support and requirements |
|---|---|
| Instructions / manual skills | Ten Agent Skills, with host repository/shell capabilities, individual implementation and independent audit. Works with an agent supporting the `SKILL.md` convention or explicit skill file selection. |
| Local install | Python3, Git repository checkout; macOS/Linux/WSL symlink path; Windows directory junction fallback where symlink privileges are unavailable. Native Windows junction behavior still needs native verification. |
| Existing legacy delegation | Named `claude`, `codex` and `agy` CLI with appropriate authentication and sandbox; exact role/model/effort supported by the CLI. Native Windows launcher refuses; use WSL. Offline connector tests do not guarantee live provider availability, quota or isolation. Never fall back or enable paid usage implicitly. |
| Opt-in policy & receipts | Commit `ADL_POLICY.json`, exact task matrix and independent observed receipts. `quality.py check-receipts` is read-only; receipt validity is not release permission or proof that untrusted claims are true. |
| Protected host runtime | Experimental source under [protected runtime](PROTECTED-RUNTIME.md). Ordinary external protected CLI and strict native scheduler route remain **HOLD** without authenticated host transport. Trusted in-process roles require separately registered owner scope and reviewed native custody. Mac Claude adapter only; bounded private R1/R3/H7 qualifications do not establish generic platform/provider support, arbitrary tool isolation, structural/parallel closure or promotion. |
| Evidence reuse | Two synthetic allowlisted deterministic checks only, under trusted local owner/host and pinned Git/interpreter/inputs. Current Mac verification uses canonical Command Line Tools Git and conservative ACL checks. Linux direct Git backend is source-designed but not verified on actual Linux; unavailable/ambiguous backend means fresh-check-required. No generic same-user or malicious-agent isolation guarantee. |
| Local prepared scheduler | Opt-in single private coordinator state root, declared resources, bounded job queue, distinct-repository overlap, same Git repository serialized, unresolved lease retained. Resource declarations are not OS limits. No automatic promotion or new authorization. |
| Promotion readiness | Exact local Git/policy/rollback/evidence check, no ref move from readiness alone. Production integration/deployment, owner-approved promotion and external credentials are separate. |
| Evaluation | Python3/Git; test Git identity in disposable environment. Browser scenarios also need Node.js and Chromium-compatible browser; see [benchmark guide](benchmarks/README.md), `ADL_CHROME` if necessary. |

Never use a provider/model label, a parsed receipt, a pass count or a simulated run as a substitute for the actual observed product behavior. Keep private real data, account information, raw provider streams and private worktrees out of public packages and logs.

## Verification and benchmark limitations

The earlier public-safe source candidate was `3acac9aaccd36051323ee93c132f2ff340da14ee`. Its exact tests were **228 core +219 benchmark regression =447/447**, both exit0; offline Agy connector included, no native provider call in those tests. The later exact integrated source preview `e488b313757925e973529d5ee3bdbec0943c9117` ran 238 core checks (237 passed, one README heading-contract failure) and 222 benchmark checks (all passed, including offline Agy). Its documentation-only successor `ee95e2dc6a4f70454235c31b8fc9b6a1792e774c` corrected the heading and passed the unchanged focused contract test plus 31 README relative file/anchor checks. All other 226 tracked file blobs were identical. This is combined evidence covering 460 checks, not a fresh 460/460 run on the successor. Later release documentation does not alter code or tests. The integrated R3/H7 source also passed its two existing focused linked synthetic integration checks.

| Evidence | What it established | What it did not establish |
|---|---|---|
| Offline 447/447 on earlier source; exact integrated preview 459/460 plus focused 1/1 documentation correction | Local regression coverage of the independently reviewed reusable implementation; sole heading failure corrected without code/test changes. | Fresh full-suite pass on the documentation successor, arbitrary product/provider isolation, stable release or cross-platform guarantee. |
| Restricted advanced ingestion pair | Same ten cases and83 literal observations each passed both frozen baseline/current role outputs; independent host SQLite/response observation, scoped cleanup. | Full native delivery, automatic audit authority, runtime speed/cost advantage, native WSGI/general equivalence. Separate authorization/resource windows prevent a wall-clock arm comparison. |
| Private bounded native R1 local closure | Genuine distinct Sonnet5.5 Medium implementation and Opus5.5 Medium independent acceptance; one existing synthetic JSON change, five independent fixed checks, durable reconstruction and distinct owner-authorized exact local ref closure, no repeated inference or checks. | The actual qualification used a separate private supervisor and recovery; source preview includes reusable mechanisms only. Not arbitrary tool execution, structural/parallel closure, integration, promotion or release. Machine `audit_credit` remains false; local closure is separate. |
| Private bounded H7 native overlap | Two separate invented R1 tasks; four distinct first-party native role sessions, ten passing registered checks, two independent acceptance verdicts. Actual process overlap 4.664505458s, stdout overlap 4.348809125s, peak two; blocked dependent did not launch. | Neither task closed, no concurrent full delivery, no benchmark speedup or production performance conclusion. |
| Private bounded seeded R3 native correction | Three genuine native calls (initial proposal, independent rejection, fresh independent acceptance); initial 8/12 to both strict alternatives 12/12; exact selected indexed option had lower measured synthetic cost. Final independent qualification review passed; no findings or owed requests. | No structural closure, general performance/quality superiority, arbitrary code runtime or promotion. |
| Same-model generation before restricted evaluation | Both actual Sonnet5.5 Medium outputs met that restricted case bar; generation old73.678s vs candidate96.056s (+30.4%), output12,034 vs15,705 (+30.5%). | Quality-adjusted productivity gain, general token/cost penalty or native full delivery timing. |
| Lean R1 matched three-arm cohort | 13/13 mandatory gates each; old426.550s, full446.666s, lean359.360s. All0/2 separately recorded optional quality. Actual lean one-run typed case projections. | Universal benefit or extra quality; higher risk still needs full relevant proof. |
| Fixed finite evidence reuse fixture | Record16.20849s vs median eligible probe0.649758s (~24.95×), changed mutant declined. One fixed deterministic check. | Whole workflow speed, token savings, production caching or independent audit credit. |

### Actual bounded R1 native closure (private prototype)

One privately authorized invented configuration task changed only a bounded data file, preserving its other invariants. The protected scheduler used an actual Sonnet5.5 Medium implementation proposal and a distinct actual Opus5.5 Medium independent audit proposal. Both were tool-free and one turn; the trusted host applied the exact proposed data replacement and observed five registered checks PASS. The audit accepted the exact evidence with no findings or owed checks. No typed request was required in this run.

Acceptance alone did not edit a Git ref. The initial approval window ended before final execution, so an independently reviewed separate durable recovery reconstructed the exact prior transaction and receipts without new model calls or check execution. A separate owner approval authorized the local feature-ref CAS. Independent verification established one parent, exact reviewed product bytes, status-only backlog completion, clean index/worktree and unchanged integration ref. No audit credit or promotion/release authority was inferred. This was one actual private qualification, not a reproducible public capstone; the owner-specific supervisor, guarded recovery and raw evidence are excluded.

### Actual bounded native H7 and seeded R3 qualifications (private prototypes)

H7 ran two separate invented R1 tasks in distinct repository ownership scopes using four distinct first-party native sessions. The process intervals overlapped for 4.664505458 seconds and stdout intervals for 4.348809125 seconds, at a peak of two sessions. All ten registered host checks passed and both independent auditors accepted; the blocked dependent never launched. Acceptance did not authorize closure and neither local task was closed. This is evidence of actual bounded native process overlap and independent acceptance, not a serial-versus-parallel speed comparison or full-delivery throughput result.

The serial R3 fixture deliberately seeded a bounded data defect. The initial implementation passed 8/12 registered checks; the independently rejected state and separately authorized alternative comparison preserved the same 12 strict cases. Both candidate alternatives passed 12/12. The measured synthetic cost was initially 2 statements, 649 ticks, 0 index units, total 1298; scan alternative 2 statements, 490 ticks, 0 index units, total 980; selected indexed alternative 2 statements, 170 ticks, 2 index units, total 339. These are fixture-specific cost units, not real elapsed latency or production throughput. Three genuine tool-free native calls included a fresh independent Opus5.5 Medium acceptance of the selected correction with no findings or owed requests. Final independent qualification review verified all 12 case and four metric observations from separately recorded raw artifacts, exact selected index/overlap/unknown-tenant and rollback behavior, and unchanged original refs/backlog. Role elapsed time was 17.453 seconds total (7.003 + 5.736 + 4.713 seconds, excluding the surrounding workflow), with 33,497 input and 1,483 output tokens and no paid overage. This is not total workflow time or a comparative speed result. No structural closure, machine audit authority, promotion or arbitrary code execution is established.

Earlier matched normal/complex tasks showed mixed overhead/results. Do not market universal speedup. Use the smallest demonstrably capable model/role for ordinary work, strengthen review when risk or unresolved evidence requires it; never lower agreed security, correctness, optimization or resource criteria to improve time. The benchmark wrapper is in [benchmarks/README.md](benchmarks/README.md); the restricted comparison and private qualification tests are separate from the public benchmark wrapper and are not shipped as a reproducible full native capstone.

## Publication gates (maintainer checklist)

- [x] Preserve the independently verified narrow private native R1 local-closure proof and exact result; do not repeat already-passing provider roles or product checks for packaging.
- [x] Final independent R3 qualification review and bounded private H7 acceptance/overlap verification passed. Preserve unsupported structural/parallel closure HOLD; local closure does not establish integration/promotion.
- [ ] Confirm the narrower opt-in release scope with owner before publication.
- [ ] Independently review the exact sanitized protected-runtime source and final affected behavior. The reusable controller, local closure, R3 source and scheduler are integrated in this candidate; owner-specific recovery and private qualification are excluded. No unsupported mode or provider fallback.
- [ ] Review the final Git diff, sanitized history and tracked-file inventory; remove any personal path, private fixture, raw session material or private qualification code. Never push the private development lineage. Recheck public-safe parent and attribution.
- [ ] Review exact final documentation/link and package checks; retain the exact integrated-source test report and documentation correction. Do not misstate either the earlier 447 result or corrected 460-case coverage as a fresh full suite on the release commit. Installation on the owner's live setup remains separately controlled. If provider behavior changes, targeted actual role proof as appropriate.
- [ ] Confirm version/tag and release notes with owner; use final clean commit for both destinations. Stage GitHub branch/PR/release as separately authorized; no force or unexpected main/tag change. Verify remote exact SHA and notes before calling published.
- [ ] Agensi: existing free Build, Review, Deliver listing (`build-review-deliver`) was read-only verified live at version2.3 with no pending update and creator eligibility. Recheck at submission, use the existing listing update (not a duplicate), select a higher approved version, verify compatibility and package root. `SKILL.md` must be at the skill package root; keep all required text references/scripts at resolvable package-relative paths, no private files. Preserve the ten-skill repository layout where supported; if the existing listing uses a suite entrypoint/packaging adapter, reproduce that verified contract rather than inventing alternate listings or rewriting skill references. The archived local Build, Review, Deliver 2.0 package used a root `SKILL.md` (`name: agent-delivery-loop`), `LICENSE.txt`, `README.md`, `scripts/install.py`, and `skills/` module hierarchy. Preserve that verified package convention, include referenced v3 root docs, and resolve benchmark/source references to the final public GitHub commit if the package omits benchmark files. Local repository has no Agensi-specific manifest; final new version and marketplace acceptance remain unverified in source-only preparation. Regenerate the full text-file package only from the exact final sanitized commit, including all new reviewed runtime dependencies and docs. Verify deterministic file inventory/checksums, root router and package-relative references; use the same final GitHub source reference and changelog (up to2,000 characters), preserve existing free pricing/listing tools unless explicitly directed. Existing live version remains during review. Show preview/package to owner and submit only with approval, then verify review/listing state. No marketplace upload is implied by a local release draft.
- [ ] Maintain tested previous version and documented rollback instructions. Record actual release identity and the independent review status in the final changelog, not a promise made ahead of execution.
