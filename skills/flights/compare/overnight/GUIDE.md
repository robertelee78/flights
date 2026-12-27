---
name: compare-overnight
description: Open when comparing a deliberate hotel stopover with continuous travel. Teaches legitimate ticket partitions, preserved destination nights and complete air, room and transfer costs.
---
# Compare an intentional overnight

A session working this leaf MUST also follow the [comparison domain rules](../GUIDE.md).

## Steps

1. The session MUST retain the actual [ranking input](../ranking/GUIDE.md): raw `intent` and `searches`, not a claimed same-day winner or hand-entered eligibility flag. The engine recomputes the same-day rows. The session MUST keep the approved date window, hard anchors, destination nights, full party, travel-date ages, market and currency unchanged. An earlier departure or later return requires a newly priced, permitted date pair; it MUST NOT silently remove a destination night.
2. The session MUST identify each intentional hotel break between two adjacent flights at the same airport. It MUST preserve the connection cap, including a zero-connection policy. A midnight crossing alone is not a hotel break. The engine accepts exactly one local date boundary, or an ordered same-date continuation with onward departure strictly before local noon. Noon is not morning. The session MUST still establish the correct room night, late admission and minimum usable rest. A preceding room-night label MUST NOT turn an 08:00 arrival and 22:00 departure into an overnight.
3. The session MUST retain separately quoted sale alternatives for the following legitimate shapes. It MUST quote a whole ticket, including its actual return, rather than combine independently advertised leg minima:
   - `protected`: one airline-direct multi-city ticket covering the entire design.
   - `directional`: separately priced directional tickets, each either protected across the hotel break or divided there into independent continuous journeys. A one-way permits one protected stopover or two tickets meeting at the break.
   - `open_jaw`: a long-haul round trip with the interrupted-side feeder on a separate ticket. With outbound legs `A,B` and continuous return `R`, both `{A,R}+{B}` and `{A}+{B,R}` are evaluated. The interrupted-return variants mirror these. With both sides interrupted, the paired outer or paired inner legs can form the long-haul ticket while the two feeders remain separate.
   - `nested`: outer and inner round trips only when both directions have an intentional overnight at the same hub. The session MUST NOT use a nested partition that splits a same-day return.

   Every continuous connection MUST stay inside one confirmed protected ticket and pass the [dated transfer rules](../../search/connections/GUIDE.md). Permission to reclaim bags, change terminals, enter landside or check in again applies only across the intentional hotel break. The session MUST preserve unsupported or unquoted shapes as coverage gaps.
4. The session MUST prepare the [standard envelope](../GUIDE.md#shared-mechanics), operation `overnight`, with exactly `payload: {now, same_day, candidates}`. `now` is the explicit UTC evaluation epoch in seconds, not evidence of a live supplier read. `same_day` is the raw `{intent,searches}` ranking input. `candidates` contains 1–32 designs with these exact fields:

| Candidate field | Typed value |
|---|---|
| `id` | Unique opaque design label. |
| `directions` | `outbound` and optional `return`, each an ordered list of physical [route segments](../../search/routes/GUIDE.md): `id,source,origin,destination,date,departure,arrival,operating,marketed,stops`. Clocks MUST be resolved dated offsets. |
| `flights` | Object keyed by every physical segment ID, each containing `revision,departure_zone,arrival_zone`. |
| `breaks` | Nonempty object keyed only by interrupted directions. Each value is the exact [room-and-both-transfers input](../../search/rest/GUIDE.md). Its events MUST match the adjacent physical flights, revisions and airport zones; party, ages, market, currency and required luggage MUST match the trip. |
| `sales` | Zero to 64 distinct whole-journey sale alternatives described below. An empty list reports unquoted shapes; it does not establish a fare. |

Each sale has exactly `id,shape,quote,seats,connections`. `shape` is one of the four labels above. `quote` uses the full [fare payload](../../search/fares/GUIDE.md): `party,market,directions,tickets`. Its fare directions MUST cover the actual ordered physical flights and marketed numbers. Each ticket MUST contain its exact seller, complete ordered partition, party inventory, fare product, mandatory charges, terms, observation clock and opaque reproducible booking path. Different fare combinations MUST remain different sales.

`seats` is a list of [seat evidence packets](../seats/GUIDE.md), one per seller ticket, omitting `intent`; the engine binds the trip and rechecks sold cabin, layout, party fit, required fees and flight revisions. `connections` is a list of [continuous connection bindings](../../search/connections/GUIDE.md), each containing `id,direction,segments,ticket,comparison_class,evidence` and optional `context`. Evidence MUST describe the actual adjacent continuous pair and preserve its direction and ticket scope. The session MUST NOT attach a continuous-transfer exemption across another ticket split.

5. A restricted session MUST use the typed local operation. The operator MAY submit a sanitized envelope on stdin instead:

```sh
flights local < overnight-request.json
```

The session MUST inspect `result.same_day`, `result.options`, `result.coverage` and `result.summary`. For each alternative it MUST show destination arrival, dates and nights, per-direction cabin, exact ticket boundaries and sellers, airfare, room, airport-to-hotel and hotel-to-airport costs, currency, conservative usable-rest hours, cancellation terms and all unresolved reasons. It MUST retain known air components when a ground price is unknown. It MUST NOT replace an unpriced van with zero or combine different currencies.
6. The session MUST show a verified international-first overnight in parallel with same-day business in the affected direction. Ordinary compliant primary same-day travel otherwise suppresses hotel work unless overnight is requested. A last-resort hub MUST NOT remove the overnight comparison. Incomplete or conditional primary evidence, or a closed search covering another stay date, makes the no-primary claim provisional. The session MUST NOT infer the cabin in one direction from the other direction's cabin.
7. Before any handoff the session MUST revalidate all air, room and ground components together, disclose cancellation exposure, lack of guaranteed onward protection across independent tickets, repricing between purchases and unknown recovery options, and obtain the traveler's risk decision. This operation grants no checkout authority. For any separate handoff the traveler MUST act on one component at a time and confirm each purchase; the session MUST recheck remaining availability. If an onward component disappears, the session MUST stop and present recovery choices. It MUST NOT cancel, reserve or rebook automatically.

## What the results mean

- Exit 0 and envelope `status: ok` mean a supplied-evidence comparison, not a booking or current public verification. `eligible` means the supplied components satisfy the checks at `now`; `review_verified` remains false and `recheck_required` remains true.
- `conditional` requires resolving the listed `gaps`. Missing or unverified transport keeps its component and the combined `total_minor` null; known airfare and room costs remain visible. A session MUST NOT call a conditional combined price complete.
- `rejected` preserves hard failures, including lost destination nights, moved exact anchors, illegal partitions, zero-connection limits, a fake overnight, denied entry or infeasible rest. It MUST NOT qualify. `suppressed` means an ordinary same-day option or policy prevents unnecessary hotel work; it is not sold-out lodging.
- `coverage.gaps` lists legitimate shapes without a supported quote. The session MUST show these alongside the recomputed same-day coverage, unresolved and suppressed counts, and as-observed age. It MUST NOT claim an exhaustive cheapest itinerary from partial supplied evidence.
- Each option's stable `id`, `candidate_id`, `sale_id`, `tickets` and `path` identify the actual alternative. The session MUST use that exact seller path only after a fresh check, not transplant it to another date, fare or partition. A price-path token is not a session URL or authority to act.
- Exit 2 or envelope `status: blocked` requires correcting the declared shape, scope or malformed input. The session MUST NOT salvage a favorable partial response or replace the raw same-day evidence with asserted results. Exit 1 requires local diagnostics; exit 75 requires completion of the competing operation. Neither is an airline availability result.

## Dropping down a level

The session MAY inspect only the affected seller ticket, seat packet, transfer binding or room/ride observation and recompute from those supplied facts. It MUST refresh changed dates, party, revisions, mandatory charges or supplier deadlines before another comparison. Without qualified live access it MUST continue manually under the same research-only limits, not open an unconstrained browser, collect credentials or invent rates. Hotel and ground services remain research and direct-link handoffs only.
