# H3: does fusion with weights chosen on val, or a learned fusion, beat the plain average of the channels? (protocol)

Committed before any run of this folder (EC4): this protocol and its config are at a commit
before the first `fusion` run on `wts-multichannel`, so the model, the methods, the costs,
the analysis and the verdict rule are fixed before any H3 number exists. Every number
reported for H3 is a run of the config here, with its export under `results/` (EC1c,
ADR-0028, ADR-0033, ADR-0035).

## Hypothesis

H3: across the patterns of missing channels, fusing a case's channel scores with weights
chosen on val (`weighted`), or with a logistic regression fitted on train (`learned`), gives
a lower expected loss on test than the plain average of the channel scores (`average`), on
the same cases.

## Data

One dataset, one analysis: the methods are chosen on its train and val splits and scored on
its test split, which the configuration reads once, by a final run.

| Dataset | Version | Train / val / test cases | Case labels (INTERESTED / UNCERTAIN / DISENGAGED): train; val; test | Status |
|---|---|---|---|---|
| `wts-multichannel` (`experiments/datasets/wts-multichannel/v0`) | 0 | 20 / 16 / 24 | 7 / 6 / 7; 5 / 6 / 5; 8 / 8 / 8 | **provisional**: model-written, kept where two blind model labellers agreed; every number from it says so |

- **A case** is one customer and campaign in one month, seen through exactly three texts:
  a call, an email and a form. Each text has its own label (`wts-label-rule-1`) and the case
  has one (`wts-case-rule-1`, which mirrors the engine's fusion rules). The splits are by
  case: a case never straddles two.
- **Missing channels come from masking.** Each case is decided under the seven non-empty
  subsets of its channels, the patterns `call`, `email`, `form`, `call+email`, `call+form`,
  `email+form` and `call+email+form`; the case's label is the truth under every pattern
  (the plan's definition). So each method decides seven rows per case: 112 on val (70 of
  them of the 10 stop-or-continue cases) and 168 on test (112 of the 16 stop-or-continue
  cases).
- **Provisional.** The cases were written by models and labelled blind by two model
  labellers (Claude Sonnet and Claude Fable), and kept only where both gave the written
  case label and all three text labels. They did on 78 of 78 cases (234 of 234 texts), so
  the cases are clear-cut more than hard; people annotating them are expected to disagree
  more often. Every number from this version says provisional until two people annotate it
  through the tool and their version replaces it (open question 1).
- **The guards.** The worker's opt-out and bare-reply rules decide some texts before any
  model: over the 60 cases, 7 opt-outs (one in each `opt_out_one_channel` case) and 10 bare
  replies (5 calls and 5 forms; the dataset's README). They decide the same rows for every
  method.
- **The frozen benchmark takes no part**: it has no channels (one call per item, no email,
  form, customer, campaign or window), and a fusion config refuses a version that is not
  `multichannel`. Nor does `wts-calls`, which holds calls only.

## What is read before the final, and what is not

- **To write this protocol:** the dataset's README and manifest (the per-split case and
  label counts above, and its tables over all 60 cases), and H1's committed exports of the
  model (its train, eval, transfer and calibrate runs). No item of
  `wts-multichannel` was opened, and no fusion run of any kind on it existed (none in the
  database, and the version was not registered) when this protocol and its config were
  committed.
- **The selection run** (the config's val entry) scores every train and val text once and
  chooses from them. Before the final run, what is known is what it records: the train and
  val texts' scores, the choices and their val losses, the learned fits and the rows they
  fitted on, and the val figures.
- **The final run** (the test entry, `--final`) is the configuration's one read of the test
  split. No test row, test text, test score or test label is read before it:
  `scoring.dataset_files` hands the test split to a final run or a reproduction only, and a
  final run follows its configuration's clean val run (ADR-0028). A later run is a
  reproduction, and the first final run is the result.
- The dataset's writers and labellers saw every case, test included, as the builders of
  any dataset do; nothing here was chosen from them.

## The model

One model, the H1 model with the best val result: **`h1-calls-setfit` `minilm-i20-s2`**
(the SetFit method on `sentence-transformers/all-MiniLM-L6-v2`; val macro F1 0.981 on
`wts-calls` v0, `experiments/h1/README.md` "Selection"), registered as the project's
candidate by its train run `01a20133-e4d7-77d6-a7e4-07c6b8c22fb5` (`onnx_classifier`,
bundle SHA-256 `0355fcd6864e6ce248e95086fccfdf8c1a3d29e36dab0b1ca1a47efcfd792db9`; found
registered, and its cached bundle verified against that checksum, when this protocol was
written).

- **Calibrated.** Its scores pass through its one calibration for its default style:
  isotonic, fitted on `wts-calls` v0 val by H1's calibrate run
  `01a20136-eaec-73e2-9d00-8095011b1e78` (ADR-0031). It is close to a step function: a raw
  score at or below 0.353 calibrates to 0 and one at or above 0.616 to 1; between them it
  rises to 0.4706 by 0.429, stays between 0.4706 and 0.5 up to 0.562, and rises to 1 by 0.616
  (its knots: `x` 0.103, 0.353, 0.429, 0.502, 0.505, 0.562, 0.616, 0.909; `y` 0, 0,
  0.470588, 0.470588, 0.5, 0.5, 1, 1). A guard's score is never calibrated.
- **Trained on calls only.** The model was trained on `wts-calls` v0's train calls and
  calibrated on its val calls; it never saw an email or a form. In H3 it scores emails (the
  reply, as ingest stores it) and forms (rendered as `Agent:` questions and `Customer:`
  answers) it has never seen, so the channel scores carry a domain shift, and the
  calibration, fitted on calls, may not hold on them. **H3 measures fusion over this
  model's scores, not fusion in general**: what a method gains or loses here reflects how
  this model's errors fall across the channels.

## Methods

Every method decides every row through `domain.fusion.fuse`, the function the engine calls,
under the benchmark band (threshold 0.5, review band 0.4 to 0.6: a fused score under 0.4
stops, one at 0.6 or over continues, one between is a review), `latest` within a channel (a
case holds one text per channel) and `review_on_conflict`. ADR-0035's rules come first, in
order: (1) an opt-out stops; (2) no channel with a counted score is a review, with the
no-signal score 0.5; (3) an INTERESTED and a DISENGAGED channel (each through the band) is a
review; (4) otherwise the fused score goes through the band.

- **`average`**: the mean of the scores of the channels present. No parameter.
- **`weighted`**: the weighted mean over the channels present, renormalized, with a weight
  per channel from {0, 0.5, 1, 2}: the 63 points of {0, 0.5, 1, 2}^3 that are not all 0.
  The point with the least expected loss over all seven patterns of the val cases is
  chosen; ties go to the equal weights (1, 1, 1), then to the lexicographically smallest
  point in call, email, form order.
- **`learned`**: a logistic regression over the three channel scores and the three
  presence flags, with an intercept: seven numbers. An absent channel enters as the score
  0.5 with its presence 0 (a bare reply's channel is absent).
  - It is fitted on train, only on the rows that reach rule 4 (a case under a pattern with
    no opt-out, a counted score and no conflict); the rows rules 1 to 3 decide are left
    out, since they are decided whatever the numbers say. INTERESTED is the target 1 and
    DISENGAGED 0, each at weight 1; an UNCERTAIN case enters twice at half weight, once as
    each.
  - The fit is scikit-learn's `LogisticRegression` (L2, `lbfgs`, tolerance 1e-10, at most
    10,000 iterations), for each C in {0.01, 0.1, 1, 10, 100}; a fit that does not converge,
    or whose numbers reach past 1e3, is refused; the numbers are rounded to six places.
    The C with the least val loss, by the same loss as `weighted`'s, is kept; ties go to the
    smaller C.
  - If no train row that reaches rule 4 is labelled INTERESTED, or none DISENGAGED, or no
    value of C gives a fit, the rung is reported as **not run**, with its reason, and has no
    verdict.

## Costs and the loss

- **Costs.** `C_FS : C_FC` = 5 : 1 (a false continue costs 1) and a review costs 0.2: the
  middle setting of open question 9. They are assumptions, and are reported as such.
- **The loss** is ADR-0033's normalized loss over the rows of the cases labelled
  INTERESTED or DISENGAGED: `(5 * N_FS + 1 * N_FC + 0.2 * N_review) / n`, `n` those rows
  (seven per case). A false stop is a row of an INTERESTED case decided stop; a false
  continue a row of a DISENGAGED case decided continue.
- **UNCERTAIN cases are invisible** to the selection, the loss and the verdict (ADR-0033):
  a method that forces every UNCERTAIN case to a decision pays nothing for it there. So
  every verdict is reported beside the method's action accuracy, which counts every case,
  and `uncertain.forced`, the UNCERTAIN rows it stopped or continued.

## Reported figures

From the selection run (val; in-sample for its choices, so not evidence for H3):
- `weighted`'s weights, their val loss, and the grid points tied with them;
- `learned`'s fit rows by label (`fit_rows`), every value of C's seven numbers and val loss
  (or its refusal), and the C kept; or `not run` and why;
- each method's val figures over every pattern.

From the final run (test), per method and pattern (each of the seven, and `all`):
- the **action accuracy**: the share of rows whose outcome is the action the case's label
  calls for (continue for INTERESTED, stop for DISENGAGED, review for UNCERTAIN), over every
  case, UNCERTAIN included, with its 95% interval: **Wilson per pattern; for `all` a
  percentile bootstrap over cases** (10,000 resamples, the config's seed), a case's seven
  rows drawn together;
- the **normalized loss** (a point figure);
- the false stops, the false continues, the reviews, and the UNCERTAIN rows forced and
  reviewed.

Overall, for `weighted` and for `learned`: the **paired difference in loss to `average`**
(the method minus `average`) over the stop-or-continue cases' rows: each case's cost over
its seven patterns under the method minus under `average`, summed over the cases and divided
by the rows, with a 95% percentile bootstrap over cases (10,000 resamples, the config's
seed); and the verdict.

The figures are those the runs record (`metrics.fusion`, rounded to four places), and the
report shows them as stored, at four places (the learned numbers at the six they are
fitted to). `compare.py` reads them from the committed exports, computes both blocks again
from the exported texts with `scoring.fusion_runs` (as an import does), tallies every
figure and comparison again from the blocks' rows, refuses a difference, and renders the
report's tables.

## Verdict (for `weighted` and for `learned`)

As the plan states it:
- `supported` when its test loss is lower than `average`'s and the paired interval
  excludes zero;
- `not supported` when it is higher and the interval excludes zero;
- `inconclusive` otherwise.

Read from the difference as the run stores it (rounded to four places): a bound stored as
0.0 does not exclude zero (ADR-0033, `scoring.thresholds.verdict`). A `learned` rung that
was not run has no verdict, and is reported as `not run`.

H3 has two verdicts, reported apart. No verdict pools the two methods, or pools H3 with H1 or
H2, and no per-pattern verdict is drawn: the per-pattern rows are descriptive. No correction
is made for the two comparisons, which the report states. Both verdicts say provisional.
Null and negative results are reported as such (EC4).

Fixed here, before the runs: if `weighted`'s choice is the equal weights, `weighted` is
`average` on every row, the difference is 0 by construction and the verdict `inconclusive`.
That would say val found no better weights, not that weighting cannot help.

## Readings (fixed before any number)

How the rules above bear on the figures, written down before any H3 number exists:
- **Multiples fuse alike.** The weights renormalize over the channels present, so (0.5, 0.5,
  0.5), (1, 1, 1) and (2, 2, 2) decide every row alike, as do (1, 0.5, 0) and (2, 1, 0). The
  63 points hold fewer distinct fusions, and some ties are structural; the tie rule settles
  them as stated.
- **A weight of 0 drops its channel.** The channel counts for nothing: a pattern of that
  channel alone is a review (rule 2, costing 0.2 on a stop-or-continue case), it takes no
  side in a conflict, and it leaves the mean; an opt-out on it still stops (rule 1). Nonzero
  weights move only the rows with two or three counted channels.
- **`learned` keeps `average`'s rules 1 to 3** (its channels count as under `average`), so it
  differs from `average` only on the rows that reach rule 4, where its function replaces the
  mean. Its presence coefficients give each pattern an offset of its own, so it can differ
  on single-channel rows too.
- **Rows every method decides alike.** A row holding an opt-out stops under every method,
  and a row whose only channel is a bare reply is a review under every method. These rows
  add the same cost to every method: they dilute a difference, never move it.
- **The label is the truth under every pattern**, even where the masked channels held its
  evidence: an opt-out case seen without its opt-out channel, or a refusal case seen only
  through its polite text, is still DISENGAGED, and a method that decides what the visible
  channels say pays for it. That puts a floor under every method's loss on the patterns
  with fewer channels.
- **Every pattern weighs alike** in the overall figures (each case holds all seven): the
  three-channel pattern is one row in seven.
- **Scale.** Test holds 112 stop-or-continue rows: one false stop adds 5/112 = 0.0446 to a
  loss, a false continue 0.0089 and a review 0.0018, and a method that reviews every one of
  them has the loss 0.2. Val holds 70 such rows. The intervals resample the 16
  stop-or-continue test cases, not the rows: a case's seven rows are one case's evidence.
- **Calibrated scores cluster.** Under H1's calibration many channel scores are exactly 0 or
  1, so many grid points and values of C may tie on val; the tie rules settle them.

## Settings (pinned)

The config states them, so none rests on a default:

| Setting | Value |
|---|---|
| Config | `experiments/h3/multichannel-setfit.toml`, `kind = "fusion"`, one val entry and one test entry |
| Dataset | `wts-multichannel` v0, `experiments/datasets/wts-multichannel/v0` |
| Model | `h1-calls-setfit` `minilm-i20-s2`, `calibrated = true` (its calibration for its default style) |
| `[policy]` | threshold 0.5, `review_low` 0.4, `review_high` 0.6: the benchmark's band, the run's default |
| `[fusion]` | `cost_ratio` 5.0 (`C_FC` = 1), `review_cost` 0.2 |
| Within a channel, conflicts | `latest`; `review_on_conflict` true (the run's own, which a policy filled from it carries) |
| Weight grid | {0, 0.5, 1, 2}^3 without (0, 0, 0): 63 points; ties to (1, 1, 1), then the lexicographically smallest |
| Values of C | 0.01, 0.1, 1, 10, 100; ties to the smaller |
| `seed` | 0 (the bootstraps') |
| Intervals | 95%: Wilson per pattern; a percentile bootstrap over cases (10,000 resamples, seed 0) for `all`'s accuracy and the paired differences |

## Expectation (written before the runs)

There are 24 test cases, and the learned fusion fits seven numbers on 20. It may well not
beat the average, and the report says what it finds. If train cannot support a fit (a label
absent), the learned rung is reported as not run.

(The plan's words, `docs/plan/11-phase-4-plan.md`, 4.9 "H3".)

## Running

From `apps/api`; every run needs a committed, clean tree (no `--allow-dirty`). The config
holds its val entry and its test entry, so one command runs the selection and then the final
run that follows it (the command refuses a test entry without `--final`); a selection that
fails leaves the test entry unrun, as no clean selection precedes it.

```bash
df -h /                                   # stop under 5 GiB free before a model loads
cd apps/api
uv run manage.py dataset_register experiments/datasets/wts-multichannel/v0 --name wts-multichannel
uv run manage.py run_experiment experiments/h3/multichannel-setfit.toml --final
uv run manage.py export_runs              # the exports land in experiments/h3/results/
cd ../.. && uv run --project apps/api python experiments/h3/compare.py   # after the runs
uv run --project apps/api python experiments/h3/compare.py --markdown    # the tables below
```

If the model cache lost the bundle (after `just reset`), restore the models before the other
runs are imported, in the order `experiments/h1/README.md` ("Reproducing") gives: the train
runs that registered a model, `model_import` of each bundle from the kept copy, then
`import_runs experiments` (a calibration imported before its model is linked to no model, and
this run's scores would be raw). For this config's model, from `apps/api`:

```bash
uv run manage.py import_runs experiments/h1/results/01a20133-e4d7-77d6-a7e4-07c6b8c22fb5.json
uv run manage.py model_import \
    ../../var/artifacts/0355fcd6864e6ce248e95086fccfdf8c1a3d29e36dab0b1ca1a47efcfd792db9.zip \
    --project --name h1-calls-setfit --version minilm-i20-s2 \
    --run 01a20133-e4d7-77d6-a7e4-07c6b8c22fb5
uv run manage.py import_runs experiments
```

| Config | What |
|---|---|
| `multichannel-setfit.toml` | `kind = "fusion"`: its val entry is the selection run (train and val), its test entry the final run that applies what the selection froze (`selected_by`) |

## Reproducing

- **The runs.** A fresh database takes every H3 run back with `manage.py import_runs
  experiments` (from `apps/api`), after the H1 runs that registered and calibrated the model.
  An import computes each block again from its texts (a selection's learned numbers
  accepted when each lies within 3e-6 of a refit, everything after from the recorded
  numbers; a test run's from its selection's block) and refuses a difference.
- **The test texts' scores.** They reproduce from the bundle kept in the gitignored
  `var/artifacts/<sha256>.zip` (`experiments/h1/README.md`, "Reproducing"): another
  `--final` run records a reproduction, which matches when its texts and rows are the final
  run's. It never replaces the final run.
- **The report.** `experiments/h3/compare.py` computes the tables from the committed exports
  alone (`--check` fails when `results/comparisons.json` is not what they give).

## Results

Written after the final run, from `compare.py --markdown` (the tables, verbatim) and
`results/comparisons.json`, which `compare.py --check` holds to the committed exports;
`apps/api/tests/unit/test_thesis_numbers_h3.py` holds the tables and every figure of this
prose to the same exports, the post hoc figures included. The one selection run and the one
final run ran from the protocol's commit `621b046`, clean; the final run is the
configuration's first and only read of the test split. Every figure is **provisional**:
`wts-multichannel` v0 is model-written and model-labelled.

### Selection

The selection run scored the train and val cases' texts once and chose:
- **`weighted`: call 0.5, email 0.5, form 2**, with a val loss of 0.1286 against `average`'s
  0.1457; no other grid point reached that loss.
- **`learned`: C = 1**, fitted on 120 of the 140 train rows (rules 1 to 3 decided the other
  20). Its val loss, 0.1571, is above `average`'s: the selection chooses C, not whether
  `learned` beats `average`, so the rung went to test as the protocol says. The only fits
  with false stops on val, C = 10 and C = 100 (6 and 7), reached val losses of 0.5657 and
  0.6343: on 20 train cases the fit turns on its regularization.

What the selection chose on val (provisional):

| Method | Chosen | Val loss | How |
|---|---|---|---|
| `average` | no parameter | 0.1457 |  |
| `weighted` | call 0.5, email 0.5, form 2 | 0.1286 | the least val loss of 63 grid points; 1 at that loss, the choice included |
| `learned` | C = 1 | 0.1571 | the least val loss of 5 values of C; fitted on 120 train rows (48 INTERESTED, 36 UNCERTAIN, 36 DISENGAGED) |

`learned`'s fits, one per value of C (provisional):

| C | Status | Val loss | Intercept | Score: call, email, form | Presence: call, email, form |
|---|---|---|---|---|---|
| 0.01 | fitted | 0.1771 | 0.110140 | 0.086836, 0.018615, 0.036520 | -0.004410, 0.015926, 0.011682 |
| 0.1 | fitted | 0.1686 | -0.512436 | 0.709756, 0.149083, 0.314132 | -0.040498, 0.100552, 0.071437 |
| 1 | fitted | 0.1571 | -2.531491 | 2.832585, 0.524919, 1.552280 | -0.239300, 0.222130, 0.112574 |
| 10 | fitted | 0.5657 | -4.915718 | 5.317152, 0.683076, 3.510115 | -0.555324, 0.322011, 0.077429 |
| 100 | fitted | 0.6343 | -5.907475 | 6.324028, 0.677815, 4.415235 | -0.674827, 0.370246, 0.074642 |

Val, every pattern: the selection's own figures, in-sample for its choices (provisional):

| Pattern | Method | Rows (stop-or-continue) | Normalized loss | Action accuracy [95%] | False stops | False continues | Reviews | UNCERTAIN forced |
|---|---|---|---|---|---|---|---|---|
| `all` | `average` | 112 (70) | 0.1457 | 0.6696 [0.5625, 0.7857] | 0 | 6 | 53 | 10/42 |
| `all` | `weighted` | 112 (70) | 0.1286 | 0.6518 [0.5268, 0.7768] | 0 | 4 | 57 | 10/42 |
| `all` | `learned` | 112 (70) | 0.1571 | 0.6429 [0.4911, 0.7857] | 0 | 5 | 67 | 5/42 |

### Final

Cases: train 20 cases (7 INTERESTED, 6 UNCERTAIN, 7 DISENGAGED); val 16 cases (5 INTERESTED, 6 UNCERTAIN, 5 DISENGAGED); test 24 cases (8 INTERESTED, 8 UNCERTAIN, 8 DISENGAGED). Each case is decided under its 7 patterns: val holds 112 rows (70 of them stop-or-continue), test 168 rows (112 stop-or-continue). The committed runs read its test split once (a floor: a read with no committed export is not counted).

| Run | Id | Commit |
|---|---|---|
| Selection (train and val) | `01a2058a-a9ad-71b4-af8a-3e8ca550cd87` | `621b046aa522e9a80ba4c4339ce8e5741ae124fc` |
| Final (test) | `01a2058a-af30-7667-ad1d-70174c481a79` | `621b046aa522e9a80ba4c4339ce8e5741ae124fc` |

Scores: `h1-calls-setfit` minilm-i20-s2, calibrated (its isotonic calibration, calibrate run `01a20136-eaec-73e2-9d00-8095011b1e78`). Costs (assumptions): a false stop 5, a false continue 1, a review 0.2. Band: threshold 0.5, review band [0.4, 0.6). Intervals are 95%; every figure is shown as its run stores it, at four places.

Test, per pattern and method (provisional). Action accuracy: Wilson per pattern; over every pattern (`all`) a percentile bootstrap over cases (10,000 resamples, seed 0), a case's patterns drawn together:

| Pattern | Method | Rows (stop-or-continue) | Normalized loss | Action accuracy [95%] | False stops | False continues | Reviews | UNCERTAIN forced |
|---|---|---|---|---|---|---|---|---|
| `all` | `average` | 168 (112) | 0.1411 | 0.6726 [0.5417, 0.7976] | 0 | 10 | 69 | 16/56 |
| `all` | `weighted` | 168 (112) | 0.1286 | 0.6488 [0.5179, 0.7738] | 0 | 7 | 78 | 15/56 |
| `all` | `learned` | 168 (112) | 0.1286 | 0.6726 [0.5417, 0.7917] | 0 | 7 | 82 | 11/56 |
| `call` | `average` | 24 (16) | 0.1875 | 0.6250 [0.4271, 0.7884] | 0 | 2 | 11 | 2/8 |
| `call` | `weighted` | 24 (16) | 0.1875 | 0.6250 [0.4271, 0.7884] | 0 | 2 | 11 | 2/8 |
| `call` | `learned` | 24 (16) | 0.2000 | 0.5833 [0.3883, 0.7553] | 0 | 2 | 12 | 2/8 |
| `email` | `average` | 24 (16) | 0.1875 | 0.5833 [0.3883, 0.7553] | 0 | 2 | 10 | 3/8 |
| `email` | `weighted` | 24 (16) | 0.1875 | 0.5833 [0.3883, 0.7553] | 0 | 2 | 10 | 3/8 |
| `email` | `learned` | 24 (16) | 0.1625 | 0.5833 [0.3883, 0.7553] | 0 | 1 | 15 | 1/8 |
| `form` | `average` | 24 (16) | 0.1000 | 0.5833 [0.3883, 0.7553] | 0 | 0 | 14 | 2/8 |
| `form` | `weighted` | 24 (16) | 0.1000 | 0.5833 [0.3883, 0.7553] | 0 | 0 | 14 | 2/8 |
| `form` | `learned` | 24 (16) | 0.1125 | 0.5417 [0.3507, 0.7211] | 0 | 0 | 15 | 2/8 |
| `call+email` | `average` | 24 (16) | 0.2000 | 0.7083 [0.5083, 0.8509] | 0 | 3 | 6 | 3/8 |
| `call+email` | `weighted` | 24 (16) | 0.2000 | 0.7083 [0.5083, 0.8509] | 0 | 3 | 6 | 3/8 |
| `call+email` | `learned` | 24 (16) | 0.1125 | 0.7083 [0.5083, 0.8509] | 0 | 1 | 10 | 2/8 |
| `call+form` | `average` | 24 (16) | 0.1625 | 0.7083 [0.5083, 0.8509] | 0 | 2 | 9 | 2/8 |
| `call+form` | `weighted` | 24 (16) | 0.0750 | 0.6667 [0.4671, 0.8203] | 0 | 0 | 12 | 2/8 |
| `call+form` | `learned` | 24 (16) | 0.1500 | 0.7500 [0.5510, 0.8800] | 0 | 2 | 8 | 2/8 |
| `email+form` | `average` | 24 (16) | 0.1125 | 0.6667 [0.4671, 0.8203] | 0 | 1 | 9 | 3/8 |
| `email+form` | `weighted` | 24 (16) | 0.0875 | 0.6250 [0.4271, 0.7884] | 0 | 0 | 13 | 2/8 |
| `email+form` | `learned` | 24 (16) | 0.0625 | 0.7083 [0.5083, 0.8509] | 0 | 0 | 11 | 2/8 |
| `call+email+form` | `average` | 24 (16) | 0.0375 | 0.8333 [0.6415, 0.9332] | 0 | 0 | 10 | 1/8 |
| `call+email+form` | `weighted` | 24 (16) | 0.0625 | 0.7500 [0.5510, 0.8800] | 0 | 0 | 12 | 1/8 |
| `call+email+form` | `learned` | 24 (16) | 0.1000 | 0.8333 [0.6415, 0.9332] | 0 | 1 | 11 | 0/8 |

### Verdicts

The verdicts (provisional): the paired difference in normalized loss to `average` over the stop-or-continue cases' patterns, a percentile bootstrap over cases, beside each method's action accuracy and the UNCERTAIN cases it forced, which the loss does not see:

| Method | Test loss, every pattern | Minus `average`'s [95%] | Cases compared | Action accuracy, every pattern [95%] | UNCERTAIN forced | Verdict |
|---|---|---|---|---|---|---|
| `average` | 0.1411 |  |  | 0.6726 [0.5417, 0.7976] | 16/56 |  |
| `weighted` | 0.1286 | -0.0125 [-0.0393, 0.0107] | 16 | 0.6488 [0.5179, 0.7738] | 15/56 | **inconclusive** (provisional) |
| `learned` | 0.1286 | -0.0125 [-0.0696, 0.0268] | 16 | 0.6726 [0.5417, 0.7917] | 11/56 | **inconclusive** (provisional) |

- `weighted`: **inconclusive** (provisional). Test loss 0.1286 against `average`'s 0.1411, a
  difference of -0.0125 [-0.0393, 0.0107] over the 16 stop-or-continue test cases; action
  accuracy 0.6488 [0.5179, 0.7738] against `average`'s 0.6726 [0.5417, 0.7976]; 15/56
  UNCERTAIN rows forced to a decision against `average`'s 16/56.
- `learned`: **inconclusive** (provisional). Test loss 0.1286 against `average`'s 0.1411, a
  difference of -0.0125 [-0.0696, 0.0268] over the 16 stop-or-continue test cases; action
  accuracy 0.6726 [0.5417, 0.7917] against `average`'s 0.6726 [0.5417, 0.7976]; 11/56
  UNCERTAIN rows forced to a decision against `average`'s 16/56.

Both verdicts are **inconclusive** (provisional); H3 has no pooled verdict. They are
reported apart, neither pooled with H1 or H2, and no correction was made for their
multiplicity: a correction only widens an interval that already holds zero.

### Readings of the results

- **No false stops.** No chosen method stopped an INTERESTED case under any pattern, on test
  or in the selection's val figures, so the 5 to 1 cost never acted on these figures: every
  loss here is false continues at 1 and reviews at 0.2.
- **A higher cost ratio changes nothing here.** No point of `weighted`'s grid has a false
  stop on val, so its val losses, and its choice, are the same at every ratio. The only fits
  of `learned` with one, C = 10 and C = 100, already lose to C = 1 at 1 to 1, and their val
  losses only grow with the ratio, so C = 1 is kept at every ratio of 1 or more. Computed
  again at 1, 2, 5, 10 and 100 to 1, val chooses the same weights and the same C at each.
- **The same counts, by different routes.** `weighted` and `learned` each end with 7 false
  continues against `average`'s 10 and 37 reviews of stop-or-continue rows against 29, so
  their losses are equal; they get there differently. `weighted` only turns `average`'s
  continues into reviews: 8 stop-or-continue rows, 3 of them false continues and 5 right
  continues of INTERESTED cases, which makes 3 cases better and 3 worse. `learned` moves 12
  stop-or-continue rows both ways, 10 of them to a review and 2 from one, among them 1 new
  false continue, which makes 2 cases better and 6 worse. Its gain rests on one case:
  `wtsm-030` alone is -2.6 in cost over its patterns and the other 15 cases sum to +1.2, so
  without it `learned`'s loss would be above `average`'s.
- **Accuracy does not follow the loss.** A review of a DISENGAGED case is no more right than
  a continue, so `weighted` lowers the loss while its action accuracy falls (0.6488 against
  0.6726), and `learned`'s stays at `average`'s (0.6726).
- **Per pattern** (descriptive: each pattern holds 16 stop-or-continue cases, so one false
  continue moves its loss by 0.0625; no ranking of the methods follows from one pattern),
  `weighted` equals `average` on every single-channel pattern and on `call+email`, where its
  two weights are equal, is lower on `call+form` (0.0750 against 0.1625) and `email+form`
  (0.0875 against 0.1125), and is higher on `call+email+form` (0.0625 against 0.0375).
  `learned` is lower than `average` on `email` and on every two-channel pattern, and higher
  on `call`, `form` and `call+email+form`, where its action accuracy equals `average`'s
  (0.8333).
- **The choices disagree on which channel to trust.** `weighted` gives the form the largest
  weight (2); `learned` gives the call the largest score coefficient (2.832585), then the
  form (1.552280) and the email (0.524919).
- **A channel effect is beyond the per-pattern losses.** With the UNCERTAIN cases left out
  and 16 stop-or-continue cases a pattern, they cannot detect one, and a lower loss can come
  from more reviews: under `average` the `form` pattern has the lowest loss of the single
  channels (0.1000) and the most reviews (14 against 11 for `call` and 10 for `email`). Post
  hoc and uncorrected (outside the protocol, no verdict), the texts' own labels suggest the
  model, trained on calls, reads emails and forms less well than calls, refusals most of
  all. Over the 60 cases' texts no guard decided, the band of the calibrated score gives the
  text's label on 51/53 calls, 47/57 emails and 46/53 forms (email against call: a two-sided
  Fisher exact p of 0.03), and stops 10/10 of the calls' refusals (DISENGAGED texts), 8/11
  of the emails' and 5/9 of the forms'; on test alone it gives the label on 20/22, 18/23 and
  18/21.
- **Val did not predict test for `learned`.** Its val loss (0.1571) was above `average`'s
  (0.1457) and its test loss (0.1286) below `average`'s (0.1411). With 16 val cases, 10 of
  them stop-or-continue, a selection's loss carries noise of the size of the differences it
  chooses between.

### What the numbers can and cannot say

- **They can say** that on `wts-multichannel` v0 (provisional), with `h1-calls-setfit`
  `minilm-i20-s2`'s calibrated scores and at 5 to 1 with a review cost of 0.2, neither
  weights chosen on val nor a learned fusion fitted on train gave a loss difference to
  `average` that its interval separates from zero. Both point estimates are below zero by
  the same 0.0125.
- **They cannot say** that fusion does not help. The intervals span 0.0500 (`weighted`) and
  0.0964 (`learned`), 4.0 and 7.7 times the difference observed: 16 stop-or-continue test
  cases cannot resolve a difference this size.
- **They cannot speak to fusion in general.** They come from one model, trained on calls
  only, scoring emails and forms it never saw, and from model-written cases kept where both
  model labellers agreed with every label, which are clear-cut more than hard.
- **They cannot speak to other review costs.** A different review cost would reweigh the
  trade between false continues and reviews; the cost ratio changes nothing here, as the
  readings show.
- **The rest is descriptive.** The per-pattern rows and the post hoc text figures carry no
  verdict of their own, and the UNCERTAIN cases take no part in the loss; their rows are
  reported beside it. The figures stay provisional until two people annotate the version
  that replaces it (open question 1).

## Corrections after the runs

Statements of this folder made more precise after the runs; the model, the methods, the
settings, the analysis and the verdict rule are unchanged, and so is every recorded figure:
- `compare.py`'s table of the selection's choices said "N tied with it" for `weighted`, a
  count that includes the choice itself (the block's `tied`). It now says "N at that loss,
  the choice included".
- `compare.py`'s table of `learned`'s fits printed the numbers with `:g` (six significant
  digits), which showed 8 of its 35 numbers up to 5e-6 away from the stored ones. It now
  prints them at the six decimal places they are stored at, as "Reported figures" says.
- `compare.py` gained `parts()` and the four `_*_part` functions it joins, so that the
  README's result sections and the report hold the same rendered parts. They change the
  rendering only: the `compare.py` of the protocol's commit and the new one give
  byte-identical `results/comparisons.json`.
