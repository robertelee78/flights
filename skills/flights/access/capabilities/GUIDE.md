---
name: access-capabilities
description: Open when a traveler wants proof of support or site shutoff. Teaches observations, invalidation and local revocation.
---
# Capability report

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The operator MAY run `flights capabilities status --json` on a managed installation. The session MUST distinguish the local fixture from live airline operations and independently check `enabled`, scope, observation date and per-action `supported` before making a claim.
2. The operator MAY use `flights capabilities disable` to stop the controlled site. The broker MUST reject work issued under an earlier switch generation. Only the operator MAY re-enable with `flights capabilities enable` and a native confirmation; a new activation is still required.
3. The session MUST report changed layouts, blocked flows and unverified operations separately. A session MUST NOT treat a previous observation, release note or successful search as authorization to perform any checkout action.
4. For a public site the operator MUST add `--site SITE` to the same status, disable or enable command, using a slug from `public_sites`. The session MUST distinguish an observed `read` (possibly an undated lead or reference only) from the separate unqualified claims in `live`. The session MAY use [public research](../../search/public/GUIDE.md) for a new attended check.

5. For schedule-only capability status the operator MUST add `--kind departures`, `--kind arrivals`, `--kind carriers` or `--kind schedule` to the matching site query. The site switch covers every kind. The session MUST NOT treat an airport list as evidence that a carrier or a dated flight is bookable.

## What the results mean

| Status | Meaning and next action |
|---|---|
| 0, observed | The session MAY report the dated demonstration for that exact scope when enabled. |
| 0, unverified or unsupported | The session MUST describe missing evidence and offer manual continuation. |
| 0, blocked or regressed | The session MUST withdraw the affected claim and request a new controlled check. |
| 0, disabled | The operator MAY review historical observations; the session MUST NOT act on them. |
| 1 or 2 | The operator SHOULD inspect installation and runtime health before retrying. |
| 75 | The operator SHOULD finish the competing operation first. |

## Dropping down a level

The operator MAY use [diagnostics](../doctor/GUIDE.md) to check installation ownership. A session MUST NOT change evidence files, bypass a local decision or present a controlled exercise as live airline support.
