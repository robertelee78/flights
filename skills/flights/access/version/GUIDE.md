---
name: access-version
description: Open when checking installed pack identity. Teaches version, provenance and session mismatch handling.
---
# Identify installation

A session working this leaf MUST also follow the [access domain rules](../GUIDE.md).

## Steps

1. The operator MUST run `flights version` from the relevant shell. The result is a JSON object with `source`, `version`, `revision`, `dirty` and the skill `digest`.
2. The session MUST compare the loaded skill version and available revision evidence to the reported identity before using privileged operations. The session MUST NOT treat a matching name alone as proof.

## What the results mean

| Exit or condition | Meaning | Required action |
|---|---|---|
| 0, identity matches | Identified | The session MAY report the version and revision. |
| 0, dirty, different or unknown identity | Unqualified | The session MUST stop privileged work and request a fresh session on the intended installation. |
| 1 or 2 | Missing or invalid installation | The operator SHOULD verify the source and command path; the session MUST NOT guess a revision. |
| Command absent | Guide-only copy or missing command directory | The operator MAY use the installed command by its full path or repair the installation. |

## Dropping down a level

The operator MAY check `command -v flights` and the loaded entry's version. If these disagree the session MUST leave the installation untouched and report the mismatch.
