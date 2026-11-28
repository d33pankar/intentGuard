# ADR-0018: Human decisions are new versions

Status: accepted · Date: 2026-11-01

## Context
Slice 2.3 lets reviewers decide and override the engine's decisions, and the
Phase 2 exit criteria require every review and override to have an audit row
(EC4b) and `Not contacted` to appear only from contact history, never from a
stored decision (EC3). Decisions are append-only (ADR-0008, ADR-0014), so a
human verdict cannot edit the engine's row, and Phase 1's rows did not say
who wrote them.

## Decision
- **Provenance on every version.** `decisions_decision` gains `source`
  (`engine`, `review` or `override`; database default `engine`),
  `created_by` (`PROTECT`, null) and `supersedes` (self-referencing,
  `PROTECT`, null), in `decisions/0005_decision_provenance`. The engine writes
  `engine` with no author. A human verdict is a new version with `review` or
  `override`, its author and the version it supersedes.
- **The database holds the vocabulary.** `ck_decision_source`,
  `ck_decision_status` (`DECIDED` or `REQUIRES_REVIEW`),
  `ck_decision_provenance` (an engine row has no author; any other row names
  the version it supersedes) and `ck_decision_resolution_vocabulary`
  (`engine_resolution` is null, `Interested` or `Not interested`). The last
  one makes `Not contacted` unstorable. The author of a human version is
  required by the service, not the database, so an integration may one day
  override through an API key without a schema change.
- **A human version joins the reviewed decision's own series.** It is
  allocated on the reviewed decision's customer, under the same lock every
  decision writer takes (ADR-0017), with the policy, score and inputs copied
  from the version it supersedes (slice 2.3). `decision_for_communication`
  and the dashboard's producing-communication subquery need no change.
- **The latest version wins.** The current decision for a pair is the newest
  by `created_at` across the customer's merge group, human or engine
  (`decisions_current` v2; question 7 of 09). A newer engine version after a
  human verdict becomes current, and one that again needs review returns the
  pair to the queue.
- **Shown everywhere a decision is.** `DecisionOut` and the dashboard's
  `ResultOut` carry `source`, `author_display` ("Engine" or the author's
  email), `supersedes_id` and `policy_version`; the communication page lists
  the pair's versions newest first with a source badge.

## Consequences
- No verdict ever hides the engine's version or its evidence; the history of
  a pair is the list of its versions.
- Slice 2.3 adds the deferred constraint triggers that make a non-engine row
  commit only with the review that produced it and that review's audit row
  (EC4b), and extends `tests/api/test_audit_coverage.py`.
- The `source` vocabulary is for decisions only; labelled examples keep
  their own (`annotation`, `synthetic`) in the datasets slice.
- `reason` stays machine-written text; a reviewer's note belongs to the
  review row, not the decision.
- The payload additions are additive, so `/api/v1` keeps growing without a
  break (09's third rule).
