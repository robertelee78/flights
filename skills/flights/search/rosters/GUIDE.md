---
name: search-rosters
description: Open when discovering connections or identifying who flies between airports before pricing. Teaches bounded directional route and carrier reads, schedule gaps and recovery.
---
# Discover who flies each leg

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## Steps

1. A session MUST begin with airports, dates and the service scope. It MUST gather each end's departure and arrival lists separately, repeating in reverse for a return. It MUST NOT start with a seller fare query or assume that a flight in one direction proves its reverse. It MUST NOT load seller, account or checkout procedures to look for routes. A published timetable is a schedule source, not a price search.
2. A qualified session MUST use `flights_public` with the [typed envelope](../../plan/GUIDE.md#shared-mechanics). Use `rosters` for observed site and kind pairs. Only for an explicitly requested attended trial MAY the session use `qualify-rosters`. The operator MAY inspect `flights capabilities status --site SITE --kind KIND --json`. The operator MUST review the whole scope on this Mac; the session cannot provide confirmation, enable a site, make a cookie choice, or answer a location or account prompt. It MUST stop if the scope changes.
3. The session MUST supply an ordered `reads` list of 1–12 distinct queries, positive whole `max_reads` (at most 12), `max_actions` (at most 80 browser actions total) and `max_seconds` (at most 180 seconds). The trial is US English, signed out, one visible fresh context per read, no fares or passenger data. Example:

```json
{"schema":"flights/v1","operation":"qualify-rosters","run_id":"trip-a","revision":1,"request_id":"roster-1","payload":{"reads":[{"site":"flightconnections","kind":"departures","airport":"BGO","city":"bergen"},{"site":"flightconnections","kind":"arrivals","airport":"OSL","city":"oslo"},{"site":"flightsfrom","kind":"departures","airport":"BGO"}],"max_reads":3,"max_actions":20,"max_seconds":90}}
```

| Site and kind | Other fields |
|---|---|
| `flightconnections` · `departures` or `arrivals` | `airport` (uppercase IATA), `city` (the site's lowercase city slug without the airport suffix) |
| `flightsfrom` · `departures` | `airport` only; a departure roster cannot certify arrivals |
| Either directory · `carriers` | `origin`, `destination` for one directed nonstop edge |
| `flyteam` · `schedule` | `origin`, `destination`, `date` (ISO local departure day) |

4. The session MUST retain every `observation_id`, its source and time; compare unique directed airports with the advertised count and cross-check a second publisher. It MUST obtain the separate `carriers` list for incomplete operators, not extrapolate the first logo. For an edge without carrier evidence, the session MUST record a gap. It MUST check both sides of each hub and dated third-leg bridges, retaining seasonal and next-day work. An advertised route or codeshare is not proof of a nonstop service, cabin, protection or ticket availability.
5. To inspect only the relevant page, the session MUST send `roster-page` with `payload: {"observation_id":"…","offset":0}` on the same run and revision. The session MUST use `next_offset` until null for a full list. Pages hold up to 40 records. A session MUST label these reads historical, never treat paging as a refresh and never paste whole rosters into chat.

6. Once observations exist or a gap stops a read, the session MUST [update the dated network](../network/GUIDE.md) with the available handles for this run and revision. It MUST keep season notices at their reported scope, not assign an edge notice to every carrier.

## What the results mean

- `ok`: requested roster evidence was returned. The session MUST distinguish the date-independent directory from a confirmed operating flight. The session MUST NOT claim worldwide completeness or a known price.
- `partial`: the session MUST show observed versus advertised counts, missing carriers, and `pending` and `gaps` indexes (zero-based). Empty, incomplete or blocked results cannot prove no service. A `no-scheduled-flights` observation concerns one publisher and one day only. The session MUST retain differing source claims.
- `blocked`: the session MUST stop on a refusal, denied site, drift, permission request or unsupported controls. The operator MAY check enrollment or restore a disabled site using the [capability guide](../../access/capabilities/GUIDE.md). Qualification and normal reads are different operations. The operator MAY close a tab to cancel.
- Replaying a submitted batch returns its checkpoint, not a new grant. After interruption or a budget stop the session MUST use a fresh request ID and fresh operator confirmation for the remaining reads only. It MUST NOT automatically retry an access denial. A changed request requires its own ID. A closed channel or failed confirmation is not proof of a read.

## Dropping down a level

The session MAY inspect a single stored observation or ask for a missing city slug or sanitized timetable. It MUST keep that supplied observation separate from automation proof. The session MUST NOT bypass a challenge, open an uncontrolled browser, replay network requests or query prices to fill a schedule gap.
