---
name: access-signin
description: Open when managing Safari airline access. Teaches one-time site enrollment, opening a search page and revocation.
---
# Safari airline access

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The session MUST compare `flights version` with the loaded revision before using an integration. Stop on unknown, dirty or mismatched builds. Check `flights doctor --json` before asking the traveler to inspect Safari.
2. For first setup only, the operator MAY run `flights setup safari` on macOS with Xcode and `FLIGHTS_DEVELOPMENT_TEAM` set to their configured signing team. The operator MUST open the installed Flights app once and enable Flights under Safari Settings → Extensions in the desired profile. The installer does not grant website access.
3. The traveler MAY choose **Enable Delta** or **Enable Virgin Atlantic** in the Flights toolbar menu and grant the named website access in Safari. A temporary permission lasts only until Safari withdraws it. The session MUST NOT ask for repeat approval while the airline is enabled. Safari owns any existing login; do not sign out or copy passwords, cookies or profiles. If the airline requires sign-in again after a restart, the traveler signs in privately.
4. Use `flights safari status delta` or `flights safari status virgin` to check enrollment. On an explicit request to open the search page, use `flights safari open delta` or `flights safari open virgin`. These commands do not collect an account identifier, search a fare or verify the loaded page. The session MUST NOT report a search result from an open tab.
5. Only if the traveler wants local account matching, the traveler MAY open the signed-in airline account overview page — Delta My SkyMiles (`https://www.delta.com/myskymiles/overview`) or Virgin Atlantic Flying Club account overview (`https://www.virginatlantic.com/flying-club/account/overview`) — confirm the intended membership reference, then select **Remember account** in the Flights toolbar menu. Wait while the traveler handles sign-in or verification privately. Never ask for a number or screenshot. Only a protected match value stays on this Mac. Later `flights safari match delta` or `flights safari match virgin` opens that airline account overview page for a single local comparison. `matched` applies only to that check. It grants no permission to retrieve fares or prepare a purchase.
6. `unbound`, `mismatch`, `auth-required`, `ambiguous`, `off-origin` or `unavailable-control` MUST stop private work. Do not infer the intended account from a login indicator or greeting name. To withdraw access, the traveler MAY revoke the airline from Flights or remove the website permission in Safari. This clears the local account binding. Reenabling a Safari permission alone does not restore a revoked enrollment.

## What the results mean

`enrolled` confirms the named site permission in the matching profile, not the identity of an account. `opened` means Safari created a new search tab. `matched` applies only to the single `flights safari match` check.

`not-enrolled` or `permission-missing` means no permission is available. `busy` means another request owns this site. `unbound` means the enrollment has no remembered account; `mismatch` means the visible reference is a different account; `auth-required` means the page showed sign-in controls; `ambiguous` means more than one reference was visible; `off-origin` means the returned page was not the approved airline origin; `unavailable-control` means the approved reference was not readable on the page. In the popup, Remember account reports a pending account page and asks you to wait for the page to finish loading; the CLI checks never print `pending`.

| Exit | Output | Meaning |
|---|---|---|
| 0 | `enrolled`, `opened`, `matched` | The named check was confirmed. |
| 2 | `not-enrolled`, `permission-missing`, `unbound`, `mismatch`, `auth-required`, `ambiguous`, `off-origin`, `unavailable-control`, `busy`, `denied`, `team-build-required` | Definite refusal or absence; stop private work and follow the named remedy. |
| 1 | `no-extension-reply`, `unconfirmed`, `failed`, `bridge-storage-unavailable`, `bridge-watch-unavailable`, `unknown` | The reply was missing or inconsistent; run `flights doctor --json` and stop rather than opening duplicate tabs. |
| 75 | another flights operation is running | Wait for the other operation to finish, then retry. |

If a reply is missing or uncertain, the session MUST stop rather than open duplicate tabs.

## Dropping down a level

The operator MAY inspect the signed app's `--extension-status` and `--bridge-check` diagnostics. Unknown is not proof that the extension is disabled. Only `connected` confirms a matching extension reply. The session MUST NOT request login details or infer airline access from a transport check.
