# Opt-in host-delivered skill evidence: host-pinned-v1

The existing Codex workflow scorer intentionally rejects unverified compound
shell/brace reads. Two actual retained Astra benchmark attempts observed the
entire pinned instruction text in compound command output but received no
skill-read credit. Do not regrade the existing results or weaken the legacy
parser by trying to infer arbitrary shell expansions, mixed output, echoed
content or missing cwd. User-facing behavior is more important than forcing
another agent-specific read-command syntax.

For the explicit v10 responsive-checklist policy fixture, **host-pinned-v1**
delivers the exact bounded approved skill files in the actual provider
prompt argv. It is opt-in and currently only for the Codex coordinator and
both Codex host-bridge roles, with matching scenario/rubric protocol
declarations. Legacy fixtures/rubrics remain unchanged.

* Host checks copied skill bytes against the canonical regular pinned files,
  and supplies coordinator delivery-loop/backlog/promote once, and the
  relevant implementation/audit skill once per delegated role. No arbitrary
  companion files or conversation exports. Max 64 KiB per skill and 120,000
  bytes actual prompt total; fails closed if unsupported/exceeded.
* Host writes the actual prompt and records per-skill SHA256/length, full
  prompt digest/length, exact role and run/launch/slug/candidate binding.
  Immediately before Popen it checks actual argv contains the exact prompt
  once and as the final Codex argument. After execution, a passed exit,
  observed completed provider turn and sole linked root session are
  required; missing, failed, nested or foreign evidence is not credited.
* Instruction delivery evidence is **not** proof the model paid attention or
  obeyed a skill. No fake invocation trace is inserted. The old read trace
  and skill coverage remain observed reads only; host-delivery receipts are
  separate. Required behavior still needs actual dispatched independent
  implementation/audit, protected-file/branch correctness, matching
  candidate/commit/host acknowledgements, exact local merged/promotion tree,
  independent real browser scorer, dispatch plan and all product gates. This
  is the explicitly declared v10 rubric's evidence basis, not a relaxation
  of security, policy/receipt gates or release approval.
* A correctly delivered prompt alone cannot pass a product workflow.
  Unknown evidence fails closed. Opt-in does not grant extra role launch,
  repo, external or promotion permission. Actual provider consumption,
  context preservation/latency and product behavior need measured trials.

Shared paired fixture needs a new scenario with
`"skill_evidence_protocol":"host-pinned-v1"`, and a rubric with the same key
and version `10.0.0`, existing checklist gates unchanged. Fixture includes
committed policy and exact equivalent matrix template in both arms. Shared
write surface is explicitly app.js/index.html/optional styles.css, README,
EVALUATION and BACKLOG; no scope or scorer edits.

A future paired runner must use the same instrumentation adapter and fixture
bytes for both arms, exact declared model/roles, one authorized trial pair,
and no automatic retry. Legacy raw benchmark results stay immutable.
