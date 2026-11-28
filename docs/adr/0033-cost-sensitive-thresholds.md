# ADR-0033: Cost-sensitive thresholds

Status: accepted · Date: 2026-11-22

## Context
A false stop (an interested customer the campaign stops contacting) costs more than a
false continue, and the engine's threshold has been a hand-set 0.5 since Phase 1.
`catalog_policy` has carried `cost_false_stop` and `cost_false_continue` from the start,
read by nothing. Slice 4.5 (`11-phase-4-plan.md`; EC1b, EC4) chooses a threshold on val
by expected loss, compares it on test with one chosen for accuracy (H2), and lets a
policy version record the run its numbers came from. ADR-0028 gave runs, the test-split
guard, final runs and reproductions; ADR-0031 gave calibrations. The costs are
assumptions (question 9: `C_FS : C_FC` of 1, 2, 5 and 10 to 1; a review costs 0.1, 0.2 or
0.5 in the extension and 0 by default in a policy), and are reported as such.

## Decision
- **The engine does not change.** It applies a policy version's threshold and band as
  before. Costs act only through the choice of threshold: nothing in the worker or the
  decisions slice reads them.
- **The cost rules** (`domain/costs.py`, pure):
  - A false stop is a gold INTERESTED item decided stop; a false continue a gold
    DISENGAGED item decided continue, the published metrics' definitions.
  - The loss of a set of decided items is `(C_FS * N_FS + C_FC * N_FC + C_R * N_review)
    / n`.
  - Every item is decided by `domain.decisions.engine_decision`, never a copy of it: a
    model-judged item through the band on its score, a guard's item with the guard's
    label. An opt-out stops and a bare reply goes to review under every threshold, so
    the items a guard decided are counted apart (`guard_decided`) and add the same to
    every candidate's loss.
  - `select_threshold(items, costs, objective)` searches the two-way policies
    (`review_low = threshold = review_high`) at 0, 1 and the midpoints between
    neighbouring distinct scores of the model-judged items: a guard's score moves
    nothing, and a candidate between two equal partitions would only change which of
    two identical policies a tie picks. The objective is `expected_loss` or `accuracy`
    (the decision each gold label calls for: INTERESTED continued, DISENGAGED stopped,
    UNCERTAIN reviewed; under these policies it is label accuracy). The signature takes
    items rather than parallel score and gold lists, because an item carries its guard.
  - A tie goes to the candidate nearest 0.5, then to the lower one, fixed before any
    data was seen. Losses, scores and candidates are compared exactly, as fractions of
    their decimal digits, so three reviews at 0.1 tie with one false continue at 0.3 as
    they do on paper (floats would not).
  - `select_band` runs the same search over every `(review_low, review_high)` pair of
    candidates, `low <= high`, so the two-way policies are among the bands. Its
    threshold is `review_high`: an INTERESTED label is at or over `review_high`, so a
    threshold inside the band decides nothing. A tie goes to the pair with the least
    sum of distances to 0.5, then the lower `review_low`, then the lower `review_high`;
    on a closed band that is the threshold rule.
  - `analytic_threshold` is `C_FC / (C_FS + C_FC)`, where continuing an item of
    calibrated score `p` and stopping it cost the same. It is one more row on calibrated
    scores, a comparison, never an engine feature and never a policy's source.
- **The block** (`scoring/thresholds.py`, pure Python, shared by recording and
  importing). From a split's rows: scores calibrated when the run read a calibration
  (applied to model-judged scores only, rounded to six digits so every machine computes
  the same number), else raw. The choices are judged on the stop-or-continue items (the
  primary analysis); `uncertain.forced` counts the gold-UNCERTAIN items each policy
  forced to a decision. Per cost ratio (`C_FC` = 1): the two-way policy by each
  objective, per review cost the three-way band by each objective, and with calibrated
  scores the analytic row. Each choice carries the normalized loss with a seeded
  percentile bootstrap, the counts, the false-stop, false-continue and review rates and
  accuracy with Wilson intervals, what the guards decided, and how many candidates tied
  with it. On test, `comparisons` pairs each loss-chosen (and analytic) policy with the
  accuracy-chosen one of the same costs: the paired per-item difference in loss with a
  bootstrap interval and the verdict (`supported` when below zero and the interval
  excludes zero, `not_supported` when above and it excludes zero, `inconclusive`
  otherwise). A split with no stop-or-continue item is refused before anything is read.
- **The `threshold` config kind** (`run_experiment`, run by `run_config` beside `eval`):
  - `[thresholds]` takes `cost_ratios` (default 1, 2, 5, 10), `review_costs` (default
    0.1, 0.2, 0.5; empty for no band) and `objectives` (default both). A val entry
    names `source_run`, the recorded val run whose rows it reads; a test entry names
    none; a train entry is refused.
  - The source is an `eval` val run of the entry's model (name, version, prompt style,
    registered version), policy and dataset version, recorded from a config at a clean
    commit, the project's or the run owner's own (`readable_run`: another
    organization's is not visible). A test run is refused by the split guard
    (`SplitGuardError`): a threshold is never chosen on test items, not even through
    another run's rows. The selection scores nothing: its rows are the source's, row
    for row, its purpose `selection`, its block (`metrics.threshold`, stage
    `selection`) names the source and the calibration's numbers it read
    (`modelregistry` `calibration_for` the model and style, or none: `score_kind`
    says which), and a trained model's `artifacts.bundle_sha256` is the source's.
  - A test entry scores the test split through the worker's pipeline as an `eval` test
    entry does (its slot claimed by the advisory lock, a final run and then
    reproductions), names its selection run in `selected_by`, and applies exactly the
    values, settings and calibration that run froze, never the registry's of the
    moment.
  - The keys add `thresholds` (the settings and the calibration's numbers, values
    rather than row ids) to the model's behaviour. A val run and its test run share
    them; a model calibrated after a selection is a new configuration, whose final run
    needs a new selection first.
- **The source's configuration.** A source must have this build's `eval` configuration
  key for the entry's model, guards, policy and dataset version (`rules.eval_key`): a val
  run scored before a guard's pattern or cap, a prompt, a pinned revision or a model's
  training changed is refused (record its val run again). The block keeps the key it was
  checked against (`source_config_key`), and an import checks the source against that
  recorded key, not against the importing build's code, so committed exports still
  import after a guard changes.
- **The settings.** A config's `[thresholds]` (the defaults when it states none) are the
  block's settings, held by the rules on record and import and read through the config
  model (`ThresholdSettings`, which bounds them: at most 20 cost ratios and 20 review
  costs, distinct); an import computes the block again from the config's settings.
- **Size.** The search is a sweep with prefix sums (O(candidates) per costs and
  objective; the independent oracle of the review agrees on 32,096 cases), and every
  policy's loss interval and every paired difference come from one set of bootstrap
  draws (`stats.bootstrap_draws`, the draws `bootstrap_interval` makes), so a selection
  on 2,000 rows takes seconds. More than 10,001 candidates (`MAX_CANDIDATES`) are
  refused with a clear error.
- **The verdict** is read from the difference's figures as stored (rounded to four
  places): a bound stored as 0.0 (or -0.0) is `inconclusive`, so no block contradicts
  its verdict.
- **One rule set** (`experiments.services.rules`, `check_source` and
  `_check_threshold`), met by a run recorded now and one imported: a threshold run
  comes from a config and holds its block; a selection is on val and reads a source
  that meets the rules above, its block naming that source and its rows equal to the
  source's; a test run follows a `threshold` selection and scores with what it froze; a
  calibration the block names is its model's for the style (unless the trained model is
  not restored here). An import also computes the block again from the rows (a
  selection's from its recorded settings, which must be its config's, and calibration;
  a test run's from its selection's block) and refuses a difference; a selection whose
  source is not imported yet is refused (`import_runs` imports oldest first). Exports
  are as every project run's.
- **The policy's costs and source** (`catalog/0007_policy_costs`, `ADD COLUMN ...
  DEFAULT`: no row version written, so the append-only trigger never fired; and
  `catalog/0008_policy_finite_costs`, which holds the three costs to finite numbers, 0
  or more: PostgreSQL's NaN sorts above every number, so `>= 0` alone let NaN and
  Infinity through and `< 'Infinity'` refuses both):
  `cost_review` (0 or more, default 0, `ck_policy_cost_review`) and `source_run_id` (a
  uuid, null; a plain id, since `experiments` sits above `catalog`). `policies_create`
  takes both and `PolicyOut` shows both. With a `source_run_id`, `add_policy_version`
  reads the run through the reader the experiments slice connects at start-up
  (`catalog.services.connect_source_run_reader`, as the registry's run readers are; none
  connected, no version names a run) and refuses with 422 `policy_run_mismatch`, writing
  nothing, unless:
  - the run is one the organization may read (the project's or its own) and a
    `threshold` (from 4.7 also `fusion`: `domain.research.POLICY_SOURCE_KINDS`) run:
    one answer, on `source_run_id`, for
    another organization's run, a run of another kind and none;
  - the version names the run's model (`model_version_id`: the default model is no
    model);
  - the run chose for the prompt style the model scores with (its default);
  - one of the run's two-way or three-way choices (selection or test block alike; never
    the analytic row) is this threshold, band, `cost_false_stop`, `cost_false_continue`,
    `cost_review` and `score_kind`, within 1e-9.
  Runs are append-only, so the check takes no lock; it runs after the model is held and
  before the campaign is locked, so ADR-0030's lock order is unchanged. The
  `policy.version_created` event's context names the run (`source_run_id`, null when
  stated by hand), and its changes show `cost_review` and `source_run_id`.

## For the H2 protocol to quote
These readings are fixed here, before any data is seen:
- The candidate set excludes the scores of guard-decided items and of gold-UNCERTAIN
  items (the search runs on the stop-or-continue items, and a guard's score moves
  nothing). This is a reading of "the midpoints between neighbouring distinct scores":
  it can move a chosen threshold between neighbouring scores on test, not only change
  which of two tied candidates val picks.
- The `[thresholds]` settings (cost ratios, review costs, objectives) are part of the
  configuration's key, so the protocol pins them before the first final run: changing
  them later is a new configuration with a first look of its own.
- The three-way extension is judged on the stop-or-continue items, like the primary
  analysis; reviews and decisions of gold-UNCERTAIN items are reported apart
  (`uncertain`: how many each policy forced to a decision, and how many it reviewed).
- A model with no calibration for the style is scored on its raw scores, and the block
  records which (`score_kind` `raw`, no analytic row).
- The costs are assumptions (question 9) and are reported as such.

## Consequences
- A policy version's numbers come from a named run, or are stated by hand, and the audit
  trail says which. A version from a run carries the costs the run chose for exactly:
  10:2 is not 5:1 for this check, although it chooses the same threshold.
- The frozen benchmark's val split holds 8 stop-or-continue items, two decided by the
  opt-out guard; with the baseline they separate perfectly, so every candidate ties and
  the tie rule picks the one nearest 0.5: H2 on it will most likely be inconclusive.
  `wts-calls` gives more items.
- Without a review cost a band can send everything to review at no cost; the extension's
  review costs are what make a band's review rate a price.
- Each threshold configuration's test entry is a first look of its own method, counted
  in `test_looks` like any other.
- Listing the runs a policy may be filled from (`experiment_runs_list?kind=threshold&
  model_version_id=`) needs `research.manage`; creating the version needs
  `catalog.manage`.

## Alternatives rejected
- **Costs read by the engine** (an expected-loss decision at scoring time): the engine
  would change in a slice whose hypothesis is about choosing a threshold, and a
  decision would depend on assumed numbers no run measured.
- **Scoring val again in a threshold selection**: the val rows are already a recorded
  run; reading them ties the choice to the evidence the model was measured by, and needs
  no model files.
- **A foreign key from `catalog_policy` to the run**: `experiments` sits above
  `catalog`, as for the calibration's `run_id`.
- **Matching a policy's costs by ratio**: the version would say costs the run never
  chose for; exact costs keep the trail literal.
