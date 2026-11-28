# H1: does a model trained on labelled calls beat the baseline and zero-shot? (protocol)

Committed before any run of this folder (EC4): this protocol and every config of the
selection grid are at a commit before the first train run, and the selection below is
at a commit before the first final run. Every number reported for H1 is a run of a
config here, with its export under `results/` (EC1a, ADR-0028).

## Hypothesis

H1: a small encoder fine-tuned with the SetFit method on labelled calls classifies the
customer's intent (INTERESTED, UNCERTAIN, DISENGAGED) better than the Phase 1 baseline
and than zero-shot NLI, on the same items.

## Data

Each dataset is its own analysis: a model is trained, selected and tested inside one
version, and each method reads its test split once, by a final run; a later read is a
reproduction, checked row by row against that final run, and the report counts every
read.

| Dataset | Version | Train / val / test | Status |
|---|---|---|---|
| `wts-synthetic` (the frozen benchmark, `datasets/synthetic`) | 1 | 22 / 17 / 23 | hand-written, gold labels |
| `wts-calls` (`experiments/datasets/wts-calls/v0`) | 0 | 96 / 48 / 96 | **provisional**: model-written, kept where two blind model labellers agreed; every number from it says so |

Training leaves out the train items a guard decides (an opt-out, a bare reply), which
never reach a model in the worker: 6 of the frozen benchmark's 22 (so 16 train), 24 of
`wts-calls`' 96 (so 72). Val and test are scored whole, guards first, as the worker
scores. (The first commit of this protocol said 4 for the frozen benchmark; the train
runs record 6. Nothing else in the protocol changed.)

The frozen benchmark's test split had its first look for `baseline` and `zeroshot`
`direct` in Phase 1 (`experiments/benchmark/phase1-parity.toml`, final runs of the same
configurations). Their test runs here are therefore reproductions of those final runs,
checked row by row; nothing was tuned on them, and H1 cites the final run and its
reproduction together.

The model trained on `wts-calls` (the selected SetFit configuration) is also scored
once on the frozen benchmark's val and then test split, as a final run of its own (a
transfer check, not a third analysis: its figures are reported, with no comparison and
no verdict).

## Models

Fixed before any look at a number:
- `baseline` (the Phase 1 TF-IDF baseline, unchanged);
- `zeroshot` with the `direct` prompt style (fixed a priori: no style is chosen on
  either dataset);
- `tfidf` trained on the dataset's train split (separates "more data" from "a better
  model"): one configuration, the rung's defaults (unigrams, sublinear TF, `min_df` 1,
  C 4.0, `max_iter` 1000, seed 0), no search;
- `setfit`: the SetFit method (ADR-0031) on a pinned base model, its configuration
  chosen on val from this grid, and only this grid:

| Setting | Values |
|---|---|
| Base model | `sentence-transformers/all-MiniLM-L6-v2` @ 1110a243 (`minilm`); `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` @ e8f8c211 (`multilingual`) |
| Pairs per item (`num_iterations`) | 5, 20 |
| Seed | 0, 1, 2 |
| Fixed | one epoch over the pairs, batch 16, body learning rate 2e-5 (AdamW, weight decay 0.01, linear warmup over the first 10% of steps), cosine-similarity loss; the base model's token budget (256, 128); logistic-regression head (scikit-learn defaults, `max_iter` 1000); the multilingual bundle stored int8 only when its val labels equal the fp32 graph's (ADR-0031) |

Selection: the highest val macro F1; ties go to the higher val accuracy, then the
smaller base model, then fewer pairs, then the lower seed. The figures compared are
those the unregistered train runs record (three decimals). A configuration the probe
predicts over 30 minutes is not run, and is listed as not run. The `finetune` rung is
not run: neither train split reaches its 200 items.

Only the selected SetFit configuration and the `tfidf` model are trained again with
`--register` (the project's candidates; a seed repeats on this machine weight for
weight) and scored by the bundle the worker would load.

## Metrics

On test, for every model and dataset:
- **Primary:** macro F1; accuracy on the `polite_deflection` items.
- **Also:** accuracy, the 3 x 3 confusion matrix, the false-stop rate (an INTERESTED
  call decided stop), the review rate, and accuracy on the items no guard decides (the
  opt-out and bare-reply rules decide theirs whatever the model).
- Each with its 95% interval (Wilson for proportions, the bootstrap for macro F1),
  under the policy band the benchmark uses (threshold 0.5, review band 0.4 to 0.6). The
  intervals a run records are cited as recorded (macro F1: a percentile bootstrap of
  2,000 resamples, seed 0); the two figures a run does not record (polite deflection,
  unguarded items) are computed from its rows by `compare.py`, Wilson.

## Comparison

On the same test items, the selected `setfit` model against `baseline`, and against
`zeroshot` `direct`:
- the difference in macro F1 with a paired bootstrap 95% interval (10,000 resamples of
  the test items, seed 0, `scoring/stats.py`'s percentile bootstrap);
- an exact McNemar test on the items one model gets right and the other wrong
  (reported; the verdict rests on the interval).

`compare.py` computes both from the final runs' committed exports (their per-item rows)
and writes `results/comparisons.json`.

## Verdict (per dataset, per comparison)

- `supported`: the difference in macro F1 favours `setfit` and its interval excludes
  zero;
- `not supported`: it favours the other model and its interval excludes zero;
- `inconclusive` otherwise.

H1 is reported dataset by dataset; a provisional dataset's verdict says provisional.
Null and negative results are reported as such (EC4).

## Calibration

One calibration per model version (ADR-0031), isotonic (the label as a number:
INTERESTED 1, UNCERTAIN 0.5, DISENGAGED 0, the scale a three-label score already uses),
5 folds and 10 bins, seed 0, on data the model did not train on and never test:
- `baseline` and `zeroshot` `direct` on the frozen benchmark's train split (they never
  trained on a dataset);
- each registered H1 model (`tfidf`, the selected `setfit`) on its own dataset's val
  split, cross-fitted.

Reported: the Brier score and the expected calibration error, before (the raw score)
and after (out of fold), over the stop-or-continue items the model judged, each with
its bootstrap interval, as the `calibrate` run records them. Platt is not used: it
leaves out the UNCERTAIN items, about half of these splits.

## Expectation (written before the runs)

On the frozen benchmark's 23 test items one item moves accuracy by 4.3 points, and a
95% interval around 0.7 reaches about 18 points either side: the frozen benchmark alone
will most likely end `inconclusive`, and the report will say so. `wts-calls` has 96 test
items, so its intervals are about half as wide, but its calls were written to be
decidable, so its numbers may run high for every model.

## Running

From the repository root; every run needs a committed, clean tree (no `--allow-dirty`).
`tfidf` and SetFit configs are `kind = "train"` (`just train`, which runs `uv run
--group train manage.py train`); the others are `eval` and `calibrate` configs
(`manage.py run_experiment`, from `apps/api`).

```bash
df -h /                                   # stop under 5 GiB free
# 1. Selection on val: train and val only, no test item read. The multilingual base
#    model downloads once (about 470 MB) with --download.
just train experiments/h1/train-synthetic-tfidf.toml --probe
just train experiments/h1/train-synthetic-setfit-minilm-i5-s0.toml --probe
just train experiments/h1/train-synthetic-setfit-multilingual-i5-s0.toml --probe --download
#    ... and the other 21 SetFit configs and train-calls-tfidf.toml, each with --probe.
# 2. Register the selected SetFit configuration and the tfidf model of each dataset.
just train experiments/h1/train-<dataset>-setfit-<selected>.toml --register
just train experiments/h1/train-<dataset>-tfidf.toml --register
# 3. Finals, each config's val run first (one command runs both).
cd apps/api
uv run manage.py run_experiment experiments/h1/builtins-synthetic.toml --final
uv run manage.py run_experiment experiments/h1/builtins-calls.toml --final
uv run manage.py run_experiment experiments/h1/trained-synthetic.toml --final
uv run manage.py run_experiment experiments/h1/trained-calls.toml --final
uv run manage.py run_experiment experiments/h1/transfer-calls-on-synthetic.toml --final
# 4. Calibrations (never test).
uv run manage.py run_experiment experiments/h1/calibrate-builtins.toml
uv run manage.py run_experiment experiments/h1/calibrate-synthetic.toml
uv run manage.py run_experiment experiments/h1/calibrate-calls.toml
# 5. Comparisons, from the committed exports.
cd ../.. && uv run --project apps/api python experiments/h1/compare.py
```

The configs of steps 2 to 4 that name a trained model (`trained-*.toml`,
`transfer-calls-on-synthetic.toml`, `calibrate-*.toml`) are written after the selection
and committed before they run.

| Config | What |
|---|---|
| `builtins-<dataset>.toml` | `baseline` and `zeroshot` `direct`, val then test |
| `train-<dataset>-tfidf.toml` | the `tfidf` model |
| `train-<dataset>-setfit-<base>-i<pairs>-s<seed>.toml` | the 12 points of the grid per dataset |

## Reproducing

- **The runs, in this order.** A fresh database takes the runs back from the exports, but a
  trained model's calibration is linked to the model only if the model is registered when its
  calibrate run is imported (otherwise it links to no model and the scores that follow are
  raw, so every later key differs and `just reproduce` refuses). So, from `apps/api`:
  1. import the train runs that registered a model (their exports record the bundle's
     checksum), which also brings their dataset versions;
  2. register each model from its kept bundle (`var/artifacts/<sha256>.zip`, gitignored; or
     train the seeded configuration again with `just train <config> --register`, which
     repeats the weights on this machine, across machines a float's last bits may differ);
  3. import every other run, oldest first, with `experiments` as a whole, not
     `experiments/h1` alone: the frozen benchmark's two reproductions follow Phase 1's runs
     (`experiments/benchmark/results/`). Runs already here are left alone.

  ```bash
  uv run manage.py import_runs \
      experiments/h1/results/01a20130-919a-7641-bcef-f55f63567cf8.json \
      experiments/h1/results/01a20130-9a07-7548-95eb-af721924a300.json \
      experiments/h1/results/01a20133-e4d7-77d6-a7e4-07c6b8c22fb5.json \
      experiments/h1/results/01a20134-b848-72fe-8413-e2cf6419cb88.json
  uv run manage.py model_import ../../var/artifacts/<sha256>.zip --project \
      --name <name> --version <version> --run <its train run>      # four times, below
  uv run manage.py import_runs experiments
  ```

  | Model | Version | Its train run (`--run`) | Bundle `<sha256>` |
  |---|---|---|---|
  | `h1-synthetic-tfidf` | `v1` | `01a20130-919a-7641-bcef-f55f63567cf8` | `092fbef821e668ab2dce45f446b3e50f4eba775d91073855debd2385cef446bd` |
  | `h1-calls-tfidf` | `v1` | `01a20130-9a07-7548-95eb-af721924a300` | `ae0b832a3bf0910d137139b5f97b6ee80944f2d340e3ae2454b759f3e6a205e9` |
  | `h1-calls-setfit` | `minilm-i20-s2` | `01a20133-e4d7-77d6-a7e4-07c6b8c22fb5` | `0355fcd6864e6ce248e95086fccfdf8c1a3d29e36dab0b1ca1a47efcfd792db9` |
  | `h1-synthetic-setfit` | `multilingual-i20-s1` | `01a20134-b848-72fe-8413-e2cf6419cb88` | `c2037d7aca5b6519fd1d204c4dd7cd1e86ba0118fcca291eb2266e509ec9e1cf` |

- **The trained models' rows** reproduce from those registered bundles: the eval configs with
  `--final` record reproductions, and so does `just reproduce`, which checks every config's
  keys in this build against its committed final run's before it scores anything.
- **The code.** Each run records the scoring and domain trees of its commit
  (`code_fingerprint`). A later commit that changes those trees without changing a
  scorer (137161e changed training's refusals) gives a reproduction another
  fingerprint and the same rows.

## Corrections after the runs

Statements of this file corrected after the runs; the grid, the selection rule, the
metrics, the comparisons and the verdict rule are unchanged:
- "Data": training leaves out 6 of the frozen benchmark's train items, not 4 (corrected
  with the selection).
- "Data": a test split is read once per method, by its final run, and again by any
  reproduction; the first version said "read once".
- "Selection": no H1 test number existed when it was written; the first version said
  "no test number", though the built-ins' Phase 1 test numbers did.

## Selection

Written after the 24 selection runs of the grid (and the two `tfidf` train runs), from
their recorded val figures, before any final run and before any model was registered:
no H1 test number existed (the built-ins' Phase 1 test numbers on the frozen benchmark
did, as "Data" says; the selection reads SetFit's val figures only). Every configuration
of the grid ran: the probe predicted each one under its 30 minutes (the longest,
`wts-calls` multilingual with 20 pairs, about 6 minutes of training).

- `wts-synthetic` v1: **multilingual-i20-s1** (the highest val macro F1, no tie);
  registered as `h1-synthetic-setfit` `multilingual-i20-s1`.
- `wts-calls` v0 (provisional): **minilm-i20-s2** (the highest val macro F1, no tie);
  registered as `h1-calls-setfit` `minilm-i20-s2`.

Val has 17 items on the frozen benchmark (one item moves accuracy by 5.9 points) and 48
on `wts-calls`. The seeds of one point differ by up to 0.163 in val macro F1 on the
frozen benchmark (multilingual, 20 pairs: 0.658 to 0.821) and 0.120 on `wts-calls`
(multilingual, 5 pairs: 0.676 to 0.796), so the selection carries that much noise.

| Dataset | Point | Val macro F1 | Val accuracy | Train run |
|---|---|---|---|---|
| `wts-synthetic` | minilm-i5-s0 | 0.490 | 0.471 | `01a20106-5069-7770-b164-f8cc52421007` |
| `wts-synthetic` | minilm-i5-s1 | 0.437 | 0.412 | `01a20106-69db-7652-96f9-cfa24ad0a412` |
| `wts-synthetic` | minilm-i5-s2 | 0.490 | 0.471 | `01a20106-832b-7323-9973-642b1a72e7ae` |
| `wts-synthetic` | minilm-i20-s0 | 0.672 | 0.706 | `01a20106-b1b6-7171-b99a-1036bec863a3` |
| `wts-synthetic` | minilm-i20-s1 | 0.626 | 0.647 | `01a20106-e544-74f7-ab62-629b4eef2a4b` |
| `wts-synthetic` | minilm-i20-s2 | 0.672 | 0.706 | `01a20107-1be3-70c6-8941-9124a2ff7fc8` |
| `wts-synthetic` | multilingual-i5-s0 | 0.719 | 0.706 | `01a20108-3521-7590-b5e1-31006026f045` |
| `wts-synthetic` | multilingual-i5-s1 | 0.719 | 0.706 | `01a20108-9ba4-75e7-8d33-3637a3bb8e07` |
| `wts-synthetic` | multilingual-i5-s2 | 0.658 | 0.647 | `01a20108-f089-7799-a5ca-f6c41d14cea1` |
| `wts-synthetic` | multilingual-i20-s0 | 0.658 | 0.647 | `01a20109-7aac-7270-8fcc-dd33fc99e644` |
| `wts-synthetic` | **multilingual-i20-s1** | 0.821 | 0.824 | `01a2010a-06df-712c-b995-fe17c0fc3001` |
| `wts-synthetic` | multilingual-i20-s2 | 0.708 | 0.706 | `01a2010a-8b79-7700-b729-10b010998435` |
| `wts-calls` | minilm-i5-s0 | 0.561 | 0.667 | `01a2010b-d7b7-75cc-8b79-641ce0facd6a` |
| `wts-calls` | minilm-i5-s1 | 0.561 | 0.667 | `01a2010d-02de-7583-9c77-201b8384a07f` |
| `wts-calls` | minilm-i5-s2 | 0.617 | 0.688 | `01a2010e-2aa5-74eb-9fe1-d5cc29548698` |
| `wts-calls` | minilm-i20-s0 | 0.914 | 0.917 | `01a20111-901c-76cf-8c27-8058c16b6edc` |
| `wts-calls` | minilm-i20-s1 | 0.914 | 0.917 | `01a20114-d9cd-75ac-ae84-d52bed647c5a` |
| `wts-calls` | **minilm-i20-s2** | 0.981 | 0.979 | `01a20118-2ddc-70c9-b0df-98933c30b1f5` |
| `wts-calls` | multilingual-i5-s0 | 0.676 | 0.708 | `01a2011a-0152-7051-bce6-9ef73c34b411` |
| `wts-calls` | multilingual-i5-s1 | 0.796 | 0.812 | `01a2011b-cb18-70ca-ae00-2aaa4831b15c` |
| `wts-calls` | multilingual-i5-s2 | 0.755 | 0.771 | `01a2011d-9f90-70d9-b5a8-1b6c61ce1b73` |
| `wts-calls` | multilingual-i20-s0 | 0.930 | 0.938 | `01a20123-0a9e-7338-a3c7-263bfc7ad78e` |
| `wts-calls` | multilingual-i20-s1 | 0.916 | 0.917 | `01a20128-db78-771a-9c90-1ce18067dd20` |
| `wts-calls` | multilingual-i20-s2 | 0.893 | 0.896 | `01a2012f-0a99-74e2-8621-6feb1eb2897a` |
