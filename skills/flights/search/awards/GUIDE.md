---
name: search-awards
description: Open when comparing whole-party cash, award or mixed-ticket alternatives. Teaches program relationships, indicative Amex funding terms and evidence gaps without transactions.
---
# Compare awards and cash

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md). This is supplied-evidence research, not live qualification, a booking, a transfer instruction or authority to access an account. Account-only award observations MUST come only from the separate [account research](../account-research/GUIDE.md) procedure.

## Steps

After [dated discovery](../network/GUIDE.md), the session SHOULD check public program evidence. In a qualified session use `flights_public` operation `partners` (observed read) or `qualify-partners` (explicitly requested attended trial), with payload exactly `{"network_id":"net-local","site":"virgin-atlantic"}` replacing the handle and choosing `delta`, `virgin-atlantic` or `amex`. Each read requires separate local confirmation. No trip, name or account goes to the directory. The operator MAY inspect `flights capabilities status --site SITE --kind partners --json`. This capability is a public directory read only.

The session MUST retain the source `reference`, clock and locator. To combine `program-roster` results, use one `market` and concatenate only `edges`, `coverage` and `gaps` for distinct sites. Keep `listed_members` for further research, not as evidence of redemption rights. Missing benefits, unknown validity, login prompts, permissions or site stops remain gaps. No live award inventory or current transfer terms have been qualified. The session MUST NOT infer that an authentication challenge requires credentials or repeat a blocked read. The traveler MAY supply sanitized program evidence from their own session. Exact request replay returns historical information.

1. The session MUST first resolve a retained physical plan and ticket design. It MUST use `awards` with `plan_id`, `design_id` and the payload below under the [typed request format](../GUIDE.md#request-format). The engine resolves trusted flights, traveler age-by-departure-date scope and complete ticket partitions; the session MUST NOT submit replacement flights or identities. It MUST retain missing regional or return tickets rather than presenting an incomplete long-haul award as the trip total.
2. The session MUST establish the applicable country's scoped roster from Delta SkyMiles, Virgin Atlantic Flying Club, their current redemption partners and all current Amex Membership Rewards airline transfer partners. It MUST retain market, source, verification date, terms, coverage and gaps. It MUST treat earning, redemption and bank-transfer relationships as different directed edges. A directory name, chart, cash seat or another program's award is not inventory. A session MUST NOT infer a current partner roster from this guide or silently hardcode one.
3. The session MUST supply a separate complete offer for each ticket. Every traveler on a flight MUST share the same ticket payment basis; mixed means award and cash tickets on successive portions, never splitting the party. For an award the session MUST use the selling program's own full-party dated observation, actual operating flight and selected marketing alias, per-leg cabin and brand, equipment status, age scope, availability and exact public booking path. A login-only offer MUST remain a `requires_login` gap; the session MUST NOT authenticate.
4. The session MUST disclose native program points separately from every tax, carrier surcharge and other cash fee. It MUST retain required bags and seat supplements at their actual scope. It MUST NOT value points implicitly, sum different programs, convert currencies without a separately supported dated conversion, or use cash-only savings alerts for awards. Cash-only, award-only and mixed rows MUST remain separate; per-ticket native currencies, programs and the ordered boundary vectors are part of the comparison class. One basis MUST NOT take another's picks, dominate or suppress it.
5. The session MAY supply current sourced transfer terms for an indicative full-funding calculation. It MUST supply the effective ratio, minimum, increment, actual eligibility, promotion status, timing range and every applicable fee. It MUST NOT assume a balance, bonus, eligibility, instant transfer, guaranteed inventory or reversibility. `promotion: "none"` and `fees: []` mean an observed absence, not missing research. The session MUST retain unknowns as null and explain any `funding[].reasons`.
6. Before any user-operated handoff the session MUST show evidence clocks, remaining gaps, full-party scope, separate-ticket exposure, and that a transfer can be irreversible and can arrive after inventory changes. Award portions remain research and user-operated handoff only until separately qualified. The session MUST NOT transfer, redeem, hold, link an account, cancel, buy or initiate any paid commitment. Every such traveler action remains outside this product.

## Payload and source adapter contract

The request payload has `plan_id`, `design_id`, opaque `market`, `roster`, `offers` and optional `transfers`. The engine strips the two retained IDs before calling the pure evaluator. All references MUST be opaque labels, not URLs, raw pages, names, birthdays, account information or session material. Monetary amounts are integer currency minor units, points are whole integers, timestamps are UTC epoch seconds and dates are ISO local days. Unknown amounts MUST be null, not zero.

### Airline and bank relationship records

A session or independently qualified public-source adapter MUST publish normalized evidence, not a live-coverage claim. Airline relationship sources and bank transfer sources are separate; cash-price qualification does not qualify either.

`roster` has exactly:

- `market`: the applicable country/market token, equal to the request market.
- `edges`: directed records `{id,kind,from,to,market,source_kind,locator,observed_at,verified_on,valid_until,confidence,terms,status}`. `kind` is `earning`, `redemption` or `bank_transfer`. A redemption destination is the exact uppercase operating airline designator (two or three alphanumeric characters), not a marketing carrier or alliance. Transfer destinations are program tokens. Source roots are `delta_skymiles`, `virgin_atlantic_flying_club` and `amex_membership_rewards`. Additional program tokens come from supplied current Amex airline-transfer edges, not a built-in partner list.
- `coverage`: records `{scope,members,complete,source_kind,locator,observed_at,verified_on,valid_until,confidence,terms,status}`. Required scope names are `delta_redemption`, `virgin_redemption` and `amex_airline_transfer`; `members` lists the corresponding outgoing relationship destinations. `complete` is a boolean limited to this market and supplied source scope. Missing scopes, incomplete pagination, stale relationships and unresolved terms remain gaps, never worldwide completeness.
- `gaps`: opaque labels naming blocked, missing or unfinished source work.

Evidence `source_kind` is `airline` for earning/redemption and `bank` for bank transfers. `confidence` is `confirmed`, `inferred`, `unknown` or `conflicting`; `status` is `current`, `changed` or `incompatible`. `terms` is an opaque versioned evidence label; `unknown` or `conflicting` is unresolved. `verified_on` MUST match the observation's UTC date. `valid_until` MAY be null when the source gives no supported validity bound; this yields `unknown_validity`, not an invented expiry or current eligibility. Adapters MUST NOT invent a dated term, eligibility or a deadline from a partner's name. The evaluator records supplied assertions; it never independently verifies a directory or source.

### Per-ticket offers

Each `offers` entry is `{ticket_id,payment,offer}` with `payment: "cash"` or `"award"`. A missing entry or null `offer` retains an unpriced ticket. Each non-null `offer` MUST use this exact schema:

- `id`: equal to the retained ticket ID; `segments`: exact ordered physical leg IDs.
- `seller`, `kind: "airline"`, `locator`, `observed_at`, three-letter `currency`, complete `party` reference list, `available` party seat count or null, whole-party `base_minor` or null, `displayed_minor` final cash total or null, `taxes_included` boolean, `fees`, `required`, opaque exact-offer `path` or null, `terms`.
- `terms` has `change`, `refund`, `bags`, `boarding`, `seats` and `restrictions` labels. Unknown/conflicting terms remain gaps.
- `flight_evidence`: ordered `{id,date,operating,marketed,cabin,brand,equipment}` per leg. `operating` and selected `marketed` alias MAY be null; `equipment` is `confirmed`, `unknown` or `conflicting`. The evaluator requires the retained operating identity, local date, marketing alias and premium cabin evidence, not a program's advertised cabin name alone.
- `party_ages`: `{traveler_ref:{ticket_departure_date:age_or_null}}` for every traveler on every ticket departure date. An adult's explicitly supplied unknown numerical age MAY be null; a child's missing age cannot qualify.
- `protection`: `protected`, `unprotected` or `unknown`; `inventory_changed`: boolean or null; `mandatory_costs_complete`: boolean or null.
- Optional `valid_until`, `confidence`, `requires_login` and `invalidated`. A current offer needs confirmed direct-airline evidence; a session MUST set login and invalidation flags honestly.

Each supplement in `fees` is `{id,kind,currency,amount_minor,quantity,included,applies_to,locator}`. `kind` is `bag`, `seat`, `suite` or `other`; `required` names all required line IDs. Equal repeated lines count once; a conflicting repeat, unknown amount or omitted required line blocks the total. `applies_to` MUST reference only this ticket, its legs or its travelers.

Award entries additionally MUST contain:

- `program`, `inventory_program`: the same selling program token; `offer.seller` MUST equal that program. A second program requires its own observation, even for identical flights.
- `points`, `displayed_points`: whole-party program points or null. A changed displayed amount blocks comparison.
- `cash_charges`: whole-party `{id,kind,currency,amount_minor}` lines, where `kind` is `tax`, `carrier_surcharge` or `other`. These cash lines MUST sum to `offer.base_minor`; required supplements are then added once. Charges MUST remain separately inspectable; they are never folded into points.
- `charge_coverage`: `{tax,carrier_surcharge,other}` booleans or null. An observed zero category may have no lines and true coverage; an unresearched category MUST be null, not silently free.
- `terms_changed`: boolean or null; `redemption_edges`: `{segment,edge_id}` binding every ticket leg to a current redemption edge from the selling program to its actual operating airline. Earning and bank-transfer edges never satisfy this requirement.

### Indicative funding

Each `transfers` record is `{edge_id,ratio,increment,minimum,eligible,promotion,delay,fees,source_kind,locator,observed_at,verified_on,valid_until,confidence,terms,status}`. It binds a current `bank_transfer` edge from `amex_membership_rewards` and the same terms version and market. `ratio` is `{bank_units,program_units}` with positive whole numbers or null. `minimum` and `increment` are positive bank-point units or null. `eligible` is boolean or null, and `promotion` is an observed opaque label, `none` or null. `delay` is `{min_seconds,max_seconds}`, each nonnegative or null. Each fee is `{currency,fixed_minor,per_increment_minor}`, each amount nonnegative or null; one line per native currency, with an observed empty list meaning no fee.

For complete current terms the evaluator calculates the bank units needed to fund all observed required points in that program, rounds up to the increment after applying the minimum, and preserves native fee totals. It does not subtract assumed balances. Incomplete or changed terms, missing eligibility, stale evidence or missing award points produce no funding number. Transfer fees are indicative funding costs, not payable ticket charges, and MUST NOT be added twice to the itinerary. The session MUST explain delay risk even for a sourced zero-duration range.

## Synthetic typed example

A session MAY use this fictional single-ticket example to understand the shape. The plan must already contain the referenced synthetic design: one `leg_demo` flight operated by `XX900`, marketed as `ZZ900`, departing `2030-05-01`, and one adult `p1` with an explicit null numerical age on that date. The session MUST replace evidence only with actually supplied observations, never submit these fixtures as live facts.

```json
{
  "schema": "flights/v1",
  "operation": "awards",
  "request_id": "award_demo_1",
  "run_id": "research_demo",
  "revision": 1,
  "payload": {
    "plan_id": "plan_demo",
    "design_id": "design_demo",
    "market": "US",
    "roster": {
      "market": "US",
      "edges": [
        {"id":"delta_xx","kind":"redemption","from":"delta_skymiles","to":"XX","market":"US","source_kind":"airline","locator":"synthetic_delta_terms","observed_at":1900000000,"verified_on":"2030-03-17","valid_until":1900003600,"confidence":"confirmed","terms":"demo_v1","status":"current"},
        {"id":"amex_delta","kind":"bank_transfer","from":"amex_membership_rewards","to":"delta_skymiles","market":"US","source_kind":"bank","locator":"synthetic_bank_terms","observed_at":1900000000,"verified_on":"2030-03-17","valid_until":1900003600,"confidence":"confirmed","terms":"demo_v1","status":"current"}
      ],
      "coverage": [
        {"scope":"delta_redemption","members":["XX"],"complete":false,"source_kind":"airline","locator":"synthetic_delta_directory","observed_at":1900000000,"verified_on":"2030-03-17","valid_until":1900003600,"confidence":"confirmed","terms":"demo_v1","status":"current"},
        {"scope":"virgin_redemption","members":[],"complete":false,"source_kind":"airline","locator":"synthetic_virgin_directory","observed_at":1900000000,"verified_on":"2030-03-17","valid_until":1900003600,"confidence":"unknown","terms":"unknown","status":"current"},
        {"scope":"amex_airline_transfer","members":["delta_skymiles"],"complete":false,"source_kind":"bank","locator":"synthetic_bank_directory","observed_at":1900000000,"verified_on":"2030-03-17","valid_until":null,"confidence":"confirmed","terms":"unknown","status":"current"}
      ],
      "gaps": ["synthetic_remaining_programs_unchecked"]
    },
    "offers": [
      {
        "ticket_id": "ticket_demo",
        "payment": "award",
        "program": "delta_skymiles",
        "inventory_program": "delta_skymiles",
        "points": 40000,
        "displayed_points": 40000,
        "cash_charges": [
          {"id":"tax_demo","kind":"tax","currency":"USD","amount_minor":2000},
          {"id":"surcharge_demo","kind":"carrier_surcharge","currency":"USD","amount_minor":5000}
        ],
        "charge_coverage": {"tax":true,"carrier_surcharge":true,"other":true},
        "terms_changed": false,
        "redemption_edges": [{"segment":"leg_demo","edge_id":"delta_xx"}],
        "offer": {
          "id":"ticket_demo","segments":["leg_demo"],"seller":"delta_skymiles",
          "kind":"airline","locator":"synthetic_full_party_offer","observed_at":1900000000,
          "valid_until":1900003600,"confidence":"confirmed","currency":"USD",
          "party":["p1"],"available":1,"base_minor":7000,"displayed_minor":7000,
          "taxes_included":true,"fees":[],"required":[],"path":"synthetic_exact_offer",
          "terms":{"change":"restricted","refund":"restricted","bags":"one","boarding":"priority","seats":"included","restrictions":"none"},
          "flight_evidence":[{"id":"leg_demo","date":"2030-05-01","operating":"XX900","marketed":"ZZ900","cabin":"business","brand":"synthetic_premium","equipment":"confirmed"}],
          "party_ages":{"p1":{"2030-05-01":null}},"protection":"protected",
          "inventory_changed":false,"mandatory_costs_complete":true
        }
      }
    ],
    "transfers": [
      {"edge_id":"amex_delta","ratio":{"bank_units":1,"program_units":1},"increment":1000,"minimum":1000,"eligible":null,"promotion":"none","delay":{"min_seconds":60,"max_seconds":172800},"fees":[],"source_kind":"bank","locator":"synthetic_funding_terms","observed_at":1900000000,"verified_on":"2030-03-17","valid_until":1900003600,"confidence":"confirmed","terms":"demo_v1","status":"current"}
    ]
  }
}
```

This example intentionally retains incomplete roster coverage and unknown transfer eligibility. With a matching synthetic retained plan and clock it can preserve 40,000 Delta points plus USD 7,000 minor units as observed ticket research, but MUST NOT claim complete program coverage or a usable funding amount. To describe a mixed journey, a session MUST add a separate retained cash ticket entry for the successive regional portion, with the complete whole-party cash offer schema above. It MUST NOT split `p1` or another traveler between payment types on the same flight.

## What the results mean

| Result | Meaning | Required action |
|---|---|---|
| 0, `current` | Supplied ticket and relationship observations are within their shorter clocks | The session MAY compare only within the exact payment/boundary class, MUST label supplied evidence and MUST disclose `coverage_gaps` and funding risks. This is not live inventory. |
| 0, `as_observed` | At least one otherwise usable observation passed its shorter clock | The session MUST show its age/deadline and refresh before a current recommendation. |
| 0, `lead` or `stale` | A ticket, party, program, charge or evidence requirement failed | The session MUST explain `reasons`, retain every partition and seek only affected evidence. A missing amount is not zero or unavailability. |
| 0, funding reasons or roster gaps | Ticket observations and research coverage are distinct | The session MUST disclose incomplete program coverage or blocked funding; it MUST NOT erase a usable observed ticket or infer a transfer. |
| 2, `blocked` | Invalid fields, unsafe references or a partition/age/quantity mismatch | The session MUST correct the sanitized input from original evidence or stop if it is unavailable. |
| 1 or 75 | Operation failed or is busy | The operator SHOULD inspect local diagnostics and retry only after the cause clears. |

`native_cash_totals` and `native_points_totals` retain a separate `unit`, `known_subtotal`, `complete`, `tickets` and `total` for every currency/program. The session MUST NOT present `known_subtotal` as a complete trip total. An unknown ticket payment basis prevents complete native totals. `tickets[].cash_charges` preserves tax/surcharge/other lines and `tickets[].lines` preserves ticket supplements. `comparison_class` includes the payment vector and exact boundaries. `roster.complete_within_scope` never means worldwide coverage. `funding` calculations never establish inventory, balances or account authority. `live_verified`, `review_verified`, `transaction_authority`, `account_action`, `savings_eligible`, `cross_basis_dominance` and `cross_program_sum` are false.

## Dropping down a level

The session MAY reproduce one program's points requirement and that ticket's separately itemized mandatory cash charges from the supplied seller observation. It MAY reproduce a funding ceiling with the sourced ratio and increment, without contacting an account. It MUST NOT reconstruct missing charges, substitute another program's availability, use a roster as a seat count, store raw airline content, or perform any transfer or redemption. A blocked public source remains a named gap; a session MUST NOT open account, login or checkout guides as a workaround.
