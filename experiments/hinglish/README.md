# Hinglish track: how do the models read code-mixed and Devanagari calls? (protocol)

Committed before any run of this folder (EC4): this protocol, every config of the selection grid,
the built-ins' configs and `compare.py` are at a commit before the first train run. The two
configs that name the selected models (`trained.toml`) and the selection itself are written
after the grid and committed before any registration or final run, as H1's were; nothing else
changes between that commit and the final runs except results. Every number of the track is a
run of a config here, with its export under `results/` (EC1a, ADR-0028).

**Exploratory.** No hypothesis of the thesis rests on this track, so it has no verdict and no
comparison test: it reports figures with their intervals. **Provisional.** Every number comes
from model-written, model-labelled calls (`wts-hinglish` v0 and `wts-calls-hinglish` v0), until
a Hindi speaker annotates the Hinglish calls (open question 21); the figures are pipeline checks,
not how well a model does on real callers. The v2 guards (ADR-0037) are not yet reviewed by a
Hindi speaker either.

## Question

How do SetFit on the multilingual base model and SetFit on the English one, the zero-shot model
and the baseline read code-mixed (romanized Hinglish) and Devanagari calls, and what do the v2
guards decide on the same calls that the v1 guards do not?

## Data

| Dataset | Version | Train / val / test | Used for |
|---|---|---|---|
| `wts-calls-hinglish` (`experiments/datasets/wts-calls-hinglish/v0`) | 0, **provisional** | 128 / 64 / 128 | the train split trains; the Hinglish items of the val split select; its test split is **never read** |
| `wts-hinglish` (`experiments/datasets/wts-hinglish/v0`) | 0, **provisional** | 32 / 16 / 32 | its val (16) and test (32) split score every model |

`wts-calls-hinglish` is `wts-calls` v0 (240 calls, English but for six `code_mixed` romanized
Hinglish ones) and `wts-hinglish` v0 (80 Hinglish and Hindi calls) one after the other, byte for
byte, each item keeping its source's split
(`experiments/datasets/wts-calls-hinglish/README.md`), so a `wts-hinglish` test call never
trains. A Hinglish call has the style `hinglish_roman` (the customer writes Hindi in Latin
script) or `hinglish_devanagari` (in Devanagari script); the `wts-calls` calls have none, except
their varied-style calls (`terse`, `verbose`, `code_mixed`, `indirect`). The Hinglish items are
the ones with a `hinglish_*` style:

| Split | `hinglish_roman` | `hinglish_devanagari` |
|---|---|---|
| train | 25 | 7 |
| val | 12 | 4 |
| test | 25 | 7 |

Training leaves out the train items a guard decides (an opt-out, a bare reply), as the worker
never sends them to a model: the v2 guards decide which (`guards = "v2"` in every train config),
and the train runs record how many. Val and test are scored whole, guards first, as the worker
scores them. The test split of `wts-hinglish` has its first look in the final runs below, and
every look is reported (`results/comparisons.json`, `looks`).

## Models

Fixed before any look at a number:
- `baseline` (the Phase 1 TF-IDF baseline, unchanged), with the v2 guards and, once, with the
  default v1 guards (what the v2 guards change);
- `zeroshot` with the `direct` prompt style (fixed a priori, as H1 fixed it), v2 guards;
- `setfit`: the SetFit method (ADR-0031) on a pinned base model, trained on
  `wts-calls-hinglish`'s train split, its configuration chosen on val from this grid, and only
  this grid (the settings are H1's):

| Setting | Values |
|---|---|
| Base model | `sentence-transformers/all-MiniLM-L6-v2` @ 1110a243 (`minilm`, English); `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` @ e8f8c211 (`multilingual`) |
| Pairs per item (`num_iterations`) | 5, 20 |
| Seed | 0, 1, 2 |
| Fixed | one epoch over the pairs, batch 16, body learning rate 2e-5 (AdamW, weight decay 0.01, linear warmup over the first 10% of steps), cosine-similarity loss; the base model's token budget (256, 128); logistic-regression head (scikit-learn defaults, `max_iter` 1000); the multilingual bundle stored int8 only when its val labels equal the fp32 graph's (ADR-0031) |

Twelve configs, `train-setfit-<base>-i<pairs>-s<seed>.toml`, all named `hinglish-setfit`, their
version the point (`minilm-i5-s0`). The `finetune` rung is not run (128 train items are under
its 200). The multilingual encoder has about 7,700 tokens with Devanagari in its vocabulary
(words and word pieces) and the English one about 70, all single letters: that is the contrast
the track measures.

## Selection

One winner per base model, by the Hinglish val items alone (the 16 val items with a
`hinglish_*` style, among the 64 the train run scores):
1. the highest macro F1 on them;
2. ties: the higher macro F1 on the whole val split (64 items);
3. then the higher accuracy on the Hinglish val items;
4. then fewer pairs, then the lower seed.

The figures are computed by `compare.py` from the unregistered train runs' exported rows
(three decimals; the macro F1 is `scoring.benchmark.macro_f1`: three labels, a label with no
true positive scores 0). The whole-val figures are reported beside them. The two winners are not
compared with each other for selection: the track compares what each base does, trained on the
same data. A configuration the probe predicts over 30 minutes (`--probe`, given to every run) is
not run, and is listed as not run. Sixteen items are few (one moves accuracy by 6.3 points, and
macro F1 more), so ties are likely and the selection carries that much noise; the rule above is
written for it.

Only the two winners are trained again with `--register` (the project's candidates; a seed
repeats on this machine weight for weight) and scored by the bundle the worker would load. Their
bundles are kept in `var/artifacts/`, which git ignores.

## Final runs

Each configuration reads the `wts-hinglish` test split once, as a final run following its own
val run (one command runs both):

| Config | Models | Guards |
|---|---|---|
| `trained.toml` | the two selected SetFit models (`hinglish-setfit`) | v2 |
| `builtins-v2.toml` | `baseline`, `zeroshot` `direct` | v2 |
| `baseline-v1.toml` | `baseline` | v1 (the default) |

## Metrics

On the test split (and on its val items, as their selection runs), for every model:
- accuracy and macro F1 overall (32 items) and in each style cell (`hinglish_roman`,
  `hinglish_devanagari`), each with its `n` and a 95% percentile-bootstrap interval (2,000
  resamples of the cell's items, seed 0, `scoring.stats.bootstrap_interval`): a bootstrap, not
  Wilson, for both figures. The per-style accuracy is checked against the run's recorded
  `by_style`.
- **A cell under 10 items is printed as "too few to compare"**, with its `n` and no figure, and
  is not indexed as a thesis number: the `hinglish_devanagari` test cell has 7 items by
  construction, so it will print so for every model.
- the guards: how many test (and val) items each guard set decided, by guard, for the baseline
  under v1 and under v2 on the same items; the items whose decision differs; and every guard
  decision that is not the item's gold label, by key (a stop on an item whose gold label is not
  DISENGAGED is a **false stop**). The baseline is the model because a guard decides the same
  items whatever the model is.
- the combined val figures of the two selected models (64 items) beside their Hinglish val ones,
  and the test split's looks.

No paired test, no verdict and no comparison of models is made: with 32 test items an interval
around 0.8 reaches about 15 points either side, and 7 Devanagari items say nothing. The report
reads the figures and their intervals and says where they overlap.

## Expectation (written before the runs)

On 32 test items one item moves accuracy by 3.1 points, and the intervals of every model
overlap widely: the track will most likely show the models' figures near each other, and no
difference between the two SetFit models will stand out of its interval. The Hinglish calls were
written to be decidable, so figures may run high. The multilingual encoder may read Devanagari
better than the English one, whose vocabulary has only single Devanagari letters, but 7 test
items cannot show it; the train and val Devanagari items (7 and 4) are as few. The v2 guards
should decide more items than v1 (Hindi opt-outs and Devanagari bare replies) and, since the
dataset's `opt_out` calls were written without seeing them, not all of its opt-outs; a wrong
stop is what to look for first.

## Running

From the repository root; every run needs a committed, clean tree (no `--allow-dirty`). Both base
models are in the model cache already (`--download` is for a cold cache).

```bash
df -h /                                   # stop under 5 GiB free, before every --register
# 0. The datasets (committed files only).
cd apps/api
uv run manage.py dataset_register experiments/datasets/wts-hinglish/v0 --name wts-hinglish
uv run manage.py dataset_register experiments/datasets/wts-calls-hinglish/v0 --name wts-calls-hinglish
cd ../..
# 1. Selection on val: train and val only, no test item read.
just train experiments/hinglish/train-setfit-minilm-i5-s0.toml --probe
#    ... and the other eleven, each with --probe.
# 2. The selection (the rule above), then register the two winners.
uv run --project apps/api python experiments/hinglish/compare.py --selection
just train experiments/hinglish/train-setfit-<winner>.toml --register
# 3. Finals, each config's val run first (one command runs both).
cd apps/api
uv run manage.py run_experiment experiments/hinglish/builtins-v2.toml --final
uv run manage.py run_experiment experiments/hinglish/baseline-v1.toml --final
uv run manage.py run_experiment experiments/hinglish/trained.toml --final
# 4. The figures, from the committed exports.
cd ../.. && uv run --project apps/api python experiments/hinglish/compare.py
```

## Corrections after the runs

Statements of this file corrected after the runs, in place above and listed here. The grid, the
selection rule, the metrics and the final runs are unchanged, and no figure of a run is affected.

- **2026-11-24, the composed dataset.** The Data section called `wts-calls` v0's 240 calls
  English; six of them (`wtsc-` items with the style `code_mixed`: 3 train, 1 val, 2 test) are
  romanized Hinglish. They carry no `hinglish_*` style, so they are not among the 16 Hinglish
  val items the selection reads: the val one is among the other 48.
- **2026-11-24, the encoders' vocabularies.** The Models section (and the Expectation, which
  repeats it) said the English encoder has no Devanagari in its vocabulary. The pinned
  `all-MiniLM-L6-v2` has 70 tokens with a Devanagari character, every one a single letter; the
  pinned `paraphrase-multilingual-MiniLM-L12-v2` has 7,726 (words and word pieces, counted from
  each `tokenizer.json`). The contrast the track measures stands.

## Selection

Written after the twelve selection runs of the grid, from their recorded val rows, before any
registration and before any final run: no test number of this track existed, and the selection
reads the unregistered train runs' val rows only (`compare.py --selection`). Every point ran:
the probe predicted each one under its 30 minutes (the longest, `multilingual-i20-s2`, about 846
s; the machine was shared and its load varied, so a run took from 0.7 to 2.9 times its probe).
Training left out 28 of the 128 train items, the same 28 in every run: the v2 guards decide 24
of `wts-calls`' (its 12 `opt_out` and 12 `thin_reply` calls) and 4 of the Hinglish ones, all
bare replies; none of the 4 Hinglish `opt_out` train calls is decided by a guard, so they train.

- `minilm`: **minilm-i20-s1**. It ties `minilm-i20-s2` on the Hinglish val items (macro F1
  0.657), and the second rule, the macro F1 on the whole val split, takes it (0.897 against
  0.878).
- `multilingual`: **multilingual-i20-s2**. It ties `multilingual-i20-s0` on the Hinglish val
  items (macro F1 0.859), and the whole val split takes it (0.936 against 0.931).

Registered as `hinglish-setfit` `minilm-i20-s1` and `hinglish-setfit` `multilingual-i20-s2`.
The Hinglish val figures are on 16 items, one of them 6.3 points of accuracy, and the seeds of
one point differ by up to 0.09 (`minilm`, 5 pairs: 0.372 to 0.463) and 0.07 (`multilingual`, 20
pairs: 0.793 to 0.859) in Hinglish val macro F1, so the selection carries that much noise; the
second rule decided both.

| Point | Hinglish val macro F1 | Hinglish val accuracy | Combined val macro F1 | Combined val accuracy | Left out of training | Train run |
|---|---|---|---|---|---|---|
| minilm-i5-s0 | 0.372 | 0.625 | 0.549 | 0.656 | 28 | `01a209da-54fa-709a-ac7a-ae9488e67a92` |
| minilm-i5-s1 | 0.421 | 0.625 | 0.558 | 0.656 | 28 | `01a209dc-ba89-7227-b71e-84ee3a805b01` |
| minilm-i5-s2 | 0.463 | 0.688 | 0.636 | 0.719 | 28 | `01a209de-5f15-70e1-90ef-0cf4a98d0a10` |
| minilm-i20-s0 | 0.608 | 0.688 | 0.853 | 0.875 | 28 | `01a209e3-d622-74fe-a6b9-db003eb0b84d` |
| **minilm-i20-s1** | 0.657 | 0.688 | 0.897 | 0.906 | 28 | `01a209f0-7309-75bc-82b0-d915910f932b` |
| minilm-i20-s2 | 0.657 | 0.688 | 0.878 | 0.891 | 28 | `01a209fa-bdcf-725e-a6f6-c60ac9c79b6d` |
| multilingual-i5-s0 | 0.744 | 0.812 | 0.700 | 0.750 | 28 | `01a20a01-2930-728c-b5ea-8b1095141762` |
| multilingual-i5-s1 | 0.793 | 0.812 | 0.734 | 0.766 | 28 | `01a20a03-bf33-77a3-809d-38d3b9ab3af4` |
| multilingual-i5-s2 | 0.800 | 0.875 | 0.714 | 0.766 | 28 | `01a20a06-6cde-70c8-8046-5d4744092e89` |
| multilingual-i20-s0 | 0.859 | 0.875 | 0.931 | 0.938 | 28 | `01a20a13-bedc-7216-9a2b-6c21255a4e16` |
| multilingual-i20-s1 | 0.793 | 0.812 | 0.899 | 0.906 | 28 | `01a20a1c-4de8-769c-b072-2b0344eb6932` |
| **multilingual-i20-s2** | 0.859 | 0.875 | 0.936 | 0.938 | 28 | `01a20a27-e0cb-7253-9ab2-06eb3acead3f` |

The config that names the two selected models, `trained.toml`, is written after this selection
and committed before the registrations and the finals run, as H1's `trained-*.toml` were; the
twelve train configs, the built-ins' configs, this protocol and `compare.py` are unchanged since
before the first run.

## Results

In the report: `docs/benchmark-results.md`, "2026-11-24, Hinglish track" (the tables between its
markers are `compare.py --markdown`; `tests/unit/test_hinglish_compare.py` holds them, the
comparison file and the prose's figures to the exports), and one row per number in "Thesis
numbers" (`hinglish.<dataset>.<model>.<cell>.<figure>`). The runs' exports are in `results/`, and
`results/comparisons.json` is `compare.py`'s output.

## Reproducing

The two selected models are the project's candidates, registered from the train runs below, so a
fresh database takes the runs back in the order `experiments/h1/README.md` ("Reproducing") gives:
the train runs that registered a model first (their exports record the bundle's checksum, and
bring the dataset versions), then each model from its kept bundle (`var/artifacts/<sha256>.zip`,
gitignored; or train the seeded configuration again with `just train <config> --register`, which
repeats the weights on this machine, and across machines a float's last bits may differ), then
every other run with `experiments` as a whole. From `apps/api`:

```bash
uv run manage.py import_runs \
    experiments/hinglish/results/01a20a2d-ab00-774d-bb9c-599513a4d784.json \
    experiments/hinglish/results/01a20a34-45b7-764b-b231-2b8b129134e6.json
uv run manage.py model_import ../../var/artifacts/<sha256>.zip --project \
    --name hinglish-setfit --version <version> --run <its train run>      # twice, below
uv run manage.py import_runs experiments
```

| Model | Version | Its train run (`--run`) | Bundle `<sha256>` |
|---|---|---|---|
| `hinglish-setfit` | `minilm-i20-s1` | `01a20a2d-ab00-774d-bb9c-599513a4d784` | `159153af8a92bd362e00d2f6f17eca9506bd4813c60e7c012f7c45b3baf96219` |
| `hinglish-setfit` | `multilingual-i20-s2` | `01a20a34-45b7-764b-b231-2b8b129134e6` | `95eaa1f71ded0e9c759adaa52d2ce0657ece5350f4cca47663ec1a9fee829f9a` |

`just reproduce` repeats the three final configs of this track (`builtins-v2.toml`,
`baseline-v1.toml`, `trained.toml`) with the others and reports each match. On 2026-11-24 the
Phase 4 close ran it on a clean tree at `e30e03f`: it repeated every committed test config (18
configs, 27 runs) and all 27 matched, the five Hinglish finals among them (the baseline under v1;
under v2 the baseline, the zero-shot model `direct` and the two SetFit models). Those
reproduction rows are in the local database and were not exported (`--export` writes them), so
the committed exports hold five final reads of the test split and no reproduction. The
multilingual bundle is stored fp32 (470 MB): the int8 graph moved a val band label (`checks` in
its train run's export), as H1's multilingual bundle did.
