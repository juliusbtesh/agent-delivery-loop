---
name: delivery-docs
description: Create or update repository documentation from verified behavior or an explicitly labeled design. Use for focused documentation requests or when an authorized delivery task affects setup, interfaces, operation or user instructions.
---

# Delivery Docs

This is an on-demand method, usable directly or within an authorized task. It does not monitor a repository, authorize implementation, or change task acceptance. The delivery workflow identifies when documentation needs attention; this skill performs that work.

## Find the canonical source

Read repository instructions, `AGENT_WORKFLOW.md` when present, the task scope, and existing documentation for the affected behavior. Follow the project's documentation locations and ownership. Reuse its README, module docs, runbooks, API documentation or decision records; do not create parallel explanations or a second task tracker. If no convention exists, choose the smallest useful location consistent with nearby files and record the choice in the workflow during setup. Ask only about a material unresolved conflict.

Identify the reader and what they need to accomplish. Trace claims to source, configuration, reproducible checks or approved requirements. Distinguish implemented behavior, proposed design and unverified assumptions. Do not turn an unrun command into a working setup instruction or a successful test into proof of production behavior.

## Write only what the change needs

- Update affected entry points and links so a reader can find the canonical explanation. Keep task-specific logs and verdicts in delivery evidence, linking to durable documentation rather than repeating it.
- Cover the relevant responsibility: onboarding and prerequisites; module ownership and public interfaces; input/output examples; configuration and errors; operational recovery; or user steps. Include only what helps this reader perform the task.
- Record a consequential architecture decision in the project's decision-record format when the task calls for one. Preserve the rationale and supersession history; do not silently rewrite an old decision as if it had always been true.
- Keep secrets, private data and machine-specific configuration out of examples. Do not publish or upload documentation without authorization.
- Use `delivery-diagrams` if a changed flow or dependency is clearer visually or an existing diagram needs updating. Link to its canonical source instead of duplicating it.

## Verify and hand off

Check affected links, paths, identifiers and examples against the final tree. Run the project's relevant documentation checks when available. Execute examples only when their effects are understood and authorized; otherwise label what is unverified and why. Report changed documents, evidence checked and remaining limits. Within a delivery task, include this in the existing implementation summary; do not create another handoff or mark the task accepted. For a direct request, return the documentation changes and verification without invoking the full delivery loop.
