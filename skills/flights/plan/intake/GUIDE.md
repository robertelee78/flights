---
name: plan-intake
description: Open when a traveler wants to organize trip constraints. Teaches a sanitized manual intake.
---
# Intake

A session working this leaf MUST also follow the [plan domain rules](../GUIDE.md).

## When to use

The traveler wants a planning brief, not a live search or booking.

## Steps

1. A session MUST ask for origin, destination, travel dates or date range, party size, cabin and material constraints where not already supplied. The traveler MAY decline or leave any field unknown.
2. A session MUST return a compact brief distinguishing supplied requirements, preferences and unknowns. The artifact is a draft for the traveler, not an itinerary or a quote.
3. A session MUST ask for clarification when a missing or ambiguous field prevents the next decision. If the traveler supplies source material, the session MUST re-route to [evidence inspection](../evidence/GUIDE.md) only when that is the next requested operation.

## What the results mean

| Result | Meaning | Required action |
|---|---|---|
| Required fields supplied | A draft brief can be made | The session MUST present the brief without claiming availability. |
| Missing or ambiguous field | The brief is incomplete | The session MUST label the gap and ask a targeted question; it MUST NOT guess. |
| Traveler declines a field | The field remains unknown | The session MUST retain the gap and stop if it blocks the requested decision. |
| Live search or booking requested | This pack does not provide it | The session MUST explain the limitation and offer a sanitized manual continuation; it MUST NOT improvise a live operation. |

## Dropping down a level

A session MAY manually review the traveler's supplied text if the brief cannot be formed. The session MUST preserve uncertainty, request clarification and avoid private data; it MUST NOT scan for a substitute guide or assume a live capability.
