# Live walkthrough

## Choose coverage before launching

Use the actual diff, dispatch and project acceptance rules. Record one choice and a short reason:

- **Skip:** No runtime interaction, rendered state or reachable user journey is affected, and the project does not require a walkthrough. Examples include internal documentation and isolated changes with no user-facing effect.
- **Focused:** Exercise the affected path through normal controls. Check entry state, input, transition and resulting state. Include back, cancel, retry or resume when affected. For a visual-only change, inspect the affected rendered state.
- **Full journey:** Trace the relevant primary journey end to end when shared navigation, input handling, persistence, or release criteria put adjacent scenes at risk. Pick the journey and input modes up front.

Use an authorized local or staging environment and safe test data. Record build/commit, environment, viewport and input method, starting state, reproduction steps, expected and observed behavior, and evidence where useful. Report severity and affected transitions. Route findings through the existing remediation handoff. After a fix, replay the failed path and relevant neighboring transitions, and add a deterministic regression check when practical.

Automated browser checks can drive the normal interface and count for the steps they actually exercise. Inspect rendered states and transitions when visual or input behavior matters.


## Rendered evidence and owner review

For visible changes, capture the running build when useful or when the dispatch requires it. For responsive UI, show the changed state at representative viewport sizes for each applicable project breakpoint, including both sides of a breakpoint when its transition changed. Use the project's standard sizes when defined; otherwise choose representative narrow, medium and wide sizes for the supported surfaces. Label each capture with viewport dimensions and state. Include before and after when useful, and a short GIF, recording, or sequence of frames when motion or navigation matters. Use a GIF for brief, silent interactions and a recording when audio or precise timing matters. Link the captures from the handoff and present the relevant ones to the owner.

### Evidence placement

Use the project's recorded evidence directory. When none exists, put review captures beside the local handoffs under `.agent-delivery/dispatch/<task-slug>/evidence/round-<n>/` in the task worktree. For example, `checkout-payment-error-390x844.png` names the screen, state and viewport. Add a before/after suffix when capturing both. Keep a single index in the task handoff with relative links, the audited build or worktree state, and capture context. Identify the current round and label older evidence as superseded.

Keep raw captures, recordings, and tool output local and out of the task commit. Commit a curated artifact only when the project calls for durable evidence, using its documented location and a link from its delivery record. Use safe test data and check captures for sensitive content before sharing. Before removing a worktree, preserve any evidence still referenced by an active review or closeout record in the project's recorded location and verify the links.

Capture alone does not create an approval gate. When the project or dispatch explicitly requires pre-commit visual approval, show the audited captures and report the technical verdict before closure. Keep the task open and uncommitted until the owner approves that audited state. If required evidence is unavailable, follow the stop rule below. If relevant changes follow approval, refresh affected evidence and obtain approval for the new audited state.

## Stop and report

If the app, access, test data or a required device is unavailable, try one targeted recovery only when there is a concrete, authorized fix. If a prerequisite is known missing or access is denied, stop the walkthrough immediately. Finish independent checks and report the blocked step, verified coverage and smallest prerequisite to resume. Do not repeat the same attempt or restart the entire journey.

A reproduced product defect goes to remediation. A missing prerequisite for required coverage yields **Cannot verify** unless the project allows a waiver and the owner grants it. Optional missing coverage is a reported limitation. Resume the blocked step only when the prerequisite changes, and replay just the failed path and affected neighboring transitions after a product fix.
