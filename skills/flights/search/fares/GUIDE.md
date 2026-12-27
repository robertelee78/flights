---
name: search-fares
description: Open when a ticket or fee changes the total price. Teaches whole-party fare reconciliation, deadlines and uncertainty.
---
# Explain the fare

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## Steps

1. The session MUST identify the original airline evidence for this exact party, market, date, flights, product and ticket boundaries. For a price change it MUST inspect the old and new quote separately; a fee or fare-brand change is not necessarily a fare increase for the same product. It MUST NOT restart route discovery to explain one line.
2. The session MUST use `quote` under the [request format](../GUIDE.md#request-format) for each alternative separately. The payload contains `party` (opaque labels), `market`, `directions` (`outbound` and optional `return` lists of segments with `id`, ISO `date`, `flight`, `cabin` and `brand`) and `tickets`. Every continuous direction belongs wholly to one ticket.
3. The session MUST include each ticket's `id`, ordered `segments` IDs, `seller`, source `kind` (`airline` only for the direct seller), opaque `locator`, `observed_at` UTC epoch seconds, `confidence`, three-letter `currency`, priced `party`, `available` seat count, tax-inclusive `base_minor` for that entire party, `taxes_included`, `required` fee IDs, `fees`, opaque offer-specific `path` or null, and `terms` labels for `change`, `refund`, `bags`, `boarding`, `seats` and `restrictions`. The session MUST use `unknown` if terms are missing, flag `requires_login` or `invalidated` where applicable and supply `valid_until` and final `displayed_minor` when known. The session MUST NOT store session URLs or treat independent one-way prices as a protected through fare.
4. A session MUST give each charge its seller line `id`, `kind` (`bag`, `seat`, `suite`, `other`), `locator`, `currency`, per-unit `amount_minor` or null, `quantity`, `included` boolean and `applies_to` reference list. It MUST include every needed charge in `required` even if the amount is unknown. Included charges contribute zero extra; equal repeats count once. The session MUST compare native currency totals and state remaining gaps before a traveler chooses.

5. For an inventory discrepancy the session MUST match only the affected ticket and seller line ID in `tickets[].lines`. It MUST check `applies_to`, `quantity`, `included`, `amount_minor`, `subtotal_minor` and `locator` against that specific seller supplement. An absent required line is a missing supplement, not a zero. If a specific seat charge needs verification, the session MAY open [party seating](../../compare/seats/GUIDE.md) for that leg only. The session MUST NOT load unrelated route, equipment or account instructions.

## What the results mean

| Result | Meaning | Required action |
|---|---|---|
| 0, current | Supplied observation within its shorter deadline | The session MAY compare it as supplied, not as a live verification or reservation. |
| 0, as_observed | At least 15 minutes old but under 24 hours and not past a seller deadline | The session MUST show its age and require refreshed evidence before a current recommendation. |
| 0, lead or stale | A required amount, scope, currency, availability or freshness check failed | The session MUST explain `reasons` and request the affected evidence, not infer a payable price. |
| 2, blocked | Invalid quantity, date, partition or field | The session MUST correct the input using the original evidence or stop if unavailable. |
| 1 or 75 | Operation failed or busy | The operator SHOULD check local diagnostics and retry only after the cause clears. |

## Dropping down a level

The session MAY reproduce the subtotal from the seller's tax-inclusive party amount and each distinct required non-included line. The session MUST NOT fill a missing value with zero or present a manual sum as checkout verification.
