---
name: search-routes
description: Open when supplied schedules or through searches need matching. Teaches dated route enumeration and codeshare identity.
---
# Enumerate dated routes

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## Steps

1. The session MUST choose one date pair and collect the dated flights leaving each end and reaching the other. It MUST include independent through results, the arrival day and next local morning at each candidate hub. A session MUST NOT infer a dated service from a weekly pattern without checking season, weekday and exceptions.
2. The session MUST use `routes` with the [typed envelope](../../plan/GUIDE.md#shared-mechanics) and a payload like this one. `return_date: null` means one way.

```json
{"origin":"BOS","destination":"VIE","outbound":"2028-05-01","return_date":null,"segments":[{"id":"s1","source":"schedule","origin":"BOS","destination":"VIE","date":"2028-05-01","departure":"2028-05-01T17:00-04:00","arrival":"2028-05-02T08:00+02:00","operating":"XX123","marketed":["YY421"],"stops":0}],"through":[{"direction":"outbound","source":"seller","segments":["s1"]}]}
```

3. A session MUST give each observation a unique short `id` and a source label. It MUST preserve separate seller aliases as separate observations. A through path lists the original IDs in travel order for `outbound` or `return`; its legs MUST also appear in `segments`. `date` is local departure day. The session MUST use local minutes with UTC offsets, two-character carrier codes plus flight numbers, and actual intermediate `stops` within a service. It MUST use null for unresolved clocks, operator or stop count and an empty list for absent marketing numbers. A schedule change requires a new revision, not reuse of a stale observation.
4. The session MUST check both directions and the full `routes` list, retaining every reason. It MUST use the `segments` index to resolve canonical IDs and original `observations` to recover source and marketed numbers. Original through paths preserve the submitted aliases. A session MUST separately check transfer, cabin, ticket, seat and price evidence before recommending any option.

## What the results mean

- Exit 0, `candidate`: a dated nonstop or one connection, including a domestic hub or next-morning continuation. The session MUST NOT treat this as proof of protection, a compliant transfer or available inventory.
- Exit 0, `unresolved`: the session MUST recheck unknown or conflicting facts. Unknown physical identities are not combined.
- Exit 0, `rejected`: the session MUST retain failures including a technical stop, wrong day, airport change, impossible timing or extra connection. `coverage: supplied-only` never proves worldwide coverage, even with an empty result.
- Exit 2: the session MUST correct the input or bound the search without losing branches. At most 400 segments, 400 through paths, 800 distinct routes and 240,000 output characters per batch are accepted. The session MUST split by hub and retain both sides, nonstop services and all aliases. Exit 1 or 75 requires local diagnostics or completion of a competing operation, not a negative flight claim.

## Dropping down a level

The session MAY compare original observation IDs with each physical segment and [check a transfer](../../plan/transfer/GUIDE.md) independently. It MUST NOT turn unrelated segment fares into a through fare or discard a path because another source omitted it.
