---
name: search-ticket-prices
description: Open when a retained ticket design needs complete airline-direct cash prices. Teaches whole-party ticket offers, required extras, native totals and quote clocks.
---
# Price the selected ticket design

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## Steps

1. The session MUST start from a retained `plan_id` and `design_id` produced by ticket partitioning after physical discovery. The session MUST preserve every selected ticket, its exact ordered physical-flight IDs, seller search `shape` and `slices`. A long-haul return and separate regional tickets MUST be priced as those complete seller searches, not as segment minima. The session MUST NOT restart discovery or load checkout instructions to reconcile a price.
2. The session MUST obtain the direct selling airline's evidence for the exact market, entire party, ages on each ticket's local departure dates, operating and selected marketed flight numbers, cabins, brands and ticket terms. An airline selling a partner-operated ticket MAY supply its price. The session MUST record unknowns instead of inventing amounts, equipment, protection or inventory. The session MUST NOT infer a protected connection from an airline, alliance, cart or locator shared across purchases.
3. The session MUST use `ticket-prices` under the [request format](../GUIDE.md#request-format) with the exact schema below. The local operation resolves the selected design; the session MUST NOT submit replacement directions, travelers, ticket slices or boundary classifications. The session MAY omit an unavailable ticket offer from `tickets`; the result retains that missing component and withholds a combined total. The session MUST NOT use a partial subset as a complete trip price.
4. The session MUST reconcile every required charge at its actual passenger, flight or ticket scope. A duplicate seller line on the same ticket counts once only when every field agrees. The same line label on another ticket is a separate charge. An included charge contributes zero extra even when its unneeded standalone amount is unknown. A required, non-included unknown or absent charge prevents a known total. The session MUST compare the final whole-party amount, including selected extras, with `displayed_minor`.
5. The session MUST show each ticket's booking-path reference, terms, availability gaps, equipment status and separate expiry beside the native subtotals. The session MUST retain the exact directional boundary vectors and disclose separate-purchase failure exposure, no atomic guarantee and any missing protection. The session MUST NOT present a local result as live inventory, a held fare, a reservation, a verified review or authority to authenticate, purchase or create a commitment. Before any later preparation the session MUST require an explicit traveler choice, refreshed evidence and one-at-a-time handoffs under the applicable preparation procedure.

### Observe a complete ticket

The session MUST first [review necessary ages](../../plan/travelers/GUIDE.md) if still missing, then [resolve the ticket design](../partitions/GUIDE.md). The session MAY request an attended `flights_public` `ticket-search` for an observed capability or an expressly requested `qualify-ticket` trial. Payload: `plan_id`, `design_id`, `ticket_id`, `site: condor`, `brand` (`Classic`, `Choice` or `Flex`), `origin_city` and `destination_city` (the Condor US English city slugs). Dates, airports, flight numbers, passenger counts and ages come from the selected design. Only Condor-operated nonstops in business, one-way or return, for up to nine travelers with children aged 2–11 at outbound are in this read's scope. The operator MUST confirm the exact itinerary and make cookie choices locally. The operator MAY close the tab to stop. No passenger form or commitment is allowed.

An observed `ticket-summary` is the seller's all-party air price including the reported taxes and fees, **before** additional required seat selections or other missing extras. The session MUST retain the returned `locator`, `selection`, `query`, flight data, amounts and clocks. Repeating the exact request reads history, not inventory. A fresh request ID repeats the same fare navigation after separate confirmation. The session MUST NOT multiply a per-adult amount or treat a headline economy offer as the only cabin. It MUST stop on a technical error, failure to match either flight, changed totals, a challenge or a site refusal. Unsupported shapes, carriers and unavailable brands remain named gaps; use direct seller evidence rather than substituting another route.

The operator MAY check `flights capabilities status --site condor --kind return --party family --json` (or `one_way`; party `solo`, `group` for adults together, or `family` with children). The session MUST check the exact party class and shape. Solo qualification does not establish support for a family.

### Exact request

The session MUST send the single `flights/v1` envelope with `operation: "ticket-prices"`, normal request identifiers and revision, and this `payload`:

| Field | Type and meaning |
|---|---|
| `plan_id`, `design_id` | Retained opaque identifiers. The operation removes these before reconciliation. |
| `market` | Opaque point-of-sale label matching the seller evidence, for example `US`. |
| `tickets` | List of complete offers below. One offer at most per selected ticket; unknown or duplicate IDs are invalid. An empty list means all tickets remain unpriced. |
| `fx` | Optional indicative conversion object below; never a payable price. |

The session MUST give each supplied offer exactly these required fields, plus only the optional fields listed:

| Offer field | Type and meaning |
|---|---|
| `id`, `segments` | Selected ticket ID and its exact ordered flight-ID list. Lost, added or reordered flights are invalid, not a reduced price. |
| `seller`, `kind`, `locator` | Opaque seller label, source-kind label and opaque observation reference. Only `kind: "airline"` supports a priced offer; an agency, estimate or other source remains a lead. These labels do not qualify live automation. |
| `observed_at`, `currency` | UTC epoch seconds and uppercase three-letter currency. |
| `party` | Distinct opaque traveler-reference list for the entire quoted party. |
| `party_ages` | Object keyed by every traveler reference, each containing exactly the ticket's distinct local departure dates as `YYYY-MM-DD` keys and integer ages or adult `null` values. These must match retained ages, including birthdays between legs. A child's unknown age prevents a total. Unnecessary dates or mismatched party references prevent a total. |
| `available` | Whole-party available-seat count, or `null` when unknown. One seat or a cash route listing is not party availability. |
| `base_minor`, `displayed_minor` | Nonnegative safe integer minor-unit seller totals for the entire party, or `null` when unknown. `base_minor` includes taxes and mandatory airfare charges but not the additional non-included required lines. `displayed_minor` is the final seller total including selected extras; it must reconcile. |
| `taxes_included` | Boolean; false prevents a total. |
| `mandatory_costs_complete` | Boolean or `null`; only true establishes that all necessary costs are represented. |
| `required`, `fees` | Required seller-line-ID list and fee-object list defined below. Include known needed charges in `required` even when their amount is unknown. |
| `path` | Opaque reference to the offer-specific reproducible airline navigation recipe, or `null` when unavailable. A generic homepage is not sufficient; never submit a session URL. |
| `terms` | Object with exactly `change`, `refund`, `bags`, `boarding`, `seats`, `restrictions`; values are opaque labels. Use `unknown` or `conflicting` for incomplete evidence, which prevents a total. |
| `flight_evidence` | Ordered list with exactly one observation per selected flight, schema below. |
| `protection` | `protected`, `unprotected` or `unknown`, explicitly evidenced for this ticket only. A ticket with an onward connection in one direction needs confirmed protection. Nonstop out and back contains no connection. Never relabel independent purchases as one protected ticket. |
| `inventory_changed` | Boolean or `null`; true records a changed offer and null an unresolved change check. Both invalidate the usable total and clocks. False records supplied unchanged-inventory evidence, not an independent live check by this operation. |
| Optional `confidence` | `confirmed`, `inferred`, `unknown` or `conflicting`; default `unknown`. Only confirmed airline evidence supports a total. |
| Optional `valid_until` | Seller deadline as UTC epoch seconds. |
| Optional `requires_login`, `invalidated` | Booleans, default false. Either true prevents a usable price. A login-only price remains a named gap, not permission to authenticate. |

Each `flight_evidence` item MUST have exactly `id`, `date`, `operating`, `marketed`, `cabin`, `brand`, `equipment`. The session MUST use the selected physical-flight ID and ISO local departure date, an operating flight-number label or `null`, one marketed flight-number label from that physical flight's retained aliases or `null`, cabin and brand labels, and equipment status `confirmed`, `unknown` or `conflicting`. The session MUST bind equipment status and all product evidence to this exact dated flight and offer observation; an undated aircraft-family lead is not confirmed equipment. Unknown or conflicting equipment, missing identity, an identity change, a cabin below business or unknown fare brand prevents a total. This operation does not itself inspect an aircraft or establish cabin eligibility from a seat map.

Each fee MUST have exactly `id`, `kind` (`bag`, `seat`, `suite`, `other`), `currency`, `amount_minor` (nonnegative safe integer per unit or `null`), `quantity` (positive safe integer), `included` (boolean), `applies_to` (nonempty distinct references within this ticket's travelers, flights or ticket ID), and opaque `locator`. The session MUST NOT mix fee currencies inside a ticket total. The session MUST supply actual quantities rather than automatically multiplying by every traveler or leg.

All monetary values and timestamps MUST be integers between zero and `9007199254740991`; fractional, negative and boolean quantities are invalid. Opaque labels MUST match `[A-Za-z0-9][A-Za-z0-9_.-]{0,79}`. The session MUST NOT put personal identities, credentials, raw airline content, session data or URLs in these labels or evidence fields.

### Optional indicative FX

The session MAY provide `fx: {"currency": "USD", "rates": [...]}` only with sourced, dated rates. Each rate MUST have exactly `from_currency`, `to_currency`, positive integer `numerator` and `denominator`, `kind`, `locator`, `observed_at`, `confidence`, and optional `valid_until`. `to_currency` MUST equal the declared target. `from_currency` MUST be a different native payment currency; duplicate, irrelevant and chained rates are invalid.

The session MUST express the rational as **target minor units per source minor unit**, accounting for currency exponents before submission. Only `kind: "central_bank"`, `confidence: "confirmed"`, a non-future observation and an unexpired comparison deadline support conversion. Each native-currency subtotal is converted and rounded half up once. A missing rate or ticket prevents the indicative combined estimate. The session MUST label `indicative_conversion` as not payable and MUST NOT use it to award a cross-currency lowest-total label or trigger savings. It MUST preserve native currencies and rates, including their timestamps and sources.

## What the results mean

| Exit or result | Meaning and required action |
|---|---|
| `0`, `state: current` | All supplied components are usable within the earlier of 15 minutes and their seller deadlines. The session MAY compare supplied evidence, not advertise a verified live offer. |
| `0`, `state: as_observed` | Complete evidence is outside at least one current deadline but before every 24-hour comparison or seller deadline. The session MUST display age and reprice before a current recommendation or handoff. |
| `0`, `state: lead` | A component, identity, product, age, cost, party availability, booking path, term or protection fact is missing or conflicting. The session MUST explain `reasons` and obtain the affected evidence; it MUST NOT infer a combined total. |
| `0`, `state: stale` | A ticket expired or was invalidated. The session MUST retain the evidence and reprice before use. |
| `0`, `mixed_currencies` reason | Native subtotals remain inspectable, but `currency` and `total_minor` for the combined design are null. This reason alone does not discard otherwise current native ticket observations. The session MUST NOT replace them with an unlabeled FX sum. |
| `2`, blocked | The schema, selected ticket coverage, ordering, units or reference scope is invalid. The session MUST correct it from the source evidence, not silently omit flights or fees. |
| `1` or `75` | Operation failure or busy. The session SHOULD inspect local diagnostics and retry only after the cause clears. |

`result.tickets` retains each selected ticket, even if its offer is missing. A supplied row includes source, confidence, timestamp, age, terms, booking path, fee lines, identity/product observations, protection, `total_minor`, `reasons`, `current_until`, `compare_until` and state. A missing-offer row has unknown currency and clocks. The session MUST treat per-currency `known_subtotal_minor` as diagnostic partial arithmetic only; `total_minor` is null when a component in that currency is unresolved or a missing ticket's currency is unknown. Native totals from unrelated currencies MUST NOT be added. `payment_basis` identifies each ticket's native cash currency. `boundaries` preserves the selected comparison class; pricing does not verify independent-transfer feasibility.

The session MUST use the earliest component deadlines for the combined design, while retaining every individual deadline. Equality with a deadline ends that clock. Mismatch or incomplete evidence ends usable clocks immediately. `review_verified` is always false and `protection_across_purchases` is always false. The session MUST obey `action: reprice` before any later current use. Cash-only price arithmetic MUST NOT be carried over to an award or changed payment basis.

## Dropping down a level

The session MAY inspect one ticket using pure `flights.ticket_prices.cash_ticket(directions, party, ticket, offer, market, now)`, where the first three values are trusted retained objects and `offer` is the exact schema above or `None`. Its JSON-safe dictionary always contains `currency`, `total_minor`, `reasons`, `current_until`, `compare_until` and ticket detail. A mixed-award reconciliation MAY reuse that single cash component; it MUST NOT turn an award's points, award seat, transfer ratio or another ticket's evidence into cash availability or protection.

The session MAY reproduce a ticket's arithmetic from its tax-inclusive party amount and distinct required non-included fees. It MUST preserve unknowns and actual charge scope. An unsupported seller or blocked source MUST remain a named manual evidence gap. Local arithmetic and a manual continuation MUST NOT be represented as live capability qualification or final checkout verification.
