---
name: search-layout
description: Open when a dated operating flight needs its sold cabin or seat-plan variant resolved, or equipment evidence changes. Teaches supplied-evidence layout evaluation without live reads or seat selection.
---

# Resolve a dated aircraft layout

A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).

## When to use

The session MUST use `layout` to distinguish sold cabin, scheduled equipment and verified configuration on every operating flight in a selected research journey. The session MUST NOT treat an aircraft family, route history, a premium headline or an operator's seat map as proof of seller-specific seat rights, whole-party inventory or assigned seats.

This operation evaluates sanitized supplied observations only. The session MUST keep live source collection on the separately qualified public-read channel. Loading this guide MUST NOT initiate browsing, sign-in, installation, a reservation, seat interaction or checkout. This local operation creates no browser, storage, host or scheduler integration to enroll or remove.

## Steps

1. The session MUST retain the dated operating segments and marketed aliases from route research. It MUST supply the exact route-observation fields `id`, `source`, `origin`, `destination`, `date`, `departure`, `arrival`, `operating`, `marketed`, `stops`. Dates use `YYYY-MM-DD`; dated times use a minute with an explicit UTC offset or `Z`, or null when unknown. Operating and marketed numbers combine the two-character carrier code and flight number. The session MUST NOT substitute a marketing flight for an unknown operating identity.
2. The session MUST supply the ordered segment IDs in `journey` and one seller, ticket, whole passenger group, market and access context. Codeshare observations of the same operating number, airports and scheduled UTC departure share a canonical segment ID, the first supplied observation's ID. The session MUST key `products`, `flight_revisions` and `equipment_revisions` by those canonical IDs, with exactly one entry for every journey leg. Unknown operating identities or departure times remain conditional, never anonymous deduplication keys. The session MUST create a new flight revision for a changed operating flight or schedule and a new equipment revision for a changed configuration or map, including a retrofit retaining the same aircraft code.
3. The session MUST supply normalized Fact observations and carrier/reference plans using the contract below. It MUST keep unknown values unknown, preserve material disagreements and retain observation IDs. It MUST use seller evidence for the cabin sold, and seller or operator evidence for dated equipment and maps. A generic carrier plan or permitted reference is a comparison plan, not a dated seat map. The session MUST NOT infer dimensions, connectivity, privacy, boarding or baggage benefits from missing evidence.
4. The session MUST use the typed `layout` operation with one `flights/v1` envelope. The operator MAY use the stdin example below. It MUST send no private values on the command line. The following is a complete synthetic unresolved research example; the session MUST replace observations with actual minimized, permitted evidence before describing a real result as verified:

   ```sh
   flights local <<'JSON'
   {
     "schema": "flights/v1", "operation": "layout",
     "request_id": "layout-example", "run_id": "synthetic", "revision": 1,
     "payload": {
       "now": 2000000000,
       "segments": [{
         "id": "leg", "source": "schedule", "origin": "BOS", "destination": "VIE",
         "date": "2033-05-18", "departure": "2033-05-18T12:00-04:00",
         "arrival": "2033-05-19T06:00+02:00", "operating": "XX101",
         "marketed": ["YY201"], "stops": 0
       }],
       "journey": ["leg"],
       "context": {
         "seller": "YY", "ticket": "ticket", "party": ["adult", "child"],
         "market": "US", "access": "public", "products": {"leg": "business-flex"},
         "flight_revisions": {"leg": "flight-1"}, "equipment_revisions": {"leg": "equipment-1"}
       },
       "observations": [], "plans": []
     }
   }
   JSON
   ```

   The session MUST interpret the resulting journey as `conditional`, with `sold-cabin-unverified` and `dated-layout-unverified`, not as a failed search or unavailable seats. An application embedding the engine MAY call `flights.layout.evaluate(payload)` with the same payload; malformed inputs raise `LayoutError`, a `ValueError` subclass with no supplied-value echoes. The session MUST use only the installed revision's advertised operations; an unavailable operation is an installation/version gap, not permission to run a copied engine or generic browser fallback.
5. The session MUST inspect every leg, not only the long haul. It MUST exclude a journey with `state: rejected`, retain `conditional` separately and describe `eligible` as cabin/layout eligible only. It MUST carry the graph and evidence IDs to party-seat evaluation without treating graph capability as availability. It MUST stop here when the requested layout question is answered; if the remaining decision is seating, price or source collection, it MUST route from the observed state through the domain rules rather than preload unrelated guides.
6. On an equipment, flight, fare product, party or map change, the session MUST resubmit current context and revalidated observations. It MUST withdraw obsolete configuration and amenity claims and invalidate affected seat costs, ranking and selection before rendering. A date or party change MUST use a new plan; this evaluator cannot authorize reuse of an old selection.

### Input contract

The session MUST supply exactly `segments`, `journey`, `context`, `observations`, `plans`, `now` at payload level. It MUST use nonnegative integer UTC epoch seconds for `now`, `observed_at` and optional `valid_until`; no observation may follow `now` and no validity end may precede its observation. At the validity end evidence is expired. Expiry of newer evidence does not reinstate an older observation it superseded. The session MUST use short opaque codes consisting of letters, digits, dots, underscores or hyphens, beginning with a letter or digit, at most 80 characters; route fields retain the route contract's tighter limits. It MUST NOT provide source page text, identities, session URLs or private locators. The installed local envelope is limited to 256 KiB; the session MUST reduce to the selected journey and relevant evidence rather than omit a flight to fit.

The session MUST supply `context` with exactly these fields:

| Field | Value |
|---|---|
| `seller`, `ticket`, `market` | Opaque seller, ticket and point-of-sale codes |
| `party` | Nonempty list of distinct opaque traveler references for the whole party |
| `access` | `public` or `sanitized`; never an approval or privilege assertion |
| `products` | Canonical segment ID → seller fare-product code |
| `flight_revisions`, `equipment_revisions` | Canonical segment ID → current immutable revision code |

Each observation MUST contain exactly `id`, `kind`, `segment`, `value`, `unit`, `source_kind`, `locator`, `observed_at`, `scope`, `confidence`, with optional `valid_until`, `reason`. Confidence MUST be `confirmed`, `inferred`, `unknown` or `conflicting`. `reason`, when present, MUST be a safe code, not prose.

`scope` MUST contain exactly `ticket`, `segments`, `party`, `market`, `access`, `travel_date`, `seller`, `product`, `flight_revision`, `equipment_revision`. `segments` MUST contain one known segment ID and `travel_date` MUST be its local departure date. Cabin observations MUST match every sale-context field, the whole party, both revisions and the operating segment. Equipment and map observations MAY use that same sale scope or a physical public scope: null `ticket`, `seller`, `product`, `market`; empty `party`; `access: public`; all dated segment/revision fields still required. An operator's physical map MUST NOT establish partner-ticket seat entitlements.

| `kind` / `unit` | `value` | Required authority |
|---|---|---|
| `cabin` / `cabin` | Sold-cabin object below | `seller` |
| `equipment` / `aircraft` | `{family, subtype, configuration}`, each a code or null | `seller` or `operator` |
| `seat_map` / `seat_graph` | `{family, subtype, configuration, geometry}` | `seller` or `operator`; flight/date/revision-specific |

A null observation value MUST use `unknown` or `conflicting` confidence. The session MUST NOT fill it with an invented aircraft or empty seat list.

The sold-cabin object MUST contain all of:

- `cabin`: `first`, `business`, `premium_economy`, `economy` or `unknown`;
- `booking_class`, `brand`, `product_name`, `boarding`, `baggage`: a safe published code or null;
- `seat_type`: `standard`, `recliner`, `angled_flat`, `lie_flat`, `suite` or null;
- `blocked_middle`: boolean or null; true MUST mean business with `seat_type: standard`;
- `first_kind`: `international`, `domestic`, `unknown` or null, and MUST be null outside first class.

The session MUST describe blocked-middle business as a standard seat, not lie-flat. It MUST verify its boarding and baggage benefits; null benefits leave that leg conditional. A domestic first label MUST NOT receive an international-first advantage.

A reference plan MUST contain exactly `id`, `operator`, `family`, `subtype`, `configuration`, `geometry`, `features`, `source_kind`, `locator`, `observed_at`, `confidence`, and optional `valid_until`. All identity fields MUST be non-null codes; `operator` MUST be the operating two-character carrier. `source_kind` MUST be `operator` or `reference`. Only current confirmed plans may verify a layout. The session MUST retain reference alternatives when rows cannot distinguish them.

`features` MUST be a map keyed by applicable cabin (`first`, `business`, `premium_economy`, `economy`), not a single aircraft-wide product description. Each cabin object MAY contain only:

- `product_name`, `connectivity`: safe published codes;
- `seat_type`: one of the non-null seat types above;
- `direct_aisle_access`, `privacy_door`: booleans established by the source;
- `bed_length`, `pitch`, `width`: `{value: positive integer, unit: "mm"}`;
- `limitations`: a list of distinct safe codes.

The session MUST omit unknown features, not supply false or zero. Standard seats and recliners MUST NOT claim a bed length. Amenities for another cabin MUST NOT be applied to the cabin sold. A published seat-type disagreement between fare disclosure and resolved plan remains conflicting.

### Geometry and downstream graph

The session MUST supply `geometry.rows` as a nonempty list of `{number, cabin, blocks}`. `number` MUST be a unique integer 1–999, `cabin` one of the four named cabins, and `blocks` ordered seat blocks separated by aisles, with each block a nonempty ordered list of distinct seat IDs. Seat IDs MUST be unique across the plan. Rows MUST faithfully preserve seat letters, missing seats, cabin boundaries and arrangement; the session MUST NOT invent missing rows or use a generic marketing illustration as a complete dated map. The evaluator compares complete supplied row geometry to the reference plan; a partial map that cannot support this comparison MUST remain unverified rather than be padded with guessed rows.

Geometry MAY also contain:

| Field | Shape and meaning |
|---|---|
| `edges` | List of `{from, to, kind, value}` referring to two distinct known seats. `kind`: `adjacency`, `aisle_separation`, `orientation`, `partition`, `companion_eligibility`, `row_alignment`; `value`: boolean or safe label. All except orientation are symmetric. |
| `orientations` | Seat ID → `forward`, `rear`, `angled`, `unknown` |
| `restrictions` | List of `{id, kind, seats, value, unit}`; distinct IDs, nonempty known seat references, safe rule/unit codes and boolean, nonnegative integer or safe-code values. Preserve minimum-age, exit-row, suite, oxygen-mask and accompanying-adult rules when published. |
| `markers` | Distinct published product-marker codes useful in variant matching |

The session MUST NOT infer a permitted child–adult relationship from adjacency, consecutive seat letters or an omitted edge. Missing graph facts stay unknown for party-seat evaluation. The session MUST preserve unfamiliar restriction codes for downstream resolution, never treat them as no restriction. A shared rule ID or labeled edge contradicting the reference prevents that plan from verifying. Separate remaining restrictions MUST all be retained; an omitted restriction does not waive one.

The session MUST stay within these evaluator bounds: 400 segment observations, 12 journey legs, 32 party members, 1,200 evidence observations, 64 reference plans, and per geometry 150 rows, 6 blocks per row, 12 seats per block, 1,000 seats total, 8,000 edges, 2,000 restrictions, 32 product markers. A bound refusal requires a smaller relevant evidence packet preserving every journey leg and all material conflicts, not a silent truncation of required facts.

The output limit is 240,000 serialized characters. On a size refusal the session MUST split by operating segment, preserving all facts, revisions, restrictions and conflicting plans for that leg. It MUST NOT present the journey as eligible unless every leg passes. A resolved `seat_graph` already incorporates the dated observation; `observed_seat_graph` holds the separate observed geometry only when no verified graph can be produced.

## What the results mean

The session MUST distinguish successful computation from eligibility. The local envelope's `status: ok` and `authority: local-only` do not mean a flight is compliant, live or bookable. The evaluator result contains `state`, ordered `legs`, `observation_ids` and `plan_ids` pointing to the supplied evidence, `unused_observations`, `inventory: not-checked`, `seat_rights: not-checked` and `authority: supplied_evidence_only`.

| Result | Required interpretation and next action |
|---|---|
| `state: eligible` | Every leg has passing sold cabin and one verified layout. The session MAY proceed to party fit and inventory evidence; it MUST NOT call seats available, assigned or fee-free. |
| `state: conditional` | At least one leg lacks resolved cabin/layout evidence. The session MUST retain it separately and name the missing/conflicting fact; it MUST NOT promote it as compliant. |
| `state: rejected` | At least one confirmed economy or premium-economy leg fails the business floor, even a short feeder. The session MUST exclude this journey under that floor, not hide the failing leg. |
| Local `status: blocked`, exit 2 | Invalid envelope or layout contract. The session MUST correct sanitized fields using this leaf; it MUST NOT echo rejected private contents or retry with broader authority. |
| Local `status: failed`, exit 1 | Local execution/state unavailable. The session MUST use the drop-down diagnostics, not report an empty airline result. |
| Local exit 75 | A local lock is busy. The session MUST preserve the request and use the installed recovery guidance; it MUST NOT clear an unproven lock. |

Each leg preserves `segment`, `operating`, `marketed`, `date`, current revisions, `seller`, `product`, `party`, `state`, `cabin_state`, `sold`, `equipment`, `layout_state`, `configuration`, `alternatives`, `features`, `seat_graph`, `observed_seat_graph`, `cabin_count`, `seat_count_by_cabin`, `reasons`, `evidence`, `plan_evidence`, `as_observed_age_seconds`. The session MUST use the evidence/plan IDs to recover detail, not dump all maps into chat. Counts describe the supplied verified geometry, not sale inventory. `as_observed_age_seconds` includes the oldest retained leg observation and chosen reference plan; it is not a current-read guarantee.

- `cabin_state` is `passes`, `conditional` or `rejected`. The session MUST interpret `cabin-below-business` as the hard floor failure; `sold-cabin-unverified`, `cabin-conflicting` and `blocked-middle-benefits-unverified` require evidence, not guesses.
- `layout_state` is `verified`, `ambiguous`, `unknown` or `conflicting`. The session MUST interpret `configuration-ambiguous` as multiple matching plans; `dated-layout-unverified` as no sufficient dated map; `conflicting-seat-plans` as unreconciled evidence; `equipment-layout-mismatch` as no reference matching both equipment and map; `operating-flight-unresolved` as an unresolved physical flight; `sold-cabin-not-in-layout` and `sold-product-layout-conflict` as sale/plan disagreements.
- Only a verified plan provides non-null `configuration`, `seat_graph`, `plan_evidence` and cabin-specific `features`. The session MUST NOT grant product-specific advantages from `alternatives`. `observed_seat_graph` retains a uniquely confirmed map even when it cannot be verified against a plan; it MUST NOT be treated as a verified variant.
- `seat_graph` supplies ordered `rows`, nodes `{id,row,cabin,block,position,orientation?}`, labeled edges, restrictions and markers. The session MUST pass all these facts and source references to downstream fit work. It MUST NOT generate seat holds, assignments, fees or ticket inventory from them.
- `unused_observations` records `outside-journey`, `scope-mismatch`, `flight-revised`, `equipment-revised`, `sale-scope-mismatch`, `non-authoritative-source`, `expired` or `superseded`. The session MUST retain the reason and obtain appropriately scoped current evidence where needed; it MUST NOT count discarded evidence as verification. Only a newer observation of the same kind, authority and exact normalized scope supersedes an older one. Same-time disagreements and disagreements across authorities stay visible.

### Specific edge cases

- The session MUST distinguish two layouts of one aircraft type using rows, seat IDs, cabin boundaries, subtype/configuration and product markers. Identical rows with conflicting possible products MUST remain ambiguous, not pick the more attractive plan.
- Following a 1–2–1 to 2–2–2 swap with the same flight/type code, the session MUST advance the equipment revision, withdraw old direct-aisle/privacy/bed claims and re-evaluate. Until fresh evidence matches, it MUST show conditional; a new plan's confirmed `direct_aisle_access: false` MUST replace the old true claim.
- A locked or failed map MUST NOT turn tickets or seats into sold-out evidence. The session MUST keep inventory and partner-seat entitlement unresolved for their own checks.
- An equipment observation may name only a family. The session MAY combine noncontradictory confirmed equipment details, but MUST NOT use a family or inferred subtype alone to verify configuration. A dated map matching one confirmed reference plan may resolve the variant by geometry.
- The session MUST keep operator maps separate from seller/fare-specific cabin and seat rights, and MUST NOT split passengers across cabins or reservations to fabricate feasibility.

## Dropping down a level

The session MUST first inspect the stable reason code, affected leg, evidence IDs and current revisions. For a contract refusal it MUST correct units, complete exact fields, dangling seat references, duplicate IDs, unsafe locators or malformed dates in the sanitized packet; it MUST NOT add arbitrary approval fields or paste raw pages. For uncertainty it MUST obtain the missing permitted dated seller/operator observation on the qualified read channel, or report the precise gap and stop. Contradictory sources MUST remain preserved until resolved.

If the installed operation is absent, version identity differs, or local execution fails without a domain reason, the session MUST return through the domain's diagnostics route and report the affected capability. It MUST NOT modify installed files, load unrelated guides, run a copied engine, widen broker permissions or use an unconstrained browser. A traveler MAY continue manually on their own airline site under the same no-purchase delegation boundary; the session MUST describe that as manual continuation, never equivalent proof that this operation succeeded.
