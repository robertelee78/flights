---
name: watch-enroll
description: Open when a traveler explicitly requests monitoring of one flight choice. Teaches separate scheduler setup, baseline confirmation and actual coverage limits.
---
# Enroll one watch

A session working this leaf MUST also follow the [watch domain rules](../GUIDE.md).

## Steps

1. Only on explicit request the operator MAY use [setup](../../access/setup/GUIDE.md) to review `flights setup scheduler` on a supported Mac. This installs an hourly clock, not a watch. The session MUST check `flights doctor --json` for enrollment and distinguish the host, browser and clock.
2. Reuse the exact [current choice](../../compare/ranking/GUIDE.md) and ask for event interests, cutoff and notification preference. The session MUST submit operation `watch` with payload exactly `action: enroll`, `snapshot_id`, `offer_id`, `offer_revision`, `scope` (`unbooked` or `purchased`), `expires_at` (UTC epoch seconds), `delivery` (`local` or `notification`) and a distinct `events` list drawn from `schedule`, `equipment`, `savings`, `transfer`, `seats`, `cancellation`. This surface accepts one currently eligible continuous cash ticket with verified fit, not an independent, overnight or award journey. A selected itinerary is not evidence of a purchase.
3. The traveler MUST check the private local summary against the actual itinerary, policy and whole-party amount. Only choose `purchased` if the traveler explicitly confirms the exact paid amount and restrictions match; otherwise cancel. The session MUST NOT request a booking code or account details. The session MUST report which sources are public, attended or unavailable. Public timetable checks do not reveal a private reassignment or booking cancellation. No unattended airline or program source is qualified by this release alone.
4. Retain the returned `watch_id` for [management](../manage/GUIDE.md). The session MUST explain any uncovered events and the difference between an installed clock and effective monitoring. Events requiring attended access remain gaps, not implicit permission for more work.

## What the results mean

- `active` is a retained watch, not a guarantee of live coverage. Only a current permitted public action is eligible. `attended` and `unavailable` sources are **not being monitored**. A watch with no qualified sources collects nothing.
- `cancelled` or `blocked` grants no new authority. The operator MAY review the specific failure; a missing offer or expired snapshot needs a new comparison.
- Daily checks may accelerate to six-hour intervals for schedule and equipment in the final 72 hours. They stop per leg at departure and end no later than the last arrival. Sleep, locks and backoff can cause gaps.

## Dropping down a level

The operator MAY inspect the local status and permissions, or decline to enroll until a source qualifies. The session MUST NOT create an operating-system job itself, claim a background login, or imply that a manual check is automatic.
