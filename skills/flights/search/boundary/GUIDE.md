---
name: search-boundary
description: Open when adjacent same-day flights use independent tickets. Teaches scoped step timelines, airline cutoffs, conditional feasibility and missed-connection exposure without weakening protected-ticket checks.
---
# Check an independent ticket boundary

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## Steps

1. The session MUST distinguish `same_day_independent` from protected transfers and deliberate overnight breaks. It MUST use operation `boundary` only for continuous onward travel on two separate ticket partitions; crossing midnight alone does not create a deliberate night. It MUST retain continuous-ticket checks inside each partition and hotel checks across an intentional night. It MUST NOT infer protection from an airline, alliance, cart or locator.
2. The session MUST submit the [typed envelope](../../plan/GUIDE.md#shared-mechanics) with payload exactly `intent`, `boundary`, `evidence`, `evaluated_at`. `intent` is the sanitized request and optional policy snapshot, not an asserted effective policy. The session MUST supply an explicit UTC clock. An operator MAY submit an envelope over stdin to `flights local`; a restricted session MUST use its typed local operation. This complete synthetic envelope has no facts and returns `decision: conditional`, not an airline rejection or verified connection:

```json
{"schema":"flights/v1","operation":"boundary","run_id":"synthetic-run","revision":1,"request_id":"boundary-check","payload":{"intent":{"request":{"origin":"AAA","destination":"BBB","outbound_date":"2027-04-10","trip_type":"one_way","date_mode":"exact","anchor_kind":"home_departure","point_of_sale":"US","currency":"USD","party":[{"traveler_ref":"adult-a","age_outbound":40}],"required_bags":{"checked_per_traveler":1,"cabin_per_traveler":1}}},"boundary":{"id":"independent-a","direction":"outbound","arrival_ticket":"ticket-a","departure_ticket":"ticket-b","date_pair":["2027-04-10"],"comparison_class":"business-independent","arrival":{"segment":"leg-a","flight_revision":"r1","travel_date":"2027-04-10","airport":"CCC","at":"2027-04-10T08:00:00+00:00","zone":"UTC"},"departure":{"segment":"leg-b","flight_revision":"r1","travel_date":"2027-04-10","airport":"CCC","at":"2027-04-10T10:00:00+00:00","zone":"UTC"}},"evidence":{},"evaluated_at":"2027-04-10T07:30:00Z"}}
```

3. The session MUST bind `boundary` to exactly `id`, `direction`, distinct `arrival_ticket` and `departure_ticket`, `arrival`, `departure`, `date_pair`, `comparison_class`. A round trip uses both comparison dates; a one-way uses one. Each event MUST contain canonical physical `segment`, `flight_revision`, departure-local `travel_date`, `airport`, offset-bearing `at` and matching IANA `zone`; optional `marketing_carrier` is not the operator. The session MUST change affected flight revisions after a schedule change. It MUST NOT reuse reverse-direction or other-ticket evidence.
4. The session MUST supply each `evidence` field as one typed fact or a nonempty history of at most 32 facts. Each fact has exactly `value`, `unit`, `source_kind`, opaque `locator`, epoch-second integer `observed_at`, `confidence`, `scope`, and optional epoch-second `valid_until` and opaque `reason`. Confidence MUST be `confirmed`, `inferred`, `unknown` or `conflicting`; unknown/conflicting values MAY be null. The session MUST use this scope shape, not protected-transfer `scope.ticket`:

```json
{"boundary":"independent-a","direction":"outbound","tickets":["ticket-a","ticket-b"],"segments":["leg-a","leg-b"],"party":["adult-a"],"market":"US","access":"sanitized","travel_date":"2027-04-10","flight_revisions":{"leg-a":"r1","leg-b":"r1"}}
```

For `arrival_terminal`/`arrival_operator`, the scope MUST instead contain only the arrival ticket, segment, revision and flight date. Departure terminal/operator facts MUST similarly cover only the departure side. Every other field MUST cover both ordered-boundary tickets and flights, using the arrival flight's departure-local date. The scope MUST match the boundary ID, direction, whole party and point of sale; `access` MUST be `public` or `sanitized`. A locator MUST NOT contain a private URL or traveler identity. The session MUST reuse a locator only for revisions of the same source statement and distinguish independent official statements with different locators. Histories retain superseded, stale and conflicting observations; an unknown observation cannot erase a confirmed veto. Newer equally sourced/confident observations supersede older ones only within the same locator, scope and flight revision.

| Evidence | Typed values and applicable sources |
|---|---|
| `arrival_terminal`, `departure_terminal` | Unit `terminal`, official uppercase code; `airport`, `operator`, `carrier`. Confirmed reason MUST be `dated_flight_detail` or `single_terminal_map`; an inferred route assignment stays conditional. |
| `arrival_operator`, `departure_operator` | Unit `carrier`, operating-carrier code; `operator`, `carrier`, `seller`. |
| `arrival_type` | Unit `arrival_type`: `domestic`, `shared_border`, `international`; `airport`, `border`, `operator`, `carrier`. |
| `minimum_minutes` | Unit `minutes`, integer 0–1440; `airport`, `operator`, `carrier`. The session MUST establish the applicable published minimum; zero means an evidenced absence of a higher minimum, not missing work. |
| `bag_disposition` | Unit `bag_disposition`: `through_checked`, `reclaim_recheck`, `no_checked_bags`; `seller`, `operator`, `carrier`. Checked-bag requirements MUST still be met. |
| `mandatory_reclaim` | Unit `boolean`; `airport`, `border`. False MUST have reason `official_direction_rule` or `preclearance_exemption`. |
| `through_check` | Unit `boolean`; `seller`, `operator`, `carrier`. A `through_checked` disposition MUST also establish true with reason `applicable_through_check_rule` covering both tickets/carriers. Mandatory reclaim wins over a through tag. |
| `entry_eligible`, `transit_eligible` | Unit `boolean`; `border` only. Landside movement, reclaim or new check-in requires entry evidence; an airside transfer requires transit evidence. The session MUST NOT give legal entry assurance. |
| `airside`, `border_control`, `security_screening` | Unit `boolean`; `airport`, `border`. |
| `new_check_in` | Unit `boolean`; `airport`, `operator`, `carrier`, `seller`. This means a required new landside check-in. |
| `ground_movement` | Unit `movement`: `none`, `walk`, `airside_bus`, `landside`; `airport`. |
| `deplane_minutes`, `border_minutes`, `reclaim_minutes`, `movement_minutes`, `check_in_minutes`, `recheck_minutes`, `security_minutes`, `gate_minutes` | Unit `minutes`, integer 0–1440; `airport`, `operator`, `carrier`; reason MUST be `conservative_step_time`. The session MUST supply applicable conservative durations, including queues and walking, for the actual family/party and process; it MUST NOT substitute generic two-hour arithmetic. |
| `check_in_cutoff_minutes`, `bag_drop_cutoff_minutes`, `boarding_cutoff_minutes` | Unit `minutes`, integer 0–1440 before departure; actual `operator` or `carrier` evidence. Boarding is always required; check-in and bag-drop cutoffs are required when those processes apply. |
| Optional `carrier_valid` | Unit `boolean`; `seller`, `operator`, `carrier`; confirmed false vetoes. |
| Optional `terminal_equivalence`, `operator_equivalence` | Units `terminal_pairs`/`carrier_pairs`; bounded code pairs from `airport` / `operator` or `carrier`, respectively. The session MUST NOT infer equivalence from names or marketing aliases. |

5. The session MUST inspect every `reasons`, `gaps`, `risks`, `timeline`, `cutoffs`, `summary`, policy provenance and retained evidence entry. The engine applies an inclusive 120-minute elapsed floor or a higher effective/published minimum, using UTC instants. There is no default four-hour ceiling. An explicitly supplied hard maximum still applies; a long gap otherwise stays visible with `long_gap_comfort_penalty`. The retained effective-policy snapshot includes protected defaults, but `explicit_maximum_minutes: null` means its inherited 240-minute limit is not applied here. Airport exclusions, effective terminal-pair/no-change rules and same-operator restrictions still prune.
6. The session MUST evaluate the sequential timeline: deplane → border → reclaim → movement → check-in → recheck → security → gate, omitting only evidenced unnecessary steps. Durations MUST include movement/queues within each step without assuming parallel family tasks. Deplaning and gate access always need timings. Multiple applicable minima, conservative times and cutoffs combine by maximum. Completion at an airline cutoff is inclusive. Known insufficient time, airport change, entry/transit ineligibility and missed cutoffs reject even when other evidence is missing. Reclaim/recheck, lack of protection and new check-in are costs and disclosed risks, not automatic vetoes in this class. An explicit carry-on-only intent removes only bag steps, not entry, check-in or security.
7. The session MUST preserve separate protected, independent and intentional-night alternatives. It MUST disclose missed-connection exposure, onward-ticket/recovery costs, entry, bag handling, security, actual cutoffs and usable delay margin. It MUST retain rejected and conditional details rather than erase a discovered route. It MUST obtain an explicit traveler choice, revalidate on selection and before preparation, and use one-at-a-time handoffs. This operation grants no purchase, cancellation, booking or paid-commitment authority.

## What the results mean

| Result | Meaning and required action |
|---|---|
| Exit 0, `status: ok`, `decision: confirmed` | Supplied independent-boundary evidence passes. The session MUST still disclose `protected: false`, the floor-not-guarantee risk, obtain traveler choice and revalidate. Confirmed never means protected or guaranteed. |
| Exit 0, `decision: conditional` | A hard fact, scope, revision, freshness, step time or cutoff is unresolved. The session MUST name `gaps`, preserve the option separately and resolve only affected evidence; it MUST NOT recommend it as verified. |
| Exit 0, `decision: rejected` | A confirmed impossibility wins before unknowns. The session MUST retain all `reasons` and remaining gaps; it MUST NOT hide reclaim time or a missed cutoff to pass the floor. |
| Exit 0, `status: needs_input` | Material intent/policy issues remain. The session MUST resolve them without inventing a policy exception. |
| `timeline_complete: false`, null `required_step_seconds`/`usable_delay_margin_seconds` | Required durations/processes are not fully established. The session MUST NOT report known-step lower bounds as an actual usable margin. Null cutoff margins similarly do not prove feasibility. |
| `usable_delay_margin_seconds` | Minimum remaining margin across applicable check-in, bag-drop and boarding deadlines after required steps. The session MUST describe it as an as-observed estimate, not a guaranteed delay allowance. |
| `selection_invalidated: true` | Known failures or expired/conflicting/changed-revision hard evidence invalidate the prior selection. The session MUST revalidate affected evidence before continuing. |
| `next: resolve_reasons`, `confirm_evidence`, `traveler_choice_and_revalidation` | The session MUST respectively retain failures and seek another feasible option, resolve listed gaps, or obtain traveler choice and revalidation. It MUST NOT rerun unchanged data as a substitute. |
| Exit 2, `blocked` / Python `BoundaryError(ValueError)` | Malformed or unsupported sanitized input, units, scopes, zones or quantities. The session MUST correct input without bypassing validation or echoing private values. |
| Exit 1, `failed` | Local state/I/O failure, not airline evidence. The operator SHOULD diagnose it. |
| Exit 75 | Local contention. The session MUST wait for the competing operation or report the evidenced blockage, not claim a flight result. |

The session MUST show `summary` coverage, unresolved/conditional/rejected counts, zero suppressed observations and as-observed ages. Null ages mean no observations, not fresh evidence. `evidence` retains each field's provenance and superseded state. `eligible_for_protected_handoff` and `preparation_authorized` are always false. A successful boundary does not establish itinerary, cabin, seat, fare, inventory or live-source coverage.

## Dropping down a level

The session MAY inspect field-specific evidence issues, scope, policy provenance and the known-step timeline without recollecting unrelated data. The operator SHOULD use [diagnostics](../../access/doctor/GUIDE.md) for CLI failures. The session MAY request the named missing sanitized official statement under the existing permitted channel; it MUST NOT open a browser, sign in, change permissions or run an availability query on the authority of this calculation. In a source checkout, `tests.test_boundary.sample()` returns a complete synthetic `boundary` payload with confirmed feasibility and mandatory reclaim; developers MAY wrap it in the envelope above for a local consumer walkthrough. It MUST NOT be described as live airline or airport verification.
