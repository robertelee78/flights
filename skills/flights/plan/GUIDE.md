---
name: plan
description: Domain for sanitized travel planning. Open to choose an intake or evidence inspection operation.
---
# Planning

Planning organizes user-provided information without asserting availability. The [model](../model/GUIDE.md#definitions) defines its terms.

## Route

A session MUST open the destination named in the second column for the situation in the first column.

| Situation | Open |
|---|---|
| Trip requirements need organizing | [Intake](intake/GUIDE.md) |
| A supplied flight statement needs assessment | [Evidence](evidence/GUIDE.md) |
| A requested capability is not available | [Unavailable capabilities](#unavailable-capabilities) |

## Rules for the whole domain

A session MUST use only information supplied or independently authorized by the traveler. A session MUST NOT request identity documents, credentials or payment details for these operations. A session MUST label unresolved constraints and observations and MUST NOT treat a manual assessment as a live quote.

## Shared mechanics

A session MUST identify the question, source and scope before drawing a conclusion. A session MUST ask for only the missing information needed for the next decision and MUST NOT expose private material in a summary.

## Unavailable capabilities

A session MUST explain that this revision provides no live search, booking, account operation or monitoring. The traveler MAY provide sanitized constraints for [intake](intake/GUIDE.md) or a sanitized source for [evidence inspection](evidence/GUIDE.md); the session MUST NOT substitute a live claim or an unqualified browser action.
