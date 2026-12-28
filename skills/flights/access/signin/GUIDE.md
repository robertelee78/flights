---
name: access-signin
description: Open when the operator explicitly requests an independent airline sign-in check. Teaches manual sign-in, local account confirmation and detachment.
---
# Manual sign-in trial

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The operator MUST use the enrolled dedicated `flights browser`, not an anonymous research window. No flight selection is needed. Wait for the local Flights page, then choose **Open Delta** or **Open Virgin Atlantic**. A new tab or URL alone does not establish that the page loaded. The traveler MUST handle any system Keychain prompt personally. If the page stays blank, check the exact airline address before pressing Enter. Once the site is visible, select the Flights toolbar icon, then **Start manual sign-in**. Approve only the intended site in the private dialog.
2. The traveler alone signs in and handles any verification. The session MUST NOT observe the page, type credentials, ask for codes or request screenshots.
3. Within five minutes, on the same tab and approved origin, reopen the toolbar, choose **I’m back · confirm account**, and confirm locally only if the account is correct. Otherwise cancel. The session MUST NOT treat an existing browser session or a previous manual login as a completed trial.

## What the results mean

`manual_sign_in` means detached. `account_confirmed_by_traveler` records only the traveler's confirmation. No account inspection, purchase or research authority exists. A changed tab, mismatched site, cancelled dialog, expiry or interrupted channel requires a fresh trial.

## Dropping down a level

If the toolbar is unavailable, the operator MAY review [browser setup](../browser/GUIDE.md). The session MUST NOT substitute a personal profile, copy cookies or report a login outside the integration as a successful trial.
