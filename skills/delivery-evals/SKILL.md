---
name: delivery-evals
description: Design and run repeatable evaluations for model quality, product outcomes, game balance, or performance. Use when a task needs evidence against a baseline or rubric beyond deterministic correctness checks.
---

# Delivery Evals

Use this method on demand within the authorized task. Read the project workflow, dispatch, existing fixtures and results. Use ordinary regression tests for deterministic invariants. An eval measures quality or outcomes across representative cases. A usability or learning claim may need human observation.

## Define the comparison

- Name the decision, primary metric, hard constraints, relevant slices and comparison baseline. Agree thresholds and acceptable trade-offs before seeing candidate results. If no baseline exists, record a reference run and label conclusions accordingly.
- Version the case set and rubric. Include ordinary cases, important edge cases and known failures. For tuning, separate development cases from held-out cases with shared sources or near duplicates kept together. Keep private inputs and restricted fixtures in approved storage.
- Match measurement to the decision. Examples include transcription accuracy and correction effort, game economy simulation across policies and seeds, and player comprehension in an observed playtest. Label proxy measures. A simulation can expose a dominant strategy but cannot establish that players enjoy a game.

## Run and report

- Compare on the same cases and conditions. Record code, model and prompt revisions as applicable, runtime/configuration, seeds, commands, case counts, failures and skipped cases. For stochastic outputs, repeat where variance matters and report spread. For judged outputs, document the rubric and spot-check judge agreement with human examples when available.
- Report absolute results and deltas by relevant slice, with representative failures and verification limits. Keep failed or timed-out cases visible. Do not tune thresholds after the run to pass a gate. When a required measure is unavailable, report the missing evidence and route the decision to the owner.
- Keep the runnable harness, fixture metadata and results in their canonical project locations. Link evidence from the existing implementation handoff. Durable deterministic failures belong in regression tests. Preserve the project's acceptance gates.
