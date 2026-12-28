---
name: watch
description: Domain for user-requested local watches. Open to choose enrollment, coverage review or revocation.
---
# Watches

## Route

The session MUST open only the procedure needed.

| Situation | Open |
|---|---|
| A specific current option needs a new watch | [Enroll](enroll/GUIDE.md) |
| The traveler needs status, recheck, pause, resume or deletion | [Manage](manage/GUIDE.md) |
| A fresh quote, seat, schedule, transfer or official flight status changed | [Check changes](events/GUIDE.md) |

## Limits

The session MUST use the [typed envelope](../plan/GUIDE.md#shared-mechanics) via the qualified `flights_public` channel. It MUST NOT turn a comparison into an enrollment, infer purchase, authorize a background source or use an interactive account. The private local dialog is the only approval surface. The installed clock does not establish coverage; only separately authorized, currently qualified public sources may be read. Missing data is not a cancellation or an assurance that nothing changed.
