---
name: search-network
description: Open when discovering, resuming or inspecting dated routes before pricing. Teaches directed network expansion, evidence checkpoints, paging and reserve decisions.
---
# Discover routes before fares

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## Steps

1. The session MUST start with the requested airport pair and local departure days, not a seller's offer list. Use one `network` [local envelope](../../plan/GUIDE.md#shared-mechanics) per action. Open one checkpoint per date pair per run and revision. Use `return_date: null` for one way. Example:

```json
{"schema":"flights/v1","operation":"network","run_id":"case-a","request_id":"start","revision":1,"payload":{"action":"open","trip":{"origin":"BOS","destination":"VIE","outbound":"2028-05-01","return_date":"2028-05-10"}}}
```

2. The session MUST retain the returned `network_id`. Use `action: status` with the same `trip` to recover it. All other actions below take `network_id` instead of `trip`. The session MUST inspect `action: page`, `section: gaps` and follow only the relevant [schedule reads](../rosters/GUIDE.md) with their own bounded permission. It MUST NOT load pricing, sign-in or checkout instructions for discovery. It MUST collect each direction independently, including both hub sets, hidden carriers, dated bridges, arrival-day and next-day departures. A through result can add a lead, never remove a path.
3. The session MUST use `action: extend` with new evidence only. Both `open` and `extend` accept optional `observations` (array of schedule `observation_id` handles in this run and revision), `zones` (IATA to verified IANA time zone), `segments` and `through` (supplied data, not automation proof). Use a fresh request ID for each action except exact replay. Example extension payload, substituting the actual checkpoint:

```json
{"action":"extend","network_id":"net-local","zones":{"BOS":"America/New_York","VIE":"Europe/Vienna"},"segments":[{"id":"a1","source":"timetable","origin":"BOS","destination":"VIE","date":"2028-05-01","departure":"2028-05-01T17:00-04:00","arrival":"2028-05-02T08:00+02:00","operating":"XX123","marketed":["YY421"],"stops":0}],"through":[{"direction":"outbound","source":"published","segments":["a1"]}]}
```

Use new short observation IDs, local minutes with offsets and actual intermediate stop counts. Unknown clocks, operating numbers or stop counts MUST be null. A through lead lists raw segment IDs in travel order, direction `outbound` or `return`. The session MUST verify each day against actual exceptions, not infer service from weekday or season alone. Refresh only changed reads. A new checkpoint supersedes the old one; the session MUST reassess affected eligibility and use a new revision for corrected manual facts.
4. While `progress` is `interrupted`, the session MUST use `action: resume` with a fresh request ID for another local block, or report the explicit partial checkpoint. No fresh site read occurs. Use `page` with `section` of `sources`, `edges`, `gaps`, `flights` or `paths`, starting at `offset: 0` and following `next_offset` until null. Each page holds at most 40 records. `inspect` takes `section` of `paths` or `flights` and one returned `id`. Resolve each path's `segments` through `flights`, preserving operating and marketed numbers, conflicting observations, equipment and terminal leads. The session MUST summarize choices and gaps, not paste the network into chat.
5. Only after this inventory or an explicit partial checkpoint exists MAY the session apply traveler constraints. Check all nonstop, one- and two-connection paths including different carriers. Keep the failed and uncertain ones visible. For a known hard exclusion, viable choice or unresolved check, use `action: assess`, `path_id`, `protection`, `finding` (`excluded`, `viable`, `unresolved`) and `evidence` (short source reference). Use `protected`, `same_day_independent`, `overnight_protected` or `overnight_independent` as applicable. A nonstop is protected for this test. The session MUST NOT mark missing prices, unresolved options or preferences as hard failures. A protection class is a search question, not verification of a ticket.
6. The session MUST check `action: pricing`, `path_id`, `protection`, `include_reserve: false` before expanding a price query. Set `include_reserve` true only when the traveler explicitly requests two-connection pricing. Keep separate checks per direction, date and protection class. No action here searches sellers, approves a read or buys anything.

## What the results mean

- `enumerated` covers combinations of the observations supplied, not every flight worldwide. `partial` identifies open work. An interrupted or blocked source is not a negative. The session MUST distinguish duty to check missing service from an actual dated cancellation or absence.
- `candidate` is a physical schedule, not confirmed protection, connection fit or a price. `unresolved` requires verification. `rejected` retains the reason. A new schedule or changed cabin requires rechecking the family fit before recommending it.
- `eligible: false` means hold that price query. A viable or still unresolved shorter option defers reserve work in its own class; coverage gaps leave a fallback provisional. A fresh eligible query still needs the separate qualified read and operator review. The session MUST NOT infer that an independent connection protects or replaces a through option.
- `historical` is a replay, not current work. A stale or foreign handle, invalid data or request conflict stops the action. The session MUST use `status` for the current checkpoint. On busy storage the operator SHOULD finish the other operation before resuming.

## Dropping down a level

The session MAY inspect a single flight or source, date, direction or gap. It MUST name what remains unknown and request only the affected evidence. It MUST NOT retry a refusal automatically, erase blocked branches, guess a time zone or use fare results to declare the route inventory complete.
