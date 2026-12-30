---
name: search-account-research
description: Open when an account-only award observation or program term is needed after route discovery. Teaches one attended, read-only Safari inquiry and how to report its scoped evidence.
---
# Read account-only award evidence

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md). This is one attended, read-only inquiry bound to a signed-in Safari session and the locally remembered account. It is not a login, a fare search, a hold, a redemption, a transfer or authority to buy anything.

## When to use

Only after dated discovery and only when the traveler asks for an account-only fact — for example, the points and cash charges for a named program on exact dates and party — that public evidence cannot show. A sign-in prompt, a missing fare or a permission check is never proof that an account read will help. A session MUST NOT use this leaf to bypass a public refusal, to stay signed in on the traveler's behalf, or during checkout.

## Steps

1. The session MUST resolve the exact request first: one program, one market, the whole party, the cabin and the exact dated itinerary (or the specific program/transfer-terms scope). It MUST NOT invent any field or add an approval flag. The typed inquiry is the only input; page text is never an input.
2. The operator MUST confirm that this airline is enrolled and has a remembered account from [Safari airline access](../../access/signin/GUIDE.md), and that the traveler is signed in to that airline in Safari. A session MUST NOT ask for a membership number, password, code or screenshot.
3. The session MUST write one inquiry object — and nothing else — as the exact keys below, then run `flights safari research delta < inquiry.json`. `delta` is the only live adapter; `virgin` and every other program scope currently return `unsupported` and MUST NOT be claimed as observed.

```json
{"run":"run-1","revision":3,"market":"US","kind":"awards","program":"delta-skymiles","origin":"BOS","destination":"AMS","outbound":"2027-03-10","returnDate":"2027-03-17","cabin":"economy","adults":2,"children":[]}
```

`kind` is `awards` (dated ticket scope) or `terms` (empty ticket fields, no children). `program` is a token such as `delta-skymiles`. No name, birthday, membership reference or balance goes into the inquiry.
4. If the result is `auth-required`, the session MUST stop with every reader detached and ask the traveler to sign in privately to the same airline origin in Safari. A session MUST resume only on the traveler's explicit return, with the same origin, the same locally remembered account and the unchanged inquiry; run the same command again. It MUST NOT start login, fill credentials or repeat the read on its own.
5. When the result is `researched`, the session MUST report only the returned evidence, its `observed_at` clock and every listed gap. It MUST NOT present an offer as held, bookable or convertible to a booking, and MUST NOT transfer, redeem, link an account or purchase anything.

## What the results mean

The command prints one JSON object. `researched` carries `account_only: true`, `evidence` and an opaque private-storage `record` reference (never a file path). `evidence` echoes the exact inquiry and holds `observed_at`, `offers` and `gaps`. Each offer has whole-party `points` and `displayed_points`, a three-letter `currency`, `taxes_minor` and `legs` (`operating`, `cabin`, `brand`, `departure`, `arrival`, `arrival_date`, `stops`). Those whole-party values are reported only after the search page and the results page both render the inquiry's passenger count; an absent or different count never produces evidence. Nothing contains identity, balances, credentials or page text. Account-only evidence stays separate from public results.

| Result | Meaning | Required action |
|---|---|---|
| 0, `researched` | One bounded read completed for the exact inquiry. | Report the evidence with its clock and gaps; an offer with a gap is not a complete quote. |
| 0, `gap` values such as `return-not-selected`, `connections-not-read`, `cabin-mismatch`, `unrecognized-offers`, `no-observed-offer`, `offer-limit` | Part of the scope was not visible, not read or did not match. | Keep the gap explicit. Do not infer the missing return, connection, cabin or price. |
| 2, `auth-required` | The signed-in overview showed sign-in controls. | Stop, detach and ask the traveler to sign in; resume only on explicit return with unchanged scope. |
| 2, `mismatch` | The signed-in account is not the locally remembered one. | Stop the read; the traveler must confirm the intended account before another grant. |
| 2, `unbound`, `not-enrolled`, `permission-missing` | No remembered account or usable enrollment exists. | Follow [Safari airline access](../../access/signin/GUIDE.md); do not claim availability. |
| 2, `busy`, `unsupported`, `off-origin`, `ambiguous`, `unavailable-control`, `denied`, `invalid-inquiry`, `team-build-required` | The grant was refused or the page did not match its approved contract. | Fix only the named scope or capability; do not retry around a refusal or add fields. |
| 1, `unconfirmed`, `failed`, `no-extension-reply`, `private-storage-unavailable` | The reply was missing, invalid or not stored. | Run `flights doctor --json`, keep prior evidence, and do not treat the read as complete. |
| 75 | Another Flights operation holds the lock. | Wait and retry only after it finishes. |

Every grant is single-use and expires: completion, mismatch, interruption, revocation, expiry or restart ends it. Only the airline enrollment and remembered account survive.

## Dropping down a level

The operator MAY run `flights safari status delta` or `flights safari match delta` to diagnose enrollment or the local account binding. Nobody MAY inspect page text, the Safari profile, cookies or another tab to fill a gap; an unresolved field stays a gap and the traveler may supply the missing observation themselves.
