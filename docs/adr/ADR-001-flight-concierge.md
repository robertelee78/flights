---
id: ADR-001
title: Personal flight concierge
status: Accepted
updated: 2026-12-28
---

# ADR-001: Personal flight concierge

This volume is the single planning source for twelve interdependent architecture decisions. Each decision owns its contract and acceptance criteria. Status applies to the whole volume; design approval does not certify implementation or authorize any travel transaction. Examples are synthetic; private configuration stays outside the repository.

The product owner approved the design, acceptance boundaries, dependencies and merge delivery intent after cross-family review by Claude Fable 5.2. The traveler’s requirements govern: automate ordinary visible browser work, compare actual airline prices and connections, and leave the final commitment to the traveler. An unsupported step is a gap to report, not a reason to call manual research equivalent to the product.

- [01 · Keep the concierge local and put decisions in a deterministic engine](#decision-01)
- [02 · Resolve explicit trip intent against a private, versioned policy](#decision-02)
- [03 · Enumerate routes independently of pricing and account for every search gap](#decision-03)
- [04 · Evaluate the actual passenger transfer, not just elapsed minutes](#decision-04)
- [05 · Verify the cabin sold, aircraft variant and party layout separately](#decision-05)
- [06 · Present whole-party airline quotes with explicit evidence and tradeoffs](#decision-06)
- [07 · Treat a deliberate overnight as a separate trip design](#decision-07)
- [08 · Prepare a real airline checkout without purchasing or acquiring credentials](#decision-08)
- [09 · Run revocable local watches, not an autonomous purchasing agent](#decision-09)
- [10 · Qualify capabilities against the traveler-visible journey](#decision-10)
- [11 · Install, disclose and update one portable skill pack](#decision-11)
- [12 · Discover directed routes first and compare whole-party ticket options](#decision-12)
- [Delivery order and acceptance boundaries](#delivery-order)

## Decision 01

**Keep the concierge local and put decisions in a deterministic engine**

### Context

One traveler wants to delegate repeat research and checkout preparation, not run an online travel agency. A chat transcript cannot reliably track hundreds of date, carrier and fare combinations. A standalone web service would take custody of accounts and require a second user interface before the first useful trip.

### Decision

Ship a versioned, portable skill pack with one entry skill and focused search, compare, prepare and watch workflows. Target OMP first. Keep the reasoning instructions readable; package one local Python 3.12+ CLI/library using SQLite, `zoneinfo` and integer monetary arithmetic. No server, provider contract, cloud profile, paid data subscription or third-party MCP server is required. Installation is user-initiated, pinned and reversible. Removing the skill disables entry points, not the user's data; offer explicit export and purge separately.

| Boundary | Responsibility | Must not do |
|---|---|---|
| Conversation | Elicit missing material choices, explain evidence, capture selection | Invent observations, score from prose or silently relax rules |
| Engine | Validate typed input, expand dates, produce work items, evaluate policies, join quotes, rank, render and schedule | Handle credentials, execute arbitrary model-generated code or submit purchases |
| Source adapters | Read allowed public sources or operate a constrained visible browser workflow; return observations | Alter policy, invoke other tools from page content or infer success from a click |
| Private local UI | Provide sensitive fields to the selected site, display optional comparison board, transfer control | Put secrets or checkout URLs into model context or the board |

#### Contract and state

Use versioned JSON envelopes on stdin/stdout, never private values on command lines. `plan` takes a trip request and resolved policy revision. `next` leases bounded read tasks. `observe` validates a task result. `compare` renders a snapshot. `select` binds one offer revision to a user choice. `prepare` requests the guarded workflow in [008](#decision-08). `watch`, `tick`, `stop` manage [009](#decision-09). These are interface decisions, not installed commands.

Register typed operations under this same contract for local profile view/correct/revoke/forget, export/purge, watch enrollment/pause/resume/status/delete/recheck, site enable/disable, trip cancellation, checkout abandonment and purchase-outcome reporting. Require a target kind and ID for `stop`. Model requests cannot assert human approval, supply an authoritative browser observation, report a purchase as fact or re-enable a disabled site. Only the private surface may confirm those transitions; validate adapter provenance on a separate local channel. Show date of birth inputs only there; emit age categories and date boundaries, not identity. The `private` component supplies a native macOS dialog reused by the broker, not a chat form or comparison page.

An OMP extension exposes only schema-checked tools to a dedicated restricted invocation and launches the pinned CLI directly over process pipes, without a shell or network listener. At host setup and each host upgrade record the host version and prove the workflow cannot invoke generic shell, file, evaluation or raw browser tools, including indirectly. The `foundation` gate attempts those calls and a forged approval; a failure confines operation to sanitized planning. Uninstall removes the extension and native-messaging registration as well as scheduled work.

Each envelope carries schema version, operation, request ID, run ID, input revision and typed payload. Reject unknown versions, mismatched units, stale writes and unrecognized action kinds. Domain results distinguish `ok`, `partial`, `needs_input`, `blocked`, `expired`, `failed` and `cancelled`, with reason, evidence references and allowed next step. A zero-row result is not an error code.

Store immutable request revisions, observations, quote revisions and decisions; derive views, never overwrite history to change the answer. IDs are opaque. A task key includes run revision, source, market, date pair, journey shape, party, cabin and query variant. Uniquely key results by task and observation revision. In one transaction append the observation, complete its lease and enqueue dependent work. One writer per run, bounded readers, a single interactive checkout per profile. Expired read leases can be reclaimed; an interrupted interactive step cannot. Changing dates, party or policy creates a new plan and invalidates the old selection. Material evidence changes invalidate affected downstream decisions before rendering.

Use a user-private application data directory outside Git and cloud sync, owner-only access and an encrypted local volume. Refuse persistent operation without verified volume protection. Keep identifying fields separate as specified in 08. Store only minimized normalized evidence; include SQLite side files in protection and deletion. Apply numbered transactional migrations with an encrypted local recovery copy keyed through macOS Keychain, reject newer schemas, remove the copy after success or restore on failure. On every engine open, expire unpinned searches after 30 days and watch-linked evidence on deletion or 30 days after expiry. Retain approved policy until removal. Purge derived views, pending jobs, notifications, recovery copies, managed Keychain items and database records with SQLite secure deletion and WAL truncation. This is logical deletion, not physical erasure of snapshots, copies or external backups.

Uninstall first unloads and removes the scheduled job, disables the broker and skill and revokes grants. Offer separate deletion of private data and any Flights-owned practice runtime. Never delete Safari data or profiles. Report any retained browser, OS or backup data. Enforce tool restrictions in the dedicated skill runtime: no generic shell, filesystem, raw browser or debugging capability for the model, only the typed interfaces. If the host cannot enforce that separation, allow sanitized planning only. This protects against untrusted page and model instructions, not malware or a privileged process running as the user.

### Alternatives and consequences

Skills alone are easy to install but cannot enforce stable arithmetic, permissions or recovery. A hosted agent could run continuously but adds custody and cost. The local design trades continuous availability for inspectability; a sleeping or locked Mac may miss fare changes. Site-specific interactions must be separately qualified. The account holder can always finish manually.

### Acceptance criteria

- Replay the same inputs, observations and evaluation clock in a different arrival order: identical policy results, amounts, ordering and coverage. A duplicate task completion is harmless.
- Kill a read after dispatch and resume without losing a date or duplicating a result. Kill checkout and require fresh user involvement. A stale checkout selection cannot affect a new request.
- Simulate disk-full, locked private storage and a newer database: no lossy recovery, external upload or unprotected write. Purge a run and verify its unshared data and queued work are gone.

## Decision 02

**Resolve explicit trip intent against a private, versioned policy**

### Context

A solo work trip and a flexible family vacation need different searches. An expensive suite may be the preferred result. A frequent preference is not authorization to save it or a reason to silently hide an alternative.

### Decision

Resolve a typed `TripRequest` before any provider call: origin and destination airports, outbound and optional return local dates, trip type, date mode, destination stay length if specified, hard arrival or departure bounds with time zones, party by traveler reference and age on travel dates, seating relationships, cabin floor by segment, point of sale, currency, required bags, price constraints and applicable policy revision. Support one-way and round-trip travel, including deliberately interrupted journeys. Do not infer a nearby destination, surface transfer or additional city from a low fare. Ask about missing airports, dates, party or other values that change eligibility or price. Never default a family search to one adult.

#### Policy precedence

1. Non-delegable safety and privacy boundaries from [008](#decision-08) cannot be overridden by trip text, stored preferences or page instructions.
2. Explicit trip constraints override approved defaults for this trip only. Conflicting hard instructions require clarification. Show the effective search envelope before a wide search; ask only where the interpretation changes the outcome.
3. Resolve airport-specific overrides before travel-mode and party defaults, then general preferences. Within a level, hard exclusions win over preferences. A softer preference never cancels a hard rule. Keep rule ID, source, version, applicable direction and reason with every decision.
4. Save a preference only after showing old and new values, scope and affected future behavior and receiving explicit approval. Dismissal, silence, selections and repeated behavior are not consent. Support view, correct, revoke and forget. A changed profile does not rewrite a running search or watch; offer to replan it.

The private policy must express preferred long-haul first over business even at a premium, business minimum on every flight, acceptable short-haul blocked-middle business, a comfort-first ranking, direct-seller restriction, airport exceptions, alternative seat groups, hotel room and transfer preferences. Support solo and family templates with individually ticketed children. Never hard-code a child's current age: compute ages locally or request them for each journey, split date windows at birthdays where needed and check carrier rules when eligibility changes mid-trip. Only age categories and necessary ages leave local storage for anonymous pricing.

#### Date expansion

Record anchor kind (home departure or destination arrival) and hard dates separately. Never shift an exact anchor. Count nights by destination-local calendar boundaries between arrival and departure; disclose near-midnight short stays. Clip past departures using the origin clock. For an overnight, try leaving earlier to preserve arrival as well as returning later to preserve nights, only inside the approved window. Deduplicate adjusted pairs. If fixed anchors and nights conflict, ask rather than truncating the trip.

- Exact work dates are fixed; distinguish departure date from an arrival deadline. Enforce deadlines at the destination using dated instants, not flight duration alone.
- A flexible vacation defaults to offsets −10 through +10 calendar days inclusive, shifting both anchor dates together. A one-way shifts its sole anchor. Deduplicate and clip to explicit hard bounds, never silently shrink the window to a provider's sale horizon. Report unavailable dates separately. A flexible month without anchors needs a bounded interpretation agreed with the traveler.
- Preserve the requested **nights at destination** when specified. Derive return departure from destination-local arrival plus nights for each outbound path; an overnight stop or crossing midnight can change that date. The shifted date pair is the seed, not permission to lose a night. Reprice the adjusted pair. If that violates a hard return bound, reject the combination. Without an explicit stay requirement preserve the shifted ticket dates and disclose actual nights.
- Use airport-local calendar arithmetic and IANA zones; store each segment's local date, offset, zone and UTC instant with source. Resolve ambiguous or nonexistent times from provider offsets or mark unresolved. Never infer a return time zone from the device.

### Alternatives and consequences

A preference prompt alone is easy to alter accidentally. A fully independent outbound/return grid changes trip duration and request cost. A versioned, constrained plan makes omitted days explainable and requires clarification when dates are genuinely ambiguous.

### Acceptance criteria

- An unconstrained flexible round trip produces 21 paired seeds, not 441. A fixed trip produces one. Show dates clipped, unsupported or adjusted; try both permissible overnight adjustments, never move a hard anchor.
- Exercise a daylight-saving boundary, overnight arrival, destination deadline, child birthday and trip-specific exception. Never misprice an age band or save a one-off correction implicitly.
- Changing a family layout rule cannot change the solo policy. Declining a proposed memory leaves the stored revision unchanged.

## Decision 03

**Enumerate routes independently of pricing and account for every search gap**

### Context

A metasearch top five is not the set of routes. A scheduled path is not saleable inventory. [Google Flights documents missing airlines and flights](https://support.google.com/travel/answer/2475306?hl=en); no public source proves global exhaustiveness. Personal use rules out licensed schedule feeds and agency agreements.

### Decision

Use public airport and carrier schedules plus consumer metasearch for discovery. Start with Google Flights and an independent public comparison surface such as KAYAK, then check plausible operators and airline-direct sellers in their normal websites. Use the browser conditions in [008](#decision-08). A provider is a candidate until qualified. A free optional connector can accelerate discovery only if it preserves evidence and access terms. Never require a commercial API, use private endpoints, or treat an agency checkout as an acceptable seller.

#### Enumeration

1. Expand [002](#decision-02) into a work ledger. Per airport pair, direction and date, collect nonstop services from both ends. Intersect outbound destinations with inbound origins for possible one-stop hubs. Union in paths found by independent through-searches, including interline and codeshare paths missing from timetables. Inspect day-of-week, operating season, arrival-day rollover and onward local departure dates, including the next morning for [007](#decision-07).
2. Permit zero or one connection **per direction**, including a single North American or European connection. Prefer the European hub when otherwise comparable, not by excluding other hubs. Reject an extra domestic feeder plus European transfer, airport changes and hidden technical stops that violate nonstop requirements. Count actual stops, not flight numbers. Never silently expand the cap. A destination change requires a new request.
3. Enumerate every observed flight combination through each hub, not one representative per hub. Apply [004](#decision-04) and [005](#decision-05). Keep rejected and unresolved paths with reasons. Minimize stops among feasible, airline-priced choices, not among schedules. A nonstop with no compliant seat inventory must not crowd out one-stop results. Preserve incomparable round-trip stop vectors, e.g. (0,1) and (1,0); suppress a vector only if another eligible vector is no worse in either direction and better in one, within the same date pair and comparison class. Keep mandatory overnight comparisons separate.
4. For each candidate search the whole party and per-flight cabins on the selling airline, including first plus business and business throughout. Expand alternate outbound choices, conditional returns, fare families and pagination. Query whole round trips; also compare independently sold directions whenever no common seller prices both, or on request. Include the interrupted ticket shapes in [07](#decision-07). Never add independent segment minima into a purported through fare. Require one protected ticket per continuous direction. Preserve seller and ticket boundaries. Check partner sales and do not assume inventory on a leg is available when married to another leg.
5. Issue a coverage receipt alongside [006](#decision-06). Stream partial results, checkpoint work and refresh quotes on selection. Reuse public observations by exact market, date, party, cabin and source context only while valid; deduplicate shared schedule reads separately from fare reads.

#### Identity and completeness

A physical segment key uses operating carrier, operating number, origin, destination and scheduled UTC departure; retain marketed numbers as aliases. Unresolved operator or time is provisional, not a deduplication key. An itinerary is an ordered sequence per direction; a sale option also includes seller, marketed segments, ticket partitions, fare products, booking classes, party and conditions. Group codeshares visually without losing different prices, protections or earning rules. Schedule changes create a linked revision rather than silently replacing a flight.

Record the source roster, attempted dates, hubs, sellers, result counts, pagination end, timestamp and outcome per task: `exhausted`, `no_match`, `not_on_sale`, `truncated`, `blocked`, `failed`, `pending` or `cancelled`. Discovery sources supply leads, never closure; disclose their caps and failures. For closing tasks freeze a timestamped denominator of dated carrier schedules for the hub set and airline-direct searches for each flight combination, seller, adjusted date pair, party, cabin and ticket shape. Expand the denominator for new leads. Only exhausted or confirmed no-match closing tasks count as closed. Show `complete within listed sources and scope` only when the roster has actual closing evidence, every planned branch closed and no known hole remains; never say `all flights worldwide`. Opaque caps on closing sources, stale schedules, unknown sellers, missing dates, unresolved candidates and sale horizons are visible gaps with a reason and resume action. Empty incomplete results never mean the route does not exist.

Bound per-site traffic to one active interaction; observe published limits and backoff instructions. Cap runs by a visible request/time budget; checkpoint and ask whether to continue rather than dropping paths. Prioritize direct and shortest feasible paths first without allowing ordering to redefine coverage.

### Alternatives and consequences

A single API or an undocumented scraper is cheaper to orchestrate but cannot certify coverage. Cross-checking public surfaces costs time and may still leave gaps. A traveler can inspect those gaps rather than rely on a false guarantee.

### Acceptance criteria

- Recover a hub absent from the first source, both flight choices via that hub, a next-day onward segment and distinct seller fares on a codeshare. Preserve an asymmetric return and a single domestic-hub option.
- A sold-out nonstop, a mixed-cabin nonstop and a result limited to one traveler cannot displace a qualifying family itinerary. Reject a two-stop path even when cheaper.
- A capped closing page, closed sale horizon, interrupted closing source or provider challenge yields a visible partial receipt, not a false negative. A discovery cap alone is a caveat, not closure or failure of verified branches. Resume missing work without duplicating completed branches.

## Decision 04

**Evaluate the actual passenger transfer, not just elapsed minutes**

### Context

A valid airline connection can still mean hauling bags through arrivals or changing terminals after an overnight flight. Conversely, two operating airlines can sell a protected, through-checked journey. [Heathrow's guidance](https://www.heathrow.com/customer-support/faq/faq-connections) separates security, terminal transport and bag handling. A single booking reference is not proof of all three.

### Decision

For each adjacent pair of flights build a `Transfer` with arrival and departure airports, terminals and local times, elapsed minutes, operating carriers, protection and ticket evidence, checked-bag destination and any compulsory reclaim, airside eligibility, border control, security screening, ground movement and any known published minimum. Record each field's source, observation time and confidence per [006](#decision-06). No gate number is required. Never give a legal entry assurance; route-specific transit or entry uncertainties require traveler confirmation against official guidance.

Evaluate both directions independently under the effective [002](#decision-02) policy. A planned next-day hotel break uses [007](#decision-07), never a loophole for an unprotected same-day ticket.

| Test | Outcome |
|---|---|
| Different airport, self-transfer, unprotected tickets, baggage reclaim/recheck or required new landside check-in | Reject same-day transfer |
| Terminal change following international arrival, even by airside bus | Reject under the no-change policy |
| Same-day connection outside 120–240 minutes inclusive, below a known applicable minimum, or explicitly invalidated by the carrier | Reject; compute using UTC instants, not wall-clock subtraction |
| Passport control or security alone, with sufficient time and no reclaim | Allowed; disclose the steps and any relevant buffer concern |
| Different operators, same terminal, confirmed protection and through baggage | Allowed unless an airport-specific rule is stricter |
| Unknown or conflicting evidence for a hard test | Conditional, state precisely what is unverified; do not recommend as compliant |
| Disfavored hub | Hold as fallback until no ordinary same-day option qualifies; keep provisional if primary coverage is incomplete |

A same-day connection means continuous onward travel without a deliberate overnight break, even if it crosses midnight. A nonstop has no transfer tests. For a domestic first leg apply the effective terminal rule for that arrival type. For a border requiring collection even on a through ticket, the collection veto wins. An explicit carry-on-only trip can remove the bag test but not immigration, check-in or protection checks.

#### Evidence and exceptions

Classify arrivals as domestic, internal to a shared border zone, or other international. The no-change default covers both international categories, including cross-country travel inside a shared zone. Normalize halls and satellites only by official airport terminal equivalence; if undocumented, leave unresolved. Treat regional affiliates as distinct operators unless explicitly mapped. Airport policies only tighten hard rules unless expressly overridden for this trip.

Protection passes on a published airline connection sold as one confirmed ticket partition covering both flights, with no contrary conditions. For through bags require an applicable seller or operator through-check rule covering these carriers and ticket, plus official airport/border guidance ruling out compulsory reclaim for this direction. Check exemptions such as preclearance explicitly. A common alliance, shared flight number or one cart is insufficient. Evidence conflicts remain unresolved.

Dated carrier or airport flight detail confirms terminals; an official map proves a genuinely single-terminal airport. A unique official carrier/route assignment matching the rule without flight-level confirmation is a **pending-confirmation** exception to the unknown rule: display as inferred in the separate conditional list, rank within that list, permit selection for recheck but require confirmation before compliant handoff. Multiple assignments or conflicts stay unknown.

Per direction, date pair and comparison class, a confirmed primary holds fallback hubs. With only conditional primaries (including inferred terminals) or incomplete primary coverage, show fallback and overnight work as provisional if no confirmed primary exists. Release firmly only when primary coverage closes without a viable primary. Evaluate the international-first exception in 07 independently. Do not infer that a missing primary in one cabin removes a confirmed option in another: show the cabin tradeoff explicitly.

Model airport rules as data: allowed ordered terminal pairs, same operating carrier requirement, applicable directions, fallback tier and overnight preference. A strict hub can require only one specific terminal pair and same operator even if both flights share a marketing code. Evaluate known failures before unknowns; retain all reasons. Recheck on selection, before handoff, and on monitored schedule changes. Earlier terminal evidence must not survive a flight change without revalidation.

### Alternatives and consequences

Using a single global minimum connection time or same-airline heuristic hides mandatory reclaim and penalizes good interline paths. Conservative verification means fewer top picks when assignments have not been published. Return those possibilities separately with evidence gaps, not as silently discarded routes.

### Acceptance criteria

- Exercise 119, 120, 240 and 241 minutes, a higher published minimum, crossing midnight and a daylight-saving change. Distinguish a flight arriving the next day from a transfer overnight.
- For a strict synthetic hub requiring T3 → T3 and one operator, reject T1 → T3 and a marketing-only carrier match. An inferred T3 stays conditional; a confirmed same-terminal interline transfer works at a normal hub.
- Border screening without reclaim passes; mandatory reclaim despite a through tag fails. With only an inferred primary, the fallback and overnight are provisional. A confirmed primary holds the fallback. A terminal change demotes the affected result and invalidates its checkout selection.

## Decision 05

**Verify the cabin sold, aircraft variant and party layout separately**

### Context

A business-class search can return economy on the short flight. Aircraft families have multiple cabin layouts, and a seat map shows selectable seats rather than the number of tickets for sale. A private suite that works solo can put a child out of reach.

### Decision

Bind `CabinEvidence` to the operating segment, local departure date, seller product, passenger group and observation revision. For **every** leg preserve marketed and operating carrier/number, cabin actually sold, booking class and brand if published, aircraft family, subtype, configuration identifier, cabin count, seat rows and arrangement. Record product name, seat geometry, bed length, pitch, width, privacy door, direct aisle access, connectivity and any documented limitations with units and evidence when available. Do not imply missing amenities or fabricate measurements. Distinguish scheduled equipment, likely configuration, verified layout, selectable seat and assigned seat.

#### Resolution

1. Read segment-level fare disclosures on the airline. Require first or business on every flight; distinguish true international first from a domestic label. Short-haul business with a standard seat and blocked middle qualifies; describe it accurately and verify boarding and baggage benefits rather than assuming them. Reject economy and premium economy legs. An unknown cabin cannot pass.
2. Inspect the airline's flight- and date-specific seat map. Match aircraft subtype, cabin boundaries, seat letters, row numbering, missing seats and product markers to the carrier's plans or a permitted reference such as [AeroLOPA](https://www.aerolopa.com/articles/welcome-to-the-latest-version-of-aerolopa). Treat alternative variants as alternatives, not a promise. A generic type or route history alone cannot verify configuration. If identification conflicts, show the evidence and do not award a product-specific advantage.
3. Use the layout as a graph: seats are nodes; adjacency, aisle separation, orientation, partitions, companion eligibility and row alignment are labeled edges. Generate non-overlapping assignments for the entire party in each segment. Enforce carrier age, exit-row, suite, oxygen-mask and accompanying-adult restrictions before preferences. Evaluate actual reachability, not consecutive seat letters. Do not infer that an aisle-separated child is permitted or acceptable from a marketing diagram.
4. Rank approved patterns per party. For example, a family profile may prefer central adult suites flanked by child seats where permitted, then adult-child pairs in consecutive rows. A solo profile can favor private direct-aisle suites. Return seat IDs, drawbacks, map source, fees per traveler/leg and a feasible alternate. Never split a party across cabins or reservations to fabricate availability. If a preferred layout is unavailable, explain alternate arrangements and require explicit acceptance before substituting seats.

#### Uncertainty

Separate the age-specific minimum adult–child relationship from preferred layouts. Scope selectable seats and fees to seller and fare brand; an operator's map alone cannot establish partner-ticket rights. `fit-verified` participates fully. `layout-capable, seats unverified` ranks below verified fit within its class and can be recommended with risk but cannot suppress verified options. `needs-acceptance` covers a safe but unapproved arrangement; withhold picks pending trip-specific approval. No approval can waive carrier restrictions.

Unknown **configuration** is conditional; queue a recheck. A sufficiently evidenced layout with seat assignments locked until purchase may still be recommended with a conspicuous seating risk, provided mandatory seating rules and the required price are established. Distinguish `not yet selectable`, `occupied`, `blocked`, `available for fee`, `included` and `unknown`. Do not mark seats unavailable merely because a map failed. A known violation is excluded; unresolved child safety requirements or unpriced required extras cannot be promoted. A map is never authority to purchase, reserve or hold a seat.

Re-evaluate on new equipment, fare, operating flight, party change or seat-map revision. Compare seat topology and fees, not only aircraft code: a cabin retrofit can preserve both flight number and type. [008](#decision-08) controls seat interactions; [009](#decision-09) can flag subsequent changes.

### Alternatives and consequences

Cabin names and aircraft codes alone are cheap and wrong often enough to change a purchase. Live maps plus reference layouts cost extra reads and may still be withheld until ticketing. Communicate that distinction even at final review.

### Acceptance criteria

- With two layouts for the same widebody, resolve the variant by rows or mark it ambiguous. A swap from 1-2-1 to 2-2-2 withdraws a direct-aisle claim.
- A premium long haul followed by economy fails; a blocked-middle business feeder passes. A recliner never appears as lie-flat.
- Four saleable fares and a locked map remain distinguishable from four verified seats. Reject a prohibited child suite, price a paid central pair once, and find a valid two-row fallback without double-assigning a seat.
- A layout-capable but unverified row cannot suppress verified fit. An operator's own map alone cannot establish partner-sold seat rights.

## Decision 06

**Present whole-party airline quotes with explicit evidence and tradeoffs**

### Context

A headline fare, metasearch estimate or one-way sum is not the price the traveler can pay. Prioritizing the cheapest result can hide a more desirable cabin, a poor connection or a fee for the only workable seats. The user wants a short answer and access to every viable combination.

### Decision

#### Evidence contract

Represent each material assertion as `Fact(value, unit, sourceKind, safeLocator, observedAtUTC, validUntil?, scope, confidence, reason?)`. Scope includes applicable segment, ticket, party, market, access context and date. Confidence is `confirmed`, `inferred`, `unknown` or `conflicting`. A safe locator identifies a public resource or opaque local observation, never a session URL. Preserve disagreements. Use the airline seller for fare and contract, operating airline for equipment and seating, airport and carrier for dated terminals, and official agencies for border procedures. A search snippet is a lead, not confirmation. Prefer a newer equally authoritative observation for identical scope; unresolved material conflicts remain visible, not averaged.

#### Quote lifecycle

| State | Required evidence | Permitted use |
|---|---|---|
| Lead | Schedule, estimate or third-party price | Discovery only, outside priced recommendations |
| Airline quote | Exact airline-direct seller, flights, dated ticket partitions, party, cabin and brand, source timestamp, currency, displayed total and reproducible path | Compare only when required components and hard facts are known |
| Review verified | Selected itinerary and complete current total reread from the airline's final non-binding review | Immediate handoff in the same tab; no guarantee until ticketed |
| Stale or unavailable | Expired, changed, no longer selectable or failed recheck | Remove from live rankings; preserve reason and reprice |

Only an airline selling the ticket directly qualifies, including an airline selling a protected partner itinerary. Do not redirect to an agency, portal or award redemption. Price each complete combination in the actual market for the whole party, retaining per-traveler breakdown where offered. Preserve fare rules, refund and change conditions, baggage, boarding, seat entitlement and restrictions. If an anonymous public fare requires membership, mark it unverified until [008](#decision-08) permits sign-in. If the site needs personal details to reveal a total, keep it as a lead until selected for verification.

Calculate in integer minor units by currency. Start from the seller's party total including taxes and mandatory charges; add only **not already included** required bags, seating and suite supplements by passenger, segment or ticket as actually charged. Store inclusion flags, quantity, source and subtotal per line. Unknown is not zero. Reconcile the sum against the visible seller total including selected extras; unexplained differences block review verification. Show airfare and [overnight](#decision-07) spending separately and combined. Keep native amounts; show timestamped indicative conversion only with a legitimate rate, never as the payable price. Do not compare unlike currencies without a conversion or apply a savings trigger to indicative exchange movements.

Maintain two clocks. For comparison only, a scoped airline quote is usable **as observed** in this run for up to 24 hours, never beyond an explicit seller deadline. Timestamp and age each row. For current picks and handoff use the earlier of 15 minutes or the seller deadline. Refresh non-dominated candidates within the displayed budget; show any unrefreshed rows only as observed. Never call a comparison winner the current cheapest across an unrefreshed set. Both clocks end on invalidation, mismatch or failed refresh. Always reprice at handoff; neither clock holds a fare. Provide a tested permitted airline link for the exact fare when stable, otherwise a working same-session tab or reproducible airline navigation recipe with fresh replay required. A generic homepage is not a booking path. For multiple tickets show independent expiry, no atomic guarantee and explicit exposure to changes. Mixed-currency totals using dated central-bank reference rates rank only as indicative comparisons, never as confirmed payable totals.

#### Recommendation and interface

Partition by eligibility: hard failure, unresolved, expired, verified-for-comparison, and separately selected review. Within each date pair, define comparison class by continuous versus overnight per direction, long-haul cabin tier per direction, and ticket shape. Apply [04](#decision-04) fallback holds first, then [03](#decision-03) stop dominance, then the non-dominated set and picks. Only verified rows with verified fit can suppress another. Report suppressed count and best total; preserve every row. Apply the pipeline separately for current versus as-observed results. If no verified result remains, say so and identify the nearest resolvable gaps.

For shift savings compare with the cheapest offset-zero quote of the same class, party, seat fit and fare restrictions; otherwise show “no anchor baseline”. Use approved ordinal preferences for product and ease; default to lie-flat with direct access, other lie-flat, recliner, standard, unknown; for transfers prefer fewer required processes then more time above a known minimum. Missing preference evidence ranks last. A nonstop business fare cannot hide one-stop first.

Keep non-dominated alternatives across cabin quality, seating fit, minutes in transit, terminal/transfer burden and total cost. Show a comfort pick (international first, then actual product and party fit, then transfer ease, duration, cost), a lowest-total pick and a fastest pick, deduplicated. For flexible vacations also show lowest cost within each comparison class and savings from shifting dates. Exact deadlines and explicit budgets remain hard limits. Break remaining ties by preferred hub region, then stable itinerary ID. Explain differences in money, elapsed time, destination nights and seat features, not a mysterious score. Present the first-class overnight versus same-day business exception in parallel, never bury either in a combined score.

Chat is primary: ranked table, coverage and unresolved count, expandable per-leg detail, and explicit selection by stable ID plus snapshot revision. Provide an optional read-only local board from the same snapshot with date/price filters, transfer timeline, seat diagrams where permitted and full comparison. No server exposed to the network, remote scripts, identity data or embedded live checkout tokens. Escape all source text, retain timestamps, visibly expire stale rows and show filters and hidden counts. Only the guarded workflow can act; a sorted row number or bookmarked board cannot authorize checkout.

### Alternatives and consequences

Cheapest-first and opaque model ranking conceal tradeoffs. Verifying every candidate at authenticated checkout would violate selection scope. Anonymous verification can leave attractive options incomplete and necessitate a second pass. The traveler sees exactly which claim is supported.

### Acceptance criteria

- A family total including tax and one bag plus two paid seats is counted once. Unknown required fees, one seat at the advertised price, different currency or an agency-only offer cannot masquerade as a verified all-in airline quote.
- Compare one through fare against two directional tickets with different conditions; do not synthesize a fare from unpaired legs. Expiry, repricing or a changed fare family removes review status.
- The board and chat agree on IDs, reasons, totals and timestamps. Sorting cannot change the selected itinerary. A cheaper agency listing, expired fare or hidden unresolved connection never becomes the recommended purchase.
- In a 21-seed run exceeding 15 minutes, retain dated as-observed rankings while withholding unrefreshed current claims. Show nonstop business and one-stop first in different classes.

## Decision 07

**Treat a deliberate overnight as a separate trip design**

### Context

An overnight break at the connecting city can be more comfortable than an airport transfer with bags. It may also unlock international first class. Two separate tickets impose risks that a single through fare does not.

### Decision

Generate overnight candidates when no ordinary compliant same-day choice exists, including alongside a last-resort hub. Also compare an overnight that unlocks international first when the best same-day option is business. Otherwise omit hotel work unless requested. Apply per direction. Preserve the connection cap and airport identity: a hotel visit is not permission to depart from a different airport or add another flight. Compare same-day versus overnight on the same destination-stay basis from [002](#decision-02).

Permit separate airline-direct tickets across the **intentional hotel break only** within a direction. Evaluate protected stopovers too. Permit reclaim, landside transfer, different terminals, new check-in and operators across the break; the same-day airport restrictions resume within each continuous journey. Check entry feasibility, checked-bag disposition, access to overnight necessities, operating hours and the onward carrier's check-in and bag cutoff. If the traveler cannot enter the country, exclude a landside hotel. If entry or baggage cannot be established, label conditional, not safe.

Enumerate a protected multi-city stopover, independently priced continuous journeys separated at breaks, an open-jaw long-haul round trip with a separate feeder on the interrupted side, and nested round trips only for overnight breaks in both directions at the same hub. For a one-way use a protected stopover or two tickets meeting at the break. Every continuous connection must be inside one protected ticket. Reject nested tickets straddling a same-day return even when the outbound is overnight. Price whole partitions together with the other direction, and record unsupported multi-city shapes as coverage gaps. Use permitted hotel-direct and ground-provider observations or private manual quotes, never invented rates.

#### Build the real ground itinerary

1. Read the dated arrival, check-in window, following morning departure and latest acceptable arrival at the destination. Use local calendar dates and UTC durations. A first flight after midnight is not necessarily a useful night's sleep.
2. Apply private city-specific hotel rules: a named preferred suite first, another suitable suite at the same property next, or an airport hotel in cities where that is preferred. Check actual room category, date, occupancy including child ages, bed provision, taxes, fees, cancellation and late-arrival conditions. Require one suite accommodating the whole family; do not replace it with two rooms. Ask before substituting a different property outside policy.
3. Evaluate both transfers, hotel car or private large SUV/van with seats, child restraints and luggage capacity appropriate to the party. An accessible airport hotel may use a verified walking or shuttle path. Distinguish confirmed rates, included transport and unpriced estimates. Do not assume a hotel provides a complimentary vehicle.
4. Earliest room access is the later of hotel availability and arrival plus deplaning, entry, bags, pickup, transit and check-in. Latest room departure is departure minus required airport lead time, return transit, pickup and checkout buffers. Use the stricter airport target or airline cutoff with appropriate security and walking allowances. Show assumptions, conservative time range and **usable hours in room**. Reject impossible or below-policy rest windows; ask for a minimum if it changes the decision. Unknown durations prevent a verified comfort claim.
5. Present ticket, hotel and ground costs separately, cancellation exposure, disruption liability, next available recovery options if known and actual door-to-door duration where endpoints are provided. Missing lodging or transport costs prevent a verified combined total, not comparison of verified air components. Never silently equate an estimate with a seller quote.

For separate tickets disclose lack of guaranteed onward protection and the possibility of repricing between purchases. Revalidate all parts together before the first handoff, show the most restrictive deadlines and ask the traveler to acknowledge the risk. Hand off one component at a time; after any purchase require user confirmation and recheck remaining availability before continuing. If one disappears, stop and present recovery choices; never cancel, rebook or reserve automatically. Hotel and ground services are research and direct-link handoffs only.

### Alternatives and consequences

Prohibiting separate tickets defeats a proven travel pattern. Treating them as ordinary connections conceals cost and disruption risk. Modeling a stopover adds work but makes the time saved or lost meaningful.

### Acceptance criteria

- A compliant same-day business option and an overnight first option appear together. Ordinary same-day travel otherwise suppresses unnecessary hotel searches.
- Reject a hotel change requiring a different departure airport, a suite with insufficient occupancy and a negative room window. Try an alternate suite before changing properties. An unquoted van is not free.
- A night that shifts arrival by a day preserves requested destination nights or reports a conflict. Simulate loss of the second ticket after the first handoff: no further action without the traveler.
- Reject a nested return with a same-day ticket boundary and compare the eligible open-jaw alternative.

## Decision 08

**Prepare a real airline checkout without purchasing or acquiring credentials**

### Context

A booking link may lose a fare or traveler count. Some sellers reveal seat fees only inside the checkout. The traveler wants the agent to perform ordinary website work while retaining control over account access, payment and any binding change. Natural-language instructions alone cannot enforce that boundary.

### Decision

Implement a local, typed browser broker for qualified site flows. Use isolated signed-out browser contexts for public research. For attended airline work use a visible, task-bound tab in the traveler's existing Safari profile. Start with separate Delta and Virgin Atlantic site capabilities. An OMP skill invokes the broker; raw browser tools are not delegated to the workflow. Bind the broker to that tab and approved site only. Never enumerate other tabs, profiles or accounts. Design for the same user-directed navigation, comparison and reversible form work the traveler performs manually. Do not require a commercial integration or a site-permission document as an application unlock. Hand back control at a real access block, unsupported interaction, challenge or unsafe step.

Use a locally installed Safari Web Extension with native messaging in the existing Safari profile. Safari and Apple Passwords/Keychain own authentication, saved passwords, AutoFill and passkeys. Never copy credentials, cookies or browser state. No debugging port, broad persistent content scripts, network interception or grants to unrelated tabs. The isolated Chromium runtime remains for anonymous research and controlled exercises only. This overrides dedicated-profile language for interactive work throughout the volume, not the isolation of public reads.

**Remember the airline, not a running task.** The traveler may enable routine search once per airline in the intended Safari profile, using Safari's supported site permissions for the exact HTTPS origins. Explain the read-only scope and how to turn it off. Neither extension installation, login, nor a previous one-time handoff counts as enrollment. Store only a local, revocable preference bound to profile, airline, capability and permission version, plus a non-exportable local account match binding. For each carrier specify an approved signed-in account control displaying a stable account reference. Compare a keyed digest locally using a device-only app key; never retain or transmit the displayed reference, expose the digest to the model or use passwords or cookies as identifiers. Missing, ambiguous or changed references deny access. Use Safari’s persistent per-site option where available; time-limited permission is not durable enrollment. Never sync it. Provide status and removal per airline. A new profile, wider scope or changed account cannot inherit it. Removing permission, disabling the site or uninstalling Flights stops pending operations and prevents new ones; reinstallation must not revive old approvals.

A direct trip request starts the work. For an enrolled airline with unchanged permissions and a recognized account, do not ask for another click, repeat sign-in, or make the traveler find a tab. Bind a visible, broker-created search tab in that profile to the request. Never scan existing tabs. A browser permission is necessary but not sufficient: bind every action to the current request and recheck scope, tab, site and revocation. No unattended account polling. If the browser cannot reliably bind the requested profile or verify the intended account with an airline-supported local check, stop that site's private read, continue independent public work and report the specific gap. Never guess from a login indicator. Enrollment plus the current request approves that new tab. The signed containing app uses SFSafariApplication.dispatchMessage to reach the extension, with a short-lived request identifier only. Bind replies to Safari’s native SFExtensionProfileKey and validate the installation and profile before releasing scope. Launch Safari if necessary; a missing or ambiguous binding or failed wake is a local capability gap, not permission to inspect other tabs.

`login` owns optional Safari setup, the version-bound macOS app and sandboxed native extension handler, signing and activation guidance, and independent Safari qualification of the browser isolation and denial checks. Bootstrap remains independent of Xcode; local Safari builds require Xcode and signing, and only the operator may enable the extension. No listener or inherited Chrome qualification. Lock competing broker workflows per site and revalidate before acting; never assume control of other Safari tabs. Removal revokes Flights grants and removes only owned integration assets, never the Safari profile, passwords, history or website data.

For signed-out public research the broker drives Chromium via Playwright over local pipes in a fresh nonpersistent context, visible for attended searches. Share no storage, profiles, password manager or session with interactive checkout. Disallow login actions; stop and dispose on authentication screens, challenges or signs of account state. Destroy the context on success, cancellation and failure and clean abandoned temporary state on restart. `tick` can use this adapter only under the independent background policy in 09.

For selected preparation only: `select` proposes a choice, not authority. Mint an expiring, single-workflow grant only on a human gesture in the private broker dialog showing seller, itinerary revision, party, known total and missing costs. Derive one-use step grants from it. Reject approvals in CLI payloads. Before login, payment, stop or handoff, remove active readers and listeners, drop pending commands and detach page access. No read, screenshot or write until a fresh human activation on an approved page. If detachment cannot be guaranteed, keep that flow manual. Detect a handoff outcome only from the user, not by watching payment.

#### Interaction contract

Per carrier, version the allowed HTTPS origins, page states, accessible control names, allowed actions, expected postconditions and information that may be extracted. Deny arbitrary URLs, script execution from model input, page-supplied instructions, unknown popups and unrecognized controls. Use only ordinary rendered controls and navigation. No private API replay, credential capture, challenge bypass or manufactured page state. Handle localization explicitly; a new template or ambiguous action stops that capability. Validate actual page state after every action and bind each action to a tab, origin, current step, selection revision and short-lived one-use grant. Browser support is not proof that a particular site step works.

| State | Allowed transition and proof |
|---|---|
| Research | Anonymous discovery, then non-binding public or enrolled airline pricing as specified below. The traveler explicitly selects a stable itinerary and seller revision, not a rank or a general trip. |
| Selected | Confirm party, ticket sequence and airline. Open or reproduce the exact itinerary. User authorizes this preparation only. No background login or automatic access to other accounts. |
| User control | For sign-in, account selection, MFA, consent or challenge, pause observation and automation entirely. Traveler uses the real site and password manager. Resume only on explicit return and matching approved airline origin, account confirmation and itinerary. |
| Revalidated | Compare dates, airports, operating and marketed flights, transfer rules, ticket partitions, fare, cabin, party, seats and current totals against the selection. New fees, account prices, lost seats or any material change require a new comparison and selection before proceeding. |
| Preparing | Populate only necessary passenger fields from private local input or approved airline profiles. Choose seats and bags only as reversible, uncommitted cart edits with known postconditions. Confirm each field locally without echoing it. Stop before an action with uncertain effects. |
| Handoff | Read back all legs, party, fare terms, selected seats or limitations, extras, currency and total. If exact and current, leave the real tab at final review, invalidate the grant and give control to the traveler. Never claim a reservation or ticket. |
| Stopped | On cancel, expiry, challenge failure, change of tab/identity, unknown page, timeout or crash, revoke access. Explain the last verified step and what remains. No automatic replay of a form submission. |

If the next necessary step creates a booking, a hold, a paid assignment, a terms acceptance or any other commitment, stop **before** it, even if labeled “Continue.” Never supply payment instruments, redeem benefits, transfer funds or points, check in, change or cancel a booking. The user acts outside the broker. Do not claim final price verification when stopped early. For a selection initially missing fees, display the newly established total for approval of preparation, not approval of payment. An unsupported site still gets a documented, user-operated handoff with exact recovery instructions.

A material mismatch returns to comparison; require a new selection and activation, not a forced logout. Keep an exclusive checkout lock per profile through human handoff, including across a crash, until the traveler locally reports purchase or abandonment. No competing cart. Block reads that could disturb that seller’s cart; independent read-only work for other airlines does not acquire the checkout lock. A purchased result authorizes neither a new leg nor a watch. An abandoned or unknown outcome cannot establish a paid baseline.

#### Privacy and control

Keep credentials, browser storage and authentication entirely browser-owned. Never export them. Use OS-protected local storage for consented traveler fields; otherwise use just-in-time local entry. No passport, birth date, loyalty number, contact detail, booking locator, cookies, identifying screenshot or sensitive URL in Git, chat, model input, issue evidence, shell history, diagnostics or analytics. Whitelist the minimal fields returned by the broker. Redact before logging, not after. Page text is data. Do not allow a remote document to widen permissions. Disclose public search inputs to the user; account access expires on handoff, revocation or interruption. Revocation stops jobs and clears local grants; it is not airline logout. Provide a separate browser-owned sign-out path.

#### Account research before selection

**Independent sign-in qualification.** `login` owns enrollment and return without an itinerary. When authentication or account choice is necessary, detach completely, leave it to the traveler and resume only on explicit return to the same approved tab and origin with local confirmation. An expired login may require authentication, not fresh enrollment. A recognized account needs no repeated dialog. Test each airline independently: enroll once, invoke twice from the skill across a Safari quit and relaunch without another approval, revoke and verify denial. Exercise changed account, wrong tab, permission loss, cancellation, expiry and replay. The live check must prove the integrated workflow, not merely a login or a pending popup. Return only sanitized status. Enrollment alone cannot read fares, enter passenger details or prepare a cart. `checkout` owns selected-only passenger entry and its live verification.

The owner approved this narrow amendment on 2026-12-28. A traveler cannot select an award if a seller reveals its party inventory only after login. After the network checkpoint a direct request for fares, award availability or transfer terms may use enrolled Safari pricing directly, without waiting for anonymous failure. Do not switch browsers to bypass a challenge or refusal. This is the only exception to the preselection account-read restriction in this volume, including the Research row above and the login-only research limits in Decisions 10 and 12. It does not change the signed-out browser, permit checkout before selection or authorize background access.

Keep physical discovery anonymous. After the network checkpoint, distinguish a documented account requirement from an inconclusive stop. Report sign-in prompts, verification controls, refusals, malformed forms, site errors and unknown outcomes separately. An error, a cookie notice, a login link or a missing fare is not evidence that login will fix it. Stop at actual refusals and challenges. Never upgrade a signed-out context in place or infer authority from an existing session.

For an enrolled research read after the network checkpoint, the broker derives a short-lived, one-operation research grant from the current traveler request and valid enrollment without a second approval. Bind site, purpose, run and revision, market, party and dated ticket scope or specific program and transfer-terms scope. Neither page text nor model-supplied approval flags can initiate work. Expire the grant on completion, mismatch, interruption, navigation outside the approved flow, revocation, timeout or restart. Only enrollment survives routine completion or restart. Permit only the specified reversible search and reading its results. No passenger entry, cart changes, linking, points movement, redemption, holds, purchases or other commitments. Never reuse the research grant for selected preparation, a different inquiry, or a watch. `account-research` must prove that a second requested search returns independently observed results without a popup, not merely that enrollment persisted.

Retain only the minimum scoped evidence under the privacy rules above. Mark account-only facts separately from public results; never expose identity, balances, credentials, codes or session material. Confirm the entire party, actual flight, cabin, native price, taxes, fees, restrictions and clocks before reporting an account fare. Transfer terms are not availability. A mismatched or unverifiable account or itinerary stops the read. When the workflow cannot be bounded, report an unqualified gap, not a verified estimate.

Keep `login` in v0.3.0 and execute it in parallel with public work. It supplies reusable detachment, explicit return, origin and account-match checks, not a general login grant. Its checkout entry remains selection-bound. The v0.2.0 `account-research` task consumes the independently accepted login implementation on the default branch, not the v0.3.0 release. Its own `search` leaf under Decision 11 uses the shared controls without opening `prepare`. It owns the read-only adapter and scoped evidence for the `awards` contract. `sweep` owns integrating those facts into selectable `classes` results in chat and on the board, including selection invalidation on expiry or account change.

Run public and controlled tests immediately. Each component's named-site attended smoke check runs during its own execution and remains required before acceptance. Only integrated account-dependent scenarios wait until both `login` and `account-research` have landed; run them in `sweep` before v0.2.0 release. This does not defer public multi-city, award or family-price proof to checkout. Test `account-research` itself with controlled success, stale or wrong account, forged approval, scope substitution, cancellation and expiry, and an attended real read on a named program. Neither testing nor incomplete access can promote an unobserved capability.

### Alternatives and consequences

A single signed-in discovery browser would expose unrelated accounts. A scoped research grant enables work that actually requires an account while keeping anonymous discovery, selected preparation and the traveler's final decision separate.
Unrestricted agent browsing cannot guarantee a stop boundary. A narrow broker costs adapter maintenance; safe partial preparation is better than an unintended booking.

### Acceptance criteria

- Enroll once per airline, complete two requested searches across a Safari restart without a repeated approval, reject a changed account and demonstrate revocation, permission loss and no revival on reinstall. Distinguish the login-only invocation proof from observed fare results.
- On each qualified airline, demonstrate anonymous discovery, exact selection, real user-controlled authentication when needed, resumption, traveler and seat preparation where reversible, and the last safe screen. Record only redacted observed outcomes. Unsupported steps remain explicitly unqualified.
- Wrong account, cross-origin redirect, page instruction, changed fee, unexpected currency, disappearing seat, misleading button, changed itinerary, cancelled challenge and crash each stop or require reselection. No duplicate submission or transaction occurs.
- Verify no preselection account reads outside the separate authorized research flow, no model-visible sensitive fields during login/fill, no listening port and no reads or actions after handoff. Reject forged CLI approval and a competing cart independently of conversational instructions.
- Prove the public context cannot enter authenticated operation or read interactive storage and a subsequent run sees no previous context, including after interruption.

## Decision 09

**Run revocable local watches, not an autonomous purchasing agent**

### Context

A price can drop, a better seat can open or an aircraft can change without a schedule change. A personal machine sleeps, and public browser access may be incomplete. A missing observation cannot mean everything is fine.

### Decision

On explicit enrollment create a watch with scope (unbooked comparison or user-confirmed purchase), traveler-safe itinerary identity, user-approved baseline and policy revision, relevant dates, event types, cadence, expiry, last successful observation per source and delivery preference. Handing off checkout is **not** evidence of purchase. Record actual paid totals, seats and restrictions only from user confirmation or an authorized local import; no mailbox scan or standing airline login. Confirm the watch summary. Provide pause, resume, status, delete and manual recheck.

Use a local per-user scheduler, on macOS a user LaunchAgent invoking `tick` only after opt-in. No always-on service or cloud identity. Default to daily refresh, increasing schedule and equipment checks to every six hours in the final 72 hours if permitted. Use airline schedules, public fares and approved public seat maps. A locked machine, failed source, challenge or signed-in-only information becomes an explicit gap with last success and next opportunity. A new selected interactive check follows [008](#decision-08); a watch never grants account access. Respect rate limits, use bounded backoff and coalesce missed intervals into one wake-up check. Stop departed legs and expire the watch after the last arrival or earlier user cutoff.

`tick` executes deterministic, qualified public adapters without a model, interactive profile or harness credentials. It checks the site switch and current allowance before each read. At enrollment show each event as public-observable, attended-only or unavailable. Only public events are actively watched. Seat reassignment or private booking cancellation normally requires attended confirmation; do not imply that a public flight check monitors an individual reservation. Re-evaluate on an approved local update.

For each source and action store `background = disabled | enabled`, default disabled, changeable only through the private surface. Require both enabled status and current background qualification. Disabling revokes pending tasks before dispatch. Show private alert details in the local watch status view, not on a lock screen.

#### Event rules

- **Before purchase:** compare fresh like-for-like whole-party airline totals against the pinned baseline, not the last sample. Same currency, party, ticket protections, included extras, cabin and restrictions are required. A flexible-window alternative must satisfy the same stay and policy; identify it as a different itinerary, not a price cut on the original.
- **After purchase:** compare against the actual paid baseline. Count only recoverable cash or a traveler-approved credit value under verified fare rules, net of replacement cost, fees and lost extras. Do not double-count a fee already deducted. Unknown recoverability is a prompt for verification, never claimed savings. No automatic exchange.
- **Threshold:** default to at least 25% in either case. With positive baseline `B` in minor units and net savings `S`, compare `100*S >= 25*B` without rounding. Before purchase `S = B − new total`; after purchase `S = recoverable value − replacement total − incremental penalties`. A zero or missing baseline disables percentage triggers. Reset only by explicit choice or confirmed purchase, not after an alert.
- **Regardless of price:** flag newly feasible superior party seating, changed equipment or cabin layout, seat reassignment, cancellation, schedule or terminal changes and broken transfer assumptions. Re-evaluate [004](#decision-04) and [005](#decision-05). State confirmed versus inferred changes; a missing feed is a coverage warning, not a cancellation.

Persist state transition and a local notification outbox atomically. Key by watch, affected leg, event class and transition revision. Suppress identical ongoing observations; re-arm after verified recovery. Check enrollment and revision again at dispatch; deleting a watch cancels undelivered work. Use private in-app details and generic OS notifications by default, without names, dates, prices or routes on the lock screen. Delivery failures remain visible, retry boundedly using the same identifier, and never imply guaranteed exactly-once delivery across an OS crash.

### Alternatives and consequences

Hosted polling offers better uptime but needs persistent access and a second privacy boundary. Airline-native alerts can complement this process but do not evaluate the user's complete rules. A local watch can miss transient changes; expose that limitation at enrollment and in status.

### Acceptance criteria

- With a 10,000-unit baseline, trigger at 2,500 saved, not 2,499. A lower advertised fare with penalties below the savings threshold, different conditions, unknown credit value or stale price sends no savings claim.
- A seat opening, same-type refit or transfer-breaking terminal change alerts independently of price. Persistent repetition, recovery and recurrence generate one logical event per transition.
- Sleep through multiple intervals, lose access and resume: show the gap, run one catch-up and never launch login. A cancelled watch cannot emit queued notifications or collect new data.

## Decision 10

**Qualify capabilities against the traveler-visible journey**

### Context

A parser can pass a fixture while a real airline hides fees or requires a commitment. The product is useful only when users know which parts worked, what remains unknown and where they can buy the actual flight. A successful research run is not authorization to execute.

### Decision

Maintain a per-site capability matrix for public search, full route expansion, precise airline price, transfer evidence, equipment match, live seat inspection, user-assisted sign-in, reversible form fill, review handoff and watch refresh. Scope entries to site, market, locale, flow, adapter version and observation date. States: `unverified`, `observed`, `blocked`, `unsupported`, `regressed`. Only an observed capability may be advertised as working. A subsequent conflicting observation demotes it immediately. Changes to page contract or adapter invalidate affected evidence; requalify before advertising again. Never disguise a manual step as automation.

Distinguish technical support, owner authorization and site terms. Record the site, action, terms reference, date and known restrictions; disclose material restrictions to the operator. For example, [Delta's terms](https://www.delta.com/us/en/legal/terms-of-use) restrict automated access. User direction is not evidence of site permission. Assess ordinary attended interaction independently of unattended collection: no default carrier blacklist, no circumvention, and no automatic promotion to background access. Disable unattended use when permission is unclear or restricted. A real refusal stops the affected flow. Allow private manual observations with explicit provenance; these never qualify automation. Site shutoff invalidates active grants and future work. Separate historical release attestations from current, dated local capability status.

#### Proof scenarios

- **Policy and recovery:** independent reference cases for party changes, exact versus flexible dates, overnight and daylight-saving boundaries, changing a policy revision and interrupting a search. Compare the resulting task ledger against the explicit expected set, not just the count.
- **Search and comparison:** use a bounded itinerary with multiple hubs, aliases, conditional returns, sold-out alternatives, a hidden short-haul cabin downgrade, a disfavored hub, a late terminal assignment and different ticket partitions. Compare the enumerated paths, rejected reasons, missing-source ledger, seat graph and whole-party arithmetic against a human-checked reference. Include an intentionally incomplete search.
- **Overnight and handoff:** compare a comfortable same-day option with premium overnight, occupancy and ground costs. Exercise private browser states locally with synthetic, non-identifying pages, including redirects, surprise charges and a commitment disguised as navigation. Then conduct consented, supervised airline-direct runs with the actual account holder. Never submit fabricated passenger information to a live site. Stop at the last uncommitted step; actual payment is outside qualification.
- **Monitoring:** advance a controlled local clock through threshold equality, disrupted transfers, disappearing availability, sleep, wake, retries and revocation. Verify the user-visible event, evidence freshness and absence of unwanted actions.

#### Live acceptance boundary

Include multi-city, hotel-rate and ground-quote reads as distinct capabilities. Qualification mode allows operator-authorized, narrowly scoped supervised trials of unverified workflows; normal operation requires observed support. Each site qualifies independently. Block a live gate if no named site demonstrates the claimed automated behavior; a manual case or synthetic success is not a substitute. Unsupported steps stay manual, with no advertised automation. Changing a release claim requires an explicit scope decision, not a vacuous pass.

On a traveler-approved real long-haul journey to a smaller international destination, compare the agent's source ledger with a manual sweep of the same date pair, cabin, party and market in a narrow time window. Recheck discrepancies before assigning cause. Require every known viable route accounted for, zero unmarked missing branches, no unsupported cabin/seat claims and a matching current airline total for each claimed verified handoff. Record price movement separately from extraction errors. Qualify solo and multi-traveler behavior, including the safe fallback if seats are unavailable before payment. Do not claim that a small sample proves universal coverage.

Record only sanitized case IDs, capability revisions, timestamps, outcomes, reason codes and aggregate discrepancies. Keep personal evidence local and minimize it; publish no private itinerary, screenshots or credentials. Tests use synthetic fixtures, not copied account pages. If access is missing, record the blocked capability and the exact manual boundary. A blocked live gate is not a pass. Maintain a per-site off switch that stops new jobs and invalidates pending grants while preserving read-only comparisons with stale labels.

### Alternatives and consequences

CI-only qualification cannot see live airline drift. Live-only testing is nondeterministic and risks real charges. Combining deterministic reference cases with supervised, reversible checks makes regressions diagnosable and limits claims to demonstrated behavior.

### Acceptance criteria

- Reproduce deterministic cases using controlled inputs and sanitized outputs. Live cases are scoped operator attestations: record the manual reference before seeing agent results; check at least one solo and one party case per advertised carrier, separately for public pricing and later for attended handoff. Surface the observation date with every support claim.
- Removing an adapter, changing a page or failing a live step degrades only the affected capabilities, never produces a false success and reveals a manual continuation. A stopped adapter cannot act on an earlier grant.
- A release claim names its verified capability set and supported limitations. A clean deterministic run without supervised evidence cannot establish live checkout support.

## Decision 11

**Install, disclose and update one portable skill pack**

### Context

Amends [01](#decision-01) at [the initial design revision](https://github.com/robertelee78/flights/blob/a6e603c75ba205f7817350875c1800ac03d14133/docs/adr/ADR-001-flight-concierge.md#decision-01). A private service with a prompt in front of it would not meet the requirement. The operator wants the same lifecycle and progressive disclosure as [Agent Work Accountability](https://github.com/robertelee78/agent-work-accountability): one installation independent of the working directory, one manager, one discoverable skill, one source of instructions. AWA manages planning; it is not a runtime dependency. Do not modify `awa` or require GitHub authentication for travel.

### Decision

#### Portable artifact and progressive disclosure

Distribute the complete `skills/flights/` directory. Only its root `SKILL.md` may register a skill. Byte-zero YAML contains `name: flights`, a trigger-focused description (at most 1,024 characters) and `metadata.version` as a semantic version. Keep the entry to at most 120 nonblank lines: scope, shared authority and freshness rules, version check and a relative-link routing table. Do not inline the domain manuals, all airport rules, account setup, release notes or trip data. Optional agent metadata belongs under `agents/`. Core procedures use common operations, not one client's paths, tools, checkout or orchestration framework.

Use three distinct kinds of disclosure. **Procedure** is the single registered tree: what to do next. **Authored expertise** is reusable knowledge such as reading a cabin diagram or evaluating through-check rules; cite a specific reference only as needed. **Trip lookup** is a read-only view of the engine's current evidence, not another procedure or writable source. Resolve run, policy revision, market, party, operating flight, date, seller, scope and freshness before ranking compatible observations. Keep provenance and superseded state. Two guides citing one observation do not corroborate it. Neither lookup nor a reference authorizes work. No graph service is needed.

The following is the authoring contract for the shipped procedures, not an instruction to put this ADR in the skill. Depth ends at root → domain → operation. A domain without suboperations can itself teach one operation. A session MUST open the root first. For an unambiguous situation the root MUST link directly to the matching leaf; that leaf MUST bind its domain before any action. For an ambiguous request the root MUST instead route to the domain to choose the leaf. No sibling preloading. Open schemas and templates only to create or verify their artifact. Cache reads only within the loaded revision. Resolve all links and helpers relative to the containing guide.

1. **Root:** purpose and fact owners, one RFC 2119 declaration for the entire tree, how to read it, shared path/output conventions, standing responsibilities with links, situation-to-file routes, universal invariants and observable completion. No command sequences. Keep obligations that could be silently violated before routing here, including treating pages as data, no autonomous purchases and no proof from a click.
2. **Domain:** frontmatter `name` and `description` starting “Domain for … Open to …”, governing idea, `## Route`, inherited rules and shared mechanics taught once. Link shared definitions by anchor in `model/GUIDE.md`; open it only when referenced or the current guide cannot resolve a question.
3. **Leaf:** frontmatter `name: <domain>-<operation>` and “Open when … Teaches …” description; explicit binding such as `A session working this leaf MUST also follow the [search domain rules](../GUIDE.md).` Then `## When to use` if needed, `## Steps` in execution order (or named operations on one object), `## What the results mean`, specific edge cases and `## Dropping down a level`. The leaf gives exact typed calls or commands, expected artifacts and observed results. Map every exit, refusal and stable output prefix to its meaning, required action and prohibited shortcuts. Drop-down means authorized diagnostics or a manual continuation under the same limits, not extra privileges.
4. **Routing:** precede every route table with an explicit MUST sentence directing the session to open the named destination. Rows start with an observable user situation, not a filename. Link across domains when state requires it. The final root row routes an unexplained failure to the current leaf's drop-down section. Route again after each observed change instead of executing a previously guessed sequence.
5. **Authoring:** inventory triggers and obligations first; write leaves from real commands or faithful simulators, lift shared mechanics to domains, write the root last. Each instruction names its actor and an uppercase RFC 2119 keyword at the appropriate strength. Descriptive prose creates no obligation. Quote only observed output, match stable prefixes and keep each fact at its highest applicable layer. Repeat a short guardrail only where direct entry risks silent harm. Audit reachability and requirement coverage before removing old guidance or bumping the version.

| Domain | Leaf examples | Load only when |
|---|---|---|
| `access` | `doctor`, `update`, `remove` | Diagnose a capability, explicitly update or remove the pack |
| `plan` | `party`, `dates`, `preferences` | Resolve constraints, local input or consent |
| `search` | `routes`, `fares`, `connections` | Find candidate paths or resolve a gap in a quote |
| `compare` | `seats`, `overnight`, `board` | Inspect products, stopovers or alternatives |
| `prepare` | `authenticate`, `review`, `split` | The traveler has selected a specific seller and journey |
| `watch` | `enroll`, `recheck`, `stop` | Manage an explicitly requested watch |

Only advertise operations actually available at the installed revision. The first cut supplies the router, lifecycle procedures and verified local flows. Each subsequent capability story owns its linked guide and a consumer walkthrough as part of the same outcome. A public route query must not preload login, private data, watch or updater instructions. When someone asks why a price changed, load the fare procedure, not the entire pack. A setup request alone cannot open a live booking. Without a compatible broker, portable instructions still support sanitized planning, setup diagnosis and explicit manual continuation, never an unconstrained browser fallback. The engine owns decisions; instruction text cannot authorize a new action.

In restricted sessions expose a read-only guide operation limited to the validated relative-link graph for the active pack revision. Refuse escapes, external paths and links outside that graph. Record the ordered guide IDs and initial version, revision and digest at session load. Recheck identity before sensitive steps. A shell-capable client can route, read guides and plan with sanitized inputs. The PATH CLI exposes management and sanitized planning only; the operator runs management mutations. Live reads, private operations and interactive preparation require a qualified channel, never an argument, environment flag or approval field. A trusted launcher passes an inherited private pipe bound to its qualified host instance and locally confirmed broker grant; reject an arbitrary caller-provided pipe without that binding. Return `blocked` with safe continuation otherwise. Enrolled scheduler ticks use their own public-only authority, never that interactive grant.

The Python engine uses the standard library and executes only from the installed managed revision, not from copied skill trees. Copies contain portable instructions and resources, never independent engines sharing a database. Pin exact Playwright and Chromium versions and artifact hashes in the managed revision; fetch only on explicit `setup browser` or `update`, verify before activation and record them in the integration receipt. Keep the isolated versioned environment outside the skill and Git trees. Stage and qualify replacements before activation, retain the previous environment for failed-update recovery and remove only owned versions on uninstall. No updater runs data migrations. Migrate on first engine open after successful activation under 01; never automatically downgrade an already migrated database.

#### Demand-driven execution

A request is not a command to read the whole tree. Route by the next unresolved decision and the current typed state. Load one operation at a time. A complete trip may need several, but a follow-up reuses the existing plan and reads only the missing procedure. No startup traversal of guides, provider catalogs, or account records. Keep safety and authorization enforcement at the broker regardless of what the model has read.

- A natural-language search with complete inputs routes straight to `search/routes`; it still runs the engine's `plan` validation. Consult `plan/dates` only for ambiguity or an explicit change. Never load `prepare` to learn whether an airline sells a flight.
- “Why is this more expensive?” resolves the selected quote and opens `search/fares`. A new suite fee can lead to `compare/seats` for the affected segment. Do not rebuild the route graph or reload hotel guides.
- Consult airline-specific facts only when an active operation needs that carrier and step. Provider references behind the leaf have no procedural obligations of their own; they are not a fourth layer. Keep operational rules in the leaf. Localize failures: one unsupported airline opens only its recovery path.
- A seat change invalidates affected seat costs, ranking and selection, not unrelated schedules. A date or party change requires a new plan. Stop reading once the operation succeeds, needs human input or is blocked. Re-entering a guide without a state change is a routing loop; a backlink to domain rules is not. Report a broken link rather than scanning for substitutes.
- The engine enforces required checks even if a guide was not loaded. Summaries always show coverage, unresolved, conditional and suppressed counts, and as-observed age. A skipped procedure never means its invariant passed.
- Apply the same discipline to results. The engine exhausts the coverage ledger independently of context size. Give the model a compact summary, counts, stable IDs and continuation handles. Retrieve details by snapshot, itinerary, segment or gap only when needed. Never dump raw pages, full seat maps, all supplier rows or all guide files into chat. A user can still request every option via stable pagination or the board. Reject handles from another snapshot and report when a refresh is needed.

#### Installation and client integration

The planned canonical bootstrap is `curl -fsSL https://raw.githubusercontent.com/robertelee78/flights/main/install.sh | bash`. Document it as runnable only after live publication and proof. Also support reviewing the script before running it, and local `./install.sh --source PATH`. Scripts must run with stock macOS Bash 3.2, Git, tar, diff and Python 3; diagnose the engine's separate Python 3.12+, browser, extension and native-host prerequisites. No elevated privileges, background enrollment, browser login or mutation of the working repository. Default managed channel is the HTTPS `robertelee78/flights` Git remote on `main`, with a dedicated checkout at `${FLIGHTS_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/flights}` and executable `bin/flights` linked into `${FLIGHTS_BIN_DIR:-$HOME/.local/bin}`. Keep profile databases and browser state outside that checkout. Print an actionable PATH fix instead of rewriting shell startup files.

- `--presets all` defaults to the AWA path adapters: `agents` (`${AGENTS_SKILLS_DIR:-$HOME/.agents/skills}`, including OMP discovery), `codex` (`${CODEX_HOME:-$HOME/.codex}/skills`), `claude` (`${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills`) and `opencode` (`${XDG_CONFIG_HOME:-$HOME/.config}/opencode/skills`). Accept trimmed comma lists, `--targets` as an alias, `none` plus repeatable `--target-dir PATH`, `--bin-dir`, `--no-cli`, `--no-guidance`, `--copy`, `--replace` and `--help`. Deduplicate resolved destinations; reject unknown presets and empty selection. Verify OMP discovery explicitly; offer the correct additional target when shared discovery is disabled. Never equate file discovery with broker qualification.
- Default links point to one managed source. `--copy` installs the entire portable tree without caches, each with a versioned JSON receipt including revision, source, mode, version and deterministic SHA-256 over sorted relative file names and contents, excluding the receipt and generated files. `--no-cli` permits standalone guide use; `doctor` and update require the CLI or rerunning the installer. Client integrations are thin adapters. Write only short, clearly delimited activation guidance for selected supported clients, preserving unrelated text, permissions and line endings. `FLIGHTS_GUIDANCE=0` or `--no-guidance` skips that change. Do not create duplicate registration through overlapping discovery paths. Guidance routes flight intent only; it never initiates browsing or installs updates.
- Preflight all destinations, guidance markers, command collisions, writable parents and source validity **before** modifying any target. Refuse ambiguous ownership, malformed markers, unrelated files, mode changes and altered copies. Explicit `--replace` may preserve ordinary conflicts as uniquely named timestamped backups under `${XDG_STATE_HOME:-$HOME/.local/state}/flights/backups` before replacement; never overwrite an unverified checkout, unrelated instruction file or user profile. Reinstalling unchanged content creates no duplicate blocks, links or backups. Report mode, source, version, clean/dirty revision, digest, changed targets and restart instructions.
- A development source stays development-owned and is labeled as such. Never adopt it on update. Store a versioned, atomically written managed receipt inside Git metadata with expected remote name and URL, branch, enrolled targets, guidance policy, installation mode, command location and last known good revision and digest. Validate every field and restrict paths to the explicitly enrolled destinations. Copy receipts attest provenance, not permission to replace modified files.

Use the selected client's instruction file only: `AGENTS.md` at the Codex and OpenCode configuration roots, `CLAUDE.md` at the Claude configuration root, none for the shared agents directory or arbitrary paths. OMP discovers the portable pack through the shared target; its separately enrolled extension provides restricted tools. No global instruction block grants access.

#### Manager and recovery

| Interface | Operator contract |
|---|---|
| `flights help`, `flights version` | Discover management and domain operations; report exact skill version, source path, revision, clean/dirty state and digest from any directory. |
| `flights status --json` | Read-only installed/loaded identity, target consistency, support modes and watch health; never expose traveler, browser or account contents. |
| `flights doctor [--json]` | Diagnose receipt, drift, links, CLI, runtime, host isolation, browser prerequisites, registration, storage protection and scheduler state. Name the affected capability, observed cause and exact corrective action; never log in or start a search. |
| `flights setup host`, `flights setup browser`, `flights setup scheduler` | Preview scope and paths, then require local confirmation to enroll or repair one integration. Idempotent; never implied by bootstrap or update. No automatic watch enrollment. |
| `flights update --check` | Read remote branch identity and report current or differing revisions without changing checkout, refs, client integration or runtime state. A difference is not proof of a safe fast-forward. |
| `flights update [--no-guidance] [--verbose]` | Explicit refresh from the recorded managed channel only. Quiet status and restart reminder on change, verbose progress on request. Preserve opt-outs and custom targets; never expand to new clients silently. |
| `flights uninstall` | Preview owned integrations and request confirmation. Revoke grants, unload jobs and remove only owned links, unmodified copies, registration and guidance blocks. Keep private data unless separately purged under 01. Report every retained or user-modified target. |

Use versioned JSON with `ok`, `version`, `revision`, `checks` and `remediation` where JSON is offered. Exit 0 for success including a successful availability check, 1 for operational failure, 2 for invalid use, unsafe provenance or failed readiness, 75 for concurrent operation or transient busy state. A missing optional browser capability must not misreport portable guide health. Compare loaded pack version and revision to the manager before sensitive operations; on drift require a new agent session, not a hot reload.

The `access/setup` leaf covers an integration receipt under the managed installation: component version, installation paths, ownership evidence and configuration digest. `engine` owns host setup, `broker` owns the isolated practice browser, `login` owns Safari app and extension registration, enrollment and revocation, and `scheduler` owns LaunchAgent setup. Refresh only previously enrolled integrations. Verify the actual loaded extension version on each connection; on mismatch block and request reload. Each new capability owns its guide, setup if needed, receipt enrollment, status and doctor checks, update interlocks and removal proof. The initial lifecycle framework reports later features as not installed, never as working.

`main` is both integration branch and update channel. Each merge must be independently safe to install, with unqualified behavior disabled and unadvertised even before the milestone gate. Bump `metadata.version` for each published pack behavior or instruction change; identify every revision separately, including documentation-only merges. A missing loaded identity prevents privileged actions. Keep the lock owner PID and process start identity; reclaim only a proven abandoned lock under exclusive recovery, never merely because time passed.

Use increasing pre-gate versions such as `0.1.0-dev.1` until the gate integration sets `0.1.0`. Keep versions monotonic if later milestones overlap. `engine` owns host qualification and the bounded guide reader. Require a private local user gesture for setup and removal, not piped confirmation. `lifecycle` provides the minimal native confirmation dialog independent of the model and traveler data, available before host enrollment.

Use one per-user exclusive mutation lock for bootstrap, refresh and removal. Refuse concurrent installs, active checkout, active watch ticks or an incompatible open data migration; quiesce dispatch before changing code. Refuse missing or invalid receipts, altered origin, detached or wrong branch, dirty tracked or untracked files, local-only commits, non-fast-forward history and unverified ownership. Stage the exact fetched revision, validate the pack, manager and dependency compatibility before switching, and advance only by fast-forward. A shallow history must prove ancestry or stop. Reconcile installed links and guidance even on a current revision; preserve managed copy opt-ins and back up old copies, refusing local edits. The one-line reinstall follows the same rules. No silent channel changes, automatic updates or claim that an HTTPS checkout is an independently signed release.

Journal the previous revision and target backups outside the checkout before activation. On failure restore only this operation's owned changes; after interruption finish recovery before another mutation. Prevent mixed-version execution until checkout, targets, receipts and content digests agree. Validate actual installed paths after changing them. Never roll back private trip data as an updater side effect. Refresh runtime qualification after an update; existing clients must restart to discover changed guidance. Show precise recovery instructions if rollback itself cannot finish.

### Alternatives and consequences

An OMP-only plugin, copied prompt, always-running app or monolithic manual would lose portability, safe update ownership or selective context loading. One channel is easier to repair but trusts the upstream account. A client loading a copy can drift; only a checked receipt and path establish the installed bytes. Distribution is part of the first milestone, not a later convenience.

### Acceptance criteria

- On an isolated home, use the real installer, CLI and a temporary Git origin. Exercise stock Bash, four presets, a custom directory with spaces, no-target failure, no guidance/CLI, idempotence, link and copy, conflicts late in the target list, backup and preservation of unrelated instructions. Discover one skill from a fresh OMP session outside any repository.
- Prove current and changed `update --check` leave the installation untouched. Advance the origin, run `flights update`, verify exact effective bytes across targets and resume from a failed refresh. Reject dirty, divergent, wrong-origin, wrong-branch, development, tampered-receipt and concurrent updates without losing user work. Verify doctor, stale-session warning and removal through installed commands.
- Validate frontmatter, version agreement, links, bounded entry, reachable leaves, no nested skill registration, no embedded machine paths or client-specific core dependency. Walk a route request, a fare discrepancy, account handoff and a watch request at their supported milestones; record only the necessary guides and prove no unrelated branch loads. A structural validator alone cannot establish usable instructions.
- Exercise the consumer boundary under the prior approved criteria, not candidate-edited rules. Reuse existing scenarios; retain only meaningful recurring regressions. Report exact revision, observed evidence and blocked checks. A local origin demonstrates update behavior, not live publication; qualify the published bootstrap from a clean environment before advertising it.
- `foundation` owns the clean installation from published `main` after the installer lands, restart and discovery, guide trace and negative probes through the installed PATH command. A shell caller cannot initiate live work or forge approval. Check setup refusal, repeat setup, stale extension detection and removal; prove access survives neither uninstall nor an unqualified host change.
- In fresh and continuing sessions record ordered guide paths and result fetches, not sensitive contents. A fare-only follow-up loads no new route, login, unrelated carrier or watch instructions and performs no new route search. A selected segment fetch returns only its detail. Traversing every result page yields the same IDs exactly once as the full ledger; expired handles cannot drift into another trip. A missing guide or routing loop fails locally. Require these checks in the relevant capability story, not just the initial router.
- The pack validator checks relative files and anchors, frontmatter, adapter metadata invoking the skill by name, portable dependencies, one registered entry, maximum depth, reachable routes, mandatory route lead-ins, domain bindings, results and drop-down sections. Independent instruction review checks actor/keyword use, authentic outputs and every refusal's next action. Demonstrate a direct fare route and an ambiguous domain route converging on the same procedure and inherited rules, then a failed operation routing to its diagnostics without loading siblings.

## Decision 12

**Discover the physical network before pruning, selling or combining tickets**

### Context

An airline's end-to-end offer list is a view of its distribution agreements and available inventory, not a route map. Independent transatlantic and local tickets can make a valuable trip that no one website will offer. The completed bounded graph and protected-fare operations remain useful components, not proof of end-to-end coverage.

### Decision

The objective is a comfortable way from the requested origin to the destination. Judge the actual cabin and seat on each leg, whole-party fit, transfer effort and risk, time in transit and useful rest alongside the real price. For families lead with the least stressful feasible journey. Explain actual proximity and supervision, the number of times the family must move or handle bags, usable delay margin after required steps, likely sleep and disruption recovery. Do not let a cheaper, faster or nominally higher-cabin option silently outrank a safer family fit. Retain the international-first and rest tradeoffs, letting the traveler choose. More coverage is a means, not the recommendation. No commercial feed or end-to-end seller is required.

This amends the [previously approved volume](https://github.com/robertelee78/flights/blob/261e459a70442187a13f798f5ce0a4fa90546179/docs/adr/ADR-001-flight-concierge.md). The traveler approved the revised scope on 2026-12-27. Decisions 01–11 and their delivered checks remain binding except for the specific general-search deltas below. The earlier one-connection, continuous and intentional-night evaluators remain useful as specialized checks; they are not the complete journey search. No checkout or purchase authority is added.

| Prior contract | Controlling rule for general search |
|---|---|
| 01 task key and 02 policy envelope | Extend identity with direction, roster role, edge, service day, physical path, ordered ticket boundaries and revision as applicable. Explicit hard constraints still prune; a preference for one connection is not a discovery limit. |
| 03 enumeration steps 1–4, zero/one cap and two-stop rejection | Discover through two connections. Default to pricing viable shorter paths; two connections are a reserve as defined below. Count a deliberate hotel break as one connection. |
| 04 continuous-transfer vetoes, 120–240 minutes and 07 independent tickets only at an overnight break | Retain all protected-class rules. Apply the separate independent-boundary test below to same-day self-transfers; never relax a protected-class test to pass them. |
| 05–06 eligibility, price, comparison class, 07 same-day suppression and 08 interrupted handoff | Include each boundary type and complete ticket partitions. No cross-class suppression or single protected fare inferred from multiple purchases. |
| 06 first-tier comfort order | Add a family lead: verified fit and adult access, fewer transfers and bag-handling steps, more usable buffer and rest, then premium product, elapsed time and cost. Keep the original picks visible. Solo preferences are unchanged. |
| 06 exclusion of award redemption | Permit research on whole-party airline award offers and transfer options alongside cash. Never initiate redemption, transfer or account linking. |
| 08 and 10 individual public reads; 11 entry routes | Add a bounded, attended schedule-only batch and an independent network-first entry. No inherited grant, background read, sign-in or payment. |
| 09 comparability | Protection and boundary vector are mandatory for comparison. Independent-ticket watches remain unsupported until separately qualified; no old capability implicitly covers a new shape. |

1. Start with airport identities and travel dates. Construct separate directed departure and arrival rosters for each endpoint and each direction using public route maps and timetables, independently of booking websites. Cross-check independent sources. Preserve source, observed time, advertised counts, pagination completeness, start/end season, service weekdays and carrier evidence. Reciprocal services are leads only until confirmed in the travel direction. Capture every carrier on a leg including expanded/overflow lists; distinguish flight operator from marketing partners. Missing, blocked, stale or unexpanded lists are gaps, never negatives.
2. Enumerate simple physical paths with zero, one and two connections **per direction** before applying preferences. For one stop join origin departures with destination arrivals. For two stops verify the directed middle edge between the two hub sets; use bounded batched hub schedules, not just additional through results or an unverified Cartesian product. Union independent through and timetable leads. Do not assume a common carrier, alliance, seller, through fare or symmetric return. Retain missing bridge and opposite-direction work explicitly. Expand actual dates, including rollover, overnight and seasonal boundaries, and each operating flight and marketed alias. Validate UTC chronology and technical stops; reject cycles, airport swaps and more than two actual connections. Keep every combination inspectable by stable identity.
3. **Then** prune by traveler requirements and rank by the effective preferences. A one-connection preference is not a discovery cap. Evaluate premium cabin eligibility, geography, time, terminal, baggage, carrier and family-fit rules against actual evidence; keep a visible rejected/conditional ledger. Expand pricing work only after a route inventory or explicit partial checkpoint exists. A seller search here means a party- and cabin-specific availability or price query, not reading a published airline timetable. Use through results only to extend, never define, the initial roster. Two-connection options remain inspectable but unpriced by default. Price and consider them only on explicit request or when no viable shorter option meets the traveler's hard needs for that direction, date and protection class. A shorter self-transfer cannot defer a protected alternative. If shorter coverage is incomplete, label the fallback provisional and retain the shorter-route gaps. Do not infer failure from an unpriced or unresolved option. Do not trade party safety or a hard cabin floor for fewer stops. Do not wait for every source to unlock before showing partial results. The traveler can inspect flight paths, carriers and schedule gaps before any seller interaction. Distinguish complete-within-scope from open or interrupted work and never claim worldwide completeness.
4. For each retained option generate protected seller combinations, mixed-operator through tickets, and independently ticketed contiguous portions, including a transatlantic round trip plus separately bought regional flights and dissimilar return paths. Price the actual complete partitions directly with their selling airlines, not a sum of segment minima. Support one-way, return and multi-city seller searches for real partitions. Retain currencies, party ages, availability, mandatory costs, fare conditions, equipment, booking paths and clock boundaries per partition. Sum each whole-party ticket exactly once, including applicable extras once at their actual scope. A missing component cannot yield a known combined total. Mixed currencies retain native subtotals; only a dated, sourced conversion may give a labelled indicative estimate. It is not payable, never wins a cross-currency lowest-total label and cannot trigger savings. No seller offering the entire trip is required.
5. Present **protected**, **same-day independent** and **intentional overnight** alternatives separately, never automatically substitute one class for another. At a same-day independent boundary require at least 120 minutes of elapsed connection time, inclusive, or a higher applicable minimum. This is a floor, not a safe-connection guarantee. No default four-hour ceiling applies to independent tickets. A long same-day gap stays visible with a comfort penalty unless a hard rule excludes it. A self-transfer, lack of protection, reclaim/recheck and new check-in are disclosed risks rather than automatic vetoes in this class alone. Airport change, known entry ineligibility, a missed cutoff or insufficient elapsed time after all necessary steps are vetoes. Mandatory airport and terminal policies still prune. Missing evidence for any hard test keeps it conditional. Disclose any lack of missed-connection protection, immigration/entry, reclaim, recheck, transfer and security requirements and actual airline cutoffs. Evaluate feasibility from those steps, including the user's effective terminal and airport rules. Exclude known impossibilities and keep unverified cases conditional. Independent purchases are not protected by a shared airline, alliance, cart or locator. Keep the existing continuous-ticket checks inside each partition and the hotel checks across a deliberate night. Disclose separate-ticket failure exposure and require an explicit traveler choice, revalidation and one-at-a-time handoffs before any preparation. No purchase, cancellation or paid commitment.
6. Assign each direction its exact ordered boundary vector (`protected`, `same_day_independent`, `overnight_protected`, `overnight_independent`). Keep both flags for a direction combining an independent same-day boundary with a night; show it as independent with an overnight, never protected throughout. Include the vector in the comparison class. Within each class apply fallback, eligible stop dominance and separate comfort, cost and time picks. Independent tickets cannot displace a protected pick, hold a protected fallback or suppress overnight work. A genuinely better international-first or rest alternative stays visible. Lead with a compact comfort comparison and the reason each choice remains, not a graph dump.

7. Allow one visible, operator-approved public schedule batch in the qualified channel, listing exact sources, directed airport scope, dates, maximum reads, action and time budgets. Each read uses a fresh signed-out context; enforce one interaction per site, backoff and rate limits, cancellation, expiry and site shutoff at every step. Stop and checkpoint on exhaustion. Require fresh approval for expansion, cookies, location and any new permission; never turn a prompt into a general grant. Closing a session ends the batch. Unknown pages, login prompts and challenges remain stops. Price queries are separate from this grant. New capability identities for roster, bridge, schedule batch, independent partition pricing, award prices and transfer terms require their own evidence; existing route-expansion or cash-price evidence does not qualify them.

8. Run the same visible flow through installed skill, chat, board and live qualification. Keep acquisition separate from computation and qualification. Route discovery must not open seller/login/checkout guides. Persist a bounded, resumable denominator of directed rosters, hubs, bridges, flights, partitions and open gaps beyond the size of one model response. Refresh only invalidated branches. Retain partial and negative evidence; missing prices cannot erase a discovered route. Do not advertise live coverage without a current independently checked seller result.

9. Compare whole-party cash, award and mixed-payment itineraries, including a long-haul award and cash regional flights. After physical discovery, build the applicable award roster from Delta SkyMiles, Virgin Atlantic Flying Club, their current redemption partners and all current American Express Membership Rewards airline transfer partners for the applicable country. Record source, market, terms and verification date. Treat earning, redemption and bank-transfer relationships as different directed edges. A listed partner, published award chart, cash seat or single award seat is never proof of availability for a party. Require the selling program's own dated full-party price, actual flight numbers, per-leg cabin and booking restrictions. Preserve taxes, carrier-imposed surcharges and every other cash fee separately from program points. Show native totals per currency and per program, cash-only, award-only and mixed alternatives separately. Payment basis (native currencies and programs per ticket) is part of the comparison class. Cash, award and mixed rows cannot take one another's picks, dominate or suppress one another. Mixed means different tickets for successive portions, never splitting travelers on the same flight. No implicit point valuation or cross-program sum. A current, sourced transfer ratio, increment, minimum, eligibility, promotion, timing and applicable fees may support an indicative funding calculation; never assume balances, availability on another program, instant transfers or a reversible transaction. Mark unknowns and transfer-delay risk. No transfers, redemptions, holds, account linking or cash purchases. Signed-out research stays public; a login-only offer is a named gap, not permission to authenticate. No cash-only savings trigger applies to an award or changed payment basis. Until separately qualified, award portions are research and user-operated handoff only. Disclose that a points transfer may be irreversible and is always the traveler's own action outside the product.

### Acceptance criteria

- Start with only endpoint airports, dates and source scope. A controlled, independently enumerated directed graph matches all nonstop, one- and two-connection paths including mixed operators on every leg, an asymmetric return, a bridge missing from through results, a seasonal service, a next-day flight and a hidden carrier. A missing reverse direction is not inferred. A three-connection itinerary and airport swaps do not qualify. Observe **zero seller searches before discovery**. A blocked roster or budget interruption keeps a named resumable hole.
- An unavailable end-to-end offer does not erase separately saleable air components. Show a protected interline fare, distinct same-day independent tickets and a true overnight separately. Test 119/120 minutes, higher applicable cutoffs, known mandatory reclaim, unverified entry, misconnection exposure, missing regional prices and changed inventory. No separate ticket is presented as guaranteed or as one protected through fare. The user alone decides whether to proceed.
- Exercise an outbound night plus a second connection, mixed boundary types, an unprotected five-hour layover, a cheaper self-transfer unable to suppress a protected pick, and mixed currencies with and without an indicative exchange rate. A viable shorter path defers two-connection pricing; an explicit request or demonstrated lack of shorter paths activates it. Exercise batch limits, cancellation, new permissions and revocation; changing priority never reduces the denominator.
- Before the public comparison release, independently compare the observed airline and hub roster in each direction, actual dated operating combinations, conditional exclusions and both solo and family direct prices with a blind reference. Every known gap and unsupported action must be marked. A single seller's negative response cannot close the graph. No change to account, checkout, release or purchase authority is implied.

- A family with verified adjacent seating and a manageable transfer leads over a higher cabin with inaccessible or unverified seating. A shorter independent journey does not defer a protected two-connection reserve. Compare one-seat-only availability against a full-party award, a partner-specific inventory difference and mixed award/cash partitions. Exercise missing taxes, incompatible points, changed transfer terms and a delayed transfer. A program requiring login stays unverified; no funding or booking step occurs. A small award cash co-payment cannot displace an all-cash choice, or vice versa.

### Delivery ownership

The `sweep` gate requires `classes` as well as its existing prerequisites. The `split` story also requires `classes` and must support separate same-day as well as overnight tickets. `handoff` inherits both requirements through `sweep` and `split`. The `rosters`, `partitions` and `awards` stories own their new source adapters and require an attended smoke check on a named site for each claimed automated capability; `public` keeps its prior scope. These are additional product obligations, not retroactive changes to the evidence for delivered components.

### Alternatives and consequences

Metasearch and through offers remain useful for discovering exceptions but cannot define the universe. Bounded, date-scoped evidence and reuse of airport rosters reduce traffic. Public websites may lack season or operator data; show missing work explicitly instead of replacing it with a commercial API requirement. Ticket splitting exposes the traveler to independent price changes and missed connections. Additional reach does not cancel safety checks.

## Delivery order

Each key owns the specified acceptance boundary, including the applicable failure cases above. Cross-cutting checks belong to the integration row that first consumes the components. The last column names required predecessor keys, not a blanket dependency on earlier milestones. Start only after design approval and required predecessors are Done. **Delivery is independently accepted integration on the default branch (merge)** for every row. Milestones schedule work; they do not hold a predecessor open until the same release as its dependent. No due dates are implied.

Component stories use their actual operator interface with controlled inputs. `public`, `login` and `checkout` each also require an attended smoke check of their own slice on at least one named site. `foundation`, `sweep`, `handoff` and `wake` own the integrated scenarios for their respective milestones, not mere repetition of the component checks. A live gate needs actual observed automation; no website is presumed qualified by this plan.

Except for the additional adapters in [12](#decision-12), `public` owns signed-out adapters and their integration into the typed observation contract: schedules, metasearch, airline inventory and totals, airport and baggage guidance, aircraft and maps, hotel rates and ground quotes. Its predecessors define the common scoped facts. Other comparison components consume those facts and can be accepted independently on controlled inputs. `sweep` verifies the connected result, not adapter construction. The gate keys include every outcome of their own milestone transitively. A milestone is eligible for closure once its gate is Done; do not infer publication from milestone closure.

- **v0.1.0** — Installable, updatable skill pack with progressive disclosure, local policy and safety engine; no live-search claim.
- **v0.2.0** — Public route and comfort comparison with supervised price verification and separately authorized read-only account research where required; no checkout.
- **v0.3.0** — User-selected, supervised checkout and interrupted trips; no purchases.
- **v0.4.0** — Opt-in monitoring and recovery; no unattended account access.

| Key | Decision | Outcome and acceptance boundary | Milestone | Requires |
|---|---|---|---|---|
| storage | 01 | Private storage: migrate, restore, expire and purge without leaking data | v0.1.0 | — |
| disclosure | 11 | Route one portable skill through validated on-demand domain and operation guides | v0.1.0 | — |
| install | 11 | Install the managed CLI, skill targets and activation guidance without clobbering existing work | v0.1.0 | disclosure |
| update | 11 | Check and fast-forward the managed channel with verified refresh and interruption recovery | v0.1.0 | install |
| lifecycle | 11 | Diagnose effective versions, report host qualification and remove only owned integrations | v0.1.0 | install |
| engine | 01 | Enroll and qualify the host, load scoped guides and recover the typed ledger | v0.1.0 | storage, install, lifecycle |
| private | 01 | Local human input and confirmation: never export identity or accept forged consent | v0.1.0 | storage |
| intent | 02 | Resolve scoped policy and party without implicit preference changes | v0.1.0 | engine, private |
| dates | 02 | Expand dates, nights, ages and deadlines with explicit clipping | v0.1.0 | intent |
| quotes | 06 | Define scoped facts and reconcile party amounts, expiry and currencies | v0.1.0 | engine |
| transfer | 04 | Evaluate individual transfers and airport overrides on typed evidence | v0.1.0 | intent, quotes |
| broker | 08 | Enforce browser state transitions, isolation, detachment and grant denial on controlled pages | v0.1.0 | engine, private |
| matrix | 10 | Gate capabilities by operator authority, observed scope, regression and revocation | v0.1.0 | broker |
| foundation | 10 | Prove installed discovery, upgrade, integrated local policy, recovery and synthetic browser denial | v0.1.0 | dates, transfer, matrix, update, lifecycle |
| public | 08 | Observe signed-out discovery and airline-direct flows, including safe stops | v0.2.0 | foundation |
| routes | 03 | Enumerate dated zero/one-stop candidates and preserve distinct aliases | v0.2.0 | foundation |
| inventory | 03 | Verify all-party fare combinations, sold cabins and coverage gaps | v0.2.0 | routes, quotes |
| terminals | 04 | Collect dated terminal, through-baggage and protection evidence with provenance | v0.2.0 | routes, transfer |
| layout | 05 | Resolve the operating variant or report conflicting seat plans | v0.2.0 | routes, quotes |
| seats | 05 | Check party arrangements, restrictions, seller-specific fees and locked maps | v0.2.0 | layout, inventory |
| ranking | 06 | Rank chat alternatives with fallback, minimum stops, time horizons and conditional reasons | v0.2.0 | inventory, terminals, seats |
| board | 06 | Match chat IDs and totals in a private sortable read-only board | v0.2.0 | ranking |
| rest | 07 | Verify room occupancy, rest window and transfer costs from provider or local quotes | v0.2.0 | routes, quotes |
| overnight | 07 | Compare legitimate ticket partitions, hotel costs and preserved destination nights | v0.2.0 | rest, ranking |
| rosters | 12 | Acquire directed airport rosters and carrier schedules in bounded attended batches | v0.2.0 | public, matrix |
| network | 12 | Enumerate persistent dated mixed-operator paths before requesting fares | v0.2.0 | rosters, routes, dates |
| boundary | 12 | Evaluate same-day independent connections and expose family transfer risks | v0.2.0 | transfer, rest |
| partitions | 12 | Generate and price complete through and independent airline ticket combinations | v0.2.0 | network, boundary, inventory, overnight |
| awards | 12 | Compare whole-party awards, cash charges and eligible transfer programs without transacting | v0.2.0 | network, quotes |
| classes | 12 | Present comfort-first protected, independent and overnight choices in chat and board | v0.2.0 | partitions, awards, board, seats |
| account-research | 08 | Check account-only airline inventory and transfer terms without preparing a purchase | v0.2.0 | network, login, awards |
| sweep | 10 | Qualify public and account-scoped pricing and comparison against a blind manual reference | v0.2.0 | overnight, public, board, classes, account-research |
| login | 08 | Qualify Safari app setup, airline enrollment, repeat invocation across restart, account matching and revocation | v0.3.0 | public, private, ranking |
| checkout | 08 | Verify selected-only passenger entry, transfers, seats and total; stop before commitment and refuse updates during checkout | v0.3.0 | login |
| split | 07 | Sequence user handoffs and stop on loss of onward inventory | v0.3.0 | overnight, checkout, classes |
| handoff | 10 | Qualify real review screens and safe limits across party and interrupted trips | v0.3.0 | split, sweep |
| scheduler | 09 | Manage local jobs, catch-up, privacy, revocation and uninstall; refuse updates during a tick | v0.4.0 | public, matrix |
| events | 09 | Prove comparable net savings, seat changes and disruption transitions | v0.4.0 | scheduler, ranking |
| wake | 10 | Qualify end-to-end observation, delivery, recovery and deletion | v0.4.0 | events, handoff |
