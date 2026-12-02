---
name: delivery-diagrams
description: Create or update repository architecture diagrams, process flowcharts and user flows. Use for focused diagram requests or when an authorized task changes a flow or dependency that needs a visual explanation.
---

# Delivery Diagrams

This is an on-demand method, usable directly or within an authorized task. It does not watch for changes, authorize implementation or add an acceptance stage. The delivery workflow identifies affected diagrams; this skill creates or updates them.

## Choose the view and source

Read repository instructions, `AGENT_WORKFLOW.md` when present, task scope and relevant existing diagrams and documentation. Follow established locations, formats and ownership. Update a canonical diagram rather than creating a competing view of the same thing. If none exists, place it with the relevant feature/module documentation or in the project's diagram location and link it from that documentation. Do not impose a new folder hierarchy on an established project.

Choose the view that answers the reader's question:

- Architecture/dependency diagram: responsibilities, system boundaries, dependency direction and external systems.
- Process/data flowchart: inputs, transformations, decisions, outputs and relevant failure/recovery paths.
- User flow: user goals, actions, screens or states, choices, cancellation and recovery. Keep implementation details out unless they affect a user decision.

Use editable, version-controlled source. Prefer Mermaid for a simple diagram when the project's renderer supports it; preserve an established alternative when appropriate. Avoid a new tool dependency just to draw a small flow. A rendered export supplements the source, not replaces it. Use separate linked views when one diagram becomes unreadable.

## Create or update

Trace nodes and edges to actual code, interfaces and observed behavior, or to approved design requirements. Label proposed designs and unverified paths explicitly. Name arrows where direction alone is ambiguous: a dependency is different from data transfer or execution order. Include only branches and detail needed to explain the scope; do not invent screens, services or error handling to complete the picture.

Keep stable terminology aligned with code and docs. When a task changes a depicted boundary, decision or path, update the affected view and its links in that task. Do not generate diagrams for every minor change. Use `delivery-docs` when accompanying prose needs substantive work; avoid recursive routing for a simple caption or link.

## Verify and hand off

Render or preview with the project's supported tooling when available; inspect readability, labels, arrow direction and relevant branches. Do not install renderers or send private diagram source to an external service without authorization. If rendering is unavailable, check the source and trace its semantics, explicitly reporting that visual rendering is unverified. Check links and ensure exports match editable source when exports are maintained.

Report affected source/export paths, evidence used, checks and limitations. Within a delivery task, use the existing implementation summary and acceptance gates. For a direct request, return the diagram and verification without starting the delivery loop.
