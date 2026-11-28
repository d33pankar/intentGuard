# ADR-0028: Experiment runs and dataset versions

Status: accepted · Date: 2026-11-21

## Context
Phase 4 reports numbers for three hypotheses, and the roadmap's EC1 asks that
each one be reproducible from a config under `experiments/` and a run row that
names its data version and its commit (`11-phase-4-plan.md`, slice 4.0). Phase
1 left a global, mutable `experiments_experimentrun` written by `manage.py
eval --save`. That table had no config, no commit and no checksum. `eval`
defaulted to the test split and took `--threshold` on any split, so nothing
stopped tuning on test. The frozen benchmark (`datasets/synthetic`) had no
checksum anywhere, and no test pinned its bytes.

Later slices add tenant data: annotations (4.1) and trained models (4.2). The
benchmark and its numbers belong to the project, but an organization's
datasets and runs are that tenant's alone. So one registry has to hold both.

## Decision
- **Project rows and tenant rows.** `datasets_dataset` and
  `experiments_experimentrun` (and `modelregistry_modelversion` in 4.2) extend
  `core.models.ProjectOrOrgModel`, whose `org` is nullable.
  - With `org` null a row is the project's. Every organization's
    `research.manage` holders may read it, and only the command line writes
    it. No API write changes a project row, and no audit event names one: an
    audit event belongs to an organization.
  - With an `org` the row is that tenant's alone.
  - Selectors read with `.visible_to(org)` and look up what they write with
    `.owned_by(org)`, where `None` means the project. Versions and items are
    scoped through their dataset.
  - A run reads the project's datasets or its own organization's, and follows
    only a run of its own owner. A project run that named a tenant's dataset
    version would show that version to every organization.
  - Each list and detail endpoint has two cases in `test_org_isolation.py`:
    the project's row is visible to both organizations, another
    organization's row is not.
- **A run is evidence.** `experiments_experimentrun` becomes append-only (the
  trigger, every FK `PROTECT`). A run records:
  - its kind and purpose;
  - its config file's path, the SHA-256 of the file's bytes, and the parsed
    config;
  - `config_key` and `method_key`, the configuration's identity with and
    without its dataset version;
  - its commit, and whether the tree was dirty;
  - the dataset version it read, that version's content hash as verified at
    read time, and `split_sha256`, the hash of the split's items it read (each
    one's text hash and label, sorted, so a copy under another key or dataset
    hashes the same);
  - the registered model, its seed, its duration, and its environment, which
    includes `code_fingerprint`: the git tree hashes at HEAD of
    `apps/api/src/intentguard/scoring` and `.../domain`;
  - its metrics, with intervals, and its per-item rows (ids, labels and
    scores, never text).

  `method_key` hashes what defines the scores: the kind; the model's name,
  version and prompt style, and its behaviour (the pinned artifact's revision
  and the prompt's template for the zero-shot model, the hash of the training
  lines and the hyperparameters for the baseline); the pipeline's guards (their
  order, their scores, and the hash of their patterns and word lists); and the
  policy. `config_key` adds the dataset version (name, number, content hash).
  Both use values that read the same in every database, never row ids, and
  leave out the split, the purpose, the seed and the time, so a
  configuration's val run and test run share them.
- **The test split rule.**
  - Purposes are `selection` (train and val), `final` (a configuration's
    first look at the test split) and `reproduction` (a repeat of that look).
  - The reader (`FileDataset.records`) hands the test split only to a final
    or a reproduction run.
  - A final run names the val run of its configuration (`selected_by`). That
    run was recorded from a config file at a clean commit, with the same
    `config_key` and data version.
  - Each owner (the project, or one organization) has one final run per data
    version and `config_key`, and one per `split_sha256` and `method_key`: the
    same test items get one first look per method, under any dataset name or
    version. The service checks both, and two partial unique indexes on `org`
    with `NULLS NOT DISTINCT` (`uniq_experimentrun_final`,
    `uniq_experimentrun_final_items`) hold them when two runs race. One owner's
    final run never blocks another's.
  - A test entry claims its slot with a session advisory lock on its test
    items and method before it scores: a second process is refused before it
    reads the test split, instead of losing the race after reading it.
  - Running a final config again records a reproduction. The reproduction
    names the same selection run and records whether its rows equal the
    final run's (`reproduced`), which is checked against those rows.
  - Every rule above is one function (`experiments.services.rules`) that a
    run recorded now and a run imported from its export both meet.
  - CHECKs hold the shape in the database: a `test` row is final or a
    reproduction, and they read nothing else; a final row names its data, its
    items, its selection, its config and a clean commit; only a reproduction
    says whether it matched.
  - `manage.py eval` scores train and val only, and defaults to val. It
    refuses `--split test` and points to `run_experiment`. A run `eval`
    saves has no config file, so it can never be a final run or the selection
    a final run follows.
  - Phase 1's rows become `eval` runs, and its test-split rows become
    reproductions: they repeated the published numbers.
- **Running a config.** `manage.py run_experiment <config> [--final]
  [--allow-dirty]` reads a TOML file under `experiments/<name>/` with `tomllib`.
  A frozen Pydantic model validates the file and refuses unknown keys. Then the
  command:
  1. records the commit, and refuses a tree with changes unless
     `--allow-dirty` lets a selection run go on (recorded as dirty). A final run
     and a reproduction never take `--allow-dirty`. A clean status says nothing
     of ignored files, so the config and the dataset's files must also be
     tracked and equal to HEAD (`git ls-files --error-unmatch`, `git diff
     --quiet HEAD`); with `--allow-dirty` the config may differ, the data never.
     Every git call runs without the caller's `GIT_*` variables.
  2. checks that each test entry with no final run yet has its clean val run,
     and that its test items had no first look for its method under another
     dataset, before anything is scored. A split without items is refused.
  3. scores through `scoring.benchmark.evaluate`, the worker's pipeline, with
     train and val entries before test entries.

  The command fails when a run differs from the figures its config expects, or
  from the final run it repeats. The run is recorded all the same: a look at
  the test split is a fact, and every report counts the looks.

  A model whose files are not cached is skipped with a notice. The command
  never downloads weights, and `eval` downloads only with `--download`. A
  run's export (`experiments/<name>/results/<run id>.json`) is its output,
  never an input, so it alone does not make a tree dirty. No config and no
  dataset may live under a `results/` folder.
- **File datasets and their checksums.**
  - `manage.py dataset_register <folder> --name <slug>` reads two layouts: the
    frozen benchmark's (`wts_benchmark.jsonl` with `manifest.json`), and the
    export layout of 4.1 (`items.jsonl` with `manifest.json`).
  - It hashes every file the layout reads, checks that the items and the
    manifest agree, and writes the dataset, the version and each item's text
    hash.
  - The version holds a canonical manifest (rule, seed, counts) with its
    SHA-256, and `content_sha256` over every item's `(key, text_sha256, label,
    split)` in key order.
  - Registering is idempotent. A folder whose bytes differ from its registered
    version is refused: a changed dataset is a new version, in a new folder.
    The same refusal meets a folder already registered as another version, and
    a folder whose items (`content_sha256`) are already registered under
    another name or version: a copy would give its test split a second first
    look.
  - `run_experiment` and `eval --save` register on demand, as `resolve_model`
    heals the model registry. `manage.py dataset_verify` hashes every
    registered folder again and fails on a difference.
  - The frozen benchmark is `wts-synthetic` version 1, under label rule
    `wts-label-rule-1` (`datasets/README.md`). `test_benchmark_frozen.py` pins
    its two files' SHA-256 and the registry's two checksums. The folder
    `datasets/` is still never written.
  - New dataset files live in `experiments/datasets/<name>/v<N>/` (question 3).
- **The committed export is the durable record.**
  - Each run of a config is also written as JSON beside its config
    (`experiments/<name>/results/<run id>.json`), with stable bytes, and is
    committed with it.
  - An export carries the run with its id and timestamps, and the registry
    record of its dataset version: the manifest, the checksums and every
    item's hashes, never a text.
  - `manage.py import_runs` gives a fresh database the runs and their dataset
    versions back, ids kept. It imports oldest first so a final run finds its
    selection, and changes nothing the second time. A run is imported only if:
    - it meets the same rules as a run recorded now;
    - its figures follow from its rows and its seed (`metrics` is computed
      again and compared);
    - its rows are the items of its split, key for key and label for label,
      and its split hash is theirs;
    - its config path is relative and lies under `experiments/`, outside any
      `results/` folder;
    - its dataset version's record adds up (the content hash, the manifest's
      hash and counts) and belongs to the project.

    An export that passes is still only as trustworthy as its review in git:
    invented predictions that agree with their own figures cannot be told
    apart without scoring again, which a reproduction does.
  - Only project runs are exported. A tenant's run, and the data behind it,
    stay in the tenant's database. `manage.py export_runs` writes the exports
    again, and every export lands inside the repository.
- **Statistics.** `scoring/stats.py` is pure Python: the Wilson interval, an
  exact McNemar test, a seeded percentile bootstrap, the Brier score and the
  expected calibration error. `scoring.benchmark.metrics` gains these keys:
  - the false-stop rate, over the gold INTERESTED items;
  - the false-continue rate, over the gold DISENGAGED items;
  - per-style accuracy;
  - `intervals`: Wilson for accuracy and the rates, the bootstrap for macro
    F1, each with its `n`.

  Its existing keys keep their names and values.
- **Reading runs.** `experiment_runs_list`, `experiment_runs_get`,
  `datasets_list`, `dataset_versions_list` and `dataset_versions_get` are
  read-only, session only, `research.manage`, and use the `read` throttle. The
  lists are keyset pages. Payloads carry ids, labels, scores, hashes and
  counts, never a text. Every run carries `test_looks`: how many times its
  owner has read the test split of its dataset version, so a report cites the
  count of looks beside a test number.
- **Who reads texts.** An item (`FileDataset.items`) carries its text's hash,
  never the text: texts come through `FileDataset.records` alone, which keeps
  the test split for final and reproduction runs. The two older readers that
  skip the guard (`load_benchmark`, `split_records`) serve the Phase 1 harness;
  `tests/unit/test_text_readers.py` scans the application and the scripts
  under `experiments/` so that only tests use them.

## Consequences
- EC1 has its ground. Every later number is a row with a config, a data
  version, a checksum and a commit, and its export survives `just reset`.
  `experiments/benchmark/phase1-parity.toml` holds the eight published rows of
  `docs/benchmark-results.md`. Its first `--final` run in a database records
  the test rows as final runs following their val rows, and every later run
  reproduces them. Without the cached model, the zero-shot rows are skipped.
- A final run needs a clean, committed tree. Its config therefore exists at a
  commit before its first look, and so does the protocol of a report, which
  slices 4.3 to 4.12 commit before their final runs.
- Every read of a test split is a recorded look, counted in `test_looks`.
  A reproduction is a look too: it opens the test split again, and is checked
  row by row against the final run it repeats, so a change that moves a score
  shows as a mismatch. A change to what defines a score (a guard's pattern, a
  prompt, a pinned revision, the training lines) is a new configuration with
  its own first look, which the count shows. A change to code alone that the
  keys do not see appears in `code_fingerprint` and in the commit.
- A dataset folder is immutable once registered, and `dataset_verify` shows a
  folder edited in place. Reformatting a manifest is a change too, because the
  bytes are the record.
- Imports keep timestamps by writing rows as fixtures load (`save_base` with
  `raw`), since the rows cannot be updated after insert.
