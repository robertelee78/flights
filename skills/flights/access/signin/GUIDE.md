---
name: access-signin
description: Open when managing Safari airline access. Teaches one-time site enrollment, opening a search page and revocation.
---
# Safari airline access

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The session MUST compare `flights version` with the loaded revision before using an integration. Stop on unknown, dirty or mismatched builds. Check `flights doctor --json` before asking the traveler to inspect Safari.
2. For first setup only, the operator MAY run `flights setup safari` on macOS with Xcode and `FLIGHTS_DEVELOPMENT_TEAM` set to their configured signing team. The operator MUST open the installed Flights app once and enable Flights under Safari Settings → Extensions in the desired profile. The installer does not grant website access.
3. The traveler MAY choose **Enable Delta** or **Enable Virgin Atlantic** in the Flights toolbar menu and grant the named website access in Safari. A temporary permission lasts only until Safari withdraws it. The session MUST NOT ask for repeat approval while the airline is enabled. Safari retains the existing login. Do not sign out or copy passwords, cookies or profiles.
4. Use `flights safari status delta` or `flights safari status virgin` to check enrollment. On an explicit request to open the search page, use `flights safari open delta` or `flights safari open virgin`. These commands do not collect an account identifier, search a fare or verify the loaded page. The session MUST NOT report a search result from an open tab.
5. To withdraw access, the traveler MAY revoke the airline from Flights or remove the website permission in Safari. Reenabling a Safari permission alone does not restore a revoked enrollment.

## What the results mean

`enrolled` confirms the named site permission in the matching profile, not the identity of an account. `opened` means Safari created a new search tab. `not-enrolled` or `permission-missing` means no permission is available. `busy` means another request owns this site. If a reply is missing or uncertain, the session MUST stop rather than open duplicate tabs.

## Dropping down a level

The operator MAY inspect the signed app's `--extension-status` and `--bridge-check` diagnostics. Unknown is not proof that the extension is disabled. Only `connected` confirms a matching extension reply. The session MUST NOT request login details or infer airline access from a transport check.
