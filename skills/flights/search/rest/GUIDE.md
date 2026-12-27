---
name: search-rest
description: Open when evaluating a deliberate overnight connection. Teaches one-room occupancy, usable rest, return buffers and separate transfer pricing.
---
# Check the night between flights

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## Steps

1. The session MUST confirm that this is a deliberate overnight at one airport. It MUST use the dated arrival and onward departure, the actual party and approved hotel and transport rules. A session MUST NOT treat a midnight crossing alone as a hotel break.
2. The session MUST collect dated room and both ride observations from hotel and transport providers or private manual quotes. It MUST verify when the front desk and transport operate, entry feasibility, baggage disposition, access to necessities, bed setup, child restrictions, all taxes, fees and cancellation exposure. Unknown entry requirements require traveler confirmation, not legal advice.
3. The session MUST use the [standard envelope](../../plan/GUIDE.md#shared-mechanics), operation `rest`, with the following exact payload fields. Identifiers are short non-identifying labels, never links or names of travelers.

| Field | Value |
|---|---|
| `arrival`, `departure` | Each has `segment`, `flight_revision`, `travel_date` (flight's departure date), `airport`, `at` (local ISO timestamp with offset), `zone` (airport IANA zone). |
| `party`, `child_ages`, `bags`, `restraints` | Distinct traveler references, travel-age integers for children, bag count and number of required child restraints. |
| `market`, `currency`, `entry_allowed`, `overnight_essentials`, `baggage` | Point of sale, three-letter currency, two booleans or null and one of `through`, `collect`, `carry_on`, `unknown`. |
| `preferred`, `approved_properties`, `suite_required`, `allowed_modes` | `[property,category]`, list of other approved properties, boolean, list drawn from `hotel_car`, `large_suv`, `van`, `walk`, `shuttle`. A session MUST use one suite for a family requiring it. |
| `minimum_minutes`, `minutes` | Required minimum or null; object with `deplane`, `entry`, `baggage`, `hotel_pickup`, `checkin`, `checkout`, `airport_pickup`, `airport_target`, `checkin_cutoff`, `bag_cutoff`, `security_walk`. Each duration is a nonnegative whole minute count, a `[low,high]` range or null. Zero means verified unnecessary. |
| `options` | One to 32 alternatives described below. |

Each option has `property`, `category`, `suite` (boolean), `room_count`, `night` (ISO date of the reserved hotel night, which may precede late check-in), `available` (room availability for that date, boolean or null), `guests` (approved capacity or null), `child_ages` (accepted ages for this party or null), `beds_ok` (boolean or null), `available_at`, `last_checkin`, `checkout_by` (local dated offsets or null), `cancellation` (term code or `unknown`), `hotel` (price), `to_hotel` and `to_airport` (rides).

Each ride has `mode`, `operating` (verified at these times, boolean or null), `capacity`, `bags`, `restraints` (supported counts or null), `minutes` (transit duration or range, null if unknown) and `quote` (price). For walking the session MUST verify the usable path and hours. A session MUST NOT infer an included transfer.

Each price has `kind` (`manual` for a local quote, `hotel` for lodging or `ground` for either ride, including hotel cars), `locator` (opaque source reference), `observed_at` and `valid_until` (UTC epoch seconds; expiry may be null), `confidence` (`confirmed`, `inferred`, `unknown`, `conflicting`), `currency`, `total_minor` (whole-party minor units or null), `fees_included` (boolean or null). The session MUST use zero only for a verified inclusion or free service.

4. The session MUST recheck a price after 15 minutes or at its earlier supplier expiry. For an after-midnight arrival and departure on the same date, the session MUST use the preceding hotel night, an onward departure before local noon and explicit late admission; it MUST NOT assume that a missed check-in remains available. An ordinary overnight crosses exactly one local date boundary.

## What the results mean

- Exit 0: `options` preserves alternatives and reasons. `selected` indexes the first verified room package or is null. The session MUST distinguish `verified` against supplied facts from actual booking or a live guarantee. Preference order is the named room, another category at that hotel, then approved properties. For `pending_preference: true` the session MUST present the other property as provisional and resolve the preferred hotel first.
- A session MUST show both timeline bounds and use the conservative bound for eligibility. It subtracts the stricter of the airport target or the longer carrier cutoff plus security and walking time. Durations are elapsed minutes, including across clock changes.
- `conditional` requires the listed checks or explicit preference decision; `rejected` cannot qualify. The session MUST NOT replace a rejected suite with multiple rooms. Missing costs keep `ground_and_hotel_minor` null; known components remain visible. The session MUST report the air price separately and recheck all amounts before handoff.
- Exit 2 requires corrected inputs, 1 requires local diagnostics, and 75 requires waiting for a competing operation. The session MUST NOT substitute an estimate or act on a failed check.

## Dropping down a level

The session MAY recompute each bound from the supplied minute ranges and compare each price with its own source. It MUST refer unresolved entry or operating restrictions to the traveler and the provider. The session MUST NOT reserve a room, ride or flight.
