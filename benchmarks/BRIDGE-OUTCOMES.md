# Launcher and benchmark outcomes

The host verifies the handoff independently. A provider answer alone cannot complete a role. The client acknowledges each completed reply after reading it, and the host counts the handoff only then.

| Case | Bridge after request | Runner integration credit |
| --- | --- | --- |
| Committed accepted review | Verified acceptance with matching SHA | Only for the matching integration parent |
| Timeout, even after a valid commit | Blocked, no acceptance or SHA | No |
| Missing or mismatched acknowledgement | Unconfirmed, no acceptance or SHA | No |
| Owner approval pending | Technical acceptance only, no SHA | No |
| Authorized no-commit | Technical acceptance only, no SHA | No |

Two differences from a user's run: the bridge does not ask an unreadable reviewer again, and it runs only the `ADL_CHECKS.json` the fixture was seeded with, because the host executes those commands. A remediation advances exactly one round.
