---
name: search-connections
description: Open when a dated route needs terminal, ticket-protection or through-baggage evidence. Teaches independent directional evidence binding, conditional assignments and connection rechecks.
---
# Resolve dated connection evidence

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## When to use

A supplied route has an adjacent flight pair, a terminal assignment is missing or inferred, a bag rule is unclear, or a schedule change requires a transfer recheck. This operation evaluates supplied sanitized observations. It does not fetch airline pages, authorize a live channel, prove inventory, rank itineraries, validate deliberate hotel breaks or grant legal entry permission.

## Steps

1. The session MUST retain the current dated route input, trip intent and policy snapshot. It MUST use the canonical physical segment IDs from the route result, not a codeshare alias, to bind transfer facts. The engine enumerates the supplied graph again under the same physical-identity rules, retaining original source observations and through-path aliases. The session MUST keep both directions, all route rejection reasons and unresolved branches. It MUST NOT infer protection from the schedule graph.
2. The session MUST use operation `connections` with the [typed envelope](../../plan/GUIDE.md#shared-mechanics). Its payload has exactly `intent`, `routes`, `flights`, `connections` and `evaluated_at`. `intent` is the existing request with an optional typed policy snapshot, not an asserted effective policy. `routes` is the exact route-operation input: `origin`, `destination`, `outbound`, nullable `return_date`, `segments` and `through`. Endpoints, dates and trip type MUST agree with the intent. The session MUST supply an explicit UTC evaluation clock. This complete synthetic call intentionally has no evidence and therefore returns a conditional connection, not a verified one:

```json
{"schema":"flights/v1","operation":"connections","run_id":"synthetic-run","revision":1,"request_id":"connection-check","payload":{"intent":{"request":{"origin":"AAA","destination":"BBB","outbound_date":"2028-05-01","trip_type":"one_way","date_mode":"exact","anchor_kind":"home_departure","point_of_sale":"US","currency":"USD","party":[{"traveler_ref":"adult-a","age_outbound":40}],"required_bags":{"checked_per_traveler":1,"cabin_per_traveler":1}}},"routes":{"origin":"AAA","destination":"BBB","outbound":"2028-05-01","return_date":null,"segments":[{"id":"a","source":"timetable","origin":"AAA","destination":"CCC","date":"2028-05-01","departure":"2028-05-01T06:00Z","arrival":"2028-05-01T08:00Z","operating":"XX201","marketed":["XX201"],"stops":0},{"id":"b","source":"timetable","origin":"CCC","destination":"BBB","date":"2028-05-01","departure":"2028-05-01T10:00Z","arrival":"2028-05-01T12:00Z","operating":"YY302","marketed":["YY302"],"stops":0}],"through":[]},"flights":{"a":{"revision":"flight-r1","departure_zone":"UTC","arrival_zone":"UTC"},"b":{"revision":"flight-r1","departure_zone":"UTC","arrival_zone":"UTC"}},"connections":[{"id":"connection-a","direction":"outbound","segments":["a","b"],"ticket":"ticket-a","comparison_class":"business-continuous","evidence":{}}],"evaluated_at":"2028-05-01T05:00:00Z"}}
```

The operator MAY submit one envelope over stdin to `flights local`. A restricted session MUST use the typed local tool. Neither may assert browser authority. The operation has no live-source side effect.

3. The session MUST supply `flights` as a map from canonical segment ID to exactly `revision`, `departure_zone` and `arrival_zone`. Revisions MUST be short non-identifying codes; zones MUST be IANA names matching the dated offsets at the transfer. The session MUST change the operating-flight revision after a relevant flight change and revalidate affected evidence. The arrival event uses the arriving flight's departure-local `date`, even when its actual arrival is on a later calendar day. A missing schedule clock MUST be resolved before binding evidence to that pair; the session MAY leave an unbound pair conditional while resolving it.
4. The session MUST supply each connection binding with exactly `id`, `direction`, two ordered canonical `segments`, `ticket`, `comparison_class`, `evidence`, and optionally `context`. The pair MUST be adjacent in an enumerated route of that direction. IDs MUST be distinct within the batch. Multiple ticket or comparison-class alternatives MAY bind the same physical pair, but the session MUST give each alternative its own ID, ticket scope and evidence. The engine MUST NOT combine one option's protection with another option's bag rule. The date pair is derived from the route request. An absent binding yields a conditional `missing:<direction>:<segment>,<segment>` detail, not a silently successful transfer.
5. The session MUST collect or receive each relevant fact independently from a permitted, applicable source. Protection MUST establish a published airline connection sold on one confirmed ticket partition covering both flights with no contrary condition. Through baggage MUST establish an applicable seller/operator rule covering the actual carriers and ticket. A separate official airport/border rule MUST establish whether reclaim is compulsory in this direction, including any claimed preclearance exemption. A common alliance, marketing code, booking reference, cart or through tag MUST NOT replace these facts.
6. The session MUST record each fact as the object below or a nonempty history of at most 32 such objects. It MUST preserve provenance, superseded observations, conflicts and inferred status. This example is only a terminal observation; it does not satisfy the other hard checks:

```json
{"value":"T3","unit":"terminal","source_kind":"airport","locator":"airport-dated-arrival-a","observed_at":1840769940,"scope":{"direction":"outbound","ticket":"ticket-a","segments":["a"],"party":["adult-a"],"market":"US","access":"public","travel_date":"2028-05-01","flight_revisions":{"a":"flight-r1"}},"confidence":"confirmed","reason":"dated_flight_detail"}
```

The session MUST use epoch-second integer `observed_at`, optional epoch-second `valid_until`, and an opaque non-identifying `locator`, never a session URL. Confidence MUST be `confirmed`, `inferred`, `unknown` or `conflicting`; unknown/conflicting values MAY be null. The session MUST include the explicit matching `scope.direction` on every observation. Reverse-direction evidence is refused rather than borrowed. The remaining exact scope fields are `ticket`, `segments`, all `party` references, point-of-sale `market`, `access` (`public` or `sanitized`), `travel_date`, and `flight_revisions` covering exactly the scoped segments. Arrival terminal/operator facts cover only the arriving segment and its flight date. Departure terminal/operator facts cover only the departing segment and its flight date. All other facts cover both segments and use the arriving segment's flight date. The engine independently checks each flight revision, leg, ticket, party, market, confidence, authority and expiry.

| Field | Unit/value | Applicable source and detail |
|---|---|---|
| `arrival_terminal`, `departure_terminal` | `terminal`: official uppercase code | `airport`, `operator`, `carrier`; confirmed reason `dated_flight_detail` or `single_terminal_map` |
| `arrival_operator`, `departure_operator` | `carrier`: uppercase operating-carrier code | `operator`, `carrier`, `seller`; MUST agree with the graph's operating carrier, not just marketing aliases |
| `arrival_type` | `arrival_type`: `domestic`, `shared_border`, `international` | `airport`, `border`, `operator`, `carrier` |
| `protection` | `boolean` | `seller`, `operator`, `carrier`; true requires `published_connection_one_ticket` |
| `through_check` | `boolean` | `seller`, `operator`, `carrier`; true requires `applicable_through_check_rule` |
| `checked_bag_destination` | `airport`: final directional destination | `seller`, `operator`, `carrier`; the outbound destination or return origin, not merely the hub |
| `mandatory_reclaim` | `boolean` | `airport`, `border`; false requires `official_direction_rule` or `preclearance_exemption` |
| `self_transfer` | `boolean` | `seller`, `operator`, `carrier` |
| `new_check_in` | `boolean`: new landside check-in required | `airport`, `operator`, `carrier`, `seller` |
| `airside` | `boolean` | `airport`, `border` |
| `transit_eligible` | `boolean` | `border`; no legal entry assurance |
| `border_control`, `security_screening` | `boolean` | `airport`, `border` |
| `ground_movement` | `movement`: `none`, `walk`, `airside_bus`, `landside` | `airport` |
| Optional `carrier_valid` | `boolean` | `seller`, `operator`, `carrier`; false vetoes |
| Optional `minimum_minutes` | `minutes`: integer 0–1440 | `airport`, `operator`, `carrier` |
| Optional `terminal_equivalence` | `terminal_pairs`: bounded list of code pairs | `airport` only; official hall/satellite equivalence |
| Optional `operator_equivalence` | `carrier_pairs`: bounded list of code pairs | `operator`, `carrier`; explicit affiliate mapping |

The session MUST leave a unique official carrier/route terminal assignment without flight-level confirmation `inferred`, with reason `unique_route_assignment`. It MUST keep that result in the separate conditional list even when it matches a strict terminal policy. Multiple assignments or material conflicts MUST remain unresolved. The session MUST NOT normalize halls, satellites or regional affiliates by their names alone. Newer equally authoritative observations supersede older ones only within the same scoped flight revision; foreign-revision history remains traceable and cannot erase the current flight's facts.

7. The session MAY supply a binding's optional `context` only from matching comparison evidence: `{"scope":{"direction":"outbound","date_pair":["2028-05-01"],"comparison_class":"business-continuous"},"primary_state":"conditional","primary_coverage_complete":false}`. For a round trip, `date_pair` MUST contain outbound and return dates. Primary state MUST be `confirmed`, `conditional` or `none`. The session MUST NOT invent closed primary coverage from an absent row or transfer a cabin-class absence into another class.
8. The session MUST inspect `routes`, `transfer_pairs`, each `connections` detail, `compliant`, `conditional`, `rejected`, `summary`, policy provenance and evidence history. It MUST report known rejection reasons before gaps. It MUST retain the route graph's own failures even when an individual transfer passes. A compliant transfer is not a compliant itinerary, fare, cabin or inventory claim. The session MUST use `summary` to show supplied coverage, unresolved/conditional/rejected counts, zero suppressed observations and the oldest/newest as-observed ages. Null ages mean there are no supplied observations, not fresh evidence.
9. The session MUST recheck selection, pre-handoff and monitored schedule changes. It MUST withhold the affected prior selection when `selection_invalidated` is true and obtain fresh scoped evidence. It MUST NOT treat `eligible_for_compliant_handoff` as authority to purchase or as proof of live availability. The operation neither persists a checkout selection nor invalidates one itself.

## What the results mean

| Result | Meaning and required action |
|---|---|
| Exit 0, `status: ok`, `decision: compliant` | Supplied transfer facts pass effective policy. The session MUST still check the containing route, fallback, freshness, inventory and selection recheck. |
| Exit 0, `decision: conditional` | Missing, inferred, conflicting, expired, wrongly scoped or provisional physical identity. The session MUST name `gaps`, retain the option separately and obtain only affected evidence; it MUST NOT call it compliant. |
| Exit 0, `decision: rejected` | A known hard failure wins even with missing facts. The session MUST retain every `reasons` entry; it MUST NOT let a through tag conceal compulsory reclaim. |
| Exit 0, `status: needs_input` | Intent/policy has material issues. The session MUST resolve `issues` without inventing policy approval; existing known failures still stand. |
| `next: collect_connection_evidence` | No binding exists for this graph pair. The session MUST obtain a scoped binding or retain the conditional gap. |
| `next: confirm_evidence` | The session MUST resolve listed fact gaps, including pending terminal confirmation, rather than rerun unchanged input. |
| `next: resolve_reasons` | The session MUST retain known failures and seek a genuinely different candidate or an explicit permitted policy change, not suppress evidence. |
| `next: close_primary_coverage` | A fallback is held/provisional. The session MUST resolve comparison coverage in the same direction, date pair and class. |
| `next: recheck_on_selection` | Supplied facts currently pass. The session MUST recheck on selection and before handoff. |
| `fallback: held` | A confirmed primary exists in this exact comparison. The session MUST keep the last-resort hub outside ordinary picks. |
| `fallback: provisional` | Coverage is absent/incomplete or primaries are only conditional. The session MUST label it provisional, not exhausted. |
| `fallback: released` | Matching primary coverage closed without a viable primary. The session MAY retain the fallback subject to its own checks. |
| `fallback: not_applicable` | This is not a last-resort transfer. The session MUST still inspect policy rejection and graph state. |
| `route_candidate: false` or `route_requires_resolution` | No containing graph path is a schedule candidate. The session MUST resolve route failures/gaps before recommending the journey, even if the transfer's own decision passes. |
| Exit 2, `blocked` | Malformed input, mismatched direction/intent, alias rather than canonical ID, unsupported scope/unit/zone, absent clock/revision for a bound pair, or budget overflow. The session MUST correct the input without private echoes or a validation bypass. |
| Exit 1, `failed` | Local I/O/state failure. The operator SHOULD diagnose it; the session MUST NOT report it as an airline rejection. |
| Exit 75 | A competing local operation prevented completion. The session MUST wait for that operation or report the evidenced contention; it MUST NOT claim a flight result. |

A nonstop has no transfer tests, but its graph, fare and cabin checks still apply. Default continuous-connection limits are 120–240 minutes inclusive, measured in UTC; applicable published minima can tighten them. Passport/security alone can pass with sufficient time and no reclaim, and the session MUST disclose those steps. Mandatory collection of checked bags vetoes even a protected through-tagged ticket. An explicit carry-on-only request removes only the bag tests, not protection, entry/transit, airside or new-check-in checks. Different operating airlines can pass at an ordinary hub; airport-specific rules may tighten terminal pairs and operating-carrier requirements. Airport relaxations do not override hard trip defaults without an explicit typed trip exception. Both international arrival categories are subject to the default no-terminal-change rule. Midnight crossings and daylight saving do not create a hotel-break exception.

The session MUST keep within 400 supplied segments, 400 through paths, 800 graph routes, 400 connection bindings, 32 observations per evidence field and 240,000 serialized output characters. For a bound failure, it MUST split by hub or ticket comparison while preserving both directions, nonstops, aliases and alternatives. An empty supplied graph or evidence list MUST NOT be called worldwide coverage. A synthetic dated-pair walkthrough validates this deterministic evidence contract; it MUST NOT be presented as live airline/airport verification or the live-source capability.

## Dropping down a level

The session MAY inspect the canonical segment observations, connection scopes, exact field gaps, superseded history and effective policy returned by this operation. For an actually unresolved schedule, it MUST open the [route procedure](../routes/GUIDE.md) before changing the graph. For a CLI failure, the operator SHOULD use [diagnostics](../../access/doctor/GUIDE.md). A manual continuation MAY obtain the named missing public statement only under the same already permitted channel and limits; it MUST record provenance and resubmit it, not replace engine evaluation with an assurance. Without such a channel, the session MUST request a sanitized supplied observation or report the blocked source. It MUST NOT open an unconstrained browser, authenticate, alter private storage/policy, use a deliberate hotel break as a same-day loophole, or infer legal entry approval. The traveler MUST confirm unresolved route-specific transit/entry requirements against official guidance without providing identifying documents to this operation.
