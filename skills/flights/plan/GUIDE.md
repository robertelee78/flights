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
| The party includes children or private details need updating | [Private traveler details](travelers/GUIDE.md) |
| A date window, stay length or age boundary needs evaluation | [Dates](dates/GUIDE.md) |
| The traveler needs to evaluate a supplied connection | [Check a connection](transfer/GUIDE.md) |
| Party, route and policy choices need resolution or review | [Resolve intent](intent/GUIDE.md) |
| Several supplied options need a repeatable comparison | [Local research](research/GUIDE.md) |
| A supplied flight statement needs assessment | [Evidence](evidence/GUIDE.md) |
| A requested capability is not available | [Unavailable capabilities](#unavailable-capabilities) |

## Rules for the whole domain

A session MUST use only information supplied or independently authorized by the traveler. A session MUST NOT request identity documents, credentials or payment details for these operations. A session MUST label unresolved constraints and observations and MUST NOT treat a manual assessment as a live quote.

## Shared mechanics

For typed operations, a session MUST supply `schema: flights/v1`, `operation`, opaque `request_id` and `run_id`, positive integer `revision` and an object `payload`. An operator MAY submit one such JSON object on stdin to `flights local`. In a restricted session the session MUST use the registered typed tools instead of a shell. A session MUST use a new request ID for each new intent, preserving it only for exact replay. A session MUST NOT include names, birthdays, account numbers or payment data in these requests.

A session MUST identify the question, source and scope before drawing a conclusion. A session MUST ask for only the missing information needed for the next decision and MUST NOT expose private material in a summary.

## Unavailable capabilities

A session MUST explain that this revision provides no booking or airline account operation. A [local watch](../watch/enroll/GUIDE.md) is not proof of live website coverage. The traveler MAY provide sanitized constraints for [intake](intake/GUIDE.md) or a sanitized source for [evidence inspection](evidence/GUIDE.md); the session MUST NOT substitute a live claim or an unqualified browser action.
