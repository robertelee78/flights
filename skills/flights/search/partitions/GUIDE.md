---
name: search-partitions
description: Open when actual routes are selected and need ticket combinations. Teaches how to enumerate, resume and inspect complete ticket designs before pricing.
---
# Design tickets over actual flights

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## Steps

1. The session MUST first retain a current [network checkpoint](../network/GUIDE.md) and select an actual `path_id` for every trip direction. A return trip MUST select both directions, even when the routes and operators differ. A route inventory or explicit partial checkpoint is required before pricing. No common airline, alliance, seller or through fare is required to design tickets.
2. Use one `partitions` [local envelope](../../plan/GUIDE.md#shared-mechanics) with `action: plan`. Provide `network_id`, `paths`, the complete `party`, `include_reserve` and `nights`. The following handles are synthetic examples; replace them with the active returned handles:

```json
{"schema":"flights/v1","operation":"partitions","run_id":"case-a","request_id":"ticket-plan","revision":1,"payload":{"action":"plan","network_id":"net-local","paths":{"outbound":"path-out","return":"path-back"},"party":[{"traveler_ref":"p1","kind":"adult","ages":{"2028-05-01":null,"2028-05-02":null,"2028-05-12":null}},{"traveler_ref":"p2","kind":"child","ages":{"2028-05-01":8,"2028-05-02":8,"2028-05-12":8}}],"include_reserve":false,"nights":{"outbound":[],"return":[]}}}
```

Each party member has exactly `traveler_ref`, `kind` (`adult` or `child`) and `ages`. Use short non-identifying references, never names or birth dates. Supply an age for **every actual local departure date** on the selected flights, including next-day regional departures. An adult age may be null; child ages are necessary integers. `kind` describes the earliest departure day: a child turning eighteen later stays in the same party with the actual later age recorded, not a fabricated child age. Include every traveler on every ticket. Never split the party to use a single available seat. Preserve birthday changes rather than copying the first day's age.

`nights` lists unique zero-based connection boundary indices per direction: `[0]` means a deliberate night between the first and second flights. Crossing midnight alone is not a hotel break. Use empty lists for continuous travel. Known clocks contradicting a requested night reject that design; a night label cannot bypass the same-day independent floor. Hotel feasibility remains separate and unverified. A night never authorizes an airport change. Set `include_reserve: true` only on an explicit traveler request to price two-connection paths; it does not override a known exclusion. With false, reserve decisions are direction-, date- and protection-class-specific, using the current network assessments. Missing prices or an independent shorter option cannot establish failure of a protected shorter path.

## Resume and inspect

3. Retain `plan_id`, `network_id`, `paths` and `design_count`. Enumeration is local and bounded by the selected paths' maximum two connections in each direction. Its `progress: enumerated` describes ticket designs only: `network_progress`, `coverage` and `observed_at` preserve the underlying inventory's partial or interrupted state and observation clock. It persists all contiguous directional partitions and every pairing of an outbound portion with a return portion, including unpaired one-way tickets, protected mixed-operator designs, nested returns and open-jaw multi-city designs. It assumes no seller supports a design. No price query, read permission, approval or transaction occurs.
4. Use `action: page`, `plan_id` and `offset: 0`, then follow `next_offset` until null. A page contains at most 40 `rows` and may be byte-bounded earlier. Resume from that offset after interruption or restart; do not restart discovery. Use a fresh request ID for each action, except exact replay. Repeating an identical plan returns stable identities; replayed requests are marked `historical` and are not current observations.

```json
{"schema":"flights/v1","operation":"partitions","run_id":"case-a","request_id":"ticket-page","revision":1,"payload":{"action":"page","plan_id":"plan-local","offset":0}}
```

5. To inspect one design, use `action: inspect`, `plan_id` and its `design_id` (the row's `id`). The returned `design` includes ordered `tickets` with stable `id`, `segments`, `shape` (`one_way`, `return`, `multi_city`) and ordered `slices`. Resolve flight IDs through the bound network, preserving dates, operating flights and marketed aliases. A protected overnight stopover has separate seller slices inside the same proposed ticket. A return requires reversed slice endpoints; other paired endpoints are open-jaw `multi_city`. Every physical leg appears exactly once across the tickets.

## What the results mean

- `boundaries` gives each direction's exact ordered vector: `protected`, `same_day_independent`, `overnight_protected`, `overnight_independent`. A nonstop has an empty vector. Keep the vector in the comparison class. A direction containing both a same-day independent connection and a protected night remains independent **with an overnight**, not protected throughout. Never substitute one class for another or let an independent choice suppress protected or overnight work.
- `protection: design-only` is a proposed seller question, not confirmation of missed-connection protection. A shared operator, alliance, cart or locator never establishes protection across purchases. `state: conditional`, `gaps` and `reasons` remain visible until evidence resolves them. A design does not establish cabin, full-party availability, transfer safety, hotel feasibility or a fare.
- `state: rejected` retains known physical failures. Independent same-day gaps below 120 elapsed minutes are rejected; equality meets only the floor. There is no default four-hour maximum. A five-hour independent gap stays inspectable with its burden disclosed. Known airport changes and invalid chronology never become eligible because tickets are separate or a hotel is planned. Missing arrival times, entry eligibility, baggage/recheck procedures, terminal rules and actual airline cutoffs keep the case conditional, not safe. Apply any higher applicable minimum and necessary transfer steps before recommending it. Keep continuous-ticket checks inside each ticket and hotel checks across a deliberate night.
- `pricing_checks` show the current network reserve/exclusion decision for each direction. `price_eligible: false` means do not send this design to a seller. Eligibility is not a fare, a verified connection or permission for a live read. Changing network evidence invalidates its plans; select current paths and replan. Assessments can change a pricing decision without changing the immutable ticket design.
- Price computation and live acquisition are separate operations. The session MUST retain every complete ticket, the complete party, native currencies, mandatory extras at their actual scope and independent price clocks. It MUST NOT sum segment minima or infer a total when a component is missing. Unsupported seller shapes are coverage gaps, never grounds to erase the physical route or design. No single seller need offer the entire trip.

Before any selected multi-ticket preparation, disclose lack of onward protection where applicable, entry, reclaim, recheck, transfer, security and airline cutoff requirements, repricing and separate-ticket failure exposure. Require the traveler's explicit choice and revalidate all components together before one-at-a-time handoffs. A lost component stops further preparation. This operation grants no booking, payment, cancellation, credential or commitment authority.

## Dropping down a level

The session MAY inspect a single ticket in an eligible design and [check its price](../ticket-prices/GUIDE.md). On a blocked or stale design the session MUST recheck the supplied evidence and current network first. The session MUST NOT bypass a deferred path by changing the party or declaring a hotel break.
