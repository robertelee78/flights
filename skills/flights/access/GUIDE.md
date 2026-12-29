---
name: access
description: Domain for the local skill pack. Open to identify the installed version or diagnose a mismatch.
---
# Pack access

Only the manager identifies the actual installed revision. Discovering a guide does not establish operational readiness.

## Route

A session MUST open the destination in the second column for the observed situation.

| Situation | Open |
|---|---|
| Version, revision or source is unclear | [Installation identity](version/GUIDE.md) |
| The operator requests an update check or refresh | [Update](update/GUIDE.md) |
| Installation health or stale targets need investigation | [Doctor](doctor/GUIDE.md) |
| The traveler wants to manage Safari airline access, open a search page or verify the account | [Safari airline access](signin/GUIDE.md) |
| The operator wants to enroll a component | [Setup](setup/GUIDE.md) |
| The operator wants to verify reversible browser preparation | [Controlled browser](browser/GUIDE.md) |
| A site changes or must be turned off | [Capability status](capabilities/GUIDE.md) |
| Removal is requested | [Remove](remove/GUIDE.md) |

## Rules for the whole domain

The operator MUST run management mutations explicitly. A session MUST NOT request credentials or use a travel account to diagnose installation. A session MUST avoid disclosing the user's home path in shared reports.
