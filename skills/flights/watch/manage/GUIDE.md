---
name: watch-manage
description: Open when checking, pausing, resuming or deleting a local watch. Teaches status, coverage gaps and safe recovery.
---
# Manage a local watch

A session working this leaf MUST also follow the [watch domain rules](../GUIDE.md).

## Steps

1. Use the exact watch identifier, not an itinerary rank. The session MUST submit `watch` with payload `{"action":"status","watch_id":"…"}` or replace `status` with `pause`, `resume`, `recheck` or `delete`. `stop` requires `{"target_kind":"watch","target_id":"…"}` and pauses that watch only. Only the operator MAY approve mutations. No request can assert approval, grant login or select an arbitrary source.
2. The session MUST report last success per source, next opportunity, open and last recovered gaps, event count and delivery failures. `recent_events` contains the latest 20 transitions with private detail, observation time and delivery state; the notification itself remains generic. A missing or locked check is not a successful observation. A manual `recheck` coalesces requests but cannot bypass a site restriction, expiry, pause, lock or disabled source. Re-enrollment after uninstall requires a fresh confirmation; earlier grants are not transferable.
3. The enrolled per-user scheduler invokes `flights tick` without a model or interactive profile. The session MUST NOT use that command to approve a watch or permission. Updates and uninstall exclude an active tick. Deletion revokes pending alerts and removes the watch's managed evidence. Uninstall unloads the owned clock first and retains local data. The traveler MAY delete a watch separately.

4. To manage the public timetable switch in this channel use `watch` with payload `{"action":"background","site":"flyteam","kind":"schedule","enabled":false}`. Enabling requires a separate private gesture, known permission for that operation and a current background qualification. A prior public read is insufficient. The session MUST NOT claim a currently qualified background source until that exact combination exists. Site disable, adapter drift and failed qualification invalidate prior consent. Newly eligible sources require fresh watch enrollment.

## What the results mean

- `active`, `paused`, `departed`, `expired` describe the watch lifecycle. They do not certify an airline feed. Only `public` sources may run when currently qualified; `attended` or `unavailable` means no automatic checks.
- `deleted` stops work for that identifier. Recheck cannot restore it. Historical exports and external backups are not erased.
- `blocked` or exit 75: the session MUST stop and identify the missing setup, stale watch or competing operation. It MUST NOT force a second read. One missed interval or many produce at most one catch-up per source when the Mac is available again.
- Notifications carry no private details. Delivery can fail; a retry reuses its event identifier. The session MUST NOT guarantee exactly-once delivery across an operating system crash.

## Dropping down a level

The operator MAY check [installation health](../../access/doctor/GUIDE.md) and [site controls](../../access/capabilities/GUIDE.md). A disabled site invalidates its prior generation. The session MUST report the gap, not reuse an attended browser session or assume an account change.
