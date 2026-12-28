---
name: access-setup
description: Open when reviewing an optional integration. Teaches setup availability and local confirmation.
---
# Review optional setup

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The operator MAY run `flights doctor --json` to see available integration checks without opening an account or starting a search.
2. The operator MAY explicitly run `flights setup host`, [set up Safari](../signin/GUIDE.md) or [enroll the controlled browser](../browser/GUIDE.md). Bootstrap does not enroll integrations. The operator MAY explicitly install the per-user clock with `flights setup scheduler`. This does not enroll any [watch](../../watch/enroll/GUIDE.md) or authorize website reads.
3. The operator MUST review the preview and confirm in the local macOS dialog before enrollment. The session MUST NOT supply the gesture.
4. After verified host setup the operator MAY launch `flights session` for bounded guide and local research tools. A session MUST stop on a changed host or tool set and request requalification rather than falling back to a general shell.
5. The operator MAY use `flights session --qualify` for a model-free tool check or `flights session --model provider/model` with a selected provider in an interactive session. The interactive profile is ephemeral: provider sign-in and model preferences do not carry over. The operator MUST handle any provider login in the host's own interface. The session MUST NOT collect credentials. Local research records remain in the protected store.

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
