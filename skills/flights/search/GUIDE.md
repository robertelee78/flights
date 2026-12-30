---
name: search
description: Domain for finding and evaluating flight evidence. Open to choose between public reads, schedule matching and fare assessment.
---
# Search evidence

Only the airline can confirm an actual offer. Local calculations do not verify airline inventory or reserve anything.

## Route

A session MUST open the file in the second column for the observed situation.

| Situation | Open |
|---|---|
| The traveler needs possible routes, connections or resumption before pricing | [Build the dated network](network/GUIDE.md) |
| A public airport or operator list needs checking | [Discover operators and schedules](rosters/GUIDE.md) |
| A public site or airport board needs checking | [Read a public source](public/GUIDE.md) |
| Supplied nonstops and one-stop routes need a stand-alone check | [Check supplied routes](routes/GUIDE.md) |
| An overnight room, transfer cost or usable rest window needs checking | [Overnight rest](rest/GUIDE.md) |
| The same-day onward flight is on another ticket | [Check a self-transfer](boundary/GUIDE.md) |
| Selected routes could be sold as through or separate tickets | [Design ticket partitions](partitions/GUIDE.md) |
| The traveler wants to price a selected ticket design | [Check ticket prices](ticket-prices/GUIDE.md) |
| Award seats, transfer terms or a mixed cash and points journey need checking | [Compare awards and cash](awards/GUIDE.md) |
| An account-only award observation on exact dates and party is requested after route discovery | [Account-only research](account-research/GUIDE.md) |
| Dated routes need terminal, bag and protection evidence | [Bind connection facts](connections/GUIDE.md) |
| Aircraft, cabin or dated seat maps disagree | [Resolve layout](layout/GUIDE.md) |
| The traveler needs sale alternatives or a missing-supplier recheck | [Inventory and gaps](inventory/GUIDE.md) |
| A total, ticket partition or fee needs checking | [Fare reconciliation](fares/GUIDE.md) |

## Rules for the whole domain

A session MUST distinguish supplied, inferred, conflicting and missing information. It MUST NOT use a route estimate as an airline offer, supply user identifiers, or imply that an observed price is held. The traveler alone makes a purchase.

## Request format

A session MUST follow the [typed operation contract](../plan/GUIDE.md#shared-mechanics) when using local calculations. The session MUST label the result as based on supplied data; a new fetch is not implied.
