# ADR-0019: Review workflow and labelled examples

Status: accepted · Date: 2026-11-01

## Context
The engine sends uncertain calls to review (`REQUIRES_REVIEW`), and until this
slice nobody could act on them. Reviewers need a queue with a service level,
a way to record a verdict, and a way to override any current decision. The
Phase 2 exit criteria ask that the reviewer journey works end to end (EC4a)
and that every review and override has an audit row (EC4b). Decisions are
append-only (ADR-0008, ADR-0014) and every version says who wrote it
(ADR-0018), so a verdict is a new version, never an edit. Phase 4 needs the
reviewers' labels as training data with provenance, without the text, which
retention purges (slice 2.8).

## Decision
- **The queue is derived from current state; there is no queue table.** Its
  items are the `decisions_current` rows (ADR-0017) with status
  `REQUIRES_REVIEW`, oldest first. A pair leaves the queue when a human
  version or a newer engine version becomes current, and comes back when a
  newer engine version again needs review. `entered_at` is the current
  version's `created_at`; `due_at` adds the organization's
  `review_sla_hours` (default 48; null disables the SLA), and `overdue` is
  past that.
- **Assignment is the only mutable review state.** `reviews_reviewassignment`
  is keyed by the pair (effective customer, campaign, window), so it survives
  new versions; it only coordinates work, since any `reviews.decide` holder
  may decide any item. The assignee must hold `reviews.decide`; reassigning
  replaces the assignee; removing a member removes their assignments
  (`CASCADE`); recording a verdict removes the pair's assignment.
- **Verdicts are new versions, written by one transaction.**
  `reviews.services.record_review` writes, in order, the human decision
  version (`decisions.services.record_human_decision`: the effective
  customer's lock, the next version on the reviewed decision's own series,
  the policy, score and inputs copied from the version it supersedes,
  `source`, `created_by` and `supersedes` set), the labelled example when a
  label was given, the `Review` row, the pair's assignment removed, and the
  audit event (`review.recorded` for a decide, `decision.overridden` for an
  override) whose `changes` hold the status, resolution and `to_stop` before
  and after. A decide needs a label and may carry a note; an override needs a
  reason of 10 to 1,000 characters and may carry a label
  (`domain/reviews.py`). Refusals are typed 409s: `decision_superseded` when
  the reviewed version is no longer current (checked against the view under
  the lock, so two reviewers deciding at once leave one version),
  `not_in_review` when deciding a decided version, `no_change` when the
  verdict says what the current version says, and `opt_out_locked`.
- **The opt-out lock.** No verdict turns a decision whose assessment carried
  the `opt_out` guard back into "continue" (ADR-0012; question 6 of 09). The
  lock is per version: it reads the newest assessment behind the version
  being reviewed. A later uncertain call of the same pair makes a new version
  with its own guard, which a reviewer may decide either way; whether an
  opt-out should stick for the pair is a product question (question 6).
- **The latest version wins.** A newer engine version supersedes a human one
  (question 7). The human version stays in the history, and the pair returns
  to the queue only if the newer version needs review.
- **Labelled examples carry provenance.** `datasets_labeledexample` keeps the
  reviewer's label with the source (`review` or `override`), the annotator
  and their role, the organization's `data_origin` and `training_consent` as
  they were at write time, the transcript's hash, the assessment behind the
  decision with its model version, label and score, and the policy. The text
  is never copied: the example points at the communication. The Django app
  `datasets` is unrelated to the frozen benchmark folder `datasets/`.
  `labeled_examples_list` is the first enforcement of `research.manage`;
  `reviews_create` and the assignment writes are the first of
  `reviews.decide`.
- **EC4b is enforced by the database.** Two deferred constraint triggers
  (`reviews/0003_audit_invariants`): a `reviews_review` row commits only if
  an `audit_auditevent` row with `subject_type = 'review'` and its id exists,
  and a `decisions_decision` row with `source <> 'engine'` commits only if a
  review has it as `resulting_decision`. They check at commit (or at `SET
  CONSTRAINTS ALL IMMEDIATE`), so the rows may be written in any order
  inside the transaction, and a human version can never exist without its
  review and audit trail, whatever code writes it.
- **Keyed pagination.** `core.pagination.paginate` takes a key column and a
  direction; the cursor records both, a cursor from another ordering is
  refused with 422, and cursors from before the key existed decode as
  `created_at` descending.
- **A reviewer account from the start.** `manage.py bootstrap` creates (or
  reuses) a reviewer member with a verified email when given
  `--reviewer-email` and `--reviewer-password`; `just bootstrap`,
  `just bootstrap-stack` and CI's e2e step pass `e2e-reviewer@intentguard.local`.
- **Place in the layers:** `reviews` sits above `dashboard` (it reads the
  view and writes through `decisions` and `datasets`); `datasets` is a
  sibling of `decisions`. Both join the ADR-0006 model-runtime contract.

## Consequences
- The engine's version and its evidence are never hidden: the history of a
  pair is the list of its versions, and the review history points at both the
  reviewed and the resulting version.
- Tests that create human versions go through `record_review`; a direct
  insert fails at teardown, since pytest-django runs `check_constraints()`.
  A test that asserts the refusal runs `SET CONSTRAINTS ALL IMMEDIATE` inside
  a savepoint.
- Review notes are free text in an append-only table and can never be
  purged; the forms warn against contact details, notes never enter audit
  payloads or logs, and slice 2.8 masks them while masking is on.
- `entered_at` resets when a new uncertain version arrives, so the SLA
  measures the current version, not the whole streak.
- Reading the queue scans the organization's current decisions through the
  view's `DISTINCT ON`; fine at thesis scale, and Phase 3's load test decides
  on an index.
- Slice 2.6 adds the `conflict` review kind and the conflict assignments
  the models already shape; slice 2.8 decides what of a labelled example
  survives retention (its hash and label do; question 13).
