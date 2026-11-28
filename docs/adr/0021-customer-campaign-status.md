# ADR-0021: `customer_campaign_status`

Status: accepted · Date: 2026-11-01

## Context
The When-To-Stop decision is about a customer and a campaign: whether to keep
contacting them. Until this slice the system knew decisions (per pair, from
transcripts) and, since ADR-0020, contact attempts (per pair, from dialers),
but nothing said what state a pair is in when it has tries and no transcript,
and `Not contacted`, a resolution the vocabulary has carried since Phase 1
(`EngineResolution.NOT_CONTACTED`), could not be produced at all: a CHECK
constraint keeps it out of `decisions_decision` on purpose (ADR-0018). The
Phase 2 exit criteria ask that `Not contacted` appear only for pairs with no
qualifying contact and no communication (EC3), and that only connected
attempts count as contact at the status level too (EC2).

## Decision
- **One row per pair with history, in a view.** `customer_campaign_status`
  (`dashboard/0001`) has one row per (organization, effective customer,
  campaign) that appears in `contacts_contactattempt` or in
  `communications_communication`. Pairs with no history have no row: Phase 2
  has no target lists, so a customer who was never attempted is invisible
  rather than `Not contacted` (question 2 of 09). Window `default` only, until
  Phase 4 introduces decision windows.
- **The status is derived, with a fixed precedence.** `domain.status.
  derive_status(attempts_total, attempts_successful, communications_total,
  decision)` is the rule, and the view computes the same CASE in SQL (a
  property test holds them equal over random histories):
  1. the pair's current decision version: `REQUIRES_REVIEW` gives
     `needs_review`; a decided `Interested` or `Not interested` gives
     `interested` or `not_interested`;
  2. otherwise any communication, pending, failed or skipped included:
     `awaiting_decision`, because a decision is owed and a failed or purged
     scoring must never read as "nobody was contacted";
  3. otherwise any connected attempt: `contacted`;
  4. otherwise, with only failed attempts: `not_contacted`.

  `resolution` is the decision's for the first case, `Not contacted` for the
  last, and null in between. `Not contacted` is therefore never stored
  anywhere: it exists only as this view's reading of a history.
- **Merges follow ADR-0017.** Attempts, communications and decisions are
  grouped by `COALESCE(merged_into_id, customer_id)`, so a merged customer's
  history counts on its survivor and the pair has one row, keyed by the
  survivor; the `customer` filter of the list covers the whole merge group.
- **Views are built over base tables, never over views.** The newest decision
  per effective customer and campaign is the same SQL as `decisions_current`
  (`decisions/0005`), repeated inside the view and restricted to window
  `default`, and `tests/integration/test_customer_status_property.py::
  test_decision_columns_match_decisions_current` keeps the two in step; the
  attempt columns are checked against `contacts.selectors.metrics_of` the
  same way. Nothing is materialized: the aggregates are `NOT MATERIALIZED`
  common table expressions grouped by organization and campaign, so the
  organization and campaign predicates every reader applies push down into
  them and reach the base tables' indexes; the `customer`, `product_id` and
  `status` filters apply after the organization's (or campaign's) history is
  aggregated, which the plan accepts at this scale (the figures are in the
  plan's as-built block). Every join to `customers_customer` carries the
  organization, so another tenant's customers are never scanned. Phase 3's
  load tests decide whether a rollup is ever needed.
- **Columns are explicit and typed for the model.** The view carries the pair
  (`id` is `md5(org:customer:campaign)::uuid`, stable and never stored),
  the contact metrics (totals, first and last contacted over connected
  attempts, last attempt and outcome), the communications (total, last time,
  last status), the current decision (id, version, status, source,
  resolution, `to_stop`, score, time), `status` and `resolution`, and two
  activity timestamps: `created_at`, the pair's first attempt or
  communication (by when it happened), and `updated_at`, the latest of its
  attempts and communications (by when they happened) and of its current
  decision (by when the version was written, so a verdict or a fresh scoring
  moves the row), which the list is keyed on. The unmanaged model
  `dashboard.CustomerCampaignStatus` declares every column, and
  `test_view_models_match_views` compares it with `information_schema`; the
  derived varchar columns are cast to their widths in the view, because
  `array_agg(...)[1]` and CASE expressions lose them.
- **Reads.** `GET /customer-status` (`customer_status_list`: filters
  `campaign_id`, `product_id`, `status`, `customer`; newest activity first)
  and `GET /customer-status/summary` (`customer_status_summary`: counts per
  status), for any member or key of the organization, throttled.
  `dashboard_summary` gains `not_contacted`, `contacted` and
  `awaiting_decision`; `dashboard_results` is unchanged, so `/api/v1` stays
  additive. 04's planned `GET /customers/{mid}/timeline` is dropped: the
  customer page composes communications, decision versions, attempts and
  status rows from the existing lists.

## Consequences
- EC3 is a view invariant with a property test, not a rule any writer has
  to remember: whoever records attempts or transcripts, the status follows.
- The status recomputes on every read. A page of the list costs a bounded
  number of queries (an API test holds the bound), and the view's cost grows
  with the organization's attempts and communications; the EXPLAIN recorded
  in the plan's as-built block (100,000 synthetic attempts) shows the
  filters reaching the base tables.
- `updated_at` mixes two clocks: attempts and communications count by when
  they happened, decisions by when they were written. An old call stored
  late sorts by its date until it is scored, then by the decision's time;
  the list is about the pair's latest event, and a decision is one.
- Slice 2.6's merge service changes nothing here: the view already groups by
  the effective customer. Slice 2.7 exports the status rows. Phase 4 windows
  must revisit this view and `decisions_current` together.
