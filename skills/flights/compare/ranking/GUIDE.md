---
name: compare-ranking
description: Open when a traveler wants ranked alternatives, a result page, an itinerary detail or an explicit choice. Teaches scoped snapshots, two price clocks and inspection by stable ID.
---
# Compare flights in chat

A session working this leaf MUST also follow the [comparison domain rules](../GUIDE.md).

## Steps

1. For an existing comparison the session MUST use `results` below rather than start another search. For a new comparison it MUST bind the active run, revision, party, market, constraints, date windows and seller evidence. The session MUST NOT substitute hand-entered scores or an agency estimate. Each new observation or changed trip requires a new comparison and request ID.
2. The session MUST call `rank` using the [typed envelope](../GUIDE.md#shared-mechanics) with `payload: {intent, searches}`. `intent` is the raw [request and optional policy](../../plan/intent/GUIDE.md), not a claimed resolved state. Each of 1–64 `searches` contains exactly:
   - `inventory`: the original [inventory input](../../search/inventory/GUIDE.md) for the same market, airports and full party; the engine supplies the current clock. Search scopes MUST NOT overlap. The session MUST keep each seller alternative and conditional return. If results are missing it MUST carry the gaps forward.
   - `regions`: observed hub code to `europe`, `north_america` or `other`. Missing geography confers no preference.
   - `evidence`: an object keyed by the exact inventory `sale_id`. Each value MAY contain `seats` (list of [seating inputs](../seats/GUIDE.md), one per ticket, omitting `intent`) and `connections` (`flights` and `connections` fields from [dated transfer evidence](../../search/connections/GUIDE.md)). The engine binds the actual dates and recomputes each decision. The session MUST match flight IDs, seller ticket IDs, fare brand, revisions and travel-date ages. A session MUST refresh the affected facts, not reuse favorable evidence from another offer.
3. The session MUST show the snapshot ID and revision, coverage statement and counts, freshness, unresolved reasons, seating risks and distinct comfort, lowest-total and fastest picks. For each pick it MUST show dates, flight numbers, stop counts, cabin tier, terminal and transfer burden, duration, party total and currency, seller, age, destination nights and relevant product/fee differences. The session MUST use `results` to obtain missing detail. It MUST explain why a tradeoff matters without an opaque score. It MUST state when no verified result remains and identify the closest resolvable gaps.
4. The session MUST distinguish `current` from `as_observed`. Current evidence lasts at most 15 minutes; comparison lasts up to 24 hours, subject to earlier deadlines and invalidations. Neither holds inventory. The session MUST NOT describe a winner as cheapest over incomplete or unrefreshed work. For `current_quotes_only` it MUST explicitly limit the claim to refreshed rows. The session SHOULD prioritize refreshing non-dominated alternatives within the approved public-read budget. It MUST report outstanding work and obtain a decision before exceeding that budget.
5. For the next page or one question the session MUST call `results` with the **same** run and revision, a new request ID, and only the matching payload form:

| Situation | Payload |
|---|---|
| First or subsequent page | `{"snapshot_id":"…","limit":10}` plus the exact `cursor` from `next_cursor` when present |
| One offer's fare, transfer, seating or route | `{"snapshot_id":"…","offer_id":"…","section":"fare"}`; other sections are `transfer`, `seats`, `route` |
| One operating segment | Add `segment_id` from that offer to the applicable detail request |

A session MUST stop paging at null `next_cursor`. The full traversal includes rejected, expired, conditional, provisional and suppressed alternatives. A session MUST open [fare reconciliation](../../search/fares/GUIDE.md) only when the fare itself is in question. A fare-only follow-up MUST NOT rebuild schedules, open unrelated instructions or reread seat maps. The session MUST preserve displayed seller steps and identify unresolved evidence; a missing exact path is not a usable quote.

6. Only after the traveler identifies a particular sale, the session MAY call `choose` with `snapshot_id`, `offer_id` and positive `offer_revision`. This reproduces the airline path and requests a fresh check, **not** permission to sign in, prepare a cart or transact. The session MUST use the actual seller, party, flights, brand and ordered ticket boundaries in the returned recipe. It MUST NOT use a row number, select a substitute or claim an unheld quote is still available. For separate tickets it MUST warn that there is no atomic purchase and each ticket may reprice independently.

## What the results mean

- Exit 0: local research only. The session MUST retain the supplied-evidence label. In each horizon only eligible known-cost rows compete. Verified seating can hold a fallback, suppress a strictly worse stop vector within its date and class, or dominate on product, seating, transfer burden, duration and total. A locked layout cannot suppress verified fit. Incomparable stop vectors remain. A session MUST distinguish provisional fallback from a released alternative and MUST NOT combine first and business into one class.
- `conditional` or `lead`: the session MUST list the material gaps without presenting a bookable recommendation. `rejected` or `expired` cannot win. The session MUST preserve the reasons and quote times. Positive savings compare the offset-zero baseline for matching class, fit, party, currency and restrictions. Null means no anchor baseline. The session MUST compare native currencies separately.
- Exit 2: the session MUST stop on mismatched evidence, an invalid or expired handle, a changed revision, an oversized response or an invalid selection. It MUST request a fresh comparison rather than transplant a cursor, or a narrower page rather than discard alternatives. Exit 1 or 75 requires local diagnostics or completion of concurrent work. Neither is an airline result.

## Dropping down a level

The session MAY recover the affected ticket line, route or dated segment by its IDs only. A session MUST recheck against the actual airline before a current fare claim, MUST NOT open a generic browser or embedded account link, and MUST leave all purchases to the traveler.
