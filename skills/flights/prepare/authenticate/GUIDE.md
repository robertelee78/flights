---
name: prepare-authenticate
description: Open when the traveler has selected a specific airline fare for an attended sign-in trial. Teaches private confirmation, exact return and safe stopping.
---
# Selected airline access

A session working this leaf MUST also follow the [preparation domain rules](../GUIDE.md).

## Steps

1. The traveler MUST identify the specific current offer using [comparison](../../compare/ranking/GUIDE.md). Only an eligible, fit-verified single cash ticket in USD from Delta or Virgin Atlantic can enter this trial. Do not use a family quote from a solo search or a partial airline summary. A connection, seller, amount, party or equipment change requires comparison again.
2. Only at the traveler's explicit request for a supervised trial, use `flights_public` with the [typed envelope](../../plan/GUIDE.md#shared-mechanics), operation `qualify-access` and payload exactly `snapshot_id`, `offer_id`, `offer_revision`. Preserve run and revision. The session MUST NOT supply approval, site overrides, personal fields, codes, account names or URLs. Only the native dialog can propose the exact choice for five minutes; no account access has been granted.
3. The operator MAY start `flights browser`, open the selected airline in that dedicated profile, reproduce the fare using the specific seller steps, and click the Flights toolbar icon on the approved tab. The operator MUST use **Start selected sign-in** only on the exact site for that selection. The session MUST stop completely. Sign-in, passkeys, account choice, consent and any verification belong to the traveler alone. No agent screenshot or input is permitted. The controlled exercise page is not an airline.
4. After sign-in, only the traveler MAY reopen the toolbar on the same tab and use **I’m back · confirm locally**. Confirm the exact intended account and unchanged offer separately in the local dialogs. If anything is different or uncertain, cancel. A confirmed return is a local attestation, not an automated account read or final price check. The session MUST NOT initiate passenger entry, submit a cart or claim a qualified fill on an unverified page.
5. On interruption or cancellation, the operator MAY report abandonment locally in the toolbar. This releases only the selected workflow lock, not a reservation or airline login. To sign out, the traveler uses the airline's own control. The session MUST NOT infer a purchase or automatically restart the workflow.

## What the results mean

- `selected-trial-proposed` is not login permission. A missing, unapproved or stale choice blocks before sign-in. The operator MUST use a new current selection if needed.
- `sign_in_locally` means detached. An account or selection mismatch, interrupted tab, timeout, revocation or unknown surface MUST stop the workflow. Account details stay in the browser.
- `account_confirmed_no_page_access` records only the operator's confirmation. No account-only research, automatic airline form entry, booking or purchase capability has been established. The session MUST report unqualified steps instead of calling them complete.

## Dropping down a level

The operator MAY inspect [installation readiness](../../access/doctor/GUIDE.md) and the selected seller's [capability state](../../access/capabilities/GUIDE.md). The session MUST NOT ask for credentials, monitor login, upgrade an anonymous browser, use a personal browser profile or transact.
