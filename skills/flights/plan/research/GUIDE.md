---
name: plan-research
description: Open when comparing or resuming supplied flight research. Teaches a recoverable local ledger, gaps and selection without airline access.
---
# Compare supplied observations

A session working this leaf MUST also follow the [plan domain rules](../GUIDE.md).

## Steps

1. A session MUST use the [shared request format](../GUIDE.md#shared-mechanics) and the actual sanitized party and itinerary. For `plan`, the payload shape is illustrated below. Each task describes one observation to collect. A session MUST use distinct opaque party labels, the actual market and ISO local travel dates, and MUST NOT attach an account or live authority to a task.

```json
{"request":{"origin":"BOS","destination":"AMS"},"policy_revision":"p1","tasks":[{"source":"manual","market":"US","date_pair":["2028-06-01"],"journey_shape":"oneway","party":["p1"],"cabin":"business","query_variant":"nonstop"}]}
```

2. For `next`, a session MAY pass `{"limit":1,"lease_seconds":120}`. The session MUST use the returned task ID and lease ID together. After interruption it MUST allow an abandoned lease to expire and use a fresh request ID to collect remaining work.
3. For `observe`, the session MUST supply `task_id`, `lease_id`, positive `observation_revision` and an `observation` object containing `outcome` and any `offers`. Each supplied offer needs a short `offer_key`, `seller`, three-letter `currency` and nonnegative whole-party `total_minor` in minor units. The session MUST mark missing or inconclusive evidence as `partial`, `blocked` or `failed` instead of reporting `ok`. These are local observations, not verified airline inventory.
4. For `compare`, a session SHOULD begin with `{"limit":10}`. It MUST report coverage, unresolved, conditional and suppressed counts alongside visible dated rows. It MAY request another page with the same `snapshot_id` and returned `cursor` from `next_cursor`. The session MUST NOT compare different currencies as equal amounts or recommend an expired price.
5. For `select`, a session MUST use the current `snapshot_id`, `offer_id` and `offer_revision`. Selection records a preference for this run only. A session MUST NOT treat it as authority to access accounts, hold seats or purchase. The operator MAY request `cancel` with an empty payload to end the run.

## What the results mean

| Result | Meaning | Required action |
|---|---|---|
| 0, ok | A local operation completed | The session MUST inspect coverage and freshness before interpreting results. |
| 1, failed | Local storage or I/O failed | The operator SHOULD run diagnostics and preserve the existing state. |
| 2, blocked | Invalid input, expired state or unsupported operation | The session MUST report the reason and obtain a new valid scope or lease; it MUST NOT manufacture evidence. |
| 75 | Another writer holds the store | The session SHOULD allow that operation to finish before resuming. |

## Dropping down a level

The session MAY request only the affected observation again or use [diagnostics](../../access/doctor/GUIDE.md). It MUST NOT edit storage directly, assign a new identity to conceal a conflict or infer that an incomplete search found no flights.
