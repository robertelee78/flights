---
name: compare-classes
description: Open when comparing whole journeys or choosing a comfortable family route. Teaches comparable ticket classes, native payment evidence, stable selections and clock limits.
---
# Compare complete journeys

A session working this leaf MUST also follow the [comparison domain rules](../GUIDE.md).

## Steps

1. Start with [selected ticket designs](../../search/partitions/GUIDE.md) from the same trip and the traveler's actual constraints. The session MUST keep every protection class separate, including connections combining a hotel with a same-day independent ticket. It MUST NOT assume an unpriced option is unavailable or recommend it as bookable. For a family, begin with adult access, actual seating, moving the party and bags, connection margin, rest and disruption exposure, not a price or cabin badge.
2. Use the [typed envelope](../GUIDE.md#shared-mechanics) with operation `classes`. The session MUST stage each option separately under its own request ID. Payload fields:

| Field | What to supply |
|---|---|
| `action`, `collection` | `stage` and an opaque label shared by alternatives for one trip revision. |
| `plan_id`, `design_id` | The two current handles. A deferred or rejected design cannot be staged to bypass pricing limits. |
| `intent` | Original trip request with any applicable versioned policy. Do not substitute a rating or a claimed eligibility result. |
| `basis`, `price` | `cash` with the [complete-ticket price evidence](../../search/ticket-prices/GUIDE.md) or `awards` with [award or mixed evidence](../../search/awards/GUIDE.md). Omit the two handles inside `price`; preserve every ticket, seller observation, age, native amount and gap. |
| `evidence` | Positive integer `revision`, `seats` and `boundaries` lists; optional `regions` mapping hubs to `europe`, `north_america` or `other`. |

The session MUST bind each seat packet to its seller ticket and actual leg IDs. Use the [seating input](../seats/GUIDE.md) without `intent`. For each connection provide `direction` (`outbound` or `return`), zero-based `index` in that direction, and `check` for the actual boundary: [protected transfer](../../plan/transfer/GUIDE.md) or [independent transfer](../../search/boundary/GUIDE.md) without `intent` and `evaluated_at`, or [rest window](../../search/rest/GUIDE.md) without `now` for a deliberate night. Use the same observation times and flight revisions as the source. Missing evidence cannot certify the journey. The session MUST use a higher option revision for changed evidence, not silently replace a conflicting fact.

3. To compare the staged collection, send `{"action":"publish","collection":"case-a"}` with the same collection label, run and revision. This publishes a **local snapshot only**. The session MUST show its ID and revision, scope, missing work, clock and material risks. Use [results and selection](../ranking/GUIDE.md) for continued pages, details and explicit `choose` by stable offer ID and revision. The [private board](../board/GUIDE.md) consumes the same snapshot. A session MUST NOT select by row number or present research as a held offer.
4. The session MUST explain why the lead suits this party, including any extra handling, missing protection and unresolved seat access. Show the other comfort, cost, first-class, rest and time tradeoffs. Compare only matching dates, party, cabin, ticket shape, directional boundary vector and payment basis for dominance. Keep program points and each native currency separate. An award cash charge is not the cost of an all-cash ticket. Never convert a mixed payment to an implied cash price.

## What the results mean

- Staging preserves a specific observation. A replay is historical; no call here fetches new inventory. An invalidated design needs its own refresh. The coverage statement describes staged options only, not the worldwide route universe.
- Only eligible choices compete. A verified arrangement permitting supervision leads over unverified seating for the family. Conditional evidence needs follow-up; separate fares cannot confer missed-connection coverage. If no verified fit remains, the session MUST say so and name the nearest gaps.
- Current and as-observed picks have different clocks. Airline evidence lasts at most 15 minutes for current comparison and 24 hours as observed, subject to earlier limits. An unresolved full-party amount, changed route or lost seat cannot be hidden by a cheaper partial offer. Recheck prices, seat availability and any connection before handoff. No authenticated action or purchase is authorized here.
- On exit 2 the session MUST stop and correct the affected evidence, stale plan or scope mismatch. A busy local store is not an airline refusal. No cost ranking across unlike currencies or programs is implied.

## Dropping down a level

Retrieve the affected offer's route, transfer, fare or seat detail individually. Use the original ticket and segment references and report unverified claims explicitly. The session MUST NOT load unrelated seller or checkout workflows simply to explain a comparison.
