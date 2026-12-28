---
name: access-browser
description: Open when an operator requests the controlled browser exercise. Teaches enrollment, reversible actions and human handoff.
---
# Controlled browser exercise

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The operator MAY run `flights setup browser` on a supported Apple silicon Mac and confirm the preview to download and verify the pinned browser and its local dependencies. The session MUST NOT enroll it implicitly. The operator SHOULD run `flights doctor --json` after setup.
2. The operator MAY launch `flights browser` with no arguments. This is a persistent dedicated Flights profile, not the user's everyday browser. The session MUST reuse this profile for attended airline access, not create a new temporary profile per visit. Browser-managed sign-in can persist across launches and updates. The traveler MAY configure a password manager or passkey there. Never copy credentials or browser state. A remembered login is not authorization for an account operation. The initial page is a synthetic exercise. The separate [manual sign-in trial](../signin/GUIDE.md) cannot read airline pages, collect credentials or make purchases.
3. The operator MAY open the controlled fixture, activate the workflow locally and inspect the shown itinerary, party, seller and cost. The operator MUST cancel if these do not match. Only reversible actions are available. The session MUST NOT authorize itself, accept site terms, make a hold, enter payment or place an order.
4. At user control or review handoff, the session MUST stop all page interaction. Only the operator MAY explicitly return control. After a crash or abandonment the operator MAY use the local abandonment control to clear the test workflow lock. A session MUST NOT infer a purchase or clear an uncertain checkout.

## What the results mean

| Result | Required action |
|---|---|
| Active or observed | The operator MAY continue the synthetic steps only. |
| Blocked, detached or cancelled | The session MUST stop. The operator SHOULD inspect the reason before returning control. |
| Review | The session MUST leave the decision to the traveler; no purchase occurred. |
| 0 | The operator MAY close the exercise; process exit is not evidence of a ticket. |
| 1 or 2 | The operator SHOULD check the runtime, ownership and registration with diagnostics. |
| 75 | The operator SHOULD close the active test browser or finish the running installation operation. |

## Dropping down a level

The operator MAY use [installation diagnostics](../doctor/GUIDE.md). A session MUST NOT open a personal profile, use a debugging port or substitute a different website. A missing native host is a blocked exercise, not proof of browser support.
