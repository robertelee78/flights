---
name: prepare
description: Domain for an explicitly selected airline offer. Open to choose the local handoff after comparison, not to find fares.
---
# Selected offer

## Route

The session MUST open only the leaf for the current decision.

| Situation | Open |
|---|---|
| The traveler selected a specific offer and wants to supervise sign-in | [Selected airline access](authenticate/GUIDE.md) |
| The offer changed or no choice exists | [Comparison](../compare/GUIDE.md) |

## Standing boundary

The session MUST keep account details, codes, identity fields and browser state entirely out of chat and logs. It MUST stop all page interaction during user control and leave commitments to the traveler. A comparison or a previous sign-in does not grant access. This domain is not a route to account research or monitoring.
