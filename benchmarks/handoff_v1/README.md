# ADL handoff v1 • offline candidate

One optional JSON object describes one invented implementation summary or audit. Keep the 3.0.1 Markdown dispatch, summary, audit and history unchanged. This module takes bytes in memory. It never opens a named record, inspects a repository, issues a command or grants permission.

## Read a record

Using Python 3.10 from this folder, with the supplied [invented example](example.json) only:

```python
from pathlib import Path
from handoff import parse_handoff

item = parse_handoff(Path("example.json").read_bytes())
assert item.supplied.content_verdict == "accepted"
assert item.independently_verified_acceptance is None
assert item.supplied.local_closure == "no-commit"
assert item.supplied.integration is None
assert (item.supplied.review_attempt, item.dispatch_round) == (2, 1)
```

The caller chooses the bytes. Both digests in the example are placeholders. The [JSON Schema](handoff-v1.schema.json) describes object shape. The [stdlib parser](handoff.py) additionally requires UTF-8 bytes up to 65,536 bytes, unique JSON keys and integer counter tokens. Even `1.0` is refused. Invalid input raises `InvalidHandoff`. Stop on that error. Never retry an invalid v1 record through the legacy reader.

## Meaning of the fields

- Require `schema` equal to `adl.handoff/1`, a task slug, role `implement` or `audit`, a positive dispatch round, the candidate identifier and SHA-256 of the exact associated Markdown bytes. Use the supplied ADL candidate digest, not a Git commit in its place. An optional launch ID distinguishes sessions. The parser checks syntax only.
- An implementation can describe its candidate but cannot supply review outcomes. An audit can omit any unknown fact. Omission maps to Python `None` and displays as unknown. Explicit nulls and invented enum labels are invalid in v1. Review attempt is a separate nonnegative counter. Neither counter supplies the other.
- Verdict, local closure and integration are independent claims. A reported commit requires a full 40- or 64-digit lowercase hexadecimal ID in `audited_commit`. A reported merge requires its own `integration_commit`. Each ID is forbidden without its matching state. A claim about one stage never fills another. The parser does not reconcile a contradictory history.
- A reviewer must independently check the original evidence, exact task, round, candidate and handoff bytes before attributing any acceptance. The parser cannot establish those facts. It rejects verification and authorization fields in v1. Even a named commit is just a supplied ID. No record authorizes execution, closure or integration.

## Compatibility

Use `project_legacy_301(raw)` explicitly for an invented, unversioned 3.0.1 launcher result with `slug`, `role` and `status` (completed or blocked). It retains status separately, projects candidate, verdict, closure and audited commit where present, maps `no_commit` to `no-commit`, and accepts a null legacy commit as absent. For example, an accepted verdict can coexist with a blocked closure. Only this subset is projected. Other metadata, paths, exit codes and claims of verification get no credit. Round, attempt, integration, launch ID and handoff hash stay unknown in this projection.

This is a bounded, lossy view. It does not convert Markdown, bridge acknowledgements or arbitrary historical files. Missing v1 identity cannot be synthesized from a successful process exit. Existing readers keep their original inputs. No writer, dashboard connection or verifier is installed.
