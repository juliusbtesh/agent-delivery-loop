# Launcher and benchmark outcomes

The host verifies the handoff independently. A provider artifact alone cannot complete a launcher request. The launcher must acknowledge the same launch, task, round, candidate and outcome after its own checks.

| Case | Launcher | Bridge after request | Runner integration credit |
| --- | --- | --- | --- |
| Timely committed audit | Completed, committed | Verified acceptance with matching SHA | Only for the matching integration parent |
| Timeout followed by valid commit | Blocked | Unverified, no acceptance or SHA | No |
| Rejected evidence or missing or mismatched acknowledgement | Blocked or unconfirmed | Unverified, no acceptance or SHA | No |
| Owner approval pending | Completed, pending_visual | Technical acceptance only, no SHA | No |
| Authorized opt-out | Completed, no_commit | Technical acceptance only, no SHA | No |

Both deferred outcomes leave HEAD and the pinned task source unchanged. Checklist and booking start without a status. Implementation adds an open status and committed closure must change that same entry to done or accepted.

For fresh and legacy pins, remediation keeps the original source and entry, advances exactly one round and supplies corrections. Unprovable identity stops the launch.
