# H2: does a threshold chosen for expected loss beat one chosen for accuracy? (protocol)

Committed before any run of this folder (EC4): this protocol and every config are at a
commit before the first `threshold` run, so the settings, the models, the analysis and the
verdict rule are fixed before any H2 number exists. Every number reported for H2 is a run
of a config here, with its export under `results/` (EC1b, ADR-0028, ADR-0033).

## Hypothesis

H2: when a false stop (an interested customer the campaign stops contacting) costs more
than a false continue, a two-way threshold chosen on val to minimize the expected loss
under those costs has a lower expected loss on test than a threshold chosen on val for
accuracy, under the same costs, on the same items.

## Data

Each dataset is its own analysis: thresholds are chosen on its val split and scored on its
test split, and each configuration reads its test split once, by a final run.

| Dataset | Version | Val / test | Val: gold INTERESTED / DISENGAGED / UNCERTAIN | Status |
|---|---|---|---|---|
| `wts-synthetic` (the frozen benchmark, `datasets/synthetic`) | 1 | 17 / 23 | 3 / 5 / 9 | hand-written, gold labels |
| `wts-calls` (`experiments/datasets/wts-calls/v0`) | 0 | 48 / 96 | 10 / 14 / 24 | **provisional**: model-written, kept where two blind model labellers agreed; every number from it says so |

On val the opt-out guard decides 2 of the frozen benchmark's 5 gold-DISENGAGED items and 6
of `wts-calls`' 14 (and the bare-reply guard 2 and 6 gold-UNCERTAIN items), so the scores
that can move a threshold are those of 6 items on the frozen benchmark (3 INTERESTED, 3
DISENGAGED) and 18 on `wts-calls` (10 INTERESTED, 8 DISENGAGED). These counts are read from
the val rows of the H1 runs below; no test row was read to write this protocol.

H2 scores nothing on val: a selection reads the rows of the model's recorded H1 `eval` val
run (ADR-0033), and the test entry scores test through the worker's pipeline, as an `eval`
test entry does. H1's final runs already scored these test items with the same models at
the benchmark's band (threshold 0.5, review band 0.4 to 0.6); nothing in this protocol is
chosen from them, every setting below being the plan's (`11-phase-4-plan.md`, 4.5) or
ADR-0033's, and each H2 test entry is a first look of its own method (its thresholds are
part of its key), counted with the others.

## Models

Every model with a calibration from slice 4.3, scored by its calibrated scores (each
model's one calibration for its default prompt style, isotonic, ADR-0031):

| Dataset | Model | Its H1 val run (`source_run`) | Calibration fitted on (H1 run) |
|---|---|---|---|
| `wts-synthetic` | `baseline` | `01a20135-c134-75fe-99a9-524e84544860` | `wts-synthetic` v1 train (`01a20136-c45b-77c6-b77f-2a5c7dee17c6`) |
| `wts-synthetic` | `zeroshot` `direct` | `01a20135-c7cc-70be-9ca7-b40e35c1c94e` | `wts-synthetic` v1 train (`01a20136-cc45-7459-b02f-bd571d1e965b`) |
| `wts-synthetic` | `h1-synthetic-tfidf` v1 | `01a20136-24fe-776b-8f52-00178e8ec1e5` | `wts-synthetic` v1 val (`01a20136-d5ef-73b4-b097-2a85d566768f`) |
| `wts-synthetic` | `h1-synthetic-setfit` multilingual-i20-s1 | `01a20136-30b7-7303-9b2f-c31d0acb457e` | `wts-synthetic` v1 val (`01a20136-de11-77a4-a3e7-051a43c20a9a`) |
| `wts-calls` (provisional) | `baseline` | `01a20135-e4ab-72f8-97a6-319c7522fd7f` | `wts-synthetic` v1 train (`01a20136-c45b-77c6-b77f-2a5c7dee17c6`) |
| `wts-calls` (provisional) | `zeroshot` `direct` | `01a20135-f4b9-71b0-9a85-7b4e0c04bc4f` | `wts-synthetic` v1 train (`01a20136-cc45-7459-b02f-bd571d1e965b`) |
| `wts-calls` (provisional) | `h1-calls-tfidf` v1 | `01a20136-4955-72d0-893e-d48f10928a30` | `wts-calls` v0 val, provisional (`01a20136-e818-72dc-ac3e-1e315c4560b0`) |
| `wts-calls` (provisional) | `h1-calls-setfit` minilm-i20-s2 | `01a20136-4bde-7272-b7b8-2d7a2bd25ad5` | `wts-calls` v0 val, provisional (`01a20136-eaec-73e2-9d00-8095011b1e78`) |

The built-ins' calibrations are the project's for the model and style, wherever it scores:
on `wts-calls` they were fitted on another dataset's train split. The trained models'
calibrations were fitted on the val split H2 chooses on (H1's protocol: data the model did
not train on, never test), so their val losses are in-sample for the calibration and read
optimistic; their test figures are not affected. `h1-calls-setfit`'s transfer run on the
frozen benchmark is not a source: each trained model is analysed on its own dataset.

## Primary analysis

As the plan states it: a two-way policy with no review band (`review_low = threshold =
review_high`), judged on the items whose gold label is INTERESTED or DISENGAGED.
- Per dataset and model, a threshold is chosen on val twice, once for expected loss and
  once for accuracy, at `C_FS : C_FC` of 1, 2, 5 and 10 to 1 (`C_FC` = 1). The costs are
  assumptions (open question 9's defaults) and are reported as assumptions.
- Both thresholds are frozen and scored on test, by the selection's calibration.
- An item a guard decides keeps the guard's decision under every threshold; such items
  are counted apart (and add the same to both policies' loss).
- The loss is `(C_FS * N_FS + C_FC * N_FC) / n` over the stop-or-continue items (no review
  cost in the two-way policy); a false stop is a gold INTERESTED item decided stop and a
  false continue a gold DISENGAGED item decided continue.
- The comparison is, per dataset, model and cost ratio, the loss-chosen threshold against
  the accuracy-chosen one on the same test items: the paired per-item difference in loss
  (loss-chosen minus accuracy-chosen) with a percentile bootstrap interval.

Fixed here, before the runs: at 1 to 1, with no review band, the loss over the
stop-or-continue items is one minus their accuracy less the same constant for every
candidate (a guard's reviews), and both searches break ties by the same rule, so the two
objectives choose the same threshold and the difference is 0 by construction (the property
`tests/unit/test_cost_rules.py::test_at_equal_costs_the_loss_choice_is_the_accuracy_choice`
holds). The 1 to 1 rows are reported, and their verdict is
`inconclusive`; they check the rules and are not evidence for or against H2.

## Reported figures

Per dataset, model and cost ratio, on test (each with its 95% interval):
- the two thresholds (and, from the selection, the val loss each reached and how many
  candidates tied with it);
- the normalized loss of each, with a percentile bootstrap interval (2,000 resamples of
  the stop-or-continue items, seed 0, `scoring.stats.bootstrap_draws`);
- false stops and false continues, as counts and as rates (false stops over the gold
  INTERESTED items, false continues over the gold DISENGAGED ones), Wilson intervals;
- the items a guard decided, counted apart;
- the gold-UNCERTAIN items each policy forced to a decision (out of the gold-UNCERTAIN
  items; reported apart, ADR-0033);
- the paired difference in loss with its bootstrap interval (the same draws as the
  losses), and the verdict.

The figures are those the runs record (`metrics.threshold`, rounded to four places; the
report shows three). `compare.py` reads them from the committed exports, computes every
block again from the exported rows with `scoring.thresholds` and refuses a difference, and
renders the report's tables.

## Extension

The three-way policy: per cost ratio and per review cost `C_R` of 0.1, 0.2 and 0.5, the band
`(review_low, review_high)` chosen on val by each objective, frozen and scored on test, its
loss `(C_FS * N_FS + C_FC * N_FC + C_R * N_review) / n` reported with the review rate
beside it, and the same paired comparison (loss-chosen band against accuracy-chosen band,
same costs) with the same verdict rule. Without a review cost, sending everything to review
costs nothing; the review costs are what make a band's review rate a price. The extension's
verdicts are reported apart from H2's, which are the primary analysis's.

## The analytic row

With calibrated scores, the analytic threshold `C_FC / (C_FS + C_FC)` (0.5, 1/3, 1/6 and 1/11
at the four ratios), applied to the test scores and compared with the accuracy-chosen
threshold as above. It is a comparison only: never an engine feature, never a policy's
source, and its comparison is not one of H2's verdicts.

## Verdict (per dataset, model and cost ratio)

As the plan states it:
- `supported` when the cost-chosen threshold's test loss is lower and the paired interval
  excludes zero;
- `not supported` when it is higher and the interval excludes zero;
- `inconclusive` otherwise.

Read from the difference as the run stores it (rounded to four places): a bound stored as
0.0 does not exclude zero (ADR-0033). H2 is reported comparison by comparison, dataset by
dataset; no verdict pools models or cost ratios, and no correction is made for the number
of comparisons (12 per dataset beside the four 1 to 1 rows), which the report states. A
provisional dataset's verdicts say provisional. Null and negative results are reported as
such (EC4).

## ADR-0033's readings

Quoted from `docs/adr/0033-cost-sensitive-thresholds.md` ("For the H2 protocol to quote"),
fixed there before any data was seen, and followed here:

> - The candidate set excludes the scores of guard-decided items and of gold-UNCERTAIN
>   items (the search runs on the stop-or-continue items, and a guard's score moves
>   nothing). This is a reading of "the midpoints between neighbouring distinct scores":
>   it can move a chosen threshold between neighbouring scores on test, not only change
>   which of two tied candidates val picks.
> - The `[thresholds]` settings (cost ratios, review costs, objectives) are part of the
>   configuration's key, so the protocol pins them before the first final run: changing
>   them later is a new configuration with a first look of its own.
> - The three-way extension is judged on the stop-or-continue items, like the primary
>   analysis; reviews and decisions of gold-UNCERTAIN items are reported apart
>   (`uncertain`: how many each policy forced to a decision, and how many it reviewed).
> - A model with no calibration for the style is scored on its raw scores, and the block
>   records which (`score_kind` `raw`, no analytic row).
> - The costs are assumptions (question 9) and are reported as such.

Every model here has a calibration, so every block is `calibrated` and has its analytic
row. An isotonic calibration is a step function: items on one step share a calibrated
score and no threshold separates them, so the candidates are 0, 1 and the midpoints
between the neighbouring steps the judged items reach.

## Settings (pinned)

Every config states them, so none rests on a default:

| Setting | Value |
|---|---|
| `[thresholds]` `cost_ratios` | 1, 2, 5, 10 (`C_FS : C_FC`, `C_FC` = 1) |
| `[thresholds]` `review_costs` | 0.1, 0.2, 0.5 |
| `[thresholds]` `objectives` | `expected_loss`, `accuracy` |
| `seed` | 0 (the bootstrap's) |
| `[policy]` | threshold 0.5, review band 0.4 to 0.6: the source runs' policy, which labelled their rows (a source must match it) |
| Ties | the candidate nearest 0.5, then the lower; a band: the least sum of distances to 0.5, then the lower `review_low`, then the lower `review_high` (ADR-0033) |
| Intervals | 95%: Wilson for rates, a percentile bootstrap of 2,000 resamples (seed 0) for losses and paired differences |

## Expectation (written before the runs)

The frozen val split has 8 items with a stop-or-continue label, and the opt-out guard
decides 2 of them. Six items (3 INTERESTED, 3 DISENGAGED) can move a threshold, so at most
seven thresholds differ, and most tie. The frozen benchmark will most likely end
inconclusive; `wts-calls` gives more items.

(The plan's words, `11-phase-4-plan.md` 4.5, as written before slice 4.5 began.)

## Running

From `apps/api`; every run needs a committed, clean tree (no `--allow-dirty`). A config
holds its val entry and its test entry, so one command runs the selection and then the
final run that follows it (the command refuses a test entry without `--final`); a
selection that fails leaves its test entry unrun, as no clean selection precedes it.

```bash
cd apps/api
uv run manage.py run_experiment experiments/h2/synthetic-baseline.toml --final
uv run manage.py run_experiment experiments/h2/synthetic-zeroshot-direct.toml --final
uv run manage.py run_experiment experiments/h2/synthetic-tfidf.toml --final
uv run manage.py run_experiment experiments/h2/synthetic-setfit.toml --final
uv run manage.py run_experiment experiments/h2/calls-baseline.toml --final
uv run manage.py run_experiment experiments/h2/calls-zeroshot-direct.toml --final
uv run manage.py run_experiment experiments/h2/calls-tfidf.toml --final
uv run manage.py run_experiment experiments/h2/calls-setfit.toml --final
cd ../.. && uv run --project apps/api python experiments/h2/compare.py   # after the runs
```

| Config | What |
|---|---|
| `<dataset>-<model>.toml` | `kind = "threshold"`: its val entry names the model's H1 val run (`source_run`), its test entry scores test with what the selection froze (`selected_by`) |

## Reproducing

- **The runs.** A fresh database takes every H2 run back with `manage.py import_runs
  experiments` (from `apps/api`), after the trained models are registered, in the order
  `experiments/h1/README.md` ("Reproducing") gives, and after the H1 runs they read (import
  oldest first: a selection whose source is not imported is refused). An import computes each block again
  from the exported rows (a selection's from its config's settings and recorded
  calibration, a test run's from its selection's block) and refuses a difference, and
  checks the source against the key the selection recorded (`source_config_key`), not
  against the importing build's code.
- **The trained models' test rows.** They reproduce from the bundles kept in the gitignored
  `var/artifacts/<sha256>.zip` (`experiments/h1/README.md`, "Reproducing"); the selections
  need no model files.
- **The report.** `experiments/h2/compare.py` computes the report's tables from the
  committed exports alone, and `tests/unit/test_thesis_numbers_h2.py` holds the report to
  them.

## Corrections after the runs

Statements of this file made more precise after the runs; the models, the settings, the
analysis, the comparisons and the verdict rule are unchanged:
- "Reported figures": the report shows thresholds and bands to four places, and every
  other figure as the four-place value its run stores, rounded to three places for
  display; the first version said three for every figure.
- "Reported figures": how many candidates tied with a choice counts the candidates tied
  with it on the objective that chose it (its val loss, or its val accuracy), the choice
  itself included (the block's `tied`).
- "Extension": the gold-UNCERTAIN items each band forced to a decision and reviewed are
  reported beside it, as ADR-0033's reading quoted above says; the first version listed
  them for the primary analysis only.
- "The analytic row": the report counts the model-judged test items whose calibrated score
  is exactly the analytic threshold; the engine continues a score at or over a threshold,
  so those rows turn on that convention.
