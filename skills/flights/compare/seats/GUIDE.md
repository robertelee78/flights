---
name: compare-seats
description: Open when a traveler asks whether the entire party can sit together, how seat fees apply or whether a locked map means no seats. Teaches seller-specific proposals and their limits.
---
# Check the whole party

A session working this leaf MUST also follow the [comparison domain rules](../GUIDE.md).

## Steps

1. The session MUST identify one seller ticket and the current travel-date ages, approved patterns, mandatory adult–child relationships, operating legs and fare products. It MUST resolve missing trip choices using [trip intent](../../plan/intent/GUIDE.md) and unresolved aircraft evidence using [layout](../../search/layout/GUIDE.md) only when needed. An operator's map does not prove partner entitlement. Saleable fares do not prove seat availability.
2. The session MUST send `seats` under the [typed contract](../GUIDE.md#shared-mechanics) with exactly `intent` (request and optional policy), `layout` (the original layout input, including epoch-second `now`, **not** a result), `directions` (canonical segment ID to `outbound` or `return`), `rules` and `rights` (each keyed by canonical segment). The session MUST include every leg on this ticket. A session MUST use opaque traveler and ticket references, never a personal name, birth date or locator from an account.
3. Each `rules` entry MUST contain `operator` (two-character operating carrier), `flight_revision`, `equipment_revision`, `configuration`, `date` (local departure day), `ages` (all traveler references to completed years on that leg), `locator`, `observed_at` and `valid_until` (UTC epoch seconds), and `complete` (boolean). The session MUST set `complete` only after checking all applicable carrier restrictions and including them in the layout graph. Missing or expired checks cannot be waived by a preferred pattern.
4. The session MUST bind the graph to the actual cabin sold. The session MUST use these restriction kinds and units: `minimum_age`, `suite_minimum_age`, `exit_minimum_age` in `years`; `suite_allowed`, `exit_allowed` in `boolean`; `oxygen_capacity` in `persons` for the scoped group; `accompanying_adult` in `relationship` with value `adjacent`, `within_reach` or `same_row`. Unknown rules are not permission.
5. The session MUST require positive companion eligibility and a confirmed absence of separating partitions for each adult–child pair. `adjacent` additionally requires consecutive positions in one block and an explicit adjacency edge. `within_reach` requires explicit adjacency; a different block also requires documented aisle separation. `same_row` requires actual row equality and must not contradict alignment. Consecutive-row pairs require explicit alignment of corresponding seats. The session MUST NOT manufacture any edge from seat letters. Seating preferences never relax the minimum relationship.
6. Each `rights` entry MUST be a list of at most 1,200 observations. An observation contains `id`, `kind`, `segment`, `value`, `unit`, `source_kind`, `locator`, `observed_at`, `scope`, `confidence` and optionally `valid_until` and `reason`. Confidence is `confirmed`, `inferred`, `unknown` or `conflicting`. Timestamps are UTC seconds. The session MUST recheck by the earlier of the provider deadline and 15 minutes. It MUST preserve older evidence as history, not revive it after a newer map expires.

Scope contains `ticket`, `segments` (one canonical ID), `party`, `market`, `access`, `travel_date`, `seller`, `product`, `flight_revision`, `equipment_revision`, `configuration` and `map_revision`. The session MUST change the map revision after any selectable-seat change. These are separate from configuration and equipment revisions.

| Kind / unit | Evidence |
|---|---|
| `seat_map` / `seat_availability` | `seller` or `operator`; `value` has `selection` (`available` or `locked`) and `seats` mapping each seat to `available`, `occupied`, `blocked` or `unknown`. A physical operator map may use null ticket, seller, product and market, empty party and `public` access. |
| `seat_rights` / `seat_entitlement` | `seller` only; `value` has native `currency` and `seats` mapping each seat ID to `status`, `fee_id` and `amount_minor`. A seller's exact map can establish both availability and entitlement. |

The session MUST use `included` with zero and null fee ID, `paid` with a seller fee ID and whole-line minor units or null, `locked` with explicit zero, a known fee or unknown amount, and `occupied`, `blocked` or `unknown` with both fee fields null. The session MUST assign the same fee ID to both seats only when the seller charges one joint line. For separately charged seats the session MUST use separate line IDs. Omitted seats are unknown, not sold out.

7. The session MUST present the first proposal and a feasible alternate per leg when available, including pattern, seat IDs by traveler, drawbacks, map source/revision/time, seat states and pricing lines. The session MUST distinguish price from selectability and report the absence of an alternate. It MUST recheck on a different ticket, passenger set, date, equipment, fare product, rule or map. The session MUST NOT add a fee already included in a [reconciled fare](../../search/fares/GUIDE.md).

## What the results mean

| Result | Required action |
|---|---|
| Exit 0, `fit-verified` | The session MAY describe the exact priced, selectable arrangement against supplied facts. It MUST NOT say seats are held, assigned or guaranteed. |
| Exit 0, `layout-capable` | The session MUST identify the locked selections and risk. It MUST NOT use this option to suppress verified fit. |
| Exit 0, `needs-acceptance` | A feasible pattern falls outside the current choices. The session MUST ask before substituting it; a new trip rule cannot waive a restriction. |
| Exit 0, `conditional` or `needs_input` | The session MUST name unresolved evidence or missing preferences and withhold a recommendation. Unknown required fees are not free. |
| Exit 0, `rejected` | The session MUST exclude this arrangement and explain the failed cabin or safety condition. |
| Exit 2, `blocked` | The session MUST correct only mismatched scope, malformed facts or the stated bound. An interrupted search is not a proof of infeasibility. |
| Exit 1 or 75 | The operator SHOULD resolve local failure or contention first. The session MUST NOT treat this as a provider response. |

## Dropping down a level

The session MAY inspect the affected dated graph, the operator rule check and that seller's entitlement line. For a missing map it MUST request only the affected evidence or retain a gap. A session MUST NOT split a group across cabins or reservations, open an unrestricted browser, reserve a seat or purchase anything.
