# flights

Personal flight research and airline-direct checkout preparation. The traveler makes every commitment.

[Architecture decisions and delivery order](docs/adr/ADR-001-flight-concierge.md)

## Changing a decision

The architecture volume is the planning authority, not an implementation report. Keep its decision numbers and delivery keys stable. Record approval separately from delivery. Link amendments and supersessions explicitly and obtain renewed approval for changed obligations.

For every ADR change, inspect the prior binding and working tree with AWA, validate the extraction against the new immutable revision, reconcile affected issues by work key and verify the Project and source freshness against the default branch. Record reconciliation needed if blocked; do not infer approval or progress from edited text. Keep private profiles, trip details and operational manifests out of Git.
