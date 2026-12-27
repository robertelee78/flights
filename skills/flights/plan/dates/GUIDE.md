---
name: plan-dates
description: Open when a trip's dates, destination nights, age window or deadline needs clarification or adjustment. Teaches bounded paired expansion without provider access.
---
# Expand travel dates

A session working this leaf MUST also follow the [plan domain rules](../GUIDE.md).

## Steps

1. The session MUST use `dates` with the [shared request format](../GUIDE.md#shared-mechanics). It MUST supply the sanitized `request` and optional supplied `policy` accepted by [trip intent](../intent/GUIDE.md), `zones` containing the origin and destination IANA zones, and `evaluation_date` as the origin-local ISO calendar date. It MUST NOT substitute the device's time zone, omit travelers, supply names or birth dates, or treat an expansion as airline availability.

This complete synthetic call describes fixed ticket dates, not an arrival deadline:

```json
{"schema":"flights/v1","request_id":"dates-a","operation":"dates","run_id":"dates-run","revision":1,"payload":{"request":{"origin":"AAA","destination":"BBB","outbound_date":"2027-04-10","return_date":"2027-04-17","trip_type":"round_trip","date_mode":"exact","anchor_kind":"home_departure","party":[{"traveler_ref":"adult-a","age_outbound":35,"age_return":35}],"point_of_sale":"US","currency":"USD","required_bags":{"checked_per_traveler":1,"cabin_per_traveler":1}},"zones":{"origin":"America/New_York","destination":"Europe/Amsterdam"},"evaluation_date":"2027-01-01"}}
```

2. The session MUST distinguish `anchor_kind: home_departure` from `destination_arrival`. It MUST preserve an exact anchor and any hard bounds. A flexible request without `date_window` uses calendar offsets −10 through +10 inclusive, shifting outbound and return anchors together: 21 seeds, not an independent grid. A custom `request.date_window` contains nonnegative `before` and `after`, each at most 366. The session MUST resolve `exact_anchor_conflict` rather than treating a nonzero window as permission to move an exact date.
3. For shifted travel dates, the session MUST provide verified sanitized age windows or resolve `age_window_unverified`. Optional `age_boundaries` is a list of objects with `traveler_ref`, inclusive ISO `valid_from` and `valid_through`, integer `age` on `valid_from`, and `changes`. Each change contains ISO `on` and the incremented `age`, in increasing date order. An empty `changes` explicitly confirms no age change throughout that supplied window. The session MUST use only the travel-window coverage necessary for the request, never a birth date. An anchor age alone is usable only on that exact departure date, not on shifted dates. The session MUST check carrier rules when `age_changed_verify_carrier_rules` is disclosed; no universal child fare threshold is assumed.

```json
{"age_boundaries":[{"traveler_ref":"adult-a","valid_from":"2027-03-31","valid_through":"2027-04-27","age":35,"changes":[{"on":"2027-04-12","age":36}]}]}
```

4. When checking a supplied itinerary, the session MUST attach its dated schedule facts as `paths`, at most sixteen templates. Each has an opaque `path_ref`, an `outbound` list of one or two actual flight segments and, when known for a round trip, a `return` list. Each segment has an opaque evidence `source`, `departure` and `arrival`. Each event contains integer `day_offset` (−2 through 14, relative to that direction's local departure date), IANA `zone`, optional `time` in `HH:MM`, and optional numeric UTC `offset` in signed `HH:MM`. The first departure has offset day zero. Endpoint zones MUST match `zones`; connected events MUST share the hub's zone. The session MUST use a template only for dates where its schedule facts apply and MUST reprice every adjusted date pair; this operation does not establish service on a date.

```json
{"paths":[{"path_ref":"path-a","outbound":[{"source":"schedule-a","departure":{"day_offset":0,"time":"08:00","zone":"America/New_York"},"arrival":{"day_offset":1,"time":"21:00","zone":"Europe/Amsterdam"}}],"return":[{"source":"schedule-b","departure":{"day_offset":0,"time":"12:00","zone":"Europe/Amsterdam"},"arrival":{"day_offset":0,"time":"18:00","zone":"America/New_York"}}]}]}
```

The session MUST retain the returned local date, clock, offset, zone, UTC instant and source for each event. A unique IANA offset is resolved per date, not by adding 24-hour UTC periods. A provider offset can choose either occurrence of an ambiguous local time. Missing clocks, ambiguous times without a usable offset, nonexistent times and offsets inconsistent with the zone remain unresolved; the session MUST NOT invent them. `-00:00` is not an assertion of UTC.

5. For an explicit stay, the session MUST supply `request.nights` and inspect each candidate's destination-local `arrival_date`, `return_date` and `nights`. With an overnight path, the engine tries departure earlier to keep the original return, and return later to keep the original departure, inside the approved anchor windows. It deduplicates accepted path/date pairs and retains their `seed_offsets` and `adjustments`. The session MUST NOT equate a seed with permission to lose a destination night, or equate one local calendar night with 24 hours. Without a nights requirement the engine keeps the shifted ticket dates and reports actual nights where arrival is known. Without a path it discloses `actual_destination_nights_unknown`. The session MUST report `near_midnight_short_stay`, including `destination_stay_minutes`, when returned.
6. For a deadline, the session MUST supply `request.hard_bounds`, each with `direction` (`outbound` or `return`), `kind` (`arrival_before`, `arrival_after`, `departure_before` or `departure_after`), a dated offset timestamp `at` and its matching IANA `zone`. Bounds are inclusive and evaluated as UTC instants. Known wrong dates are excluded even when a clock is missing; a same-date clock gap remains `hard_time_unverified`. A destination deadline MUST NOT be replaced by a flight-duration estimate. A destination-arrival anchor can imply departure on the previous local day, which still clips against the origin-local `evaluation_date`.
7. If sale dates are known, the session MAY provide `horizons`, keyed by `outbound` and/or `return`, each containing inclusive local departure dates `first` and `last`. It MUST report `unavailable` independently of `clipped`. A horizon never silently removes an approved seed or candidate: `before_sale_horizon` and `after_sale_horizon` name missing date coverage, not a finding of no flights. The session MUST disclose all missing days, including days also excluded for a separate date constraint.
8. The session MUST inspect `issues`, per-candidate `unresolved`, `clipped`, `unavailable` and `counts` before using the expansion. `counts.unresolved` counts candidates with open details; `counts.issues` counts global issues. It MUST preserve the resolved request and policy snapshot, and create a new plan for a date or party change rather than modifying an active plan implicitly.

## What the results mean

| Result | Meaning and required action |
|---|---|
| 0, `ok` | The deterministic expansion completed. The session MUST still report exclusions, sale gaps and disclosures. Zero candidates means every supplied combination was excluded, not that every airline was searched. |
| 0, `needs_input` | A request issue or candidate detail remains open. The session MUST resolve the named fields before pricing that candidate; it MUST NOT assume an age, clock, deadline or stay length. |
| `fixed_nights_conflict` | Exact anchors and supplied arrival facts cannot preserve the requested stay. The session MUST ask which material requirement may change; it MUST NOT shorten the trip or move an exact anchor. |
| `clipped` rows | A combination fails `past_departure`, `outside_approved_window`, `exact_anchor_conflict`, `hard_bound_violation`, `negative_destination_nights`, `return_precedes_departure`, `return_precedes_destination_arrival` or `nonpositive_path_time`. The session MUST retain all returned reasons and MUST NOT retry with relaxed constraints silently. |
| Candidate time gaps | `time_missing`, `ambiguous_local_time`, `nonexistent_local_time`, `offset_zone_mismatch` and `hard_time_unverified` require corrected dated evidence. The session MUST keep those candidates separate from resolved ones. |
| Candidate age/stay gaps | `age_window_unverified`, `departure_date_unverified` or `destination_nights_unverified` require the missing sanitized age coverage or path. The session MUST NOT reuse the anchor age outside its known date. |
| 2, `blocked` | Malformed, unsupported or private input was refused. The session MUST correct the typed fields without echoing private input. |
| 1, `failed`, or 75 | The operator SHOULD use the installed CLI diagnostics or allow the active writer to finish, respectively; neither establishes an expansion result. |

## Dropping down a level

The session MAY correct only the affected sanitized field, obtain a dated provider offset, or request a bounded age window from the traveler, then repeat `dates` with a fresh request ID. It MAY use [diagnostics](../../access/doctor/GUIDE.md) for an unavailable local operation. It MUST NOT inspect private storage, infer a birth date, read airline accounts, bypass an unresolved time, or shrink the window to hide a sale gap. The Python interface is `flights.dates.expand(payload)`; malformed input raises `DateError`, while material missing or conflicting choices return `status: needs_input`.
