---
name: access-setup
description: Open when reviewing an optional integration. Teaches setup availability and local confirmation.
---
# Review optional setup

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The operator MAY run `flights doctor --json` to see available integration checks without opening an account or starting a search.
2. The operator MAY explicitly run `flights setup host`, `flights setup browser` or `flights setup scheduler`. This revision reports those integrations unavailable; bootstrap does not enroll them.
3. When an integration is provided by a later revision, the operator MUST review its printed preview and confirm in the local macOS dialog before enrollment. The session MUST NOT supply the gesture.

## What the results mean

| Result | Meaning and action |
|---|---|
| `integration is not available in this revision` | No integration was enrolled. The session MAY continue sanitized planning only. |
| `Setup cancelled; nothing changed.` | The session MUST stop without retrying or claiming enrollment. |
| `Setup complete:` | The named integration's owner completed enrollment. The operator SHOULD run doctor to inspect its checks. |
| Exit 2 | Setup was unavailable, unsafe or refused. The operator SHOULD inspect the error; the session MUST NOT substitute an unrestricted capability. |
| Exit 1 or 75 | An operation failed or another mutation holds the lock. The operator SHOULD inspect the error before trying again. |

## Dropping down a level

The operator MAY inspect the manager's diagnostics. Skill discovery alone does not qualify a host or browser.
