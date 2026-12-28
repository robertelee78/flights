---
name: watch-events
description: Open when checking a watch against a newer airline quote, changed flight or official service status. Teaches comparable savings, evidence limits and alert recovery.
---
# Check changes against the original trip

A session working this leaf MUST also follow the [watch domain rules](../GUIDE.md).

## Steps

1. Start with a retained `watch_id` and the new [comparison snapshot](../../compare/ranking/GUIDE.md). The session MUST use the qualified channel for `watch` with payload `action: compare`, `watch_id`, `snapshot_id`, `offer_id`, `offer_revision` and optional `refund` below. The comparison must be newer and current. The session MUST NOT submit raw passenger details or an assertion that a price is eligible. Only the operator can confirm the exact observation privately. A manual observation is not a background qualification.
2. Before purchase compare the pinned whole-party baseline with the new total. The session MUST compare the same cash currency, party and ages, direct ticket protections, required extras, cabins, stay, policy and restrictions. An allowed date shift or different route is a separate itinerary, not a price drop on the existing flights. Changes to those facts, stale data, points or an unknown component cannot establish savings. The session MUST NOT reset the baseline to the last quote.
3. After purchase the session MUST check recoverability for the exact ticket and replacement. A `refund` object takes `currency`, integer UTC epoch seconds `observed_at` and `current_until`, boolean `rules_verified`, `mode` (`cash` or `credit`), `gross_minor`, `net_minor`, `fees_minor`, `lost_extras_minor`, boolean `credit_accepted` and `credit_value_minor`. Use integer native minor units or null for unknown amounts. Gross is before fees; net already deducts them. If both exist they MUST reconcile. Only additional lost extras not deducted elsewhere go into `lost_extras_minor`. Cash uses false and null for credit. For credit the traveler MUST explicitly confirm the net usable credit value, not its face value. Unverified rules, fees, losses or credit value do not establish savings. No change, cancellation, exchange or purchase occurs.
4. The session MUST evaluate seating, layout, time, terminal and transfer changes independently of cost. An available proposal is not an assignment. Only a traveler-confirmed assigned seat can establish reassignment. An equipment change can remove a particular cabin layout even on the same aircraft type. The session MUST report a missing source as a gap, never as a cancellation. For official status use `action: service`, `watch_id`, `leg_index` (zero-based in itinerary order), `source_kind` (`airline` or `airport`), `cancelled` (boolean), `observed_at`, `valid_until`. The operator MUST confirm that specific official observation locally. A negative service search is not proof.

## What the results mean

- Trigger at **at least 25%** net savings. With a 10,000 baseline, 2,499 does not trigger; 2,500 does. After purchase subtract replacement cost and additional lost extras from confirmed recoverable net or approved usable credit value, never subtracting a fee twice. No positive baseline means no percentage alert.
- `savings_check` of `threshold-met` or `below-threshold` compares this exact itinerary. Flexible alternatives have their own alert state; they do not clear the original. `not-requested` means no price check was due. A mismatch, unsupported basis, stale quote, missing refund or unvalued credit means no qualified savings decision. The session MUST report the reason, not treat uncertainty as recovery.
- `recent_events` reports private, scoped transitions. The session MUST distinguish inferred from confirmed changes, and an active event from recovery. Repeated evidence of the same state is not a new alert. Recovery permits a later recurrence. Use [management](../manage/GUIDE.md) for delivery failures, rechecks, pause and deletion.
- A blocked, incomplete or stale update is not evidence of recovery. Recheck the affected facts. The session MUST NOT infer that an attended-only event is monitored automatically or that a notification was delivered exactly once.

## Dropping down a level

The session MAY request the affected offer's fare, transfer or seating detail only. It MUST preserve separate payment units and missing facts, and stop before sign-in or any commitment. The traveler alone decides how to act.
