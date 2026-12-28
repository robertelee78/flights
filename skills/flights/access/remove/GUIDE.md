---
name: access-remove
description: Open when removing the managed skill pack. Teaches preview, confirmation and retained files.
---
# Remove the pack

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

For Safari, the operator SHOULD revoke the airline sites in Flights and disable Flights in Safari Settings → Extensions before removal. Managed removal revokes local site enrollment and removes the owned app. A separately built development app remains the operator's responsibility. The session MUST NOT clear Safari data, passwords or profiles.
1. The operator MUST run `flights uninstall` explicitly from the installed manager. The command prints a removal preview, including retained or modified paths.
2. The operator MUST review the preview and choose Continue or Cancel in the local macOS dialog. The session MUST NOT supply or simulate the gesture.
3. The operator SHOULD restart running agent sessions after removal. Private data and backups remain; removal is not a private-data purge.

## What the results mean

| Result | Meaning and action |
|---|---|
| `Removal cancelled; nothing changed.` | The operator canceled; the installation remains. |
| `retained:` | The listed path was missing or modified and was not removed. The operator MAY inspect it separately. |
| `removed managed checkout:` | The owned checkout was removed. Other explicitly retained files remain. |
| Exit 2 | Unsafe ownership, unavailable confirmation or invalid receipt. The operator SHOULD inspect the error and preserve disputed files. |
| Exit 1 or 75 | Removal failed or another mutation holds the lock. The operator SHOULD inspect the error before trying again. |

## Dropping down a level

The operator MAY inspect reported retained paths. The session MUST NOT delete modified files, unrelated guidance or private data to make removal appear complete.
