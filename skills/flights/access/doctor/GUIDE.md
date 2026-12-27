---
name: access-doctor
description: Open when diagnosing installed pack health. Teaches status, doctor and session freshness.
---
# Diagnose access

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The operator MUST run `flights status --json` for installed identity and checks, or `flights doctor --json` for the same diagnostics. Neither command requires a trip or account.
2. The session MUST compare the loaded version and revision with the reported `version` and `revision` before sensitive work. If unknown or different, the session MUST stop sensitive work and ask the operator to restart the session.
3. The operator SHOULD follow each applicable check's `remedy`. Optional integrations reported unavailable do not invalidate the portable skill.

## What the results mean

| Result | Meaning and action |
|---|---|
| Exit 0, `ok: true` | The session MAY report the passing installation checks, not loaded-session or host qualification. |
| Exit 2, `ok: false` | A required installed check failed. The operator SHOULD inspect the affected path and follow its remedy. |
| Exit 2 without JSON | The installation receipt or command is invalid. The operator SHOULD inspect the error and repair the managed installation. |
| Exit 1 or 75 | An operation failed or a mutation is busy. The operator SHOULD inspect the error; no capability is established. |
| Optional capability unavailable | This revision does not provide the integration. The session MAY continue sanitized planning only. |

## Dropping down a level

The operator MAY run `flights version` to identify the manager's source and digest. The session MUST NOT infer that a discovered skill or a matching name establishes host isolation.
