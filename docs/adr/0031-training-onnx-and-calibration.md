# ADR-0031: Training off the worker, ONNX in it, one calibration per model version

Status: accepted · Date: 2026-11-22

## Context
Slice 4.3 turns a dataset version into a candidate model on this laptop, calibrates
each model version once on data it did not train on, and runs H1
(`11-phase-4-plan.md`, slice 4.3; EC1a, EC4). ADR-0030 gave the registry candidates,
bundles and promotion, and named the `onnx_classifier` family without a scorer. ADR-0006
keeps model runtimes out of the API process. The laptop has a CPU and no GPU; rented
compute needs the product owner's approval. The pre-flight of the libraries
(2026-11-22) found that the `setfit` package (1.2.0) is tested only up to transformers
5.16, sentence-transformers 6.0, huggingface-hub 1.30 and Python 3.13; that its pair
sampler ignores the seed (its issue #678: `RandomState(42)` is hard-coded); that
`from_pretrained(revision=...)` loads the encoder from `main`, not the pinned revision
(#669, #670); and that its exporter needs skl2onnx. optimum and optimum-onnx pin
transformers below 4.58.

## Decision

### Training on the laptop
- **Where it runs.** `manage.py train <config.toml> [--probe] [--register --org <slug>]
  [--download] [--allow-dirty]`, through `just train`, which runs it with `uv run --group
  train`. The `train` dependency group (`torch==2.15.0`, `transformers==5.24.0`,
  `onnx==1.23.2` for quantization only) is locked in the same `uv.lock` as everything
  else (it pins tokenizers 0.23.3, huggingface-hub 2.4.0, onnxruntime 1.31.1,
  scikit-learn 1.9.1 and numpy 2.5.4, as the project does); `just install`, CI and the
  image never install it. The device is the CPU, with fixed seeds; a run records the
  device, torch's threads and every training package's version.
- **Rungs** (`scoring/training/`: a `Trainer` protocol, framework-free at import time;
  scikit-learn, torch, transformers and the quantizer are imported inside the trainers,
  and the ADR-0006 contract ignores exactly those edges):
  - `tfidf`: TF-IDF and a multinomial logistic regression (scikit-learn), stored as
    `tfidf.json` (ADR-0030). Terms longer than the worker's file allows are dropped
    before the fit, so the model stored is the model trained. It runs in CI.
  - `setfit`: the SetFit method on this project's own code, not the package. A pair
    sampler that is a `random.Random(seed)` and nothing else draws, per training item
    and per iteration, one positive pair (another item of its label, target 1) and one
    negative (an item of another label, target 0): `num_iterations` pairs per item each
    way, shuffled with the same generator. The encoder (with its pooling) is tuned on
    the pairs with the mean squared error between their cosine similarity and the
    target (sentence-transformers' `CosineSimilarityLoss`), AdamW (weight decay 0.01)
    with a linear warmup and decay, in a plain torch loop. Then a logistic regression
    (scikit-learn, lbfgs, the seed as its `random_state`) is fitted on the tuned
    encoder's embeddings of the training texts and stored as numbers in `head.json`.
  - `finetune`: the encoder and a three-label linear layer trained end to end with
    cross-entropy. It runs only with 200 or more training items (refused below with a
    clear message, before anything loads) and is always probed. Neither dataset of this
    slice reaches 200 (`wts-calls` v0 has 96 training items, the frozen benchmark 22),
    so it is built and tested only in the opt-in test, on 200 items made for it. Its
    layer's weights become `head.json`'s rows.
- **The encoder.** `transformers.AutoModel` from the pinned snapshot's folder, offline,
  from safetensors, float32, eager attention (the math the exporter traces). Pooling is
  the mean of the token embeddings over the attention mask, as sentence-transformers
  pools, then L2 normalization when the base model's `modules.json` has a Normalize
  module (`all-MiniLM-L6-v2` has one; the multilingual model has none); a base model
  that pools any other way is refused. The tokenizer is the snapshot's `tokenizer.json`
  on `tokenizers`, its own truncation and padding settings overridden: the token budget
  is the base model's `max_seq_length` (256 and 128) unless the config lowers it, and
  the worker reads the same file the same way. A text is one segment: when the encoder
  takes token type ids it is given zeros inside the exported module, so the graph never
  takes them as an input.
- **Base models**, Apache-2.0, pinned by repository and commit through
  `scoring.artifacts.HubArtifact`, as the zero-shot model is:
  `sentence-transformers/all-MiniLM-L6-v2` at
  `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` (`model.safetensors` 90.9 MB) and
  `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` at
  `e8f8c211226b894fcb81acc59f3b34ba3efd5f42` (470.6 MB). Only the files training reads
  are downloaded into `MODEL_CACHE_DIR`, and only with `--download`, as `eval` downloads
  only with `--download`. The command stops when the volume of `var/artifacts/` or of
  `MODEL_CACHE_DIR` holds under 5 GiB free, and an encoder rung run without the `train`
  group is refused before the dataset is read.
- **What it reads.** The config's dataset version, registered on demand and its checksum
  verified (`run_experiment`'s `resolve_data`), train and val only, through
  `FileDataset.records` as a selection run (`test_training_never_reads_test.py`). Each
  text is what the worker scores: `pipeline.prepare`'s scoped text (normalized, the
  header stripped, the customer's turns), then the family's own preparation. The train
  items a guard decides (an opt-out, a bare reply), which never reach a model in the
  worker, are left out by key, and the run lists their keys; the val split is scored
  whole, guards first. A training set without each of the three labels is refused.
- **The probe.** `--probe` (always for `finetune`) times 20 optimizer steps (one fit for
  `tfidf`) on a throwaway copy of the model, so a probed configuration trains exactly
  as an unprobed one. A configuration predicted over 30 minutes is not run: its run
  (kind `train`, purpose `selection`, split `val`) holds no rows and, as its only
  metrics, `not_run` with the probe's figures, so the report can list it. The run rules
  admit such a run only as a `train` selection run with no rows (`rules.not_run`), and
  an import checks the same.
- **The run.** A `train` run with purpose `selection` on val: the val split scored
  through the worker's pipeline, with the policy band the config names. Its artifacts
  hold the training block (rung, family, seed, items, label counts, the keys left out,
  steps, pairs, losses, seconds), the probe's figures and, when registered, the export's
  checks. Without `--register` its scorer is the model in process (torch for an encoder
  rung, under the worker's head arithmetic), the run is the project's and its export is
  written beside the config. A model that fails to score fails the command; nothing is
  recorded in its place.
- **Registering** (`--register`, optionally `--org <slug>`): the bundle is exported
  (below), written, checked by `check_bundle` as any registration checks it, and the
  val split is scored by the scorer the registry builds from those bytes (the worker's
  code: checksum, family, members, runtimes). A copy is kept in
  `var/artifacts/<sha256>.zip` (ignored by git, untouched by `just reset`). Then one
  transaction registers the candidate, with the headline figures and the id (chosen
  first) of the run about to be recorded, and then records that run, its
  `artifacts.bundle_sha256` the bundle's as built and verified (never an option:
  promotion evidence binds to it, ADR-0030) and its `registered_model` the candidate,
  so the model's runs list the run that trained it. A name and version the owner
  already has is refused before anything trains.
- **Thesis models are the project's.** A trained model belongs to whoever owns the data
  that trained it (question 7). `train` reads files in the repository, the project's
  synthetic datasets (the frozen benchmark, `wts-calls`), so `--register` alone
  registers the project's candidate (`register_project_candidate`: `org` null, written
  as the system, no audit event, logged by id) and its run stays a project run,
  exported beside the config. With `--org <slug>` the candidate is that
  organization's (`register_candidate` as the system actor `train`) and its run the
  organization's, never exported. `modelregistry/0008_project_candidates` lets a
  project version of a bundle family start its history as a `candidate`
  (`intentguard_model_status_promoted()`; the built-ins still start `active`), and
  `model_status enable` returns any trained version to `candidate`, a built-in to
  `active`. A project candidate never decides: `promote` finds only the organization's
  own versions (404), `resolve_model` and the policy form offer only active models, and
  ingest refuses it. Every organization lists it (`models_list`, the Models screens) as
  a candidate the organization does not own, labelled "Built-in" by today's screens,
  with no promote or demote button. Names are reserved both ways: an organization's
  model takes no name the project's rows hold, and the project's trained model takes no
  name an organization's model holds.
- **Restoring a project candidate.** A database that lacks the project's trained model
  (after `just reset`) gets it back from its kept bundle with `manage.py model_import
  var/artifacts/<sha256>.zip --project --name <slug> --version <text> --run <id>`, as
  the system: `--run` is required, a project val run whose `artifacts.bundle_sha256` is
  these bytes (its train run, imported first), so the project publishes only a model a
  recorded run measured; only a trained bundle under a name no built-in or
  organization's model takes registers. Importing a run links its trained model only
  when the registered row's checksum is the run's `artifacts.bundle_sha256`. The H1
  bundles are not committed, so a fresh database still takes every run: `import_runs`
  imports a run whose model is missing unlinked, with a warning that names the model
  to restore, and never refuses it; it imports again as the same run, and an export
  names a trained model from the run's recorded name and version, linked or not, so a
  re-export is byte for byte the committed file (rows are append-only: a run imported
  unlinked stays unlinked, one imported after the restore links).
- **Evaluating a trained model.** An `eval` entry names a registered trained model by
  its name and `version` (`experiments.services.entry_models`): the project's, or with
  `run_experiment --org <slug>` the organization's or the project's, never another
  organization's. It must be a bundle family, not disabled, without a prompt style. Its
  bundle is fetched into the model cache and hashed against the row, and the registry
  checks it again on the bytes it parses; the run records that verified checksum as
  `artifacts.bundle_sha256` and names the version (`registered_model`). The test-split
  guard, the final and reproduction rules apply unchanged, per owner: an organization's
  first look at test items is its own (its advisory lock and partial unique index are
  keyed by the owner). A project run is exported beside its config (H1's runs under
  `experiments/h1/results/`); an organization's run stays in its database and is the
  `eval` run a promotion names. A `train` run is never promotion evidence.
- **The H1 interface.** A config under `experiments/<name>/` with `kind = "train"`:

  ```toml
  name = "h1-setfit-minilm-i20-s0"
  kind = "train"
  seed = 0                      # the bootstrap's, as in every run

  [dataset]                     # the dataset version and its folder
  name = "wts-synthetic"
  version = 1
  path = "datasets/synthetic"

  [model]                       # the run's and the candidate's name and version
  name = "wts-setfit-minilm"
  version = "i20-s0"

  [train]
  rung = "setfit"               # tfidf | setfit | finetune
  base_model = "all-minilm-l6-v2"   # or "paraphrase-multilingual-minilm-l12-v2"
  num_iterations = 20
  seed = 0
  ```

  Defaults: `epochs` 1 (3 for `finetune`), `batch_size` 16, `learning_rate` 2e-5 (3e-5
  for `finetune`), `warmup_proportion` 0.1, `head_c` 1.0, `quantize = "auto"`; `tfidf`
  takes `ngram_max`, `sublinear_tf`, `min_df` and `c`. Unknown keys are refused, and a
  model may not take a built-in's name. `[policy]` is the band the val run labels with,
  as in an `eval` config. H1 selects the base model, the iterations and the seed on val
  across such configs; only the chosen one is trained again with `--register`, and an
  `eval` config under `experiments/h1/` scores it on val and then, with `--final`, on
  test:

  ```toml
  [[runs]]
  model = "wts-setfit-minilm"
  version = "i20-s0"
  split = "val"

  [[runs]]
  model = "wts-setfit-minilm"
  version = "i20-s0"
  split = "test"
  ```

### ONNX in the worker
- **Export.** The encoder and its pooling are one module, exported with
  `torch.onnx.export(..., dynamo=False, opset_version=17)`: inputs `input_ids` and
  `attention_mask`, int64, with dynamic batch and sequence axes, one output, the pooled
  embedding. The head stays numbers in `head.json`. A bundle is `manifest.json`,
  `model.onnx`, `tokenizer.json` and `head.json` (ADR-0030's members); the manifest's
  configuration names the trainer, the config's path and hash, the commit, the dataset
  version and checksum, the items and those left out, the settings, the packages and the
  export's checks.
- **Parity**, recorded in the run and the manifest: every train and val text is scored
  one at a time, as the worker scores, by torch and by the fp32 graph under the same
  head; the labels (the most probable one, and the policy band's) must be equal and the
  probabilities within 1e-4, or the export is refused.
- **int8.** A base model that asks for it (the multilingual one) is quantized with
  `onnxruntime.quantization.quantize_dynamic` (QInt8 weights) and stored int8 only when
  its val labels equal the fp32 graph's; how far its probabilities moved is recorded
  either way, and otherwise fp32 is stored. `quantize = "never"` keeps fp32. The labels
  are compared on the training machine (this ARM laptop), and the run records its CPU
  (`checks.quantization.gated_on`): int8 kernels differ by CPU, and an x86 worker's U8S8
  path (no `reduce_range`) can saturate where ARM's does not, so an int8 bundle's val
  labels are worth measuring again on the serving CPU with an `eval` run before it is
  promoted. The rule stays: int8 for the multilingual model only, and only when the val
  labels are equal.
- **The scorer** (`scoring/onnx_classifier.py`). onnxruntime and tokenizers are imported
  lazily in `Scorer.load()`, after the bundle's SHA-256 was verified on the bytes read
  and its manifest names the family the version was registered with. The bundle is
  hostile, as ADR-0030's are: `head.json` is bounded before it is parsed (at most 6
  arrays, 1 object and the commas three rows of 4,096 numbers need) and checked field by
  field (the three labels once each, rows of one width, finite numbers at most 1e6
  across, a token budget of 8 to 512). `model.onnx` must be the protobuf ONNX format: an
  ORT-format flatbuffer (`ORTM` at bytes 4 to 8), which onnxruntime also loads, is
  refused. In the protobuf format a graph whose bytes hold `location` anywhere is
  refused: that is the key by which an initializer names an external data file, and a
  protobuf stores a string as its bytes, so the byte scan is sound for that format only,
  which is why the other one is refused outright. The graph must take `input_ids` and
  `attention_mask` (and `token_type_ids`, fed zeros) as int64 and give one float32 row
  per text, its width declared and equal to the head's (a wider float could carry
  finite values whose sums overflow). The graph is loaded from bytes (onnxruntime 1.31
  then refuses external data outright; a graph loaded from a path reads the file it
  names: checked at this slice's pre-flight). The head is applied with plain arithmetic,
  a softmax of `coef . embedding + intercept`; the score is the expected interest
  `p(INTERESTED) + 0.5 p(UNCERTAIN)`, and an embedding, a score or a probability that is
  not a finite number, an overflow included, is `NonFiniteScoreError` (ADR-0030's path:
  an opt-out takes the cap, other text fails).
- **Runtime failures are the model's.** tokenizers is Rust: a hostile or odd
  `tokenizer.json` can make it panic (`pyo3_runtime.PanicException`, a `BaseException`
  that every `except Exception` lets through), at load (an empty Precompiled charsmap)
  or on one text (a Split on `(a+)+$` hits Oniguruma's retry limit on a long run of
  `a`). Around the tokenizer and the session the scorer turns an `Exception`, and the one
  allow-listed `BaseException`, the panic (`scoring.protocol.is_runtime_panic`: module
  `pyo3_runtime`, name `PanicException`), into `BundleError` at load and a fixed-title
  `ScorerError` at scoring, never the runtime's message; every other `BaseException` (an
  interpreter's exit, a cancellation, a group of them) goes up as it is. The worker's job
  scorer (`modelregistry.services.serving`) does the same for any scorer, logs the
  failure by type alone and raises without the chain (a panic's message may quote the
  text it choked on), and treats a model's failure on a text as unavailability for the
  guards (`ModelFailedOnTextError`, a `ScorerUnavailableError` stored as
  "ModelFailedOnTextError: The model failed to score"): an opt-out holding that text is
  still decided at the cap, any other text fails after its retries and its batch
  completes. A research run scores with the model itself and fails on such a text.
- **Registration loads it once.** `check_bundle` parses `head.json`, scans the graph,
  and has the worker's runtimes load the tokenizer and the graph and check the declared
  width (`onnx_classifier.check_runtime`), so a bundle the worker could never load is
  refused before it can be promoted. Registration runs on the command line only
  (`model_import`, `train --register`, `seed_demo`; there is no upload endpoint), so the
  API server still loads no runtime. A text that makes a loaded tokenizer panic can only
  be found by scoring it.
- **The fixture.** `tests/fixtures/onnx_classifier/` holds a one-layer BERT of eight
  dimensions (about 30 KB), its word-level tokenizer and a head, built by
  `build.py` with the `train` group through the export code above, and the
  probabilities torch gave, so `test_onnx_classifier.py` and `test_onnx_candidate.py`
  check the worker's scorer against torch in CI, which has no torch.

### Calibration
- **One per model version and prompt style, never replaced.**
  `modelregistry_calibration` (`modelregistry/0007`; append-only by trigger, every FK
  `PROTECT`) holds `model_version`, `prompt_style` (`''` for a model that takes none),
  `method` (`isotonic`, `platt`), `params` (the numbers applied), `fit` (the dataset's
  name, version and checksum, the split, `n`, the folds and seed of the figures, and
  what was left out, as plain values), `metrics` and `run_id` (a plain id: `experiments`
  sits above the registry). `(model_version, prompt_style)` is unique: to calibrate
  again, register a new version from the same bundle. A CHECK holds the params to the
  method's shape (with `COALESCE`, since a missing member is NULL and a CHECK lets NULL
  through), and the service checks them with the code that applies them before it
  writes.
- **Who owns one.** Its model version's owner, which `trg_calibration_owner` holds at
  insert (`calibration_owner`): a built-in's calibration is the project's, fitted on the
  project's data by a project run, and every organization reads it with the model; a
  project trained model's is the project's too; an organization's model's is that
  organization's (a model trained on one organization's data serves only it), fitted by
  a run of its own (`run_experiment --org <slug>`) on data it may read. The run that
  fits a calibration is its model's owner's (`check_fit`, in `record_calibration`, the
  one writer): an organization never calibrates a built-in or a project model, and an
  organization's import of a project calibrate run's export is refused whole, since it
  would write the project's calibration, which every organization's worker uses, from a
  run only that organization reads. The registry never takes the run on its caller's
  word: the experiments slice connects a run reader at start-up (`connect_run_reader`,
  as promotion's evidence reader), and a calibration is written only for a recorded
  `calibrate` run of that version and style whose owner and split are the ones given and
  meet `check_fit`; with no reader connected, none is written. Only the command line
  writes one, as the system, in the run's transaction; an organization's trail records `model.calibrated` (method,
  style, calibration and run ids). A project calibration never takes `--allow-dirty`:
  it is permanent and shared.
- **The `calibrate` config.** `kind = "calibrate"`; each entry names a model as an
  `eval` entry does (a built-in by name, a trained model with its `version`), a split
  and a `method`; `[calibration]`
  sets `folds` (2 to 10, default 5) and `bins` (default 10). `run_experiment` runs it
  (`experiments.services.run_calibration`): the tree checks, the dataset's registration
  and checksum, then every entry checked before anything is scored. The fit split is
  never test (the config refuses it, and `--final` with it) and is data the model did
  not train on: train for a built-in, which never trained on a dataset; val for a
  trained model, which trained on train (`check_fit` holds an import to it too). A
  version and style already calibrated are refused (409 `calibration_exists`, naming
  the run) before scoring: a trained model is calibrated again as a new version from
  the same bundle, and a built-in, which has no bundle, only as a new version a build
  ships. Each entry scores
  its split through the worker's pipeline, fits, and records in one transaction a
  `calibrate` run (purpose `selection`, its keys with the method) whose metrics carry
  the calibration block, and the calibration row. A model that fails, or a split too
  small for its folds, fails the entry and records nothing. A project run's export is
  written beside the config; an organization's run stays in its database.
- **The fit** (`scoring/calibration_fit.py`, scikit-learn imported inside the fit, an
  edge the ADR-0006 contract ignores). Only the items the model judged are fitted: a
  guard's score is a rule's and is never calibrated. `isotonic` fits the label as a
  number (INTERESTED 1, UNCERTAIN 0.5, DISENGAGED 0) with `IsotonicRegression(y_min=0,
  y_max=1, out_of_bounds="clip")`: the calibrated value is the expected interest at that
  score, the scale a three-label score already uses. `platt` fits stop-or-continue
  (INTERESTED and DISENGAGED; UNCERTAIN left out) with a one-feature logistic regression
  without regularization (`C=inf`), on Platt's targets `(n+ + 1)/(n+ + 2)` and
  `1/(n- + 2)` given as sample weights: a small split is often separable (the baseline's
  train split is), and on 0/1 targets the coefficient would run off. A Platt fit that
  stops at its iteration cap without converging is refused, never stored (a test holds
  the fit to a scipy reference of Platt's method on separable items). The stored numbers
  are rounded to six digits before anything uses them. The block records what each
  label was fitted as (`targets`) and which labels its figures score
  (`scored_labels`): isotonic fits UNCERTAIN as 0.5, yet its before and after figures,
  like Platt's, score the stop-or-continue items only.
- **Honest figures.** The "after" scores are out of fold: the items are dealt to the
  folds within each label in an order the seed fixes, each fold is predicted by a fit on
  the others, and the calibration stored is the fit on every item. The Brier score and
  the expected calibration error (ten equal-width bins), before (the raw score) and
  after, are over the stop-or-continue items the model judged, each with a seeded
  bootstrap interval, with the reliability tables (each bin's count, mean prediction and
  observed share, before and after). Every number follows from the run's rows (their
  scores rounded as a run stores them) and the settings the block records (held to a
  config's bounds: at most 10 folds and 50 bins), so `import_run` computes the block
  again, refuses an export whose block differs, and
  gives the calibration back to its version when the version has none for the style.
- **Applying it** (`scoring/calibration.py`, plain arithmetic, in the ADR-0006
  contract): isotonic clips a score to the knots' range and interpolates linearly, as
  `IsotonicRegression(out_of_bounds="clip").predict` does from `X_thresholds_` and
  `y_thresholds_`; Platt is `1/(1 + exp(-(a x + b)))`, computed without overflow. A test
  holds both to scikit-learn's predictions over random fits (hypothesis), and isotonic to
  monotone and bounded.
- **The policy's score kind.** `catalog_policy.score_kind` (`catalog/0005`, `ADD COLUMN
  ... DEFAULT 'raw'`: no row version written, so the append-only trigger never fired):
  `raw` (as before) or `calibrated`. A version on `calibrated` names its model
  (`model_version_id`), so it never leans on whichever model is the default, and needs
  that model's calibration for its own prompt style, the one it scores with when a
  request names none: refused 422 (`score_kind`) otherwise. `policies_create` takes it,
  `PolicyOut` shows it, and `policy.version_created` shows its change.
- **The worker.** `process_communication` reads the scoring version's calibration for
  the prompt style it scores with, and the pipeline applies it to every score the model
  gives for a text it judges: `communications_assessment.calibrated_score` (a column
  since `0001`, never written before) is written whenever one exists. The band and the
  threshold read the score the policy names; the assessment's label and the input's
  `score_used` are that score, and `decisions_decisioninput.score_kind` (`decisions/0006`,
  `ADD COLUMN ... DEFAULT 'raw'`) says which. `decisions_decision.aggregate_score` stays
  on the raw model scale always: the dashboard's average and both decision exports carry
  the raw score, and the decision's inputs (`score_used`, `score_kind`) say which score
  decided. A guard decides as before: its score is never calibrated and its input is
  `raw`.
- **A calibrated policy that meets an uncalibrated version.** When the policy reads
  calibrated scores and the version that scores has no calibration for its style, the
  assessment keeps the model's own verdict (its raw score through the policy's band, as a
  raw policy would read it, and the raw score), so a labelled example written by the
  review records the model's real label; only the decision goes to review, and its input
  says why with a code, never text (`review_reason`): `calibration_missing` when the
  version that scored is not the policy's model (a call ingested under an earlier policy
  version and queued across the rollout, or a request that named another model), and
  `calibration_missing_for_style` when it is the policy's model, calibrated for its own
  style, but not for the style the request named. The job never fails for it: a rollout
  of a calibrated policy must not fail every call and batch record queued under the
  model before it, and a band set on calibrated scores never decides on a raw one. The
  fallback is never silent: the worker logs `scoring_sent_to_review` (the communication,
  decision, model version and policy ids and the code), counts it in
  `intentguard.scoring.review_reasons` (attributes task and outcome, the code; never an
  organization), and the review queue item carries the code (`QueueItemOut.review_reason`)
  so a reviewer sees why.
- **No new lock.** Calibrations are append-only and unique per version and style, so a
  calibration read once is the one that exists at commit: the worker reads it before
  its write transaction, and `add_policy_version` checks it, without a lock. ADR-0030's
  lock order and the version's fair queue are unchanged.
- **The API.** `models_list` reports `calibrated` (a calibration for the version's
  default prompt style: a zero-shot model calibrated only for `literal` reads false); `models_get` carries `calibrations` (one per style: method, params, fit,
  metrics, run id) for the model page's calibration card; `experiment_runs_get` carries
  a `calibrate` run's `calibration` (method, settings, params, `n`, what was left out,
  the figures and the reliability tables), typed in the schema, and `metrics` keeps it
  too. A calibration is seen exactly when its model is.
- **Consequences of these choices.** Calibrated scores are probabilities only in the
  sense the method gives: isotonic's is the expected label value, Platt's the chance of
  INTERESTED among stop-or-continue items. On the frozen benchmark a built-in fits on 16
  train items (Platt on 9): the intervals are wide, and the out-of-fold figures say so.
  Calls settled on an uncalibrated model under a calibrated policy cost reviewers time
  rather than failing; the review queue shows the code that says why.

## Consequences
- The SetFit method is ours to keep correct: a library update cannot move a number, and
  a seed repeats on the machine that trained, weight for weight (the run records the
  SHA-256 of the head's numbers and of the tuned encoder's state), and a probed
  configuration trains exactly as an unprobed one (`test_setfit_training.py`, opt-in
  with `IG_TEST_TRAINING=1`). Across machines a float's last bits may differ; a bundle's
  checksum, not its recipe, identifies a version.
- The default SetFit configuration on the frozen benchmark measured 0.12 s per step
  over 20 probed steps, 40 steps planned, about 5 s of tuning on this laptop's CPU; on
  `wts-calls` v0 (72 training items once its 24 guard items are left out, longer texts)
  0.86 s per step, 180 steps, about 156 s predicted. The probe stays the gate for larger
  grids, datasets and the multilingual model.
- An int8 bundle is about a quarter of the fp32 one; on MiniLM-L6 after a short tuning
  the val labels moved (largest probability move 0.03), so fp32 would be stored there.
- Training packages never reach the worker or the image, so a trained model always
  reaches the worker as a bundle; a model trained on another machine comes back through
  `model_import`.
- A graph is native input onnxruntime parses: the checksum and the scan above bound
  what it may name, not what its operators compute (a graph can still be slow or ask
  for much memory). Only `research.manage` registers, and only from the command line.
- The kept copies under `var/artifacts/` are never pruned.

## Alternatives rejected
- **The `setfit` package**: unpinnable on these versions, an unseeded sampler, the wrong
  revision loaded, and skl2onnx for its exporter.
- **optimum's exporter**: it pins transformers below 4.58.
- **The dynamo exporter** (`dynamo=True`): not needed for an encoder this size, and the
  TorchScript exporter's graph is the one the parity checks were measured on.
- **The head inside the graph**: numbers in JSON keep the head readable and checkable,
  and one formula scores SetFit and `finetune` heads alike.
- **LoRA, MPS**: the encoders are small enough to train whole on the CPU, and a stored
  model is trained with fixed seeds on the CPU.
