---
name: access-update
description: Open when checking or explicitly refreshing the managed installation. Teaches channel checks, safe refresh and interrupted-update recovery.
---
# Refresh the managed installation

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The operator MAY run `flights update --check` to compare the installed revision with the recorded remote branch. This changes neither the checkout nor the installed targets. A differing revision does not prove that updating is safe.
2. Only at the operator's explicit request, the operator MUST run `flights update`. It stages and validates the exact recorded channel revision before advancing by fast-forward. The session MUST NOT schedule or silently initiate updates.
3. The operator MAY add `--verbose` for staging progress or `--no-guidance` to skip instruction-file changes for this refresh. Existing custom destinations, copy mode and installation opt-outs remain enrolled; an update does not discover new destinations or enroll integrations.
4. After a changed installation, the session MUST request a new agent session. It MUST NOT hot-reload procedures or claim that a matching skill name establishes the loaded revision.
5. For an enrolled [Safari app](../signin/GUIDE.md), the operator MUST make the original signing team available through `FLIGHTS_DEVELOPMENT_TEAM`. Update does not adopt separately built apps or grant website access.

## What the results mean

| Exit or condition | Meaning | Required action |
|---|---|---|
| 0, current | The recorded revision matches; an explicit refresh also reconciles missing owned targets. | The session MAY report the revision. |
| 0, update available | The remote branch differs; only the availability check ran. | The operator MAY explicitly request a refresh. |
| 0, updated | Checkout, installed content and receipts passed readback. | The session MUST request restart before using changed procedures. |
| 0, recovered | An interrupted refresh was rolled back to the previous installation. | The operator MAY run `flights update` again to retry. |
| 0, finished | Verified activation finished cleanup. | The session MUST request restart before using the new version. |
| Interrupted staging | The live checkout was not modified by the staged fast-forward. | The operator MAY rerun the update. The session MUST NOT remove Git locks or reset files. |
| 1 | A local operation or remote read failed. | The operator SHOULD address the reported failure before retrying. |
| 2 | Provenance, ownership, validation or fast-forward safety failed. | The operator MUST preserve local work and resolve the reported mismatch; the session MUST NOT force a reset or replace an edited copy. |
| 75 | Another mutation owns the lock. | The operator SHOULD let that operation finish before retrying; the session MUST NOT remove its lock. |
| Interrupted update or recovery required | Other commands are blocked until recovery finishes. | The operator MUST run `flights update`; recovery refuses outside edits rather than overwriting them. |

## Dropping down a level

The operator MAY rerun the installer for the existing managed channel without new installation options; it follows the same refresh rules. A development-owned source is not adopted by the updater. On receipt, branch, origin or target drift, the operator SHOULD inspect the reported installation and preserve changes before retrying. If rollback cannot finish, the session MUST retain the recovery state and report the exact failure, not delete backups or edit ownership records. The updater does not migrate or roll back private data, install browser tools, or qualify a privileged channel.
