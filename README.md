# flights

Compare supplied flight options, check the transfer, and understand the whole-party fare before you choose. **You alone make the purchase.**

Version 0.1.0 is the local planning foundation. It handles exact and flexible dates, travel-date ages, airport-specific connection rules, supplied fare calculations, and resumable research. It does **not** fetch live airline inventory, sign in to airlines, fill live checkout pages, or monitor fares. Browser controls are qualified against a synthetic journey only.

## Install

On an Apple silicon Mac, use Bash, Git and Python 3.12 or newer. The private ledger requires an unlocked encrypted volume. Native dialogs require the macOS Command Line Tools. The interactive pilot uses OMP 19.8.14 or later and checks its actual tool surface.

```sh
curl -fsSL https://raw.githubusercontent.com/robertelee78/flights/main/install.sh | bash
```

The bootstrap tracks the HTTPS `main` branch, not a signed release. Review [install.sh](install.sh) before running it. It creates a managed checkout under `~/.local/share/flights`, links `~/.local/bin/flights` and the shared, Codex, Claude Code and OpenCode skill targets, and adds short activation guidance to the supported client instruction files. Put `~/.local/bin` on PATH and restart running agent sessions. AWA and GitHub login are not required.

For only shared skill discovery, pass `--presets agents --no-guidance` to the installer. Other options include `--target-dir`, `--copy`, `--no-cli`, `--bin-dir` and `--source` for a development checkout. Preserve local edits; `--replace` backs up conflicting targets.

```sh
flights version
flights doctor --json
flights update --check
flights update
```

Updates refresh only enrolled destinations. Restart the host after changes. If an update is interrupted, run `flights update` to recover before retrying. `flights uninstall` previews removal and asks locally; personal data and backups are separate.

## Plan a journey

Ask the **flights** skill to check a supplied connection, reconcile a family fare or expand a date range. One [skill entry](skills/flights/SKILL.md) routes to the relevant procedure; guides are not loaded all at once.

For a dedicated planning session, run `flights setup host`, confirm on this Mac, then `flights session --qualify` and `flights session`. The isolated host does not inherit authentication or save provider settings. Use its own login controls if needed. No account data belongs in a prompt.

To use the local engine directly, pipe one JSON request at a time to `flights local`. This synthetic example returns a list of missing choices rather than inventing a traveler or a fare:

```sh
printf '%s\n' '{"schema":"flights/v1","operation":"intent","run_id":"example","revision":1,"request_id":"first","payload":{"request":{"origin":"BOS","destination":"AMS"}}}' | flights local
```

See [trip input](skills/flights/plan/intent/GUIDE.md), [date windows](skills/flights/plan/dates/GUIDE.md), [dated route matching](skills/flights/search/routes/GUIDE.md), [fare evidence](skills/flights/search/fares/GUIDE.md), [transfer rules](skills/flights/plan/transfer/GUIDE.md) and [local research](skills/flights/plan/research/GUIDE.md). Use opaque references, not passenger names, credentials or payment information. Saved preferences require a separate local decision.

`flights setup browser` downloads hash-pinned browser dependencies after confirmation. Run `flights browser` for the controlled exercise in a dedicated profile, not your normal browser. Use `flights capabilities --json` for evidence and limitations. A successful practice run is not a booking.

To open [Delta](https://www.delta.com/flightsearch/book-a-flight) or [Virgin Atlantic](https://www.virginatlantic.com/) in your existing Safari profile, set `FLIGHTS_DEVELOPMENT_TEAM` to your Xcode signing team and run `flights setup safari`. Open the installed app once, enable Flights in Safari, then [choose each airline once](skills/flights/access/signin/GUIDE.md). `flights safari status delta` checks access; `flights safari open delta` opens the search page without another approval. Use `virgin` for Virgin Atlantic.

Optional local matching is separate. On the signed-in Delta My SkyMiles or Virgin Atlantic Flying Club account overview page, **Remember account** stores a protected match value, not the membership number. `flights safari match delta` opens the account overview page and checks for the same visible reference. An unavailable, pending or ambiguous reference stops the check. No airline has been qualified for private fare retrieval or purchases.

On the development branch, [attended public research](skills/flights/search/public/GUIDE.md) is separate from the practice checkout. Use a qualified `flights session` to ask for a dated schedule or a provider reference. A direct shell call cannot initiate a live read. You confirm each site and the disclosed inputs locally. `flights capabilities status --site SITE --json` reports the last scoped read. Use `flights capabilities disable --site SITE` to revoke it. A public lead is not an airline quote; blocked searches remain gaps.

For an existing ranked result, ask the qualified session to show the [private comparison board](skills/flights/compare/board/GUIDE.md). It opens an offline window for the current snapshot after local confirmation. Filters do not select flights. Return to chat with the stable offer ID to request a fresh check.

## Verify

From a checkout, run `python3 -B scripts/validate_pack.py` and `python3 -B -m unittest discover -s tests`. On a Mac with the test browser enrolled, `tests/browser_walk.py --runtime` takes the pinned runtime directory and must run under its `env/bin/python`. It opens only synthetic pages. To exercise the native controls, build `native/Consent.swift` together with `tests/ConsentWalk.swift` using `xcrun swiftc -parse-as-library` and run the resulting test app. It uses synthetic inputs and programmatic test clicks.

[Architecture decisions and delivery order](docs/adr/ADR-001-flight-concierge.md)

## Changing a decision

The architecture volume is the planning authority, not an implementation report. Keep its decision numbers and delivery keys stable. Record approval separately from delivery. Link amendments and supersessions explicitly and obtain renewed approval for changed obligations.

For every ADR change, inspect the prior binding and working tree with AWA, validate the extraction against the new immutable revision, reconcile affected issues by work key and verify the Project and source freshness against the default branch. Record reconciliation needed if blocked; do not infer approval or progress from edited text. Keep private profiles, trip details and operational manifests out of Git.
