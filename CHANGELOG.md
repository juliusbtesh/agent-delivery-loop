# Changelog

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
