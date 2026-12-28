---
name: search-public
description: Open when a traveler wants public flight discovery, a seller search or a provider reference. Teaches scoped signed-out reads, missing evidence and safe stops.
---
# Read a public source

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## Steps

Before a party-specific availability search (`google-flights`, `kayak`, `condor` or `sas`), the session MUST use the [dated network](../network/GUIDE.md) and record a complete or explicit partial checkpoint. It MUST add `selection` to that site's payload with `network_id`, `outbound` and `return` path IDs from that checkpoint and boolean `include_reserve` (false unless the traveler specifically requested reserve pricing). This is a through search, not independent-ticket protection. The session MUST NOT use a broad search response to price deferred paths. A reference, undated `flightroutes` lead or published timetable needs no selection.

1. The session MUST confirm which named site, market, party, airports, dates and cabin the traveler wants to disclose. The session MUST NOT supply names, birth dates, accounts, URLs or arbitrary page text. If the browser is missing, the operator MAY [enroll the pinned runtime](../../access/browser/GUIDE.md). No personal profile is used.
2. The session MUST distinguish the public read from exact airline pricing or checkout. The operator MAY inspect `flights capabilities status --site SITE --json`. The session MUST use the `public` operation only for an enabled observed read. For an explicitly requested supervised trial the session MAY instead request `qualify-public`; this does not authorize unattended work. The traveler MUST review the actual disclosure and site restrictions in the local dialog. Delta restricts automation without written permission. Permission is not inferred from activation or from a read. The traveler MUST decide cookie prompts separately.
3. The session MUST use only the qualified session's `flights_public` tool with the [standard envelope](../../plan/GUIDE.md#shared-mechanics). The PATH command cannot initiate a live read. The session MUST stop on a missing channel or drift and ask the operator to restart after checking host and browser setup. The session MUST send only the requested site's payload. One request opens one visible isolated browser, limited to 80 navigation and control actions and 180 seconds. The operator MAY close the tab to cancel. No login, CAPTCHA handling, hold, terms acceptance or checkout is available.

For a US English round trip the session MUST use the exact fields in this synthetic payload. `children` contains ages on the travel dates, not identifiers. The session MUST resolve age changes first. Accepted ranges are 1–9 adults, children 2–17, at most nine travelers total. Site support can be narrower.

```json
{"schema":"flights/v1","operation":"qualify-public","request_id":"read-1","run_id":"sample","revision":1,"payload":{"site":"flightroutes","origin":"BOS","destination":"VIE","outbound":"2028-04-10","return_date":"2028-04-15","adults":1,"children":[],"cabin":"business","market":"US","locale":"en-US"}}
```

The session MUST choose `first` or `business` and keep the party intact. Discovery sites are `flightroutes`, `google-flights` and `kayak`. The session MUST distinguish a failed query or an undated hub lead from a matched flight. A discovery estimate cannot substitute for an airline total. A session MUST include `duration-table` hubs in the search roster but MUST NOT infer dated operation or layover times from that table.

For `condor` the session MUST add `origin_city` and `destination_city` (the airline's lowercase English city slugs, e.g. `boston` and `frankfurt-main`). The session MUST use business, with child ages 2–11 if applicable. The traveler MUST review any privacy notice locally. The session MUST report only observed outbound details and the per-adult amount. A second cookie notice on the results page requires a separate local decision. For one matching card, the session MAY use the `legs` list for connections, local times and published equipment. A missing leg cabin or terminal remains unknown. With multiple cards it MUST retain `multiple-cards-detail-unverified` and inspect no unbound detail. It MUST exclude downgrades, defer two connections unless eligible through the network, reject longer routes and MUST NOT multiply a per-adult price into a party total, claim a return, or use an outbound card as proof of per-leg cabin. For `sas` the session MAY request a solo search; its results and cabin are unqualified. Google Flights and KAYAK currently stop without verified fare extraction.

For a dated segment the session MUST send `site: flyteam`, `market: US`, `locale: en-US`, `origin`, `destination` and `date` (ISO departure day). The session MUST preserve arrival rollover, aliases, terminal leads and aircraft separately. The session MUST verify operators, technical stops, times and terminals with the carrier or airport before treating this third-party timetable as confirmation.

For a published reference the session MUST use only `site`, `market: US` and `locale: en-US` with `delta` (A350-900 seat specifications), `virgin-atlantic` (A350-1000 cabin references), `british-airways` (baggage allowance rule), `heathrow-lodge` (room starting rates) or `fastlane` (per-vehicle airport tariffs). For `heathrow` the session MUST also include `flight` (displayed marketing code and number), `terminal` (string 2–5), `direction` (`arrivals` or `departures`) and `date` (airport-local ISO date). The live airport board is not a future timetable.

## What the results mean

| Result | Meaning and action |
|---|---|
| `ok` | The session MAY use only the returned `results` for their stated scope and observation time. The session MUST preserve the site, adapter, query, reasons and gaps. This never closes route coverage. |
| `partial` | The session MUST retain returned leads separately and record missing branches, including search errors. A request is not proof that the site used the requested criteria. |
| `blocked` | The session MUST stop that source. For enrollment or drift the operator SHOULD check diagnostics. On refusal, changed controls, unsupported scope, cancellation, budget or a challenge the session MUST identify the manual boundary and MUST NOT retry automatically. |
| Tool unavailable, channel closed or busy | The operator SHOULD check diagnostics or finish the competing operation. The session MUST NOT claim an observation. |

An exact replay returns history, not a refresh. The session MUST use a fresh request ID for a new read. A session MUST NOT treat a fleet plan as a dated configuration, a baggage allowance as through-check, a base tariff as a total, or a room name as occupancy evidence. Estimated and actual clocks are not scheduled times.

A session MUST report the observed stop signal, not assume a remedy. A visible password or one-time-code field, login prompt or account indicator ends the anonymous read. Only `login-required` describes an explicit sign-in requirement for the requested information. A verification frame, widget or message is not proof a password would help. `access-denied-message`, `rate-limited` and `http-403` stop that site. `http-5xx` codes and `seller-technical-error` mean a service error, not a lack of seats. A scope mismatch means the selected flight or party could not be verified. The session MUST NOT automatically retry, bypass a control, or sign in to fix any of these stops.

## Dropping down a level

The operator MAY [disable a site or inspect support](../../access/capabilities/GUIDE.md). The traveler MAY inspect a source manually in their own browser. The session MUST label manually supplied facts as such and MUST NOT substitute a generic browser tool, an unapproved URL or another profile. Only the traveler may purchase.
