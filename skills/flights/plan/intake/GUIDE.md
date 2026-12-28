---
name: plan-intake
description: Open when a traveler wants to organize trip constraints. Teaches sanitized intake and private traveler review before pricing.
---
# Intake

A session working this leaf MUST also follow the [plan domain rules](../GUIDE.md).

## When to use

The traveler needs a planning brief or missing constraints resolved before research or pricing.

## Steps

1. A session MUST ask for origin, destination, travel dates or date range, adult and child counts, cabin and material constraints where not already supplied. It MUST reuse supplied constraints and ask only for missing information. The traveler MAY decline or leave any field unknown.
2. Once dates and child count are known, the session SHOULD open [Private traveler details](../travelers/GUIDE.md) during intake; it MUST do so before any party-specific availability or price query. That operation checks previously saved private travelers and lets the operator choose reuse, correction, **Use once**, **Save on this Mac** or forgetting locally. The session MUST NOT ask for names or birth dates in chat. Adults need no birth date for anonymous pricing. If dates are not yet resolved, the session MUST retain the gap and collect the necessary travel-date ages just in time before pricing, not guess or silently reuse old ages.
3. A session MUST return a compact brief distinguishing supplied requirements, preferences and unknowns. The artifact is a draft for the traveler, not an itinerary or a quote. It MUST keep per-day child ages distinct when a birthday crosses the journey.
4. A session MUST ask for clarification when a missing or ambiguous field prevents the next decision. If the traveler supplies source material, the session MUST re-route to [evidence inspection](../evidence/GUIDE.md) only when that is the next requested operation.

## What the results mean

| Result | Meaning | Required action |
|---|---|---|
| Required fields supplied | A draft brief can be made | The session MUST present the brief without claiming availability. |
| Missing or ambiguous field | The brief is incomplete | The session MUST label the gap and ask a targeted question; it MUST NOT guess. |
| Traveler declines a field | The field remains unknown | The session MUST retain the gap and stop if it blocks the requested decision. |
| Child details needed before pricing | Private review is required | The session MUST open [Private traveler details](../travelers/GUIDE.md), not collect birthdays in conversation. |
| Public research requested | Start with directed routes | The session MUST open [Dated network](../../search/network/GUIDE.md); intake itself makes no live observation. |
| Booking or paid commitment requested | Intake has no transaction authority | The session MUST explain the boundary and MUST NOT improvise a purchase, hold or account operation. |

## Dropping down a level

A session MAY manually review the traveler's sanitized constraints if the brief cannot be formed. The session MUST preserve uncertainty, request only missing non-identifying information and route private child details through [Private traveler details](../travelers/GUIDE.md). It MUST NOT scan for a substitute guide, request birthdays in chat or assume a live capability.
