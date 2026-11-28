# ADR-0032: Shadow scoring

Status: accepted · Date: 2026-11-22

## Context
EC3 asks for evidence before a candidate is promoted, and EC4 for a comparison of models
on live traffic (`11-phase-4-plan.md`, slice 4.4). ADR-0030 gave the registry candidates
that never decide and promotion with recorded evidence; ADR-0031 gave calibrations and
the policy's score kind. A recorded val or test run measures a model on a dataset; what
it does not show is what a candidate would have said about a campaign's own calls, and
which decisions it would have changed. Scoring those calls with a candidate must never
touch a decision, hold up a batch, or slow the decision path's locks (ADR-0025,
ADR-0026, ADR-0030's fair queue).

## Decision
- **A table of its own.** `communications_shadowassessment` (`communications/0009_shadow`,
  append-only by trigger, every FK `PROTECT`) holds what a shadowed version said about a
  communication: the assessment's columns, plus `primary` (the assessment that decided,
  which it shadows), `policy` (the band that made its label), `score_kind` and
  `calibration_missing`. `decisions_decisioninput.assessment` points at
  `communications_assessment` only, so no decision can read a shadow row, and every
  existing reader of assessments (the dashboard, the wait endpoint, the review page,
  the exports) stays correct with no filter. Unique `(communication, model_version,
  prompt_style)` makes a second run a no-op.
- **Rules.** `catalog_shadowrule` (`catalog/0006_shadow_rules`, mutable): a campaign, a
  model version, a prompt style (the model's own default when none is named, as a
  request's), `sample_percent` (1 to 100), `enabled`, `created_by`, `stopped_at`. A
  stop keeps the row. One enabled rule per campaign, model and style: the plan's unique
  constraint is partial on `enabled`, so a model stopped once may be shadowed again
  while the stopped rule stays as history. At most three enabled rules per campaign
  (`SHADOW_LIMIT`): `create_shadow_rule` locks the campaign `FOR NO KEY UPDATE`, counts,
  then inserts, so two requests never make a fourth (409 `shadow_limit`; the same model
  and style twice is 409 `shadow_rule_exists`). The model must be a candidate or an
  active version the organization may read (the project's or its own); a disabled one,
  another organization's and none get one 422 answer (`model_version_id`), which says
  nothing of what exists. A model disabled after the check gets a rule whose jobs skip
  it. Events: `shadow.started` (campaign, model, style, sample) and `shadow.stopped`.
- **Sampling** (`domain.shadow.samples_in`, pure): the first eight bytes of SHA-256 over
  the rule's id and the communication's, modulo 100, below the percentage. The same
  communication is always in or out of the same rule, so a retried scoring job and the
  shadow job itself answer as the deferral did; two rules sample independently.
- **Deferral.** `process_communication`'s write transaction, after the decision and
  `mark_scored`, calls `communications.services.defer_shadow_jobs`: a plain read of the
  campaign's enabled rules whose model is not disabled (no lock), then one
  `shadow_score` job per model version a rule samples the call into, never for a rule of
  the version and style that just decided it, through `core.queue` (Django's
  connection: committed with the decision, rolled back with it; never Procrastinate's
  app, whose connector the worker swaps), on the queue `shadow`, priority 5, key
  `shadow:<communication id>:<model version id>` (lock and queueing lock; one job scores
  every style of that model's rules). What holds:
  - The deferral runs in a savepoint of its own. Any database error inside it, as
    Procrastinate's connector raises it (`ConnectorException`, the driver's error its
    cause) or as the ORM does (`DatabaseError`: a constraint, a statement or lock
    timeout, a lost lock), rolls the savepoint back, is logged as `shadow_defer_failed`
    by the driver error's type, SQLSTATE and constraint, is counted, and costs the call
    its shadows; the decision commits.
  - When the savepoint itself cannot be rolled back (the connection is gone), Django
    marks the whole transaction for rollback, and a swallowed error would turn the
    commit into a silent rollback: the scoring job would succeed and the call stay
    pending for good. The error then goes up instead: the scoring job fails and is
    retried, and nothing of the decision is committed.
  - `test_shadow_scoring.py` refuses the job's insert in SQL (a trigger raising
    `57014`: the decision commits) and kills the connection from inside the insert
    (`pg_terminate_backend`: the job fails, the call stays pending, no decision).
- **The job** (`communications.services.score_shadow`, task `shadow_score`) reads the
  communication; skips it when its text was purged; skips a version that is neither the
  organization's nor the project's (only a rule names the model, but a job is data) and
  one disabled; reads the assessment the decision read and that assessment's policy;
  takes the rules that are still enabled, sample the call in and started before it was
  scored, but never the style the call was decided in when the shadowed version decided
  it (after a cutover a rule would otherwise compare the model with itself); and scores
  each style not already shadowed, outside any transaction, with
  `modelregistry.services.shadow_scorer`: the version by its id, never through
  `resolve_model` (which answers active versions only), loaded only when a text needs
  it, a bundle verified as every first use is, refused at load once disabled
  (`ModelVersionDisabledError`). Guards run first, as in `pipeline.assess`: a shadow
  opt-out is just a row (at the cap when the model cannot score), a bare reply never
  calls the model.
- **The label reads the band the decision read.** The job uses the policy of the
  primary assessment, which was the campaign's current policy when the call was scored,
  rather than whatever is current when the job runs: at priority 5 a job may wait behind
  a backlog, and a policy version added meanwhile would otherwise put two bands in one
  comparison. The policy's score kind applies as a decision applies it: the calibrated
  score when the shadowed version has a calibration for the style (`score_kind`
  `calibrated`), else the raw score through the band with `calibration_missing` set
  (a decision would have gone to review), and the row records which.
- **The write takes none of the decision path's locks.** No turn in the version's
  queue, no `FOR SHARE` on it (`hold_active` is not called), no customer, no campaign.
  One short transaction inserts the row, then files its evidence text in the
  communication's `evidence_text` under `shadow:<id>` (`file_evidence`): one UPDATE
  with jsonb `||` (no read-modify-write) that matches only while `text IS NOT NULL`,
  read again after any lock it waited for, and leaves `updated_at` as it was (a batch's
  `completed_at` is its communications' last change). Django's foreign keys are deferred, so the
  insert locks no referenced row until commit, when the checks take `FOR KEY SHARE`,
  which no writer of those rows conflicts with but a `FOR UPDATE`. The only row lock
  it holds is the communication's, from the filing to its commit: the decision path
  never waits for it (a scored call's scoring job returns before it locks the row), an
  annotation's `FOR NO KEY UPDATE` waits at most that moment, and the purge
  (`FOR UPDATE SKIP LOCKED`) passes the row by for that run and empties it, shadow text
  included, the next. A purge that commits first leaves nothing written: the filing
  finds no text and the transaction rolls back. `test_shadow_scoring.py` holds another
  transaction on every lock a decision and a demotion take and the job still writes at
  once; and holds the job inside its write while a decision of the same customer and
  model, a disable of the shadowed model and a purge all go ahead.
- **A status change may let one row through.** Nothing holds the version while a job
  scores, so a version disabled or demoted meanwhile can still get the row that job was
  writing; the next job finds it disabled and writes nothing. No decision reads the row
  either way.
- **Failures are the shadow's alone.** A model that fails on a text (a tokenizer's
  panic, a runtime's error: the job scorer's `ModelFailedOnTextError`), a score that is
  not a finite number (`NonFiniteScoreError`; an opt-out takes the cap) or a database
  error fails the job, which retries like scoring (`SHADOW_RETRY`, three retries) and
  then stops. It is logged as `shadow_failed` by the communication's and the version's
  ids and the error's type, and raised again as `ShadowScoringFailedError` naming the
  type alone, without its chain, so the queue's own log of the failure carries no
  message (a runtime's or a database's may quote the text or a row). The communication's
  status and error, its decision and its batch never change. The batch's completion
  reads records and communications only, the sweep queues only `score:` and
  `batch-record:` keys, and the stalled-job recovery gives up a poison shadow job without
  settling anything (`settle_abandoned` only counts it): nothing waits for a shadow job.
- **Where shadow jobs run.** Shadow work must never take a slot, a lock or memory from
  what decides: a candidate can hang, crash its process or load a large model, and a job
  has no timeout of its own.
  - The stack runs shadow jobs in a worker of their own: the `shadow-worker` service
    (`infra/compose.yaml`: the same image, `manage.py scoring_worker --queues shadow
    --concurrency 1`, `restart: unless-stopped`, warming the default model only), while
    the decision path's `worker` runs every other queue (`scoring`, `batches`,
    `default`, Procrastinate's `builtin`; `worker.tasks.MAIN_QUEUES`). `just
    dev-worker` and `just dev-shadow-worker` are the same two on a laptop; the
    LocalStack overlay and CI's e2e stack (`up --wait`) include both. `scoring_worker`
    refuses a queue it does not know, and only the worker of the periodic tasks' queue
    reads the queue's gauges.
  - In any one process (a laptop running one worker on every queue), shadow jobs load
    bundles into a pool of their own (`scoring.registry.SHADOWS`: its own bound of four
    and its own load lock, beside the decisions' `DECISIONS`), so a shadowed candidate
    never evicts the scorer a decision needs and a shadow's bundle load never makes a
    decision's wait. Built-ins are one instance per process, warmed at start-up, read by
    both, under one built-in load lock: in a single process serving every queue (the
    dev mode), a shadow job's first load of a built-in not yet warmed (the zero-shot
    model) still holds that lock while a decision needing a built-in waits for it. The
    stack's two workers never share it.
  - One hung shadow job holds the shadow worker's only slot. Procrastinate has no
    per-job timeout, and the worker keeps beating while the job hangs, so the stalled-job
    recovery never takes it for dead: shadow jobs wait behind it until the worker is
    restarted. Decisions are unaffected (they run in `worker`). The remedy is to restart
    `shadow-worker` (its job then runs again as stalled, and is given up after its runs)
    and to stop the rule (or disable the model) so no more of its jobs are queued.
  - The rule for operators (the jobs runbook): shadow jobs run apart; a broken candidate
    fills the dead letter of the `shadow` queue only, and stopping its rule stops it.
- **Metrics.** `intentguard.shadow.outcomes` (attributes task, queue, status and outcome
  only): the scoring task's `deferred` (with the count) and `defer_failed`; a shadow
  run's `scored`, `already_scored`, `text_purged`, `model_disabled`, `not_visible`,
  `not_scored`, `rule_stopped`, or `retrying` and `gave_up`; the recovery's
  `abandoned`. Every series is seeded at 0. The queue gauges gain the `shadow` queue.
- **Comparison** (`experiments.selectors.compare`: SQL aggregates over one campaign's
  calls whose deciding assessment was written in [`from`, `to`), in one prompt style;
  never rows in memory; intervals from the counts). The rows it aggregates over are the
  owning slices' selectors (`communications.selectors.shadow_pairs` and
  `scored_assessments`, `decisions.selectors.engine_outcome` and `replayed_outcome`,
  `datasets.selectors.people_label` and `annotation_tag`); the experiments slice only
  composes them.
  - **The active side** is whatever model decided each call: the campaign's policy's,
    a request's other model, or after a cutover the shadowed model itself. A call the
    shadowed version decided in that style is no comparison: it is left out of every
    figure and counted as `self_scored` (and no job is queued for it). `active_models`
    lists who decided the scored calls, with how many each and how many were shadowed;
    `active_model_id` compares against one of them alone.
  - coverage, the shadowed over the scored;
  - agreement and the confusion (all nine cells) over the calls both models judged: a
    guard (an opt-out, a bare reply) decides the same for every model, so a
    guard-decided call always agrees and is counted apart (`guard_decided`);
  - the decisions that would change: each call's one engine decision (a decision with
    other inputs, a fused one, is never replayed) replayed in SQL with the shadowed
    label and score under the same policy, as `record_decision` and
    `domain.decisions.decide` decide (`calibration_missing` reviews, an opt-out or a
    disengaged label stops, an interested one at or over the threshold continues, else
    review), counted per transition, continue to stop first, with `replayed` and
    `unchanged`;
  - against people, per label source, annotations first, over model-judged calls: where
    two annotators labelled the call blind, a reviewer decided it, or a reviewer
    overrode it (the newest label of that source), each model's accuracy with its `n`
    and the exact McNemar test of the two. They are kept apart because they are not the
    same evidence: a review's label is of a call the active model sent to review (its
    own label there is UNCERTAIN by construction) and the reviewer saw its score; an
    override follows a decision the reviewer disputed. Review and override figures
    favour the candidate by construction and are no measurement of it;
  - per scenario and per style an annotation tagged the call: how many a guard decided,
    agreement over the rest, and the annotators' labels against both.
  - `test_replay_rule.py` holds `replayed_outcome` (SQL) to `domain.decisions.decide`
    and `record_decision` (Python) over random labels, scores, bands, opt-outs and
    missing calibrations: a change to one fails until the other follows.
  `models_compare_disagreements` is a keyset page (by the shadow row's time and id) of
  the calls labelled apart: ids, both labels, the raw scores and the scores the labels
  read, the shadowed guard; never text. `test_comparison.py` holds every figure to a
  Python oracle over random campaigns (hypothesis).
- **API.** `research.manage`, session only, throttled: `shadow_rules_list`,
  `shadow_rules_create` (201), `shadow_rules_stop` (DELETE, keeps the row),
  `shadow_assessments_list`, and, served by the experiments slice under `/models`
  (`comparison_router`, mounted beside the registry's router, as the inbox is served
  under `/orgs`), `models_compare` and `models_compare_disagreements` (`campaign_id`,
  `from` and `to`, the last 30 days by default, a time without a zone read as UTC, a
  default start before year 1 a 422 on `to`; `prompt_style`, the model's own default
  when blank; `active_model_id`). The model and the active model are ones the
  organization may read and the campaign its own; anything else is not found.
- **Retention.** Shadow evidence text lives only in `Communication.evidence_text`, which
  the purge empties whole; the EC5 canary covers it, and the shadow rows are kept, as
  assessments are.

## Consequences
- `test_shadow_never_decides.py` holds, over random sequences of calls, policy changes
  and rules (a failing model among them), that decisions, inputs, `decisions_current` and
  `customer_campaign_status` are the same row for row with and without shadow rules.
- A rule shadows only calls scored after it started; one stopped scores nothing more,
  also for jobs already queued. Coverage over a period that began before a rule started
  is below one by that much.
- People label the calls they see. Annotations are the measurement; reviews are of calls
  the active model sent to review, where it said UNCERTAIN and a reviewer saw its score,
  and overrides of decisions a reviewer disputed, so their figures favour the candidate
  and are reported apart, never pooled with the annotations'. `n` and the interval say
  how much each holds.
- A comparison is per prompt style; a model shadowed in two styles is compared twice.
- Three rules on a busy campaign mean up to three jobs per call on the `shadow` queue, one
  at a time in the shadow worker: under load they wait, and nothing waits for them.
- The communication's row lock during a shadow write can make the nightly purge leave
  one call's text for the next night.
- `communications/0009` and `catalog/0006` add tables only; their reverses are refused
  while a shadow assessment or a rule exists.

## Alternatives rejected
- **A flag on `communications_assessment`**: every reader of assessments, and every
  decision input, would need a filter, and one missed would let a candidate decide.
- **Resolving the shadowed model by name** (`resolve_model`): it answers active versions
  only, so a candidate could never be shadowed.
- **Holding the version as a decision does** (`hold_active`): it would put shadow jobs in
  the version's fair queue, where a waiting demotion holds them up and they hold up the
  demotion, for rows nothing decides on.
- **Scoring the shadow inside the decision's job**: a slow or failing candidate would
  delay or fail the decision and its batch.
- **Reading the policy current when the job runs**: a policy version added while a job
  waits would mix two bands in one comparison.
