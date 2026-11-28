# ADR-0035: Windows and fusion

Status: accepted · Date: 2026-11-22 (extended by slice 4.8)

## Context
Until slice 4.7 the engine wrote one decision version per scored communication, from
that one assessment, in window `default`, whatever the campaign's `window_policy` said
(it was stored for Phase 4 and never read). The spec (sections 8.3 to 8.5) asks for a
decision over every channel the customer was heard on, with missing channels left out
rather than counted as zero, conflicts sent to review, an explicit opt-out kept as a
separate deterministic rule, and late data making a new version. Slice 4.6 brought the
email and feedback-form channels in through the one ingest. Open questions 11, 12, 13
and 16 (`11-phase-4-plan.md`) are settled as the plan answers them. A security review and
a code review of the first build changed several rules; this record states the result.

## Decision
- **Windows** (`domain/windows.py`, pure). A campaign's window policy is set when it is
  created and never changes: a trigger refuses an UPDATE that changes it
  (`catalog/0010`), and the admin shows it read-only. `per_communication` is as it was:
  window `default` (`domain.windows.DEFAULT_WINDOW`, the one constant), one input, a
  version per communication; every product's default campaign decides this way, so the
  single-upload path is unchanged. `monthly`: the UTC calendar month of the event time
  (`YYYY-MM`), from its first instant (inclusive) to the next month's (exclusive); a date
  given alone is midnight UTC of its day. `rolling_30d`: one series (`rolling_30d`) over
  the 30 days up to the pair's newest event time, both ends inclusive, anchored on that
  event and never on the wall clock. Ingest refuses an event time or date of call before
  1990-01-01 on every channel (422, a fixed message), as it refuses an email `Date`
  before it, and the window bounds are clamped to what a datetime holds, so no event time
  can fail its job. A campaign created windowed before this slice decided per
  communication; it fuses from its next scored communication, and its `default` versions
  stay.
- **An opt-out is effective on receipt.** A scored opt-out belongs to the window of its
  event time and to the window holding the time it was received (`created_at`): scoring
  it in a monthly campaign decides both months, and a rolling window holds an opt-out
  received at or after its start. The pair's current row then reads stop until a window
  that starts after the receipt. The receipt time is part of the rule, so a reimport made
  later may place an old opt-out in the month it was imported: it contacts less, never
  more.
- **Candidates and inputs.** The candidates are chosen in SQL
  (`communications.selectors.window_assessments`, a window function per channel; its
  specification is the pure `domain.fusion.representatives` and `usable` and
  `domain.windows.holds_receipt`, which a property test holds it equal to), so a
  window's reads and its versions' input rows stay bounded however many communications it
  holds: of the merge group's scored communications in the window (the one being scored
  included), each channel's newest with a usable score (`latest`) or its newest
  `MEAN_INPUTS_PER_CHANNEL` (20) with one (`mean`); a channel's newest bare reply, or a
  score whose model version is no longer active, represents it only when it has nothing
  else. One opt-out witness per window stands beside them: the newest opt-out by event
  time that the window holds by its event or its receipt (`availability = opt_out`; one
  held by its receipt alone is never its channel's representative). Each input carries its
  own pinned model version and score: under a policy on calibrated scores it reads its
  version's calibration for its style, or keeps its raw score with ADR-0031's code, so
  each `decisions_decisioninput` row records its `score_kind` and `review_reason`.
- **Inactive models.** ADR-0030 holds: an input whose model version is no longer `active`
  counts for nothing (`availability = model_inactive`, weight 0); a guard's input (an
  opt-out, a bare reply) still counts, as it needs no model. The status is read without a
  lock: a demotion racing a window's evaluation is as one that lands just after a
  decision made before it, which keeps its inputs.
- **Fusion** (`domain/fusion.py`, pure). `average` is the mean over the channels present;
  `weighted` the mean weighted by `channel_weights` (a channel the policy does not name
  weighs 1, so `{}` is equal weights and `weighted` equals `average` until weights are
  chosen, question 12; each weight 0 or from 1e-6 to 1e6, not all 0, held by the API,
  the service and the strict `ck_policy_channel_weights_bounded`), renormalized over the
  channels present after dividing by the largest, so no total overflows and no ratio
  underflows; a weight that still rounds to 0 counts for nothing, and every division is
  guarded. An absent channel adds nothing. The
  rules, in order: (1) an opt-out stops, whatever the scores; (2) no input left that
  counts is a review with `to_stop` null and the pipeline's no-signal score 0.5
  (question 14); (3) with `review_on_conflict` (default true, question 13), an INTERESTED
  and a DISENGAGED channel is a review whatever the fused score, a channel with no
  calibration taking no side; (4) otherwise the fused score goes through
  `domain.decisions.engine_decision`, the per-communication path's own function, which
  also sends the window to review when an input had no calibration. One channel fuses to
  its own score (a property test holds it). `learned` is refused until its model arrives
  (4.9); a version stored with it before fuses as `average`, and the decision records
  `average` (`decisions_decision.fusion_method`: the fusion applied, never the policy's
  word for it).
- **Scores stored.** `aggregate_score` stays on the raw scale (ADR-0031): the fused
  weights applied to each input's raw score. `weight_used` is each input's renormalized
  weight (a version's `present` inputs sum to 1), 0 for an input that does not count.
- **Processing.** `decisions.services.evaluate_window` runs in the scoring job's write
  transaction after the assessment: lock the effective customer, then for each window the
  communication reaches (`decide_window`) collect the candidates, fuse, read the window's
  current version from the base table (`current_in_window`: v2's rule inside one window)
  and write the next version only when something changed: the inputs, or, for the
  engine's own version, the policy, the outcome or the score. A human verdict is compared
  by its inputs alone, so a policy change never supersedes a verdict: new evidence does.
  A person decided the window, so evidence in the same window that disagrees goes back to
  a person, and stays with one until a person decides. The window's verdict holder is its
  newest human version, as long as every version after it is a contested review (walked
  back through `supersedes`, `decisions.selectors.verdict_holder`). While it holds, the
  window is compared by inputs alone: unchanged inputs write nothing; changed inputs that
  fuse to another outcome than the verdict's write the next contested review (in review,
  `to_stop` null, the inputs the verdict had not read marked `verdict_contested`, which
  the queue item shows); changed inputs that fuse to the verdict's outcome write the
  engine version that agrees, which ends the contest. An opt-out always stops (rule 1
  first), whatever the verdict. The per-communication path is unchanged.
  The version records the communication whose job wrote it (`scored_communication_id`,
  from the job's locked row, never read off the inputs' timestamps, which are stamped
  before the lock), the fusion it applied, the window's bounds, `supersedes` and an input
  row per input. Every engine version names the version it supersedes, per-communication
  ones too.
- **Merges** fuse again in the merge's own transaction (`fuse_again_after_merge`, which
  `customers.services.merge_customers` calls through the receiver `decisions.apps`
  connects, after it writes `merged_into`, still under both customers' locks): only the
  windows that hold a communication of the customers merged away (by its event time, and
  an opt-out's by its receipt) are fused again, so the cost is bounded by the months they
  were heard in, and a version is written on the survivor only where a window's inputs
  changed (`scored_communication_id` null: no job wrote it). A human verdict the merged
  evidence disagrees with goes back to review as above. The `customer.merged` audit event
  lists the versions written (`fused_decision_ids`, ids only). There is no
  moment when the pair's current row reads without the merged customer's evidence.
  Per-communication campaigns keep ADR-0017's rule.
- **Locks.** The scoring transaction's order is unchanged: the communication (`FOR
  UPDATE`), the scoring version's fair queue (shared) and row (`FOR SHARE`) when the model
  judged the text, then the effective customer (`FOR NO KEY UPDATE`). The merge holds both
  customers (primary-key order) and, while it fuses again, takes no other lock: it scores
  nothing (the inputs' recorded scores are evidence) and never takes a version's queue
  after the customers. Under the customer's lock the window's other rows are read and
  never locked; the rows a version references are append-only (`FOR KEY SHARE` at commit,
  which nothing that updates them could conflict with). So two jobs of a pair, a job and a
  verdict, and a job and a merge of either customer take turns on the customer row, and
  the second reads what the first committed (`tests/integration/test_window_locking.py`).
- **Current state.** `decisions_current` v5 (`decisions/0009`) holds one row per pair:
  inside a window v2's rule; across windows a monthly version ranks by `window_end`, a
  `default` one by `created_at`, and a rolling one by `GREATEST(window_end, created_at)`
  (its end is an event time, which trails the clock; its one series' newest version fuses
  every scored communication of the window, `default`-decided ones included), then the
  newest. A monthly version keeps `window_end`: a late October version written after a
  November `default` stop must not outrank it. With only `default` windows it returns
  exactly v2's rows. `customer_campaign_status` repeats the same SQL (`dashboard/0005`). Reversing `decisions/0007` or `0008`, or
  `dashboard/0003`, is refused while a windowed version exists.
- **Reviews.** Only a pair's newest window can be in review; a verdict on an older
  window's version answers `decision_superseded`. A verdict on a fused version labels the
  case: its example is `scope = case` with the case's key (`<effective customer>/
  <campaign>/<window>`, a rolling window's end in place of its id, so two verdicts months
  apart are two cases), pointing at the newest input; `ck_labeledexample_case_key`
  (`datasets/0006`) ties the key to the scope, and text-level readers (`review_examples`,
  `people_label`) take communication-scoped examples only. The opt-out lock reads every
  input's guard. The communication a version names (`producing_communication`, the
  exports' `communication_id`, the queue item) is its `scored_communication_id`, else (a
  merge's re-fusion, an older row) its newest input. `decision_for_communication` returns
  the newest version a communication produced, or, for one whose scoring changed nothing
  in its window, that window's current version (`inputs[].communication_id` says whether
  it is an input); it reads by the job's communication (`ix_decision_scored_comm`) and by
  the inputs, two indexed queries. Review assignments stay keyed by window.
- **Shadow comparison** (ADR-0032). Replayed decisions are per-communication ones only
  (window `default`), and the comparison says so (`fused_not_replayed`).
- **Threshold runs** (ADR-0033). A policy version naming a source run must still hold the
  run's choice; the fusion fields are part of the version but not of the run's match.
- **API.** `DecisionOut` gains `window_start`, `window_end`, `missing_channels` and
  `fusion` (what was applied; null in `default`); `DecisionInputOut` gains
  `communication_id`, and `availability` takes `model_inactive`; the current-decision
  payloads and the dashboard results gain the bounds; `PolicyIn`/`PolicyOut` gain
  `channel_weights` (0, or 1e-6 to 1e6), `expected_channels`, `within_channel` and
  `review_on_conflict`; `ComparisonOut` gains `fused_not_replayed`; `LabeledExampleOut`
  gains `scope` and `case_key`, and `labeled_examples_list` a `scope` filter;
  `DecisionInputOut.review_reason` and the queue item's `review_reason` take
  `verdict_contested`; the decisions export gains `window_start` and `window_end` as its
  last columns.

## Readiness, cutoff and late data (slice 4.8)
Open questions 14, 15 and 16 are settled as the plan answers them; the plan's
`decision_pending` column is replaced by a table, for the lock order.
- **Readiness** (`domain.windows.is_ready`). A policy version's `min_channels` (1 to 4,
  default 1) and `cutoff_hours` (1 to 720, default 72; `catalog/0012`, checks
  `ck_policy_min_channels` and `ck_policy_cutoff_hours`, 422 from the API and the
  service) are stored on every version and read only by a windowed campaign; neither is
  part of a threshold run's match (ADR-0033). A window that its series' current version
  does not decide waits until `min_channels` channels count. A channel counts when it
  has an input that counts (`present`: a usable score with a weight above 0); a bare
  reply, an inactive model's score or a channel the policy weighs 0 is heard but does
  not count, so a "thanks" on a second channel never releases a wait for two (the plan's
  "valid inputs"; the code review's correction of the first build, which counted every
  channel heard). **An opt-out never waits**: rule 1 comes before readiness, so a window
  holding an opt-out, by its event time or by its receipt, is decided at once whatever
  `min_channels` says. With the default of 1 any assessment decides the window, a bare
  reply's included, and 4.7's behaviour is unchanged. Once a window has a version, every assessment in it makes the next one,
  whether it was ready or cut off. A month keeps its versions; the rolling series is
  decided while its current version's window reaches into the new one (its end at or
  after the new start, `domain.windows.decided_by`): after 30 days with nothing in them
  it begins again and waits as a new month would, its old version current meanwhile: a
  communication's page then shows the old window's version beside the new wait
  (`waiting`), which the web labels.
- **Pending state** is `decisions_pendingwindow` (`decisions/0010`): one mutable row per
  effective customer, campaign and window, with the bounds of its last evaluation and its
  `cutoff_at`, written and deleted only under the effective customer's lock
  (`decisions.services.pending`), and deleted in the transaction that writes the
  window's first version. The plan's `communications_communication.decision_pending`,
  cleared by `evaluate_window` "on the communications it used", would update other
  communications' rows while the job holds the customer: two jobs of one pair, each
  holding its own communication and then waiting for the customer in turn, would
  deadlock. With the table no writer ever updates another communication's row.
- **Cutoff** (`domain.windows.cutoff_of`): `cutoff_hours` after the window's first
  communication was received (`created_at`, whatever its status), never its event time:
  a backdated email cannot close a window in the past. It is fixed when the window first
  waits and never moves later (an evaluation keeps the earlier of the stored cutoff and
  its own, so an earlier-received communication or a shorter policy moves it earlier); a
  merge keeps the earlier of two.
- **Failed and skipped communications.** A communication whose scoring fails for good
  (the job's last run, or the stalled recovery's `settle_abandoned`) first meets the
  opt-out guard alone over its stored text (`decisions.services.fail_scoring`,
  `scoring.pipeline.opt_out_guard`): the rule is deterministic and needs no model, so an
  opt-out is recorded through the normal path (its assessment at the guard's cap, its
  per-communication decision or `evaluate_window`, `scored`) instead of `failed`, and a
  customer's stop is never lost to a failing model or database, in a decided window, a
  waiting one or a per-communication campaign; a batch counts it as scored. A purged
  text settles `failed` and is logged (`failed_unguarded`). A guard step that raises (a
  lock timeout, a merge in flight) settles `failed` with the error's fixed code
  `unguarded: ` before the plain error, and the sweep's guard pass runs the guard again
  (`retry_guard`, below), so a stop is never lost to a double fault. Anything else, and a skipped communication (its text purged),
  settles as before and in a windowed campaign makes its window wait (the skip paths),
  in one transaction with the scoring job's order: its row, then the customer, no
  version held (a guard needs no model). A decided window is left as it is (a failure is
  no evidence). The window step runs in a savepoint: when it fails (a lock timeout, a
  merge in flight) the communication is `failed` all the same (`window_wait_failed`),
  and the sweep's backstop adopts the window. At the cutoff a window with no assessment at all is a review
  with `to_stop` null, no inputs, the score 0.5 and the reason "no valid channel
  assessment" (question 14); the code `no_valid_input` is the version's own
  (`decisions_decision.review_reason`, `decisions/0011`, `ck_decision_review_reason`), as
  it has no input row to carry one; the queue item shows it, and a failed or skipped
  communication's page shows its window's current version (`decision_for_communication`).
  A verdict on such a review records (the human version, the review, the audit event) but
  writes no labelled example: there is no scored text to label. A window whose inputs are
  all bare replies keeps 4.7's review (`no_signal` inputs, no code).
- **`close_windows`** (`worker.tasks`, every five minutes, priority 200, a lock and a
  queueing lock, the `default` queue of the decision path's worker) decides every
  waiting window whose cutoff is at or before the tick's time (`now` is a parameter of
  `decisions.services.close_windows`, never a clock read there). It reads the due rows
  without a lock in keyset batches of 500 (`ix_pendingwindow_cutoff`) and decides each in
  its own transaction through the scoring job's core (`decide_window(force=True)`): the
  current policy's model held active (its fair queue shared, then its row `FOR SHARE`),
  then the effective customer, under which the pending row is read again: a row a job
  decided meanwhile is gone, and skipped (never decided again under a newer policy); a
  row a merge moved is read on its survivor, whose lock `lock_effective_customer`
  followed, and decided there. It never locks a communication. One window's failure is
  logged by its ids and the error's type and left to the next run; a second run finds
  nothing to do. First a **guard pass** retries the opt-out guard for every campaign's
  `unguarded` communications of the last 744 hours (`ix_comm_unguarded_recent`,
  `communications/0011`, keyset batches of 500): under the communication's row (`FOR
  UPDATE SKIP LOCKED`), then the effective customer, the job's own guard order with no
  model; an opt-out is decided as a stop, a text that holds none (or is gone) clears the
  code back to the plain error, so it is never tried again, and a retry that raises
  stays and is counted `failed`; one row's failure never stops the others. Then a
  **backstop** pass adopts what nothing would ever decide: a windowed campaign's communication received within 744 hours (the
  longest cutoff and a day) that is `failed` or `skipped` and whose window has neither a
  pending row nor a version that decides it, read in keyset batches of 500 through
  `ix_comm_unscored_recent` (`communications/0010`, partial on those statuses); each is
  adopted under its effective customer's lock (the policy's model first) through
  `decide_window(unscored=True)`, so the window waits, its cutoff counted from receipt,
  and the due pass decides it. Both passes look back 744 hours only: an older hole
  (one from before this fix included) is not adopted; an operator heals it with a
  recompute of the pair's version, or it heals with the pair's next communication. The
  system decides, as the scoring job does: no audit event; the counter
  `intentguard.windows.closed` (unit `{item}`; task, outcome: `decided`, `no_input` and
  `skipped` count windows, `adopted` and `guard_retried` communications, `failed`
  either).
- **Merges.** `fuse_again_after_merge` first moves the merged customers' pending rows to
  the survivor (a window both waited in keeps the earlier cutoff), then fuses again the
  windows the merged customers reach and the windows moved: one the merged evidence makes
  ready is decided in the merge's transaction, one still short waits on.
- **Recompute** (`decisions.services.recompute`, `POST /decisions/{decision_id}/recompute`,
  `decisions_recompute`: `catalog.manage`, session only, the `write` throttle). The
  current policy's model held active, then the effective customer (the scoring job's
  order); the window's current version is decided again with the campaign's current
  policy and the stored scores, scoring nothing: a windowed one over what its window holds
  now, a per-communication one from its one input (one input fuses to itself, so this is
  the job's rule, except that a score whose model is no longer active counts for nothing:
  review). A new engine version (`scored_communication_id` null) is written only when
  something differs, and `decision.recomputed` (the old and new ids and version numbers,
  the window it decided: its id and bounds, the campaign and policy ids; no text) in the
  same transaction. Refused with 409: `no_change`; `decision_superseded` when the
  decision is not its window's current version; `human_verdict_current` while
  `verdict_holder` holds the window (a human version, or a contested review): only new
  evidence or another verdict replaces a verdict; `window_waiting` while the window (a
  rolling series begun again after a gap) waits for more channels: it is decided at its
  cutoff, or when the next channel arrives; `legacy_decision` for a `default` version of
  a windowed campaign (made before it decided by windows; written again it would rank by
  `created_at` and hide a later window's stop); `model_inactive` when the policy's model
  is no longer active.
- **Locks.** Every writer keeps the scoring job's order: the communication (when it has
  one), a model version's fair queue and row, then the effective customer, under which
  the pending row is written. Two jobs of one pair, a job and the sweep, the sweep and a
  merge, a recompute and a job, the stalled recovery recording an opt-out and a live job
  of the pair, the sweep with a queued demotion of the policy's model and a job behind
  it, and a job that ends a wait (holding its communication, the customer and the
  pending row, never the window's other communications) are proved on two connections
  (`tests/integration/test_readiness_locking.py`).
- **Status.** `customer_campaign_status` (`dashboard/0006`) reads the pending rows: a
  waiting window that ranks above the pair's current decision (none, or a later window:
  a month by its end, the rolling series by `GREATEST(window_end, created_at)`) makes the
  pair `awaiting_decision` with no resolution, unless the current decision is in review
  or stops (`dashboard/0007`: `needs_review`, then a stop, then `awaiting_decision`, so a
  standing stop is never hidden while a later window waits); the decision columns, and
  `decisions_current`, still show the older window's version.
  `domain.status.derive_status(waiting=...)` is its specification.
- **API.** `PolicyIn`/`PolicyOut` gain `min_channels` and `cutoff_hours`; `DecisionOut`
  gains `review_reason`; `decisions_recompute` answers the 409s above; `CommunicationDetailOut` gains `waiting` (`WaitingWindowOut`:
  `window_id`, `window_start`, `window_end`, `cutoff_at`; null once decided);
  `CustomerStatusOut` gains `waiting` (the pair's waiting windows, soonest cutoff first);
  the queue item's `review_reason` takes `no_valid_input`.

## Learned fusion (slice 4.9)
- **The rung.** `fusion = learned` is a logistic regression over the channels its
  numbers name (`domain.fusion.LearnedFusion`, immutable): the fused score is
  `sigmoid(intercept + sum(score[c] * s[c] + presence[c] * p[c]))`, computed with an
  exponent that is never positive, so no number overflows. A channel's `s[c]` is its
  counted inputs' mean (exactly its newest input's score under `latest`) and `p[c]` is 1;
  an absent channel, or one with no usable score (a bare reply, an inactive model's
  score), enters as `s = 0.5`, `p = 0`. Over `call`, `email` and `form` that is seven
  numbers. A channel the numbers do not name (`chat`, today) takes no part: its inputs are
  `unweighted`, as under a weight of 0, so it neither counts for readiness nor takes a
  side in a conflict.
- **Rules first.** Rules 1 to 3 hold unchanged (an opt-out stops; no counted input is a
  review with 0.5; an INTERESTED and a DISENGAGED channel is a review); the band then
  reads the learned score through `engine_decision`. The conflict rule reads each
  channel's score as its representative's (the mean under `mean`), never rebuilt from the
  weights as `(w * s) / w`, so a score on a band's edge keeps its side under every weight.
  The version records `fusion_method` `learned` (`decisions/0012`).
- **`weight_used` and `aggregate_score` under learned.** The inputs' `weight_used` are
  `average`'s shares (each counted channel an equal share, split among its inputs): they
  say how each channel's score was formed, not how the channels combine. Under `learned`
  the fused score is not the weighted sum of the inputs' scores, and no screen should
  present it as one. `aggregate_score` stays on the raw scale (ADR-0031): the learned
  function applied to the channels' raw scores.
- **Where the numbers live.** `catalog_policy.config["learned"]`: `{"schema": 1,
  "channels": [...], "intercept": x, "score": {c: x}, "presence": {c: x}, "fitted_by":
  "<run id>" or ""}`. `domain.fusion.learned_problem` validates it at creation (an int
  `schema` of 1, known channels each once, `score` and `presence` naming exactly them,
  every number finite and at most 1e3 in size, the bound compared before anything
  converts a number) whenever a version carries one; `learned` without a valid block is
  422 `learned_config_invalid` (field `config.learned`). The validator and its reader
  (`learned_from_config`, which the worker calls) are total: they refuse any JSON value,
  never raise. `ck_policy_learned_shape` (`catalog/0013`) holds the block, when given, to
  an object of schema 1 in the database too. No weights file and no model runtime: the
  API validates the numbers and the worker applies them with plain arithmetic. A version
  stored with `learned` before 4.9 has no block and still fuses as `average`, recording
  `average`. `PolicyOut.learned` shows the block.
- **The fit** (`scoring/fusion_fit.py`, on the command line only; scikit-learn imported
  inside the function and ignored by the ADR-0006 contract exactly as `calibration_fit`
  is). `LogisticRegression` (`lbfgs`, which draws nothing and so takes no seed; L2
  through `l1_ratio = 0`) over each channel's score then its presence, on the train rows
  the learned function decides: a case under a pattern that reaches rule 4 (no opt-out,
  an input that counts, no conflict, no missing calibration). Rows the other rules
  decide are left out of the fit,
  and the block counts the rows fitted by label (`fit_rows`). INTERESTED is 1 and
  DISENGAGED 0 at weight 1; an UNCERTAIN case enters twice at half weight, once as each.
  A fit that does not converge or reaches past 1e3 is refused; the numbers are rounded to
  six digits. With no INTERESTED or no DISENGAGED row to fit on, the rung is `not_run`
  with its reason.
- **Fusion runs** (`kind = "fusion"`, `scoring/fusion_cases.py`, `fusion_choices.py`,
  `fusion_runs.py`, `experiments/services/fusion.py`). A config names a `multichannel`
  version (call, email and form texts only; every other config refuses one, and a
  text-level read of a text with no label of its own is refused), one model (with
  `calibrated = true` its calibration for the style, which must exist), the band
  (`[policy]`) and the costs (`[fusion]`: 5 to 1 and a review cost of 0.2 by default); its
  seed is 0 to 2^32 - 1. The val entry scores every train and val text once through the
  worker's pipeline and the model's verified bundle; each case is masked to its seven
  patterns and decided by the same `fuse` the engine calls, under the band, `latest` and
  `review_on_conflict`. `weighted` takes the point of `{0, 0.5, 1, 2}^3`, not all 0, with
  the least val loss over every pattern (ties to the equal weights, then the
  lexicographically smallest point in call, email, form order); `learned` is fitted on
  train for C in `{0.01, 0.1, 1, 10, 100}`, every candidate's numbers recorded, and the C
  with the least val loss is kept (ties to the smaller C). The `--final` test entry scores
  test once and applies the frozen choices: per method and pattern the cases, the action
  accuracy (Wilson over the pattern's cases) and the normalized loss; over every pattern
  (`all`) the accuracy's interval is a percentile bootstrap over cases, a case's patterns
  drawn together (`interval: case_bootstrap`, its `n` the cases); and per method the
  paired difference to `average` with a percentile bootstrap over cases (10,000
  resamples, the config's seed) and its verdict. The rows are per case, pattern and
  method, in the block (`metrics.fusion`); a fusion run has no item rows and no text
  anywhere.
- **The loss sees no UNCERTAIN case.** The loss is ADR-0033's, over the cases labelled
  INTERESTED or DISENGAGED. UNCERTAIN cases take no part in the selection, the loss or
  the verdict: a method that forces every UNCERTAIN case to a decision pays nothing for
  it there. The action accuracy counts every case (review is right for UNCERTAIN) and
  `uncertain.forced` counts the forced ones, so H3's report shows both beside every
  verdict.
- **Record and import.** The block is computed again from its texts when the run is
  recorded and when it is imported (`rules.fusion_block_again`). An import refits every
  C and accepts the recorded numbers when each lies within 3e-6 of its refit (another
  platform's BLAS may land a last digit apart: the honest gap measured at most 2e-6, and
  a looser bound would let a forged export move the frozen C), and a refused candidate
  only for the refit's own reason (at most 200 characters); everything after (each candidate's
  decisions and loss, the C chosen, the figures and rows) is computed from the recorded
  numbers, so it follows exactly. A recording computes it from the rounded numbers it
  fitted, the same way. Every reader of a recorded block refuses what it cannot read;
  the texts' orders are compared with the registry's, and a multichannel version's
  content hash covers each text's case, case label, channel and order. A reproduction
  matches when its texts and rows are its final run's.
- **Fill from a run.** A version naming a fusion run (`source_run_id`) must carry its
  model, prompt style and score kind, the band every method decided with (threshold,
  `review_low`, `review_high`: the run's `settings.band`), `within_channel = latest` and
  `review_on_conflict = true`, and the numbers of the fusion it names (`weighted`'s
  weights on call, email and form, a channel it does not name weighing 1; or `learned`'s
  block, numbers within 1e-9 and `fitted_by` the run's id); `average` names none.
  Anything else is 422 `policy_run_mismatch` on the field that differs. Its costs are its
  own: the engine never reads them. The fusion fields are a fusion run's match and only
  that kind's, and a threshold run's match is unchanged.

## Consequences
- A windowed campaign's dashboard, status, queue and exports read one decision per pair,
  its newest window's; older windows stay in the history.
- Fused outcomes cannot be compared across models by the shadow replay; 4.9's fusion runs
  compare them offline.
- A learned fusion fitted on 20 train cases is fragile, and the run reports what it finds;
  numbers fitted on calibrated scores mean something only under a policy that reads that
  model's calibrated scores, which "Fill from a run" holds (score kind and model).
- A window whose channels never yield a usable score is a review with no stop; 4.8 adds
  the readiness and cutoff rules that store a window with no input at all.
- Under a policy that needs more channels, a pair's newest evidence waits up to
  `cutoff_hours` (and the sweep's five minutes) before it decides; the older window's
  version stays current meanwhile, an opt-out never waits, and the status says the pair
  awaits a decision.
- A retried communication that failed (an operator's `retry_failed_scoring`) scores as
  late data: a window decided at its cutoff with no input gets the next version.
- The window-policy trigger can be bypassed only by raw SQL run as a superuser: Phase 5
  must run the application as a role that is not one.
- A receipt time has no lateness limit: a backfill can move an old opt-out into the month
  it was imported, which contacts less; a limit would lose an opt-out sent with a wrong
  clock. Both belong to question 16.
- An opt-out holds inside its window, counted from its receipt, and lapses only when new
  evidence opens a later window: it holds at least as long as a per-communication stop
  does, which lapses at the next communication. Whether it should outlast its window
  (question 16) still needs the product owner's decision before any real use.
