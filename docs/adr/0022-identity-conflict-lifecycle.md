# ADR-0022: Identity conflict lifecycle

Status: accepted · Date: 2026-11-01

## Context
A submission whose phone and email name two customers is refused and recorded
as an identity conflict (ADR-0009), deduplicated by fingerprint since
ADR-0020. Until this slice nobody could act on one: the review queue held
decisions only (ADR-0019), the merge columns of ADR-0017 were set by nothing,
and a refused integrator had no path to a stored record. The Phase 2 exit
criteria ask that the reviewer journey covers conflicts (EC4a) and that every
conflict review has its audit row (EC4b), and the scope item "merge customers
after a resolved conflict" asks for the merge itself.

## Decision
- **Conflicts are queue items.** `GET /reviews/queue/conflicts`
  (`reviews_queue_conflicts`) lists the organization's open conflicts oldest
  first with the same assignee and SLA semantics as the decision queue;
  `reviews_summary` counts them beside the decisions; `reviews_assign` takes
  `subject_kind=conflict` with a `conflict_id` (the assignment table already
  had the shape). Any member reads the queue; `reviews.decide` holders work it.
- **A verdict is a review.** `reviews_create` with `kind=conflict` records
  `same_customer` (naming the candidate that survives), `different_customers`
  or `not_actionable`, in one transaction (`reviews.services.
  record_conflict_review`): the conflict row locked and resolved
  (`customers.services.resolve_conflict`: status, verdict, survivor, a fixed
  summary as `resolution`, who and when), the `reviews_review` row of kind
  `conflict` (which keeps the reviewer's note: free text that only sessions
  read, never the conflict row, which API keys may read),
  the conflict's assignment removed, and the audit event
  `identity_conflict.resolved` whose subject is the review, as the deferred
  trigger of ADR-0019 requires. A second verdict on a resolved conflict is a
  409 `conflict_already_resolved`. The rules are pure (`domain/merge.py`): a
  survivor is named exactly for `same_customer` and must be a candidate; the
  note fits the resolution column (500 characters).
- **A settled disagreement is remembered.** When the same phone and email
  come again, `_conflict_for` answers with the open conflict if one exists,
  else with the newest resolved conflict of that fingerprint whose verdict
  settled it, `different_customers` (they are two people) or `same_customer`
  (they are one; the merge is the next step), and writes nothing; the 409
  carries that conflict as `instance` and says it was already reviewed.
  `not_actionable` settles nothing, so
  the next repeat opens a new conflict. After a merge the fingerprint changes
  (the candidates collapse), so the repeat is simply the one customer.
- **Resolve first, then merge, by owners and admins.** `POST
  /customers/{mid}/merge` (`customers_merge`; `{mid}` is the survivor; body
  `merged_mid`, `conflict_id`, `note`) requires the new permission
  `customers.merge`, held by owners and admins and never by API keys
  (question 8 of 09), and a conflict resolved as `same_customer` that names
  both customers and this survivor; neither customer may already be merged.
  A verdict and a merge judge the candidates as they are today: a candidate
  merged since the conflict was recorded names its survivor, so a conflict
  left over from an earlier merge can still be resolved and acted on.
  The refusals are the pure rule's (`merge_refusal`): 409
  `conflict_not_resolved` or `already_merged`, 422 for the shape. The merge
  (`customers.services.merge_customers`) locks both customer rows in
  primary-key order `FOR NO KEY UPDATE`, checking each row as soon as it is
  held (a customer merged meanwhile is refused before the merge waits on
  anything else, so merges never wait in a cycle), sets `merged_into` and
  `merged_at` on the merged customer, re-points the customers already merged
  into it at the survivor (`flattening_map`, so merges stay one hop deep),
  resolves the organization's other open conflicts whose candidates are now
  one effective customer, each locked and still open (verdict
  `same_customer`, resolution "resolved by merge into MID-…", an
  `identity_conflict.auto_resolved` event and no review, since nobody judged
  them; a verdict a reviewer commits first stands), writes the append-only
  `customers_customermerge` record (survivor,
  merged, conflict, actor, note, the flattened ids) and the `customer.merged`
  event, all in one transaction. Two merges of one pair take turns, and the
  second is refused. Nothing else moves: ADR-0017's redirection does the rest,
  and the ingest replay lookup already covers the merge group.
- **What the API shows.** `identity_conflicts_get` and the list gain
  `verdict`, `survivor_mid`, `resolved_at` and `candidates` (MID, name,
  identifiers, `merged_into_mid`); `CustomerBriefOut` gains `merged_into_mid`
  wherever a customer is nested, with the survivor loaded beside the customer
  in every selector; `CustomerOut` gains `merged_mids`; `ReviewOut` gains
  `survivor_mid`. The web adds the Identity conflicts tab, the conflict page
  with the merge dialog, links from the ingest notice and the import report,
  and the merged banner on the customer page.
- **The demo seeds two conflicts.** `seed_demo` submits one customer's phone
  with another's email twice over, leaving two open conflicts for the queue;
  reruns reuse them through the fingerprint, and a resolved or merged pair
  records nothing new.

## Consequences
- EC4b holds for conflict reviews by the same database trigger as for
  decisions: a conflict review cannot commit without its audit row.
- Phase 2 ships no unmerge or split (question 10). Undoing a merge is not a
  matter of clearing `merged_into`: the merge record is append-only and unique
  per merged customer, so an unmerge needs its own record and a relaxed
  uniqueness, which is schema work for the slice that adds it. Until then a
  wrong merge needs an operator procedure.
- A refused submission is not stored: the integrator resubmits after the
  resolution (question 9), and after a merge the resubmission is one customer.
- A decision assignment keyed on a customer that is merged later follows the
  merge at read time: the queue, the counts and the verdict's clean-up match
  assignments on the effective customer or on a customer merged into it, and
  the newest wins when both exist. Assignments on conflicts a merge resolved
  stay as rows the queue ignores (the merge lives below the reviews slice).
- The conflict queue scans the organization's open conflicts with their
  candidates, few by construction; nothing is indexed beyond the status.
