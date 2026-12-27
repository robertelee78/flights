---
name: compare-board
description: Open when the traveler requests a private sortable comparison board. Teaches local display of an immutable chat snapshot, filtering and stale rows.
---
# Open the comparison board

A session working this leaf MUST also follow the [comparison domain rules](../GUIDE.md).

## Steps

1. The session MUST obtain the latest [ranked snapshot](../ranking/GUIDE.md) for this run and revision. It MUST NOT assemble a different shortlist, import page text, substitute a screenshot or present an old board as a live refresh.
2. When the traveler requests the board, a qualified session MUST invoke `flights_board` with the standard envelope, operation `board` and payload `{"snapshot_id":"…"}`. Only the exact handle from chat may be substituted. No URL, editable fields, approval parameters or selection are accepted. The operator MUST review the local display confirmation and the named revision. This requires the [enrolled host and browser](../../access/setup/GUIDE.md); an ordinary shell or unqualified session cannot open the board.
3. The traveler MAY sort and filter the offline window and inspect detail. The session MUST compare the snapshot and offer IDs, timestamps, cabin, transfers, seating evidence, gap reasons and native party total with the matching chat view. It MUST report the number of hidden results and any stale or conditional evidence. Filters change visibility only. Closing the session or requesting another board replaces or closes the window.
4. The session MUST return to [ranked chat](../ranking/GUIDE.md) for refresh or a choice by stable offer ID, offer revision and current snapshot. No row, sort order, open window or previous choice authorizes action.

## What the results mean

- `ok`, `authority: read-only`: a local window opened. It remains a snapshot, not a live feed. The session MUST NOT treat prices past their current clock as current or imply a seat was assigned.
- `blocked`, `refresh-comparison`: an expired, cancelled, foreign or replaced snapshot cannot be opened. The session MUST obtain a fresh comparison before another request.
- `blocked`, `board-cancelled`: the session MUST stop without reopening it. `board-snapshot-required` means only an exact snapshot identifier is accepted.
- `blocked`, `board-display-failed`, missing enrollment, host drift, tool refusal or channel failure: the operator SHOULD inspect diagnostics and restart the qualified session after repair. The session MUST continue in chat instead of exporting data to a file or external viewer.

## Dropping down a level

The session MAY read only the affected `results` detail in [ranked chat](../ranking/GUIDE.md). It MUST NOT use a personal browser, external script, remote server or private checkout link to reproduce the board. Only the traveler makes purchases.
