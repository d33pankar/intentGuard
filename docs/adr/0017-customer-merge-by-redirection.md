# ADR-0017: Customer merge by redirection

Status: accepted · Date: 2026-11-01

## Context
Identity resolution refuses a submission whose phone and email name two
customers and records a conflict (ADR-0009's tenancy rules, slice 2.6's
review). When a reviewer finds that the two customers are one person, their
records have to become one. History is append-only (ADR-0008, ADR-0014) and
every foreign key from a history row is `PROTECT`, so assessments, decisions
and audit events cannot be re-pointed or deleted, and identifiers are capped
at five per kind per customer, so moving them could overflow. Phase 1's
`decisions_current` view also keyed current state by the raw `customer_id`,
which would show a merged pair twice.

## Decision
- **A merge is a redirection.** `customers_customer` gains `merged_into`
  (self-referencing, `PROTECT`, null) and `merged_at`
  (`customers/0003_customer_merged_into`). Nothing else moves: the merged
  customer's identifiers, communications, decisions and audit events stay on
  their rows. `ck_customer_not_merged_into_self` and
  `ck_customer_merged_at_with_merged_into` hold the shape.
- **Merges stay flat.** A survivor is never itself merged; the 2.6 service
  re-points customers already merged into the one it merges. The effective
  customer is therefore always `COALESCE(merged_into_id, id)`, one hop.
- **Identity resolves to the survivor.** `owner_of_identifier` returns the
  effective owner, so a merged customer's phone or email names the survivor
  and a merged customer's phone with the survivor's email is one customer,
  not a conflict. A MID given to ingest resolves through `effective_customer`.
  The derived idempotency key embeds the customer, so the replay lookup tries
  the key of every member of the merge group: a transcript stored for a
  customer before it was merged is found again, under any identity of the
  group, and is not stored and scored twice. `customers_list` hides merged
  customers; `customers_get` returns them
  with `merged_into_mid`, so their pages say where they went. The list
  filters by MID on communications and decisions cover the whole merge group
  (`merge_group_ids`).
- **Current state follows the merge.** `decisions_current` v2
  (`decisions/0005_decision_provenance`) has an explicit column list and one
  row per effective customer, campaign and window, in two steps: the highest
  `version` of each series first (the row lock orders a series' writes, so the
  version number decides there whatever the writers' clocks said), then the
  newest of those across the merge group by `created_at`, then `version`,
  then `id`; `customer_id` is the effective customer and
  `decided_customer_id` the row's own. Both `DISTINCT ON` keys start with
  `org_id`, which changes no row (a customer has one organization) and lets
  Postgres push the tenant and campaign filters into the view. On unmerged
  data it returns what v1 returned, by construction. Reversing the migration
  refuses while a human version exists, since the reverse drops provenance.
- **One lock per decision writer.** Every writer of a decision version locks
  the effective customer's row `FOR NO KEY UPDATE`
  (`decisions.services.lock_effective_customer`): it reads `merged_into`
  before the lock and again under it, follows one change (a merge that
  committed in between) by locking the new survivor, and refuses a second
  (`MergeInProgressError`; the worker retries the job). Each attempt runs in
  a savepoint, so the lock on the stale row goes with the rollback and the
  writer holds one customer row at a time. Versions are still
  numbered per decided customer, so
  `uniq_decision_customer_campaign_window_version` is unchanged, and the
  decided customer stays the communication's, so the chain decision -> input
  -> assessment -> communication stays consistent. `process_communication`
  locks the communication row alone (`select_for_update(of=("self",))`):
  `FOR UPDATE` without `OF` also locked the joined customer row, which would
  have given a writer two customer rows. A merge locks two customer rows and
  a writer one, so the locks cannot form a cycle. `FOR NO KEY UPDATE` rather
  than `FOR UPDATE` follows 06: the lock excludes other writers and a merge's
  own UPDATE of the row without blocking the `FOR KEY SHARE` that a call
  being ingested for the customer takes at commit.
- **No merge API yet.** Slice 2.6 adds `merge_customers` and its audit event;
  until then the columns are set by nothing (tests set them directly).

## Consequences
- History never moves, so a merge is cheap and reversible in principle, and
  split or unmerge stays out of Phase 2 (question 10 of 09).
- Any selector that filters by `customer_id` and ignores the merge group
  shows partial history after 2.6. The guards are the shared helpers in
  `customers.selectors` and the merged-customer cases in
  `tests/integration/test_effective_customer.py`; each later slice that
  filters by customer adds one.
- Across a merge group the newest decision is chosen by `created_at`, which
  Python sets, so clock skew between the API and worker hosts larger than
  the gap between two writes could misorder a merged pair. Within one series
  the version number decides, so clocks never reorder a single customer's
  versions.
- The 2.6 merge service must lock the survivor and the merged customer, keep
  merges flat, and reread both under the locks; `MergeInProgressError` is the
  decision writer's answer to a merge state that keeps changing.
- A merged customer keeps its MID and page; `customers_list` and search do
  not show it, and `customer_or_404` still finds it.
