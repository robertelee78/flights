---
name: plan-transfer
description: Open when checking a supplied flight connection or changed terminal. Teaches deterministic per-transfer checks, evidence gaps and scoped fallback holds without live collection.
---
# Check a supplied connection

A session working this leaf MUST also follow the [plan domain rules](../GUIDE.md).

## When to use

The traveler supplies two adjacent flights in a continuous journey, asks whether a connection meets their policy, or supplies a changed terminal or operating flight. This operation evaluates one transfer, not routes, fares, rankings, deliberate hotel breaks or legal entry permission.

## Steps

1. A session MUST use the [shared request format](../GUIDE.md#shared-mechanics), operation `transfer`, and a sanitized payload with exactly `intent`, `transfer`, `evidence`, `evaluated_at` and optionally `context`. The session MUST supply an explicit UTC evaluation timestamp and MUST NOT provide identity, account/session links, approval fields or asserted browser authority.
2. A session MUST supply `intent` as the same `{"request": TripRequest, "policy": optionalPolicySnapshot}` accepted by the intent operation. The engine resolves the applicable direction and airport policy again; the session MUST NOT substitute an `effective_policy` object or an approval string. The session MUST resolve returned intent gaps before claiming compliance. An airport relaxation alone is not a trip exception; an explicit typed trip constraint is required.
3. A session MUST provide the following transfer fields. The session MUST use the actual operating-flight revision and flight departure-local `travel_date`, not a marketing code as an operator identity. The arrival event's calendar date can differ from its flight date after midnight or a date-line crossing.

```json
{"id":"transfer-a","direction":"outbound","ticket":"ticket-a","date_pair":["2027-04-10","2027-04-20"],"comparison_class":"business-continuous","arrival":{"segment":"leg-a","flight_revision":"flight-r1","travel_date":"2027-04-10","airport":"CCC","at":"2027-04-10T08:00:00+00:00","zone":"UTC","marketing_carrier":"ZZ"},"departure":{"segment":"leg-b","flight_revision":"flight-r1","travel_date":"2027-04-10","airport":"CCC","at":"2027-04-10T10:00:00+00:00","zone":"UTC","marketing_carrier":"ZZ"}}
```

The session MUST supply one date for a one-way comparison or two chronological dates for a round trip. `marketing_carrier` is optional. `at` MUST include an offset matching `zone`, an IANA zone; the engine rejects nonexistent times and unqualified ambiguous times. The engine computes elapsed seconds in UTC, including across daylight saving and midnight. Default limits are 120–240 minutes inclusive; even a fraction of a second outside the limits fails. An applicable published minimum can tighten the lower limit. A continuous transfer crossing midnight is not a deliberate overnight exception.

4. A session MUST represent each evidence field as a D06 fact below, or a bounded list of up to 32 such facts for that field. The session MUST preserve each observation's actual source, confidence, scope, timestamp and disagreements; it MUST NOT replace missing evidence with `false`, a guessed terminal or an assurance. An empty `evidence` object is accepted but yields unresolved hard checks, not compliance.

```json
{"value":"T3","unit":"terminal","source_kind":"airport","locator":"terminal-observation-a","observed_at":1807340400,"scope":{"ticket":"ticket-a","segments":["leg-a"],"party":["adult-a"],"market":"US","access":"public","travel_date":"2027-04-10","flight_revisions":{"leg-a":"flight-r1"}},"confidence":"confirmed","reason":"dated_flight_detail"}
```

The session MUST use snake_case D06 fields: `value`, `unit`, `source_kind`, `locator`, UTC epoch-second integer `observed_at`, `scope`, `confidence`, and optional UTC epoch-second `valid_until` and non-identifying code `reason`. Confidence MUST be `confirmed`, `inferred`, `unknown` or `conflicting`; an unknown/conflicting value MAY be `null`. The session MUST use an opaque locator, never an authenticated or session URL. The session MUST use matching ticket, full party references, point-of-sale market, `access` of `public` or `sanitized`, flight date and exact `flight_revisions` for the scoped segments. Arrival terminal/operator facts cover only the arrival segment; departure terminal/operator facts cover only the departure segment; every other fact covers both segments and uses the arrival flight's `travel_date`. The session MUST mark expiry and scope changes, not extend validity to obtain a pass.

| Evidence field | Unit and value | Accepted source kinds and applicable detail |
|---|---|---|
| `arrival_type` | `arrival_type`: `domestic`, `shared_border`, `international` | `airport`, `border`, `operator`, `carrier` |
| `arrival_terminal`, `departure_terminal` | `terminal`: official uppercase terminal code | `airport`, `operator`, `carrier`; confirmed reason `dated_flight_detail` or `single_terminal_map` |
| `arrival_operator`, `departure_operator` | `carrier`: uppercase operating carrier code | `operator`, `carrier`, `seller`; a marketed match does not establish an operating match |
| `protection` | `boolean` | `seller`, `operator`, `carrier`; a true value requires reason `published_connection_one_ticket`, covering both flights in the scoped confirmed partition |
| `through_check` | `boolean` | `seller`, `operator`, `carrier`; a true value requires `applicable_through_check_rule`, covering the carriers and ticket |
| `checked_bag_destination` | `airport`: uppercase airport code | `seller`, `operator`, `carrier`; checked bags must reach the trip destination outbound or origin on return, not merely the hub |
| `mandatory_reclaim` | `boolean` | `airport`, `border`; false requires `official_direction_rule` or `preclearance_exemption` for the direction |
| `self_transfer` | `boolean` | `seller`, `operator`, `carrier` |
| `new_check_in` | `boolean`: required new landside check-in | `airport`, `operator`, `carrier`, `seller` |
| `airside` | `boolean`: applicable airside eligibility | `airport`, `border` |
| `transit_eligible` | `boolean`: route-specific transit requirements resolved | `border`; this supplied check is not legal entry assurance |
| `border_control` | `boolean` | `airport`, `border` |
| `security_screening` | `boolean` | `airport`, `border` |
| `ground_movement` | `movement`: `none`, `walk`, `airside_bus`, `landside` | `airport` |
| Optional `carrier_valid` | `boolean` | `seller`, `operator`, `carrier`; a confirmed false value vetoes the connection |
| Optional `minimum_minutes` | `minutes`: integer 0–1440 | `airport`, `operator`, `carrier`; an applicable published minimum |
| Optional `terminal_equivalence` | `terminal_pairs`: list of pairs | `airport`; official hall/satellite equivalence only |
| Optional `operator_equivalence` | `carrier_pairs`: list of pairs | `operator`, `carrier`; explicit affiliate mapping only |

A session MUST leave a unique official route/carrier terminal assignment as confidence `inferred`, reason `unique_route_assignment`, even when it matches the strict terminal rule. It remains conditional. The session MUST leave multiple assignments or conflicts unresolved. Official equivalence is symmetric and transitive; airport `allowed_terminal_pairs` are ordered. A session MUST NOT normalize halls, satellites or affiliates by their names alone.

5. A session MAY supply `context` only from an existing comparison's matching direction, date pair and comparison class. Its exact shape is `{"scope":{"direction":"outbound","date_pair":["2027-04-10","2027-04-20"],"comparison_class":"business-continuous"},"primary_state":"conditional","primary_coverage_complete":false}`. The session MUST NOT infer closed coverage from missing rows or carry a first-class absence into a business-class comparison. Without context, a last-resort hub remains provisional; the transfer operation does not enumerate or rank alternatives.
6. A session MUST submit the envelope to `flights local` over stdin and inspect `result.decision`, `reasons`, `gaps`, `disclosures`, `resolved_facts`, `evidence`, `effective_policy`, `policy_provenance` and `fallback`. A session MUST report retained rejection reasons before discussing remaining unknowns. The session MUST describe passport/security steps even when they do not veto the transfer. It MUST keep an inferred terminal in the separate conditional list and MUST NOT describe it as verified.
7. A session MUST recheck on selection, before handoff and after schedule, flight revision or terminal changes. The engine returns `recheck_required: true`; it does not persist or invalidate a checkout itself. When `selection_invalidated: true`, the session MUST withhold the affected previous selection until fresh scoped evidence is evaluated. A session MUST NOT claim a current airline observation, booking guarantee, live capability or legal entry approval from this local result.

## What the results mean

| Result | Meaning | Required action |
|---|---|---|
| Exit 0, envelope `ok`, `decision: compliant` | Supplied hard facts pass the effective per-transfer policy | The session MUST still inspect fallback and freshness, disclose processes and recheck before selection/handoff. |
| Exit 0, `decision: conditional` | One or more hard facts are missing, inferred, expired, conflicting or scoped elsewhere | The session MUST name `gaps` and obtain only the affected evidence; it MUST NOT recommend the transfer as compliant. |
| Exit 0, `decision: rejected` | At least one known failure exists, even if other facts are unknown | The session MUST retain all `reasons`; it MUST NOT hide a reclaim, airport change, carrier veto or hard timing failure behind uncertainty. |
| Exit 0, envelope `needs_input` | The D02 request or policy has unresolved material issues | The session MUST clarify the listed intent gaps and resubmit valid intent, not manufacture policy approval. A known transfer rejection still stands. |
| `fallback: held` | A confirmed primary exists in this exact comparison scope | The session MUST hold the last-resort transfer outside ordinary picks. |
| `fallback: provisional` | Primary coverage is absent/incomplete or only conditional primaries exist | The session MUST label the fallback provisional; it MUST NOT claim primary exhaustion. |
| `fallback: released` | Matching primary coverage closed without a viable primary | The session MAY retain the fallback as released, subject to its own transfer decision and rechecks. |
| `fallback: not_applicable` | This is not a last-resort hub | The session MUST still inspect the decision; an excluded airport is rejected. |
| Exit 2, envelope `blocked` | Malformed input, wrong units, invalid zones, unknown fields or mismatched fallback scope | The session MUST correct only the stated input problem using sanitized evidence; it MUST NOT bypass validation or assert authority. |
| Exit 1, envelope `failed` | Local CLI I/O/state is unavailable | The operator SHOULD use diagnostics; the session MUST NOT interpret a failed operation as a rejected route. |

An explicit zero-checked-bag request removes only the through-check, checked-bag-destination and reclaim tests. The session MUST still establish protection, transit, airside and check-in requirements. Mandatory collection of checked bags vetoes a transfer despite a through tag. Border/security alone can pass with sufficient time and no reclaim. Different operators can pass at an ordinary hub; a strict airport profile can require a specific ordered terminal pair and the same operator. Both international arrival categories are covered by the default terminal-change restriction. A newer equally authoritative observation supersedes an older one only for the same scope; material cross-source disagreements remain visible. A session MUST NOT average a conflict or use an inference to erase a confirmed veto.

## Dropping down a level

The session MAY inspect the supplied evidence, correct a mismatched scope or request the specific missing official statement. It MAY open [diagnostics](../../access/doctor/GUIDE.md) for a CLI failure. It MUST NOT open a raw browser, collect live airline evidence, alter private policy/storage, rank alternatives or treat a hotel break as a same-day exception through this operation. For unresolved transit or entry rules the traveler MUST confirm the applicable requirements against official guidance without sending identifying data into this operation.
