---
name: plan-travelers
description: Open when preparing party-specific prices or managing saved child details. Teaches private native traveler entry and travel-date ages.
---
# Private traveler details

A session working this leaf MUST also follow the [plan domain rules](../GUIDE.md).

## Steps

1. The session MUST check private traveler details before any party-specific availability or price query. It SHOULD do this during intake when dates and child count are known, otherwise just in time before pricing. It MUST ask only for missing travel dates, adult count and child count in conversation; adults need no birth date for anonymous pricing. It MUST NOT ask for names, birthdays, stored profile identifiers or other identifying fields in chat.
2. In a qualified session the session MUST invoke `flights_public` with operation `travelers` and the [flights/v1 envelope](../GUIDE.md#shared-mechanics). The payload MUST contain exactly `dates` (1–366 distinct ISO local departure days) and `children` (integer 0–20). The session MUST include every relevant departure day, including return, overnight and flexible-date candidates; it MUST NOT assume a child's age stays constant. With no children the operation returns without opening private storage or requesting birth dates. A direct shell or `flights local` MUST NOT substitute for the qualified channel.
3. The operator MUST review the private native picker. Existing consented travelers are offered before new entry; the operator MUST explicitly choose which saved traveler applies. Missing or ambiguous saved birth information MUST be corrected there. The session MUST NOT inspect the picker, profile database, native pipes or private answers. No private profile fields are accepted in the model request.
4. For each child, the operator MAY choose **Use once** to release only the requested travel-date ages without creating or changing a saved profile. The operator MAY explicitly choose **Save on this Mac** to create a saved traveler or correct the selected saved fields for future use. **Forget saved** stages removal of the selected traveler's private profile and returns to child entry. The operator MUST complete the full child party before any staged save or deletion applies; Cancel leaves saved profiles unchanged. Saving or forgetting MUST NOT rewrite existing plans or watches. Logical deletion does not erase OS snapshots or backups.
5. On `observed`, the session MAY use only the returned `children` age maps, in child order, keyed by the requested days. It MUST assign anonymous trip-local traveler references if needed; the operation returns no persistent identity. It MUST preserve each day's age, including a birthday crossing into adulthood, and check the seller's age rules. If departure days or party change, the session MUST request fresh local review rather than extrapolate an age or silently reuse consent.
6. To correct or forget saved details, the session MUST reopen this same operation for the current requested dates and child count so the operator acts in the private picker. The session MUST NOT treat conversation, past selection, repeated behavior or a previous save as consent for a new save or disclosure.

## What the results mean

| Result | Meaning and required action |
|---|---|
| `observed`, `traveler-ages` | The operator supplied or confirmed the returned per-day ages. The session MAY continue anonymous pricing; this is not availability or account authority. |
| `observed`, `adult-dob-not-required` | No children were requested. The session MUST NOT collect adult birth dates for anonymous pricing. |
| `blocked`, `cancelled` | The operator canceled. The session MUST leave the gap unresolved and MUST NOT request the private answers in chat. No staged profile changes applied. |
| `blocked`, `qualified-session-required` | The session is absent or expired. The session MUST stop and return through a current qualified session. |
| `blocked`, `invalid-traveler-request` | The dates/count envelope is invalid. The session MUST correct only the sanitized request. |
| Other `blocked` reason | Native entry, private storage or local details could not be safely completed. The session MUST report the safe reason, retain the pricing gap and avoid guessing ages. |

A blocked result contains an empty `children` list; partial private entry MUST NOT be used for pricing. Results MUST NOT be described as saved identities, authentication, airline permission or a quote.

## Dropping down a level

The operator MAY retry the local picker after resolving a native or protected-storage problem. The session MUST NOT read private storage, use an alternative birthday form, echo diagnostics containing private values or substitute an unsupported surface. Public route and schedule discovery MAY continue without a party-specific seller query while the age gap remains explicit.
