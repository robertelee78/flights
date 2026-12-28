---
name: access-signin
description: Open when checking an existing Safari airline login. Teaches optional setup, detached sign-in and one-time local account confirmation.
---
# Check a Safari sign-in

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The session MUST compare `flights version` with the loaded skill and the Flights app's version and revision. Stop on unknown, dirty or mismatched builds. This check needs no itinerary, passenger details or payment information.
2. If the app is missing, the operator MAY build it with Xcode on macOS using `flights safari build OUTPUT_DIRECTORY` with a new directory outside the checkout. The default local build is for development, not distribution. For a provisioned build the operator MAY set `FLIGHTS_DEVELOPMENT_TEAM` to their Apple team ID before building. The operator MUST open the resulting Flights.app and enable Flights in Safari Settings → Extensions for the intended profile. If Safari rejects the build, stop and obtain a properly signed build; the session MUST NOT change security settings.
3. The traveler MUST open Flights from the Safari toolbar on the intended `https://www.delta.com` or `https://www.virginatlantic.com` tab and approve the named airline. The session MUST NOT inspect other tabs or account content. The traveler SHOULD reuse an existing login. Only if necessary, the traveler signs in with Safari and handles verification privately while Flights is detached.
4. Within five minutes the traveler MUST return on the original tab and origin, reopen Flights if necessary and choose **Confirm intended account**, **Wrong account** or **Cancel**. The session MUST NOT request a name, screenshot, password, code or account identifier. Report only the site and outcome.

## What the results mean

Confirmed means the traveler confirmed the account locally. It grants no permission to search, prepare or buy. Mismatch, cancellation, expiry and denial end the attempt. A manual sign-in alone is not an integrated check. The session MUST report each airline independently and leave untested sites unqualified.

## Dropping down a level

The session SHOULD run `Flights.app/Contents/MacOS/Flights --extension-status` from the verified build directory before asking the traveler to inspect settings. Exit 0 means enabled, 2 disabled, and 1 unknown. Unknown does not mean missing. On a team-signed build, run `Flights.app/Contents/MacOS/Flights --bridge-check` to verify the extension answers without a popup. Only `connected` means the installed build answered. Neither result proves airline access. Cancel stale pending checks or let the five-minute lock expire. The session MUST NOT substitute another browser, copy a profile or retry an approval automatically.
