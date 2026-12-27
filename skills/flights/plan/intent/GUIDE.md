---
name: plan-intent
description: Open when resolving a trip or reviewing preferences. Teaches explicit trip overrides, conflicts and native preference consent.
---
# Resolve trip rules

A session working this leaf MUST also follow the [plan domain rules](../GUIDE.md).

## Steps

1. A session MUST use `intent` with the [typed request format](../GUIDE.md#shared-mechanics). The `request` object contains `origin`, `destination`, ISO `outbound_date`, `trip_type` (`one_way` or `round_trip`), optional `travel_mode` (`work` or `vacation`), `date_mode` (`exact` or `flexible`), `anchor_kind` (`home_departure` or `destination_arrival`), `point_of_sale`, `currency`, `required_bags` (`checked_per_traveler`, `cabin_per_traveler`) and `party`. A session MUST supply opaque `traveler_ref` and travel-date `age_outbound` per member and, for a round trip, `return_date` and each `age_return`. It MUST include `individually_ticketed: true` for children and `seating_relationships` with `adult`, `child` and `relationship` (`adjacent`, `within_reach` or `same_row`).
2. The session MAY include destination `nights`, a `date_window` in days `before` and `after`, `price_limit` with `currency` and `party_total_minor`, or `hard_bounds` with `direction`, `kind` such as `arrival_before`, offset timestamp `at` and IANA `zone`. It MUST preserve exact work dates and any fixed deadlines. Flexible trips default to a paired ten-day slide each way.
3. The session MAY provide a sanitized `policy` containing a `revision` and `rules`. A rule has `id`, `field`, `value`, `scope` with `kind` (general, solo, family, work, vacation or airport with an `airport` code), `direction` (both, outbound or return) and `strength` (hard or preference). The session MAY supply trip-only `request.constraints` with `scope.kind` set to `trip`. Examples of fields include `same_operator`, `allowed_terminal_pairs`, `fallback_tier`, `connection_min_minutes`, `seat_groups` and `long_haul_preference`.
4. The session MUST resolve `issues` before proceeding, explain material exceptions using `provenance`, and keep any `resolved_intent` snapshot attached to that exact [research plan](../research/GUIDE.md). It MUST NOT change an active run by saving new defaults.
5. Only the operator MAY run `flights preferences view`, `correct`, `apply`, `revoke` or `forget`. For `correct` the operator MUST supply a JSON object with the full proposed `rules` list on stdin and review the old and new scope locally. For `apply` the operator MUST supply a JSON object containing `request` on stdin and confirm release of the resolved snapshot. Revocation disables future use; forgetting also removes stored revisions. The session MUST NOT supply a gesture, fabricate approval, or save a choice inferred from conversation.

## What the results mean

| Result | Required action |
|---|---|
| 0, ok | The session MAY use the effective policy for that request. It MUST NOT treat a supplied rule as consent. |
| 0, needs_input | The session MUST ask only for material missing or conflicting choices. |
| 0, cancelled | The session MUST leave stored values untouched. |
| 2, blocked | The session MUST state the validation or storage problem without repeating private input. |
| 1 or 75 | The operator SHOULD inspect storage readiness or wait for the active writer. |

## Dropping down a level

The operator MAY inspect the local preference view. The session MUST NOT infer eligibility from partial input or substitute stored ages, names or dates of birth for missing travel-date ages.
