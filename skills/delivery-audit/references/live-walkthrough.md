# Live walkthrough

## Choose coverage before launching

Use the actual diff, dispatch and project acceptance rules. Record one choice and a short reason:

- **Skip:** No runtime interaction, rendered state or reachable user journey is affected, and the project does not require a walkthrough. Examples include internal documentation and isolated changes with no user-facing effect.
- **Focused:** Exercise the affected path through normal controls. Check entry state, input, transition and resulting state. Include back, cancel, retry or resume when affected. For a visual-only change, inspect the affected rendered state.
- **Full journey:** Trace the relevant primary journey end to end when shared navigation, input handling, persistence, or release criteria put adjacent scenes at risk. Pick the journey and input modes up front.

Use an authorized local or staging environment and safe test data. Record build/commit, environment, viewport and input method, starting state, reproduction steps, expected and observed behavior, and evidence where useful. Report severity and affected transitions. Route findings through the existing remediation handoff. After a fix, replay the failed path and relevant neighboring transitions, and add a deterministic regression check when practical.

Automated browser checks can drive the normal interface and count for the steps they actually exercise. Inspect rendered states and transitions when visual or input behavior matters.

## Stop and report

If the app, access, test data or a required device is unavailable, try one targeted recovery only when there is a concrete, authorized fix. If a prerequisite is known missing or access is denied, stop the walkthrough immediately. Finish independent checks and report the blocked step, verified coverage and smallest prerequisite to resume. Do not repeat the same attempt or restart the entire journey.

A reproduced product defect goes to remediation. A missing prerequisite for required coverage yields **Cannot verify** unless the project allows a waiver and the owner grants it. Optional missing coverage is a reported limitation. Resume the blocked step only when the prerequisite changes, and replay just the failed path and affected neighboring transitions after a product fix.
