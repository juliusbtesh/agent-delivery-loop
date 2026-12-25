# Typed nonterminal audit check requests — host-only staged policy

This candidate adds provider-neutral check request lifecycle policy and one
narrow trusted-host fresh-audit staging operation. It does not execute
commands, authorize roles, apply edits, change a protected ADL round receipt,
accept a task, claim independent audit authority or promote. Existing
ordinary phase transitions and native provider guards remain unchanged.

## Host inputs and immutable binding

The trusted host establishes an actual staged linked-worktree snapshot in
`before_audit` with opted-in pinned quality policy and spec. The host verifies
its preceding implementation/other prior receipt independently and supplies
its exact immutable store reference. The lifecycle binds the prior bytes,
not the truth or authority of that upstream receipt.

The owner approves a registry of exact acceptance case digests and fixed
trusted executor IDs and source/build digests. Each check must be a literal
ID in the pinned acceptance matrix, with exactly the pinned case digest.
Registry is sealed in the authenticated host store; there are **no**
commands, paths, arbitrary execution parameters or product access in a model
request. An approved registry may cover only the checks with a trustworthy
registered observer; unknown cases remain HOLD, not a fallback execution
path.

`capture(adapter, registry, prior_ref)` re-observes the current audit source:
task and branch, round, role, exact launch, generation, candidate, semantic
manifest, HEAD, all refs, policy/spec/dispatch, prior receipt and registry.
It uses the existing protected snapshot broker before additional fixed
full-ref inventory reads and checks observations for equality. The staged
reader currently supports branch refs only; any additional namespace is
conservatively rejected rather than ignored. This is a trusted single-writer
host fixture, not hostile concurrent-worker containment.

The provider-neutral request schema has exactly:

```json
{
  "protocol": "adl-check-request-v1",
  "kind": "request_checks",
  "binding_sha256": "<exact host binding digest>",
  "launch": "<current audit launch>",
  "candidate": "<current candidate digest>",
  "requested_checks": ["scope", "boundary"]
}
```

IDs must be approved, unique and nonempty. The host parses and compares
semantic values (key order and request list order do not drive changes);
unknown, duplicate, extra, stale or malformed fields HOLD. For the existing
inference proposal-plan-only path, `prebind_inference(context,binding)`
seals the exact host linkage before the turn, and
`from_inference_plan(context,seal,binding,prebound)` validates the existing
sealed proposal and that linkage before converting a nonterminal request.
Blocking findings cannot be discarded into a request. This adapter does
not claim the older model prompt itself contained the stronger typed binding;
the host owns the immutable prebind and its timing. No provider call occurs
in this policy.

## Host observation and one-use delivery

The trusted coordinator fixes its owner-private journal outside the worker
and evidence store and uses the existing descriptor-relative read boundary
and actual single-writer file lock. Generation key binds task/worktree/branch,
round and protected generation; candidate or launch changes cannot create a
second fulfillment in that same generation. Exclusive immutable records
reserve requests, launch identities, observed checks, holds, fulfillment
and continuation. Partially written or interrupted transitions do not
automatically reclaim/retry.

For an independently host-authenticated machine result on the exact
reviewed source, the host creates an immutable typed observation with
`observation_value(binding,id,artifact_ref,observed_pass,execution_id)`,
seals it in the host store, and calls
`journal.register_observed(adapter,binding,id,observation_ref)`. It binds
the stable review source, prior receipt, approved registry/executor, result
artifact and actual execution identity. A negative machine observation is
valid evidence as well as a positive one. This construction does **not**
perform or authenticate a check: a trusted host must actually observe the
registered execution and establish custody before registration. Immutable
storage alone is not evidence that arbitrary bytes came from a real machine
check; a same-UID hostile process or malicious trusted host is outside the
fixture authority boundary. An unregistered object in the store is never
eligible. Once a request exists, registration is limited to its exact bound
case IDs/current source; after fulfillment none can be added.

`journal.resolve(adapter,binding,raw_request)` either:

- returns `registered_execution_required_hold`, with exact missing IDs and
  registered executor identity/digest; nothing is run. The coordinator may
  independently perform only the approved trusted execution and register its
  result, then explicitly call `resolve(...,pending=hold_ref)` on the
  identical request/current binding. A repeated missing check holds; no
  automatic retry. An interrupted reservation cannot resume implicitly.
- returns `delivered_continuation_required`, a sealed reference delivery
  receipt with exact requested IDs, observations/artifacts and outcomes.
  The receipt explicitly states no checks were executed by delivery, no
  audit credit, no authority and no closure. A second delivery in that
  generation, even for different IDs, is blocked.

`journal.continue_audit(adapter,binding,delivery_ref)` consumes the exact
unused delivery only, revalidates all observations and current source, and
allocates a fresh random host launch ID (no caller-supplied stale alias).
It durably reserves the continuation before using the narrow private staged
adapter operation, rechecks immutable source/refs/generation and binds the
fresh context's prior receipt to the delivery. It returns that fresh binding
and reference inventory. **A genuinely independent audit continuation is
required**, not established here; no provider session is started or marked
accepted. Ordinary terminal audit consumer remains responsible for validating
its independent evidence and decision. A future combined caller must append
this distinct delivery linkage to its existing evidence, not silently
replace previously bound host facts.

## Focused proof

```
python3 -B -m unittest discover -s benchmarks/tests -p test_check_request.py -v
```

Actual disposable linked-Git snapshots contain invented non-CSV queue JSON.
A fixed host test function (its actual source hash is the approved executor
digest) observes positive capacity boundary and negative queue-over-capacity
facts. Tests exercise reference delivery, distinct fresh launch, exact
pending execution hold/completion, replay, unknown ID/command/path,
duplicate JSON, foreign candidate/launch/registry/prior, changed source and
full refs, unregistered/forged/incomplete evidence, interrupted reservation,
inference prebind swapping and blocking-finding preservation. No model, live
project, arbitrary registered execution, actual provider independence,
release or audit credit is demonstrated.
