# experiments

Research configs, scripts and results for the thesis hypotheses (H1-H4).
Every number reported anywhere is a run (ADR-0028): a row of
`experiments_experimentrun` that names its config file and hash, its dataset
version and checksum, and its commit, with its metrics, intervals and per-item
rows.

## Layout

- `<name>/*.toml`: run configs, read by `manage.py run_experiment`. Unknown keys
  are refused (`apps/api/src/intentguard/experiments/configs.py`).
- `<name>/results/<run id>.json`: each run's export, written as it is
  recorded. Commit it with its config: `manage.py import_runs experiments`
  gives a fresh database the runs and their dataset versions back, ids kept.
- `datasets/<name>/v<N>/`: dataset files written from Phase 4 on
  (`items.jsonl` and `manifest.json`), registered with `manage.py
  dataset_register`. The frozen benchmark stays in the top-level `datasets/`,
  which is never written.
- `benchmark/phase1-parity.toml`: the eight published Phase 1 rows
  (`docs/benchmark-results.md`). It fails on any difference.
- `h1/`: H1 (slice 4.3): the protocol (`README.md`, committed before its runs), the
  train, eval and calibrate configs, their runs' exports, and `compare.py`, which
  computes the selection, comparisons and verdicts from those exports into
  `results/comparisons.json` and renders the report's tables
  (`docs/benchmark-results.md`; `tests/unit/test_thesis_numbers.py` holds both).
- `h2/`: H2 (slice 4.5): the protocol (`README.md`, committed before its runs), one
  `threshold` config per model and dataset (ADR-0033), their runs' exports, and
  `compare.py`, which computes every threshold block again from its exported rows, the
  figures and verdicts into `results/comparisons.json`, and the report's tables
  (`docs/benchmark-results.md`; `tests/unit/test_thesis_numbers_h2.py` holds both).
- `h3/`: H3 (slice 4.9): the protocol (`README.md`, committed before its runs), one
  `fusion` config over `wts-multichannel` v0 (ADR-0035), its runs' exports, and
  `compare.py`, which computes both fusion blocks again from the exported texts, tallies
  every figure and comparison from their rows, and renders the report's tables.
- `hinglish/`: the Hinglish track (slice 4.12, exploratory): the protocol (`README.md`, committed
  before its runs), the train and eval configs, their runs' exports, and `compare.py`, which
  computes the selection, the per-style figures and the guard comparison from those exports
  into `results/comparisons.json`.
- `thesis_numbers.py` and `thesis_index/`: the thesis-number index (slice 4.12; the script is the
  entry point, the package holds a module per track). It renders "Thesis numbers" in
  `docs/benchmark-results.md`, the verdict table below and the summary files the Experiments
  page serves (`apps/api/src/intentguard/experiments/hypotheses/`) from the exports, never
  from typed figures; `tests/unit/test_thesis_numbers_index.py` reads each row's figure from
  its export again.
- `h4/local/`: the H4 load harness (slice 3.4) and its results.
- `demo-candidate/train.py`: trains the demo's candidate model on the frozen
  benchmark's train split and scores it on val (ADR-0030); it writes the bundle's
  members and the val run's export into the API package
  (`intentguard/cli/demo/tfidf-candidate/`), which `seed_demo --candidate` loads.

## Hypotheses

Each hypothesis has a protocol committed before its runs (EC4), configs, a command and a
verdict. The verdicts are the protocols' rule applied to the committed exports (a null
result is a result, EC4), by dataset version, and a verdict on a provisional dataset version
says so. The table is written by `thesis_numbers.py --write`, held to the exports by
`tests/unit/test_thesis_numbers_index.py`, and shown at the top of the Experiments page; the
report's sections hold every table, and "Thesis numbers" every number the thesis may cite.

<!-- verdicts:begin (generated: experiments/thesis_numbers.py --readme) -->
| Hypothesis | Primary figure | Verdict, by dataset version | Report |
|---|---|---|---|
| H1: A trained model against the baseline and zero-shot | Macro F1, SetFit minus the other model (paired bootstrap) | `wts-synthetic` v1: **inconclusive** (0 supported, 2 inconclusive, 0 not supported)<br>`wts-calls` v0 (provisional): **supported** (provisional) (2 supported, 0 inconclusive, 0 not supported) | [H1](../docs/benchmark-results.md#2026-11-22-h1-a-model-trained-on-labelled-calls-against-the-baseline-and-zero-shot) |
| H2: Cost-chosen thresholds against accuracy-chosen ones | Test loss, cost-chosen minus accuracy-chosen threshold (paired bootstrap) | `wts-synthetic` v1: **inconclusive** (0 supported, 12 inconclusive, 0 not supported)<br>`wts-calls` v0 (provisional): **mixed** (provisional) (3 supported, 9 inconclusive, 0 not supported) | [H2](../docs/benchmark-results.md#2026-11-22-h2-a-threshold-chosen-for-expected-loss-against-one-chosen-for-accuracy) |
| H3: Fused channels against their plain average | Test loss, method minus average (paired bootstrap over cases) | `wts-multichannel` v0 (provisional): **inconclusive** (provisional) (0 supported, 2 inconclusive, 0 not supported) | [H3](../docs/benchmark-results.md#2026-11-23-h3-weights-chosen-on-val-and-a-learned-fusion-against-the-plain-average-of-the-channels) |
| Hinglish track | per-style accuracy and macro F1 | exploratory: no verdict, no hypothesis rests on it | [Thesis numbers](../docs/benchmark-results.md#2026-11-23-thesis-numbers-every-number-the-thesis-cites) |
<!-- verdicts:end -->

### H1: a trained model against the baseline and zero-shot

- **Protocol:** [h1/README.md](h1/README.md), with its selection rule and expectation.
- **Configs:** `h1/train-<dataset>-*.toml` (the SetFit grid and `tfidf`, trained with `just
  train`), `h1/builtins-<dataset>.toml` (`baseline` and zero-shot), `h1/trained-<dataset>.toml`
  (the registered models), `h1/transfer-calls-on-synthetic.toml` and
  `h1/calibrate-{builtins,synthetic,calls}.toml`.
- **Command:** `cd apps/api && uv run manage.py run_experiment experiments/h1/<config>.toml
  --final` (the steps and their order are in the protocol), then `uv run --project apps/api
  python experiments/h1/compare.py`.

### H2: a threshold chosen for expected loss against one chosen for accuracy

- **Protocol:** [h2/README.md](h2/README.md): the costs are assumptions, and the extension and
  the analytic row are reported apart.
- **Configs:** `h2/<dataset>-<model>.toml`, eight `threshold` configs (ADR-0033) whose val
  entry reads a model's H1 val run and whose test entry applies what it froze.
- **Command:** `cd apps/api && uv run manage.py run_experiment experiments/h2/<config>.toml
  --final`, then `uv run --project apps/api python experiments/h2/compare.py`.

### H3: weights chosen on val and a learned fusion against the plain average

- **Protocol:** [h3/README.md](h3/README.md), with its results and the readings fixed before
  any number.
- **Configs:** `h3/multichannel-setfit.toml`, one `fusion` config over `wts-multichannel`
  v0 (ADR-0035).
- **Command:** `cd apps/api && uv run manage.py run_experiment
  experiments/h3/multichannel-setfit.toml --final`, then `uv run --project apps/api python
  experiments/h3/compare.py`.

### Hinglish track (slice 4.12, exploratory)

No hypothesis of the thesis rests on it, so it has no verdict: it reports figures with their
intervals, every one provisional (model-written, model-labelled data, until a Hindi speaker
annotates it; open question 21).

- **Protocol:** [hinglish/README.md](hinglish/README.md): the question, the data, the grid and its
  selection rule, the metrics (accuracy and macro F1 overall and per style, each with `n` and a
  bootstrap interval; a cell under 10 items is printed as too few to compare) and the expectation,
  committed before the first run.
- **Data:** `experiments/datasets/wts-hinglish/v0` (80 Hinglish and Devanagari calls, scored) and
  `experiments/datasets/wts-calls-hinglish/v0` (it and `wts-calls`, composed byte for byte,
  trained on), both provisional.
- **Configs:** `hinglish/train-setfit-<base>-i<pairs>-s<seed>.toml` (the twelve points of the
  grid, v2 guards), `hinglish/trained.toml` (the two selected SetFit models),
  `hinglish/builtins-v2.toml` (the baseline and zero-shot, v2 guards) and
  `hinglish/baseline-v1.toml` (the baseline with the v1 guards).
- **Command:** `just train experiments/hinglish/<config>.toml --probe` for the grid, then
  `--register` for the two selected; `cd apps/api && uv run manage.py run_experiment
  experiments/hinglish/<config>.toml --final` for the others, then `uv run --project apps/api
  python experiments/hinglish/compare.py`.
- **Results:** the report's section "Hinglish track" (`docs/benchmark-results.md`) and one row
  per number in "Thesis numbers" (`hinglish.<dataset>.<model>.<cell>.<figure>`, built by
  `hinglish_rows` in `thesis_index/hinglish.py`, read again by
  `tests/unit/test_thesis_numbers_index.py`).

## Reproducing every number

```bash
just reproduce            # every committed test config again, one line per run; non-zero on a difference
just reproduce --list     # the configs it would repeat, in order, running nothing
just reproduce --export   # also write each run's export beside its config (commit them before the next run)
```

`just reproduce` (`manage.py reproduce`, EC1's demonstration) finds its configs from the
committed exports, the one source of truth: every run that read the test split (a final run,
or the reproduction of one) names its config, and the configs are repeated in the order of
their paths, each as `run_experiment <config> --final` does, through the same test-split
guard. Each test entry prints one line: `matched`, or what differs (`DIFFERS`, `FAILED`,
`SKIPPED`, `FIRST LOOK`; all but `matched` fail the command).

It never records a first look: before it scores anything, for every config, it computes the
test entries' keys in this build and refuses, recording nothing, any whose keys are not its
committed final run's, naming the config and the likely cause. It also refuses:

- a tree with changes, or exports that are not committed as they are;
- a database without the committed final runs;
- a config whose file is not the one its runs recorded (`config_sha256`).

The database must hold the committed runs **restored in this order**, because a trained
model's calibration is linked to the model only if the model is registered when its calibrate
run is imported (`experiments/h1/README.md`, "Reproducing", has the commands and the four
models' checksums, and `experiments/hinglish/README.md`, "Reproducing", those of the two
Hinglish models): (1) `import_runs` of the train runs that registered a model, (2)
`model_import` of each model from its kept bundle in `var/artifacts/`, (3) `import_runs
experiments` for the rest. The models' files must also be in the cache; a model that is
missing is reported, never matched.

Each reproduction and each selection run it records is a row of the database it runs against,
and nothing is written to the tree: **the exports are written only with `--export`** (new files
beside each config, which the next `just reproduce` then wants committed). So a second `just
reproduce` runs as the first did, and a database that is reset loses only reproductions, which
are always repeatable.

## Running

```bash
cd apps/api
uv run manage.py run_experiment experiments/benchmark/phase1-parity.toml --final
uv run manage.py eval --split val --models baseline   # ad-hoc, train and val only
```

A config's train and val entries are selection runs. Its test entries need
`--final`: the first run per dataset version and configuration is the final
run, which follows that configuration's clean val run, and every later run is a
reproduction that records whether it matched. The same test items get one
final run per method, under any dataset name. The tree must be committed, and
the config and the dataset's files must be tracked and equal to HEAD. Only a
selection run may go on with `--allow-dirty`, which it records; its data must
still be committed. A run's own export (`results/<run id>.json`) does not count
as a change; nothing else under `results/` is read or exempt.

Scripts here import `intentguard.domain` and `intentguard.scoring` only, so
they run without Django settings or a database (scikit-learn too, offline, where
one trains: never the API or the worker). `scoring.dataset_files` reads
a dataset folder and hands out the test split only to a final or a
reproduction run, the same as the command does.
