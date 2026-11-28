# 11 - Phase 4 plan: models and decision intelligence

Status: plan · Date: 2026-11-21 · Base: `main` at `426d3fc` (Phase 3 complete) · Scope and exit criteria: `05-roadmap.md`, Phase 4

## Overview

Phase 4 builds the research deliverables on the product's own data paths.
Researchers grow labelled data with two annotators, train and calibrate small
models on a laptop, and watch a candidate score live traffic beside the active
model before anyone promotes it. Campaigns decide over calls, emails and
feedback forms together, with thresholds chosen by cost. An organization may
add an LLM scorer with its own key, after explicit consent. Every reported
number comes from a recorded run.

It ships as thirteen slices. Each takes one session and ships on its own:
migrations, API, regenerated client, UI, tests, docs and a green CI.

The rules that run through the plan:
- **A number is a run.** Every figure in a report, a doc or the thesis names a
  row of `experiments_experimentrun`. The row holds its config file and hash,
  its dataset version and checksum, its commit and its per-item rows. A JSON
  export of the row is committed under `experiments/`, so `just reset` loses
  nothing.
- **The test split is opened once per configuration.** Selection, calibration
  and threshold choice use train and val. A test run needs a recorded val run
  behind it. The registry refuses a second first look, and every report counts
  the looks.
- **One scoring path.** A trained model, an LLM and a shadow candidate all go
  through `scoring.pipeline.assess`: guards first (ADR-0012), the campaign's
  policy band after. A scorer returns a score and its evidence parts only.
- **A candidate never decides.** Only an `active` model version writes
  assessments that feed decisions. A candidate writes shadow assessments, in a
  table no decision can reference.
- **Text leaves the system only with consent.** Sending a transcript to any
  LLM endpoint needs the organization's recorded consent for that host. What
  is sent is the customer's turns, with phones and emails masked.
- **No slice spends money.** No test, journey or build step calls a paid API
  or creates a cloud resource. A run against a real provider is a separate
  step that needs the product owner's key and approval.
- **The laptop is the compute budget.** Training must finish on an Apple M4
  CPU with 16 GiB of memory. What does not fit is reported as not run.
- **History stays append-only.** A decision changed by late data is a new
  engine version that names the one it supersedes. Policy versions, runs,
  promotions, annotations and consents are rows that are never updated.
- **A null result is a result.** Each hypothesis ends as supported, not
  supported or inconclusive, with its interval. A dataset too small to tell is
  reported as too small to tell.

The estimate is about 33 engineer-days, against the roadmap's 4-6 weeks.
Question 20 lists what to cut if six weeks is firm.

Exit criteria from 05, with the labels used below:
- **EC1**: every H1, H2 and H3 number in the thesis is reproducible from a
  config under `experiments/` and a run row with data version and commit
  (EC1a for H1, EC1b for H2, EC1c for H3). The roadmap calls the table
  `experiment_runs`; it is `experiments_experimentrun`.
- **EC2**: the spec's decision-engine test list passes: single call, call +
  email, all three, missing channels, no channels, conflicting, boundary,
  review, late data, opt-out.
- **EC3**: model promotion from candidate to active is a recorded, reversible
  action.
- **EC4**: null or negative results are reported as such; no claim without a
  measurement.

The hypotheses, as the prototype's spec defines them. That spec is used for
these definitions and for the vocabulary of channels, windows, readiness,
cutoffs and late data, and for nothing else:
- **H1**: a model fine-tuned for this task improves disengagement
  classification over a general baseline, particularly on polite deflection.
- **H2**: a threshold chosen with an explicit cost function lowers expected
  decision loss compared with a threshold chosen for accuracy. The loss is
  `L = C_FS * N_FS + C_FC * N_FC`, normalized per evaluated customer.
- **H3**: weighted or learned fusion of channel scores improves decision
  quality over simple averaging under the tested patterns of missing channels.

Versions this plan relies on:
- In `uv.lock`: scikit-learn 1.9.1 and scipy 1.18.1 (Platt and isotonic fits),
  numpy 2.5.4, onnxruntime 1.31.1 and tokenizers 0.23.3 (the `ml` extra;
  trained models run on them), huggingface-hub 2.4.0 (pinned base models),
  httpx 0.28.1 (a runtime dependency already; the OpenAI-compatible adapter
  and its `httpx.MockTransport` tests need nothing else), cryptography 50.0.2
  (installed today through `pyjwt[crypto]`; declared directly in 4.10),
  Procrastinate 3.10.0, Django 6.1.2 (`UniqueConstraint(nulls_distinct=False)`).
- Not in the lock. `uv pip compile` resolved them for Python 3.14 on macOS
  arm64 on 2026-11-21: torch 2.11.0, sentence-transformers 6.3.0, setfit
  1.2.0, transformers 5.23.0, onnx 1.23.2. They enter in 4.3 as a `train`
  dependency group, never as an extra: CI and `just install` run `uv sync
  --all-extras`, which would install an extra on every machine and runner.
- The standard library reads experiment configs (`tomllib`) and `.eml` files
  (`email`, `html.parser`). No config, mail or chart library is added.
- Provider SDKs (`anthropic`, `google-genai`) arrive only in 4.11, as 03
  decided. Ollama exposes `response_format` with a JSON schema, `seed` and
  `temperature` on `/v1/chat/completions`, and no `tool_choice`, so the first
  adapter asks for structured output through `response_format` alone.

## Checked against the code

Facts read from `main` at `426d3fc`. Where the roadmap, 04 or the spec says
otherwise, the code wins.

| Topic | What the code holds | Consequence |
|---|---|---|
| Frozen benchmark | `datasets/synthetic/wts_benchmark.jsonl`: 62 items with `id`, `scenario`, `expected`, `text`. `manifest.json`: version 1, seed 42, splits 22 train / 17 val / 23 test. Labels: 31 UNCERTAIN, 17 DISENGAGED, 14 INTERESTED. Every item is a call with `Agent:` and `Customer:` turns. The manifest has no checksum and no test pins the files' bytes | 4.0 registers the two files and pins their SHA-256 in a test. The folder is still never written |
| Splits | Train 7 INTERESTED / 6 DISENGAGED / 9 UNCERTAIN, val 3 / 5 / 9, test 4 / 6 / 13. Polite deflection: 3 / 3 / 4, all UNCERTAIN. The guards decide 6 train items, 4 val and 4 test | H1 rests on 23 test items, 4 of them polite deflection. H2's threshold choice rests on 6 val items: 8 have a stop-or-continue label, and the opt-out guard decides 2 of them |
| Channels in the data | Calls only. No email, no form, no customer, campaign or window fields | H3 has no data in the frozen benchmark. 4.9 needs a new dataset |
| Hinglish | One code-mixed item, `wts-048`, in the test split. `wts-047` (val) has one Hindi interjection. No Devanagari, no language field. `varied_style` is 8 items (3 / 2 / 3) of terse, verbose, indirect and Hinglish calls | Per-style accuracy cannot be reported from the benchmark. 4.12 needs a new dataset |
| `manage.py eval` | Scores a split with `scoring.benchmark.evaluate` (the worker's pipeline) and prints accuracy, macro F1, false stops, false continues, review rate and per-scenario accuracy. `--save` writes a run. The default split is `test`, and `--threshold`, `--review-low` and `--review-high` apply to any split | Nothing stops tuning on test. 4.0 changes the default and guards the test split |
| Runs | `experiments_experimentrun`: global and mutable. `name`, `model_name`, `model_version`, `prompt_style`, `dataset` ("synthetic"), `dataset_version` ("1"), `split`, `params`, `metrics`, `rows`, `created_by` | No commit, config or checksum: EC1 cannot hold today |
| Model registry | `modelregistry_modelversion`: global. `name`, `version`, `kind` (sklearn/onnx/hf/llm), `label`, `prompt_styles`, `artifact_uri`, `config`, `metrics`, `status` (active/disabled), `is_default`. Two rows, mirrored from `scoring.registry.SPECS`. `artifact_uri`, `config` and `metrics` are never written. The registry caches one scorer per name and prompt style | No candidate status, no owner, no artifact, no second version of a name |
| Labelled examples | `datasets_labeledexample`: org-scoped, append-only. Label, source (review/override/annotation/synthetic), annotator, origin, consent, text hash, the model's label and score. Never the text. Written only by reviews | The table already allows `annotation` and `synthetic` sources |
| Decision engine | One engine version per scored communication, from that one assessment, in window `default`. `domain.decisions.decide` takes one label and one score. The engine never sets `supersedes`. `customer_campaign_status` reads window `default` | Fusion, windows and late data are all new. 04's "pure function of assessments, policy, availability and window" is the plan, not the code |
| Policy and campaign | `catalog_policy` has `cost_false_stop`, `cost_false_continue`, `fusion` (average/weighted/learned) and `config`. `catalog_campaign.window_policy` is per_communication/monthly/rolling_30d, set at creation and never updated. The API takes all of them and the web forms offer them. Nothing reads them | The controls exist and do nothing. 4.5 and 4.7 make them real |
| Channels | `communications.Channel` is `call`, `email`, `chat`, `form`. Ingest accepts all four as text. There is no `.eml` reader | The roadmap's "feedback" channel is `form` here. No rename |
| Calibration | `communications_assessment.calibrated_score` exists and is never written | 4.3 fills it |
| Guards | English patterns only. The opt-out guard still calls the model, to cap its score at 0.15. The bare-reply guard counts `[a-z]+` words, so a Devanagari-only reply always abstains | An LLM scorer would receive opt-out transcripts: 4.10 stops that. 4.12 extends the guards |
| Organization | `training_consent`, `data_origin`, `mask_pii`, `retention_days`. No LLM consent flag (the Phase 1 scope listed one). No credentials table: 04's `org_credentials` row is a plan | 4.10 adds both |
| Image and CI | `.dockerignore` leaves `datasets/` and `experiments/` out of the image. CI and `just install` run `uv sync --all-extras`. The `ml` extra is huggingface-hub, onnxruntime and tokenizers | `eval` and `train` run from a checkout. Training packages stay out of the image |
| Demo data | `cli/demo/credit_cards.jsonl`: 42 calls with scenario and expected label. Its README says they are never used to train, tune or report | They stay demo data |
| This laptop | Apple M4, 10 cores, 16 GiB, 7.3 GiB of free disk on 2026-11-21. Ollama 0.33 is installed with local models (the smallest chat model, `llama3.2`, is 2.0 GB). A local OpenAI-compatible server already listens on 8080 | A local provider needs no new tool and no download. It stays opt-in. Disk is the tightest limit |

04 lists Phase 4 endpoints and one table as plan rows. This plan replaces
them, and each slice updates 04 when it lands:
- `POST /models/{id}/activate` becomes `models_promote` and `models_demote`
  (4.2).
- `GET /datasets` and `POST /datasets/{id}/examples` become the dataset and
  annotation endpoints of 4.0 and 4.1. `GET /experiments` and `GET
  /experiments/{id}/runs` become `experiment_runs_list` and
  `experiment_runs_get` (4.0).
- `POST /decisions/{id}/recompute` stays, as `decisions_recompute` (4.8).
- `org_credentials` becomes `orgs_providercredential` (4.10).

## Slices

| Slice | Name | Goal | Depends on | Days |
|---|---|---|---|---|
| 4.0 | Research foundations | Runs carry config, data version, checksum and commit. File datasets are registered and the frozen benchmark is pinned. The test split is guarded in code | 3.4 | 2.5 |
| 4.1 | Annotation and dataset versions | Two blind annotators per item, agreement statistics, adjudication. Dataset versions with manifest, checksum and leakage checks. Export of synthetic versions to files | 4.0 | 3 |
| 4.2 | Model registry, artifacts and promotion | Organization-owned model versions with checksummed artifacts. Candidate to active as a recorded, reversible action. A policy version names its model | 4.0 | 2.5 |
| 4.3 | Training, calibration and H1 | `manage.py train` for TF-IDF, SetFit and a small fine-tune. ONNX bundles. One calibration per model version. The H1 runs and report. The Experiments screens | 4.1, 4.2 | 3 |
| 4.4 | Shadow scoring and comparison | Candidates score live communications beside the active model. A comparison view: agreement, confusion, per scenario, decisions that would change | 4.2 | 2 |
| 4.5 | Cost-sensitive thresholds and H2 | The cost matrix is read. Thresholds are chosen on val by expected loss. Loss, false-stop and false-continue rates are reported. A policy version records the run it came from | 4.3 | 2 |
| 4.6 | Email and feedback channels | `.eml` and feedback-form submissions parsed, ingested and scored through the existing ingest | 4.0 | 2.5 |
| 4.7 | Windows and fusion | Monthly and rolling windows. Average and weighted fusion over the channels present. `decisions_current` per pair. A later communication makes a new version. Nine of the ten spec cases end to end | 4.6 | 3 |
| 4.8 | Readiness, cutoff and late data | A window may wait for channels and is decided at its cutoff with what it has. Recompute. The tenth spec case | 4.7 | 2 |
| 4.9 | Learned fusion and H3 | A multichannel dataset, case annotation, weights chosen on val, a learned fusion, the H3 runs and report | 4.5, 4.8 | 3 |
| 4.10 | LLM scorer: OpenAI-compatible | Credentials encrypted at rest, consent per destination, the adapter, structured output with a grounded rationale, masked egress, caps | 4.2, 4.4 | 3 |
| 4.11 | More providers and backfills | Anthropic and Google adapters. Backfills as shadow jobs, and through a provider's batch API where it has one | 4.10 | 2 |
| 4.12 | Hinglish track, reports and close | A Hinglish dataset, multilingual guards and base model, per-style accuracy, the thesis-number index, phase close | 4.0-4.11 | 2.5 |
| | Total | | | 33 |

Why this order:
- 4.0 comes first because every later slice records runs and names dataset
  versions.
- 4.1 comes second because annotation takes people and calendar time. The tool
  must exist early, so labelling can run while the rest is built.
- 4.2 comes before 4.3 because a trained model needs a place to live and a
  status that keeps it from deciding.
- 4.3 comes before 4.5 because a threshold chosen by cost needs calibrated
  scores.
- 4.6, 4.7, 4.8 and 4.9 are a chain: channels, then fusing them, then waiting
  and late data, then learned weights and the H3 report. 4.9 also needs 4.5's
  loss.
- 4.10 comes after 4.4 because an LLM scorer starts as a shadow candidate,
  like any other model.
- 4.11 is optional, as the roadmap says of the LLM scorer. 4.12 closes the
  phase.

4.6 needs nothing from 4.1 to 4.5, and 4.7 and 4.8 need only 4.6. A second
engineer can take that chain in parallel, as 05 foresaw. It shares
`catalog_policy` and `decisions/services.py` with 4.2 to 4.5, so the migration
numbers below are settled at each pre-flight. If the chain runs ahead of 4.3,
4.7 fuses raw scores, and 4.3 adds the calibrated kind to both paths.

## Rules for every slice

Every rule in 09's and 10's "Rules for every slice" still holds: tenancy,
writes, audit, endpoints, permissions, privacy, property tests, jobs and the
web rules. Phase 4 adds these:

- **Layers after Phase 4.** `experiments` moves up in 4.0, because it reads
  datasets, models and assessments. `modelregistry` moves below `catalog` in
  4.2, because a policy version names a model version:

  `cli > api | worker > exports | reviews | experiments > dashboard > decisions | datasets > communications | contacts > customers | catalog > modelregistry > orgs > accounts > audit > core > scoring > domain`

  Both import-linter contracts and the layers line in CLAUDE.md change in
  those two slices. `experiments` joins the ADR-0006 source list.
- **Project rows and tenant rows.** Three registries hold rows that belong to
  no organization: `experiments_experimentrun`, `modelregistry_modelversion`
  and `datasets_dataset`. A row with `org` null is the project's: every
  organization's researchers may read it and no API write changes it. A row
  with an `org` is that tenant's alone.
  - These models extend `core.models.ProjectOrOrgModel`, and their selectors
    start with `.visible_to(org)` for reads and `.owned_by(org)` for writes.
  - Each list and detail endpoint gets two cases in
    `tests/api/test_org_isolation.py`: the project row is visible, and another
    organization's row is not.
- **Model runtimes.**
  - Training packages (torch, sentence-transformers, setfit, onnx) live in the
    `train` dependency group and are imported lazily inside
    `scoring/training/`. They are never an extra and never in the image.
  - The worker serves trained models with onnxruntime, tokenizers and numpy.
  - An artifact is ONNX and JSON only. No pickle is ever loaded: a pickled
    estimator runs code.
  - The ADR-0006 contract gains `sentence_transformers`, `setfit` and, in
    4.11, the provider SDKs as forbidden modules.
- **Research hygiene.**
  - A training or selection step never reads a test item. The dataset reader
    refuses the test split to anything but a final or a reproduction run.
  - Seeds, package versions, the device and the machine are recorded in the
    run.
  - Every metric carries its `n` and an interval. Accuracy and rates get a
    Wilson interval; macro F1 and loss a percentile bootstrap with a recorded
    seed; two models on the same items an exact McNemar test.
  - A selection run keeps metrics, not weights. Only the chosen configuration
    is trained again and stored.
  - `tests/unit/test_benchmark_harness.py` keeps reproducing the published
    numbers. Any change to `domain/` or `scoring/` runs it.
- **Provisional data.** A dataset version written or labelled by a model is
  marked `provisional`. Its numbers are printed with that word wherever they
  appear, the thesis-number index of 4.12 included, and a test checks it.
  Whether such a number may be cited is question 1.
- **Paid calls and opt-in runs.**
  - LLM adapters are tested with `httpx.MockTransport`, or the SDK's own
    transport hook, and fixture files.
  - Tests that need more than CI has are opt-in, like `IG_TEST_REAL_MODELS`:
    `IG_TEST_TRAINING=1` (the `train` group) and `IG_TEST_LLM_ENDPOINT` with
    `IG_TEST_LLM_MODEL` (a local OpenAI-compatible server).
  - A run against a paid provider is never a test. It is `run_experiment
    --allow-paid`, by hand, with the owner's key.
- **Text egress.** No code path sends communication text off the host except
  `scoring/llm/`, and only through `communications.services.llm.call`, which
  checks consent, credential and cap, masks, and records the call.
- **Jobs.** The rules of 10 hold. The priorities grow by two: recovery 200,
  interactive scoring 100, batch scoring 50, maintenance 20, batch ingest 10,
  shadow scoring 5, backfills 1. Shadow and backfill jobs run on a new queue,
  `shadow`, and never count toward a batch's completion.
- **Text homes and retention.** Phase 4 adds homes for text: an LLM's
  rationale and quotes, an email's subject, a form's answers. Each lives in
  `Communication.text` or `Communication.evidence_text`, which the purge
  already empties. Nothing textual goes into `metadata`, which is never
  purged. Every slice extends the EC5 canary
  (`tests/integration/test_retention.py`) to the text it stores. Annotation
  and adjudication notes are free text in append-only rows, like review
  notes: masked while masking is on, never purged, never in logs or audit
  payloads.
- **Privacy** (ADR-0015). A provider's error body may repeat the prompt or
  the key. It is never logged, stored or put in a span: an LLM failure is
  recorded by type, HTTP status and the provider's error code. `httpx` and
  `httpcore` join `VALUE_LOGGERS`. A secret travels in a header, never in a
  URL.
- **API.** `/api/v1` still only grows additively. No response field becomes
  nullable and no field is renamed.
- **Review.** Every slice gets a review subagent before its commit, and its
  CRITICAL and HIGH findings are fixed first. 4.2, 4.7 and 4.10 also get a
  security review: they change what may decide, how a pair's current decision
  is read, and what leaves the host.
- **Disk.** Check `df -h /` before `uv sync --group train`, before a base
  model download and before an image rebuild. Stop below 5 GiB free.

## 4.0 Research foundations

**Goal.** A run row is enough to reproduce a number: it names its config, its
dataset version with a checksum, and its commit. The frozen benchmark becomes
a registered dataset whose bytes a test pins. The test split cannot be scored
by accident.

**Exit criteria.** The ground for EC1 and EC4. No criterion closes here.

**Data model** (migrations `datasets/0003_registry`,
`experiments/0002_run_provenance`, `experiments/0003_run_append_only`; data
dictionary in the same commit).

`datasets_dataset` (`ProjectOrOrgModel`, mutable):

| Column | Notes |
|---|---|
| `org` | Null for a project dataset read from files in the repository |
| `name` | A slug, unique per owner (`nulls_distinct=False`) |
| `task` | `intent` (one text, one label) or `multichannel` (a case of several texts with one label) (CHECK) |
| `label_rule` | The annotation contract's id: `wts-label-rule-1` is `datasets/README.md`'s |
| `description`, `created_by` | |

`datasets_datasetversion` (append-only):

| Column | Notes |
|---|---|
| `dataset`, `version` | Unique together; `PROTECT` |
| `source` | `files` or `annotation` (CHECK) |
| `source_path`, `file_checksums` | For `files`: the folder, relative to the repository, and each file's SHA-256 |
| `manifest` | jsonb: the split rule, the seed and the counts by split, label, scenario, style and channel |
| `manifest_sha256`, `content_sha256` | The canonical manifest's hash, and the hash over every item's `(key, text_sha256, label, split)` in key order |
| `item_count` | |
| `provisional` | True when a model wrote or labelled any item |
| `provenance` | jsonb: who wrote the texts, who labelled them, the agreement figures |
| `leakage_report` | jsonb: each check and its result (4.1) |
| `parent` | The version it grew from, or null |
| `created_by`, `note` | |

`datasets_datasetitem` (append-only):

| Column | Notes |
|---|---|
| `version` | `PROTECT` |
| `key` | The item's id in its source (`wts-001`, or a communication's id); unique with `version` |
| `split` | `train`, `val`, `test` (CHECK) |
| `label` | The three labels (CHECK) |
| `scenario`, `style`, `channel` | Blank allowed |
| `case_key` | Groups the texts of one multichannel case; blank otherwise |
| `group_key` | What must not straddle two splits: a customer, or a case |
| `text_sha256` | Never the text |
| `communication`, `example` | Null here; set for annotated versions (4.1) |

Index: `(version, split)`.

`experiments_experimentrun` gains these columns and becomes append-only (the
trigger, `created_by` to `PROTECT`):

| Column | Notes |
|---|---|
| `org` | Null for a project run |
| `kind` | `eval`, `train`, `calibrate`, `threshold`, `fusion` (CHECK; existing rows are `eval`) |
| `purpose` | `selection`, `final`, `reproduction` (CHECK). The migration marks existing test-split rows `reproduction`: they repeated the published numbers |
| `config_path`, `config_sha256`, `config` | The file under `experiments/`, the hash of its bytes, and the parsed config |
| `config_key` | SHA-256 of what identifies the configuration: the model's identity, the pipeline and policy parameters, the dataset version. Split, purpose and time are left out |
| `commit`, `dirty` | `git rev-parse HEAD`, and whether the tree had changes |
| `data_version`, `data_sha256` | The dataset version (`PROTECT`), and its `content_sha256` as verified when the run read the data |
| `registered_model` | The model version (`PROTECT`, null) |
| `selected_by` | The val run a final run follows (self, null) |
| `seed`, `environment`, `duration_ms`, `artifacts` | `environment`: Python, platform, device and the versions of the packages that can move a number |
| `reproduced` | Null, or whether a reproduction matched the run it repeats |

Constraints: a CHECK that a `test` run is `final` or `reproduction`, and a
partial unique `(data_version, config_key)` where `purpose = 'final'`. The old
columns `dataset`, `dataset_version`, `model_name` and `model_version` stay as
readable labels.

**Processing.**
- **Configs.** A run is described by a TOML file under `experiments/<name>/`,
  read with `tomllib` and validated by a frozen Pydantic model
  (`experiments/configs.py::RunConfig`).
- **Registering data.** `manage.py dataset_register <folder> --name <slug>`
  reads a file dataset, hashes it and writes the dataset, the version and the
  items. It reads the frozen layout (`wts_benchmark.jsonl` with
  `manifest.json`) and the export layout of 4.1. It is idempotent, and it
  refuses a folder whose bytes differ from the version already registered.
  `run_experiment` registers on demand, as `resolve_model` heals the model
  registry. `manage.py dataset_verify` hashes every registered folder again
  and fails on a difference.
- **Pinning the benchmark.** `tests/unit/test_benchmark_frozen.py` pins the
  SHA-256 of `wts_benchmark.jsonl`
  (`9577ba052d8119766582c2cd17dec38ced5d49cd49e2d91edaf4f7c11cb4d2b6`) and of
  `manifest.json`
  (`845a5ac8ec6fb782bf82bd25ccc228881e1d16f9818d7a5bdef61adeec6255d8`).
- **Running.** `manage.py run_experiment <config> [--final] [--allow-dirty]`:
  1. reads the config and the commit, and refuses a tree with changes.
     `--allow-dirty` lets a selection run go on and records `dirty`; a final
     or a reproduction run never takes it;
  2. resolves the dataset version and verifies its checksum;
  3. reads the split through a reader that hands the test split only to a
     final or a reproduction run;
  4. scores through `scoring.benchmark.evaluate`, the worker's pipeline;
  5. writes the run row and its export,
     `experiments/<name>/results/<run id>.json`.
- **The test split.**
  - A final run names the val run it follows (`selected_by`), which has the
    same `config_key`.
  - There is one final run per dataset version and `config_key`. Running it
    again is a `reproduction`, which records whether it matched.
  - `manage.py eval` stays for ad-hoc scoring of train and val. Its default
    split becomes `val`, and `--split test` is refused with a pointer to
    `run_experiment`. A run saved by `eval` has no config file and can never
    be a final run.
- **The published numbers.** `experiments/benchmark/phase1-parity.toml` holds
  the eight published rows (baseline and zero-shot `direct`, `literal` and
  `role`, each on val and on test) with their accuracy, macro F1, false stops
  and review rate from `docs/benchmark-results.md`. The first time it runs in
  a database it records the test rows as the final runs of 2026-10-30, each
  following its val row. After that it reproduces them, and fails on any
  difference. The zero-shot rows need the cached model and are skipped with a
  notice without it.
- **Durable records.** `manage.py export_runs` and `import_runs` write and
  read the JSON exports, ids kept. An export carries the registry record of
  its dataset version (manifest, checksums and item hashes), so a fresh
  database gets its runs and their dataset versions back.
- **Layers.** `experiments` moves up beside `reviews` and `exports` in this
  slice, and `core.models.ProjectOrOrgModel` arrives with it.
- **Statistics** (`scoring/stats.py`, pure): `wilson_interval`,
  `mcnemar_exact`, `bootstrap_interval`, `brier`,
  `expected_calibration_error`. `scoring.benchmark.metrics` gains
  `false_stop_rate`, `false_continue_rate`, `intervals` and `by_style`; its
  existing keys keep their names and values.

**API.** Read-only, `research.manage`, session only, the `read` throttle.

| Operation | Endpoint | Notes |
|---|---|---|
| `experiment_runs_list` | `GET /experiments/runs` | `name`, `kind`, `split`, `purpose`, `model`; newest first, keyset |
| `experiment_runs_get` | `GET /experiments/runs/{run_id}` | With the per-item rows: ids, labels and scores, never text |
| `datasets_list` | `GET /datasets` | |
| `dataset_versions_list` | `GET /datasets/{dataset_id}/versions` | |
| `dataset_versions_get` | `GET /datasets/versions/{version_id}` | The manifest, checksums and counts |

No screen in this slice. The admin lists runs and versions read-only; the
screens come with 4.1 (datasets) and 4.3 (experiments).

**Tests.**
- `tests/unit/test_benchmark_frozen.py`: the two checksums.
- `tests/unit/test_stats.py`: worked values; with hypothesis, an interval
  holds its estimate, stays in [0, 1] and narrows as `n` grows.
- `tests/unit/test_run_config.py`: every config under `experiments/` parses;
  unknown keys are refused.
- `tests/integration/test_dataset_registry.py`: registering twice changes
  nothing; one changed byte refuses; the items equal the manifest; a project
  dataset is visible to two organizations.
- `tests/integration/test_run_experiment.py`: the row carries the config hash,
  the data version, the checksum and the commit; an export imports back equal.
- `tests/integration/test_test_split_guard.py`: the test split is refused
  without `--final`; a final run is refused without its val run; a second
  final run is refused; a reproduction records a match and a mismatch; `eval
  --split test` is refused.
- `tests/integration/test_eval_command.py`, updated. The generic
  `test_append_only.py` finds the new triggers.
- `tests/api/test_experiments_api.py`: roles, the two isolation cases per
  endpoint, no text in any payload.
- `tests/unit/test_benchmark_harness.py`, unchanged and green.

**ADR-0028** "Experiment runs and dataset versions": project rows and tenant
rows; a run is evidence; the test-split rule; file datasets and their
checksums; the committed export as the durable record.

**Open questions.** 3.

## 4.1 Annotation and dataset versions

**Goal.** Two people label the same communication without seeing each other's
label or the model's. The tool reports how often they agree. A third look
settles a disagreement. A frozen selection of the results is a dataset version
with a manifest, a checksum and a leakage report.

**Exit criteria.** Ground for EC1 and EC4: a citable number needs data that
people labelled, with their agreement reported.

**Data model** (migrations `datasets/0004_annotation`,
`datasets/0005_annotation_append_only`).

| Table | Columns | Notes |
|---|---|---|
| `datasets_annotationtask` | `name`, `label_rule`, `instructions` (at most 4,000 characters), `status` (`open`, `closed`), `selection` (jsonb: the filter and seed that chose the items), `created_by`, `closed_at` | `OrgScopedModel`, mutable |
| `datasets_annotationitem` | `task` and `communication` (`PROTECT`), `kind` (`communication`; `case` arrives in 4.9), `position`, `state` (`open`, `agreed`, `disputed`, `adjudicated`, `unavailable`) | Mutable. Unique `(task, communication)`; index `(task, state, position)` |
| `datasets_annotation` | `item`, `annotator` (user), `annotator_role`, `label`, `scenario` (one of the benchmark's eight, or blank), `style` (`plain`, `terse`, `verbose`, `indirect`, `hinglish_roman`, `hinglish_devanagari`, or blank), `note` (at most 1,000 characters) | Append-only. Unique `(item, annotator)` |
| `datasets_adjudication` | `item` (one-to-one), `adjudicator`, `label`, `scenario`, `style`, `note` | Append-only |
| `datasets_labeledexample` | gains `annotation_item` (`PROTECT`, null), `scenario`, `style`, `agreement` (`unanimous`, `adjudicated`, or blank for a review's example), `scope` (`communication`, or `case` from 4.7) and `case_key` | Columns are added; no row is updated. Existing rows are `communication` |

**Rules** (`domain/annotation.py`, pure).
- An item takes two annotations, from two different people. A third is refused
  (409 `item_complete`), counted under the item's row lock.
- Annotation is blind. Until an item has two annotations, nobody is shown
  another person's label. The annotate view never shows the model's label,
  score or evidence, nor a seeded `expected`.
- Two equal labels make the item `agreed` and write one labelled example
  (source `annotation`, agreement `unanimous`). Two different labels make it
  `disputed`; the adjudication writes the example (`adjudicated`). A scenario
  or style the two disagree on stays blank unless the adjudicator sets it.
- A communication whose text was purged makes its item `unavailable`.
- Each write is one transaction with its audit event (`annotation.recorded`,
  `annotation.adjudicated`). The text is never copied.

**Agreement** (`domain/agreement.py`, pure Python, since the API may not
import scikit-learn): raw agreement, Cohen's kappa for each pair of annotators
over the items both labelled, Krippendorff's alpha (nominal) over the task,
and the confusion of labels. Each figure carries its `n`.

**Dataset versions** (`datasets.services.versions.cut_version`).
1. The items are the labelled examples of the chosen closed tasks whose text
   is still stored and still matches its hash. The organization's review and
   override examples of a period may be added; they have one labeller, and the
   manifest counts them apart. An example enters only if its `consent` is
   `granted` or its `origin` is `synthetic`: this is where 2.3's provenance
   is enforced.
2. Splits. An item in the parent version keeps its split. New items are
   assigned by a seeded shuffle, stratified by scenario (by label where no
   scenario is set): about 40% test, 30% val, the rest train, the frozen
   manifest's rule. All communications of one effective customer share a
   split. Near-duplicates share a split: token overlap of 0.8 or more on the
   scoped text, the rule `tests/unit/test_benchmark.py` already applies.
3. Leakage checks, stored in `leakage_report`:
   - the same text hash in two splits;
   - near-duplicates across splits;
   - a group in two splits;
   - train or val overlapping any registered test split, the frozen one
     included;
   - any item overlapping the baseline's `CLEAR_CORPUS` or `PROBE_CORPUS`.

   A failed check refuses the version (422 `dataset_leakage`) and names item
   keys, never text.

   As built, steps 2 and 3 depart from this plan (ADR-0029): only texts that
   cover each other at 0.8 both ways are near-duplicates, which share a split
   and refuse a version across splits; one-way coverage (containment) joins
   nothing and is reported in `leakage_report.reported`, never refused; and a
   corpus copy (five tokens or more) is pinned to its split, CLEAR to train and
   PROBE to test, rather than refused.
4. The manifest as canonical JSON, both checksums and the counts.
   `provenance` records the number of annotators and the agreement figures.
5. One transaction, and `dataset_version.created` with the counts.

**Export.** `manage.py dataset_export <dataset> <version> --out
experiments/datasets/<name>/v<N>/` writes `items.jsonl` (key, split, label,
scenario, style, channel, text) and `manifest.json`. It refuses unless every
example's `origin` is `synthetic`: a real customer's text never reaches the
repository. The output is byte-stable, and `dataset_register` registers the
folder as a project dataset with the same `content_sha256`.

**API.** Session only, throttled. `research.manage` unless the table says
otherwise.

| Operation | Endpoint | Notes |
|---|---|---|
| `datasets_create` | `POST /datasets` | |
| `annotation_tasks_list` | `GET /annotation-tasks` | `datasets.annotate` |
| `annotation_tasks_create` | `POST /annotation-tasks` | Takes a name, instructions and a selection: campaign, period, channel, "in no other task", sample size and seed. At most 5,000 items. 201 |
| `annotation_tasks_get` | `GET /annotation-tasks/{task_id}` | Progress by state. `datasets.annotate` |
| `annotation_tasks_close` | `POST /annotation-tasks/{task_id}/close` | 409 `task_has_disputes` |
| `annotation_items_next` | `GET /annotation-tasks/{task_id}/next` | The next item the caller has not annotated that still needs an annotation; 204 when none. `datasets.annotate` |
| `annotation_items_get` | `GET /annotation-tasks/{task_id}/items/{item_id}` | The text and the caller's own annotation. `datasets.annotate` |
| `annotation_items_list` | `GET /annotation-tasks/{task_id}/items` | `state`; both annotations once an item has two |
| `annotations_create` | `POST /annotation-tasks/{task_id}/items/{item_id}/annotations` | 201; 409 `already_annotated`, `item_complete`, `task_closed`. `datasets.annotate` |
| `adjudications_create` | `POST /annotation-tasks/{task_id}/items/{item_id}/adjudication` | 409 `not_disputed` |
| `annotation_tasks_agreement` | `GET /annotation-tasks/{task_id}/agreement` | |
| `dataset_versions_create` | `POST /datasets/{dataset_id}/versions` | Takes task ids, an optional period of review examples, a seed and a note. 201; 422 `dataset_leakage`, `dataset_empty` |

New permission `datasets.annotate`: owner, admin, reviewer, researcher. No API
key holds it or `research.manage`.

**Web.**
- A "Datasets" sidebar item for holders of either permission.
- `/datasets`: the tasks with progress and agreement, and the datasets with
  their versions.
- `/datasets/tasks/[taskId]`: progress, the agreement card (raw agreement,
  kappa per pair, alpha, the confusion table), the disputed items, "Close
  task" and "Create dataset version".
- `/datasets/tasks/[taskId]/annotate`: one item at a time. The text card of
  the review page, a label radio, scenario and style selects, a note, the
  keys 1 to 3, "Save and next".
- `/datasets/tasks/[taskId]/items/[itemId]`: adjudication, with both
  annotations side by side and the final label.
- `/datasets/versions/[versionId]`: counts by split, label, scenario and
  style; the checksums; the leakage report; a "provisional" badge.
- `e2e/annotation.spec.ts`: the owner creates a task over two calls uploaded
  in the run. The owner and the reviewer annotate both and disagree on one.
  The task shows 50% agreement. The owner adjudicates, closes the task and
  creates a version, whose page shows two items and a checksum.

**Tests.**
- `tests/unit/test_agreement.py`: worked examples; kappa equals scikit-learn's
  `cohen_kappa_score` on random labelings (hypothesis; the test imports
  scikit-learn, the module does not); alpha is 1 for identical raters.
- `tests/unit/test_annotation_rules.py`: the state machine and the blind rule.
- `tests/unit/test_dataset_splits.py`: seeded and stratified; groups stay
  whole; a parent's items never change split (hypothesis).
- `tests/unit/test_leakage_rules.py`: each check, on built examples.
- `tests/integration/test_annotation.py`: two annotators; a third refused; two
  submissions at once (the `race` fixture); blind payloads; adjudication; the
  example's provenance; a failure rolls back whole.
- `tests/integration/test_dataset_versions.py`: checksums are stable; a leak
  refuses; purged text is left out; a child keeps its parent's splits.
- `tests/integration/test_dataset_export.py`: synthetic only; byte-stable;
  the registered export has the same `content_sha256`.
- `tests/api/test_annotation_api.py`: every endpoint, every role, keys
  refused; isolation and audit-coverage cases; a note canary in
  `test_audit_leak.py`. Vitest for the annotate form and the agreement card.

**ADR-0029** "Annotation and agreement".

**Open questions.** 3, 4, 5.

## 4.2 Model registry, artifacts and promotion

**Goal.** An organization owns model versions with checksummed artifacts. A
new one is a candidate: it can be evaluated and shadowed, and it is never
asked to decide. Promoting it, and taking that back, are recorded actions. A
campaign chooses its model in its policy version.

**Exit criteria.** EC3.

**Data model** (migrations `modelregistry/0004_registry_v2`,
`modelregistry/0005_promotions`, `catalog/0004_policy_model`; as built, also
`modelregistry/0006_version_pinned`, the pinned-columns trigger, and
`communications/0008_requested_model_version`, the version settled at ingest).

`modelregistry_modelversion` (`ProjectOrOrgModel`) gains:

| Column | Notes |
|---|---|
| `org` | Null for the built-ins, `baseline` and `zeroshot` |
| `family` | Which code builds the scorer: `baseline`, `zeroshot`, `tfidf`, `onnx_classifier`, `llm` (CHECK). Existing rows take their name |
| `status` | Now `candidate`, `active`, `disabled` (CHECK) |
| `artifact_uri`, `artifact_sha256`, `artifact_size` | The bundle's object-store key, `models/<org id>/<model version id>/bundle.zip`, its SHA-256 and its size |
| `base_model` | The repository and commit of a pinned base model, or blank |
| `config`, `metrics` | Now written: the training configuration and data version as plain values; the headline val metrics |
| `created_by` | |

Unique `(org, name, version)` with `nulls_distinct=False` replaces `(name,
version)`.

`modelregistry_modelpromotion` (append-only): `org`, `model_version`
(`PROTECT`), `action` (`promote`, `demote`, `disable`, `enable`),
`from_status`, `to_status`, `actor` (user, `PROTECT`; null for the system),
`reason` (10 to 500 characters), `evidence_run_ids` (jsonb; plain ids, since
`experiments` sits above).

`catalog_policy` gains `model_version` (`PROTECT`; null means the default
model).

Two facts the database holds, as deferred constraint triggers like
`reviews/0003`'s:
- A model version's status equals the `to_status` of its newest promotion
  row. A status changed without its promotion row fails at commit.
- A campaign's newest policy version names no model, or one that is `active`
  and visible to the campaign's organization. This is checked when a policy
  version is inserted and when a model's status changes.

**Artifacts** (`scoring/bundles.py`, pure).
- A bundle is a zip holding `manifest.json` and only the members its family
  allows: `tfidf.json`, or `model.onnx`, `tokenizer.json` and `head.json`.
- Any other member refuses the bundle. Members are read with bounded reads,
  the total is capped at 600 MiB, and no name from the zip is used as a path.
- The SHA-256 is verified before every first use.
- The worker downloads a bundle once into `MODEL_CACHE_DIR/bundles/<sha256>/`
  through a new streaming `core.objects.download_object`.

**Registry** (`scoring/registry.py`).
- `get_scorer` takes a `ScorerRef` (name, version, family, prompt style,
  bundle folder, options) and caches by version and prompt style. At most
  four bundle scorers stay loaded; the built-ins behave as today.
- The first trained family is `tfidf`: TF-IDF and logistic regression over
  the three labels, stored as numbers in JSON and scored in plain Python. It
  needs no torch, so the artifact store, the registry and promotion are
  tested end to end in CI. 4.3 adds `onnx_classifier`.
- A three-label model's score is its expected interest, `p(INTERESTED) + 0.5
  * p(UNCERTAIN)`. The policy band still makes the label (ADR-0012).

**Services.**
- `register_candidate` stores the bundle, writes the row as `candidate` and
  records `model.registered`. An organization's model may not take a
  built-in's name.
- `resolve_model(org, name, prompt_style)` answers the organization's active
  version of that name, else the built-in. A candidate is not a model a
  request may name (422).
- The model that scores a communication is settled at ingest, as today
  (`requested_model` holds the resolved name): the one the request names,
  else the one the campaign's current policy names, else the default. A new
  policy version therefore changes the model for communications ingested
  after it.
- `promote(actor, model_version, reason, evidence_run_ids)`:
  - needs `models.promote`, a model of the actor's organization and the
    status `candidate`;
  - verifies the artifact's checksum;
  - needs at least one evidence run that evaluated this model version (409
    `model_not_evaluated`): no promotion without a measurement;
  - locks the row `FOR NO KEY UPDATE`, writes the promotion row and
    `model.promoted`.
- `demote(actor, model_version, reason)` takes an active model back to
  `candidate` and records `model.demoted`. It is refused while a campaign's
  current policy names the model (409 `model_in_use`, the trigger's refusal
  caught by name): the campaign moves to another model first, with a new
  policy version.
- `catalog.services.create_policy` takes `model_version_id`, locks the model
  version's row and checks it is active and visible.
- `manage.py model_import <bundle.zip> --org <slug> --name <slug> --version
  <text> [--run <run id>]` registers a candidate from a shell, and `just
  model-import-stack` does it inside the Compose stack. There is no upload
  endpoint: a bundle may be hundreds of megabytes.
- `seed_demo --candidate` registers a small `tfidf` candidate that ships with
  the package (trained on the frozen train split, a few kilobytes of JSON)
  and imports the val run that evaluated it. The journeys use it.
- The admin shows `status` read-only. An operator disables or enables a model
  with `manage.py model_status`, which writes its promotion row as the
  system.

**API.** Session only, throttled.

| Operation | Endpoint | Notes |
|---|---|---|
| `models_list` | `GET /models` | The built-ins and the organization's own; `status`. The payload gains `family`, `owned`, `artifact_sha256` and `calibrated` |
| `models_get` | `GET /models/{model_id}` | Config and metrics |
| `models_promote` | `POST /models/{model_id}/promote` | `models.promote`. Takes `reason` and `evidence_run_ids`. 409 `model_not_candidate`, `model_not_evaluated` |
| `models_demote` | `POST /models/{model_id}/demote` | `models.promote`. 409 `model_in_use`, `model_not_active` |
| `model_promotions_list` | `GET /models/{model_id}/promotions` | |

- `policies_create` takes `model_version_id`; `PolicyOut` and `CampaignOut`
  show the current model; `campaigns_list` gains a `model_version_id` filter.
- New permission `models.promote`: owner and admin.

**Web.**
- A "Models" sidebar item.
- `/models`: the built-ins and the organization's models, with status in
  neutral tones (emerald, red and amber stay with decisions).
- `/models/[modelId]`: the checksum, the metrics, the campaigns that use it,
  the promotion history, and "Promote" and "Demote" dialogs that ask for a
  reason and the runs.
- The policy form gains a Model select of active models.
- `e2e/models.spec.ts`: the owner sees the seeded candidate and cannot pick
  it in a policy form. The owner promotes it with a reason and its run, picks
  it for a campaign and scores a call with it. A demotion is refused while
  the campaign uses it. The owner moves the campaign back and demotes.

**Tests.**
- `tests/unit/test_bundles.py`: an unknown member, an oversized member, a
  wrong checksum and a path-like name each refuse.
- `tests/unit/test_registry_refs.py`: two versions of one name coexist; the
  cache holds at most four bundles.
- `tests/unit/test_tfidf_family.py`: scores, and the expected-interest
  mapping.
- `tests/integration/test_model_registry.py`: a candidate is registered;
  `visible_to`; which model scores a communication.
- `tests/integration/test_model_promotion.py` (EC3): a promotion writes its
  row and its audit event; a demotion restores the status and keeps both
  rows; a promotion without a run is refused; a demotion of a model in use is
  refused; of two promotions at once, one wins.
- `tests/integration/test_model_status_invariant.py`: a status written without
  its promotion row, and a policy naming a candidate, both fail at `SET
  CONSTRAINTS ALL IMMEDIATE`.
- `tests/integration/test_policy_model.py`, and `test_registry_table.py`
  updated: a status changes through the service.
- `tests/api/test_models_api.py`: roles, isolation (another organization's
  model is never listed; a built-in cannot be promoted or demoted), audit
  coverage; `tests/unit/test_permissions.py` and `permissions.test.ts`.

**ADR-0030** "Model versions, artifacts and promotion".

**Open questions.** 6, 7.

## 4.3 Training, calibration and H1

**Goal.** `manage.py train` turns a dataset version into a candidate model on
this laptop. Each model version gets one calibration, fitted on data it did
not train on. H1 is run and reported.

**Exit criteria.** EC1a, EC4.

**What fits on the laptop.**

| Rung | Model | Local |
|---|---|---|
| `tfidf` | TF-IDF and logistic regression on the train split, three labels | Seconds. Runs in CI |
| `setfit` | SetFit on `sentence-transformers/all-MiniLM-L6-v2` (about 23 M parameters, 90 MB) and on `paraphrase-multilingual-MiniLM-L12-v2` (about 118 M, 470 MB) | With 22 training items SetFit makes a few hundred to about 900 pairs, depending on its sampling setting. Expected: tens of seconds to a few minutes per run on the CPU. The probe replaces this guess with a measurement |
| `finetune` | End-to-end fine-tune of the same small encoders with a three-label head | Only with 200 or more training items, and only when the probe predicts under 30 minutes per configuration. With 22 items it would memorize them |
| Out of reach | Full fine-tuning of DeBERTa-v3-base (the zero-shot model, 184 M parameters) or larger over seeds and a grid; any LLM fine-tuning; any search that needs a GPU | Not run locally. `train` runs unchanged on another machine and `model_import` brings the bundle back. Rented compute costs money, so that needs the product owner's approval |

The device is the CPU. MPS may speed up a selection run, but a stored model is
trained on the CPU with fixed seeds. LoRA is not used: the encoders are small
enough to train whole, and it would add a package.

**Training** (`scoring/training/`: a `Trainer` protocol with `tfidf`, `setfit`
and `finetune`; framework-free; torch imported lazily).

The `train` group is locked in `uv.lock` and installed only by `uv run --group
train`. `just install`, CI and the image never install it.

`manage.py train <config.toml> [--probe] [--register]`, run through `just
train`:
1. It reads the config, resolves the dataset version, verifies its checksum
   and reads train and val only.
2. It prepares each text with `pipeline.prepare`, so a model trains on what
   the worker scores: the customer's turns, the header stripped. Items a
   guard decides are left out of training.
3. `--probe` times 20 steps and records seconds per step. A configuration
   predicted over 30 minutes is refused, and its run row says "not run" with
   the probe's figure, so the report can list it.
4. It trains with the config's seed, evaluates on val in process, and writes
   a `train` run with purpose `selection`.
5. `--register` exports the model to ONNX with SetFit's exporter
   (`setfit[onnx]`). If that fails on the pinned versions, the encoder is
   exported with `torch.onnx.export` and the head is kept as numbers in
   `head.json`. It then checks parity: ONNX and torch give the same labels,
   and probabilities within 1e-4, on train and val, recorded in the run. It
   builds the bundle, keeps a copy in `var/artifacts/<sha256>.zip` (ignored
   by git, untouched by `just reset`) and registers the candidate.

The worker runs these bundles as the `onnx_classifier` family, on onnxruntime
and tokenizers. The multilingual model is stored int8-quantized (about 120 MB
instead of 470) when its val labels equal the fp32 model's; otherwise fp32.
Base models are pinned by repository and commit through
`scoring.artifacts.HubArtifact`, as the zero-shot model is.

**Calibration.**
- `modelregistry_calibration` (append-only, `modelregistry/0007`; 4.2's pinned-columns
  trigger took `0006`):
  `model_version`, `prompt_style`, `method` (`isotonic`, `platt`), `params`
  (jsonb: the knots, or the two coefficients), `fit` (jsonb: the dataset's
  name, version, checksum, split and `n`, as plain values), `metrics` (Brier
  score and expected calibration error, before and after, with intervals),
  `run_id`. Unique `(model_version, prompt_style)`: one calibration, never
  replaced. To calibrate again, register a new model version from the same
  bundle.
- A `calibrate` config fits on data the model did not train on and that is
  not test: the train split for the baseline and the zero-shot model, which
  never saw it; val, cross-fitted, for a model trained on train.
- The target is the label as a number (INTERESTED 1, UNCERTAIN 0.5,
  DISENGAGED 0) for `isotonic`. `platt` uses the stop-or-continue items only.
- scikit-learn fits. `scoring/calibration.py` applies the result with plain
  arithmetic, so the worker needs nothing new.
- `catalog_policy` gains `score_kind` (`raw` or `calibrated`, default `raw`;
  `catalog/0005`). `calibrated` needs a calibration for the policy's model.
  The worker writes `calibrated_score` whenever a calibration exists; the
  band and the threshold read the kind the policy names;
  `DecisionInput.score_used` records the score that was used.

**H1** (configs and protocol under `experiments/h1/`).
- **Models.** `baseline`; `zeroshot` with `direct`, fixed before any look;
  `tfidf` trained on train, which separates "more data" from "a better
  model"; `setfit`, with its base model, iterations and seed chosen on val.
- **Data.** `wts-synthetic` version 1, the frozen benchmark; and `wts-calls`
  version 0, 240 new calls written in this slice (30 per scenario,
  `experiments/datasets/wts-calls/v0/`, provisional; questions 1 and 2). Each
  dataset is its own analysis: a model is trained, selected and tested inside
  one version. The model trained on `wts-calls` is also scored once on the
  frozen test split, as a final run of its own.
- **Metrics.** Primary: macro F1 on test, and accuracy on the
  polite-deflection items. Also accuracy, the confusion matrix, the
  false-stop rate, the review rate, and accuracy on the items no guard
  decides.
- **Comparison.** SetFit against the baseline and against zero-shot `direct`,
  on the same items: the difference in macro F1 with a paired bootstrap
  interval, and an exact McNemar test on right and wrong items.
- **Verdict.** `supported` when the difference in macro F1 favours the
  fine-tuned model and its interval excludes zero. `not supported` when it
  favours the baseline and excludes zero. `inconclusive` otherwise.
- **Expectation.** On 23 test items one item moves accuracy by 4.3 points,
  and a 95% interval around 0.7 reaches about 18 points either side. The
  frozen benchmark alone will most likely end inconclusive, and the report
  will say so.
- `experiments/h1/README.md` holds the protocol and is committed before the
  final runs. `docs/benchmark-results.md` gains the H1 section, each row with
  its run id.

**Web.**
- An "Experiments" sidebar item for `research.manage`.
- `/experiments`: runs by experiment, with filters, purpose badges and the
  "provisional" badge.
- `/experiments/runs/[runId]`: the provenance (config path and hash, dataset
  version and checksum, commit, model, seed); the metrics with intervals; the
  confusion matrix; per-scenario and per-style tables; a reliability table
  for a calibrated run; the per-item rows. Tables and CSS bars, no chart
  library.
- The model page gains the calibration card and the runs that evaluated the
  model.
- `e2e/experiments.spec.ts`: after `seed_demo --candidate`, the owner opens
  the candidate's run and reads its dataset version and commit.

**Tests.**
- `tests/unit/test_training_orchestration.py`, with the `tfidf` trainer: a
  config becomes a run, a bundle and a candidate; a seed repeats; guard items
  are left out.
- `tests/unit/test_training_never_reads_test.py`: a spy reader sees no test
  item.
- `tests/unit/test_onnx_classifier.py`: a few-kilobyte ONNX fixture bundle
  committed under `tests/fixtures/`.
- `tests/unit/test_calibration.py`: isotonic is monotone and bounded; applying
  equals scikit-learn's prediction (hypothesis).
- `tests/integration/test_train_command.py`, `test_calibrate.py` and
  `test_calibrated_scoring.py`: the worker writes `calibrated_score`; a
  `calibrated` policy decides on it and is refused without a calibration.
- `tests/integration/test_setfit_training.py`, opt-in (`IG_TEST_TRAINING=1`):
  train on the frozen train split, export, parity.
- `tests/unit/test_benchmark_harness.py` and the parity config, green.

**ADR-0031** "Training off the worker, ONNX in it, one calibration per model
version".

**Open questions.** 1, 2, 7, 8.

## 4.4 Shadow scoring and comparison

**Goal.** A candidate scores a campaign's live communications beside the
active model, without touching a decision. A comparison view shows whether
promoting it would change anything, and where.

**Exit criteria.** Evidence for EC3's promotions, and EC4.

**Data model** (migrations `communications/0009_shadow`,
`catalog/0006_shadow_rules`; 0007 and 0008 went to 4.1's origin and 4.2's pinned
version).

`communications_shadowassessment` (append-only):

| Column | Notes |
|---|---|
| `communication`, `model_version`, `policy` | `PROTECT`. `policy` is the band that made the label |
| `primary` | The assessment it shadows (`PROTECT`) |
| `prompt_style`, `label`, `score`, `calibrated_score`, `guard`, `insufficient_signal`, `opt_out_detected`, `latency_ms` | As an assessment's |
| `evidence` | The structure only. Its text lives in `Communication.evidence_text` under `shadow:<id>`, where the purge empties it |

Unique `(communication, model_version, prompt_style)`. Index `(org,
model_version, -created_at)`. `decisions_decisioninput.assessment` points at
`communications_assessment` only, so no decision can use a shadow row. A
separate table keeps every existing reader of assessments correct: the
dashboard, the wait endpoint and the review page need no filter.

`catalog_shadowrule` (mutable): `campaign`, `model_version`, `prompt_style`,
`sample_percent` (1 to 100), `enabled`, `created_by`, `stopped_at`. Unique
`(campaign, model_version, prompt_style)` among enabled rules (built: a stopped rule
keeps its row and the model may be shadowed again, ADR-0032). At most three enabled
rules per campaign.

**Processing.**
1. When `process_communication` commits a scored communication, it defers in
   that transaction, through `core/queue.py`, one `shadow_score` job for each
   enabled rule that samples the communication in. Sampling hashes the
   communication's id with the rule's, so a retry answers the same. Queue
   `shadow`, priority 5, key `shadow:<communication id>:<model version id>`.
2. The job reads the communication, skips it when its text is purged, builds
   the candidate's scorer, runs `pipeline.assess` with the campaign's current
   policy and inserts the row. The unique constraint makes a second run a
   no-op.
3. A failed shadow job retries like scoring and then stops. The
   communication's status, its decision and its batch never depend on it.
   Failures are counted (`intentguard.shadow.outcomes`) and logged by id.
4. A candidate or an active model may be shadowed; a disabled one may not.

**Comparison** (`experiments.selectors.compare`: SQL aggregates over a
campaign and a period, never rows in memory).
- Coverage: shadowed over scored.
- Agreement: the share of equal labels, with its interval.
- Confusion: the active model's label by the candidate's.
- Decisions that would change: each communication decided again with the
  candidate's label and score under the same policy, counted by transition.
  Continue to stop comes first: it is the costly one. The count is per
  communication; a fused decision is not replayed.
- Against people: where a labelled example exists for the communication (a
  review, an override or an annotation), each model's accuracy there, with
  `n`.
- Per scenario and per style, where an annotation tagged the communication.

**API.** `research.manage`, session only, throttled. The two comparison
endpoints are served by the `experiments` slice under `/models`, as 3.3's
inbox endpoints are served under `/orgs`.

| Operation | Endpoint | Notes |
|---|---|---|
| `shadow_rules_list` | `GET /campaigns/{campaign_id}/shadow-rules` | |
| `shadow_rules_create` | `POST /campaigns/{campaign_id}/shadow-rules` | 201; 409 `shadow_limit`; 422 for a disabled model. Audited `shadow.started` |
| `shadow_rules_stop` | `DELETE /campaigns/{campaign_id}/shadow-rules/{rule_id}` | Keeps the row. Audited `shadow.stopped` |
| `shadow_assessments_list` | `GET /communications/{communication_id}/shadow-assessments` | |
| `models_compare` | `GET /models/{model_id}/comparison` | `campaign_id`, `from`, `to` |
| `models_compare_disagreements` | `GET /models/{model_id}/comparison/disagreements` | Keyset: communication ids, both labels and scores |

**Web.**
- The campaign page gains a "Shadow models" card.
- The model page gains a "Comparison" tab: campaign and period pickers,
  tiles, the confusion table, the table of changed decisions, and the
  disagreements with links to their communications.
- The communication page gains a "Shadow" card for `research.manage`.
- `e2e/models.spec.ts` gains a part: the owner shadows the seeded candidate
  on a campaign, scores two calls, and reads two shadow assessments and the
  agreement on the comparison tab.

**Tests.**
- `tests/integration/test_shadow_scoring.py`: a shadow row and no decision;
  a second run changes nothing; sampling is stable; purged text is skipped; a
  failing candidate leaves the communication scored; the job commits with the
  scoring transaction (held open, as `test_batch_worker.py` does).
- `tests/integration/test_shadow_never_decides.py`: over random sequences
  (hypothesis), decisions, inputs, `decisions_current` and
  `customer_campaign_status` are fingerprint-identical with and without
  shadow rules.
- `tests/integration/test_comparison.py`: the aggregates against a Python
  oracle.
- `tests/integration/test_batch_ingest.py`, extended: a batch completes
  without waiting for shadow jobs. The retention canary covers shadow
  evidence text.
- `tests/api/test_shadow_api.py`: roles, isolation, audit coverage.

**ADR-0032** "Shadow scoring".

**Open questions.** None new.

## 4.5 Cost-sensitive thresholds and H2

**Goal.** The cost matrix on a policy version is read. A threshold is chosen
on val by expected loss and compared on test with one chosen for accuracy. A
policy version records the run its numbers came from.

**Exit criteria.** EC1b, EC4.

**Data model** (migration `catalog/0007_policy_costs`). `catalog_policy` gains
`cost_review` (0 or more, default 0) and `source_run_id` (a uuid, null; a
plain id, since `experiments` sits above). `cost_false_stop` and
`cost_false_continue` exist already.

**Rules** (`domain/costs.py`, pure).
- A false stop is a gold INTERESTED item decided stop. A false continue is a
  gold DISENGAGED item decided continue. These are the published metrics'
  definitions.
- The loss of a set of decided items is `C_FS * N_FS + C_FC * N_FC + C_R *
  N_review`, divided by the number of items.
- `select_threshold(scores, golds, costs, objective)`. The candidates are 0, 1
  and the midpoints between neighbouring distinct scores. The objective is
  `expected_loss` or `accuracy`. A tie goes to the candidate nearest 0.5, then
  to the lower one. The tie rule is fixed here, before any data is seen.
- `select_band` runs the same search over `(review_low, review_high)` pairs
  for the three-way policy.

**H2** (configs and protocol under `experiments/h2/`).
- **Primary analysis**, as the hypothesis states it: a two-way policy with no
  review band (`review_low = threshold = review_high`), judged on the items
  whose gold label is INTERESTED or DISENGAGED.
  - Thresholds are chosen on val twice, once for expected loss and once for
    accuracy, at `C_FS : C_FC` of 1, 2, 5 and 10 to 1. The costs are
    assumptions and are reported as assumptions.
  - Both thresholds are then frozen and scored on test.
  - An item a guard decides keeps the guard's decision under every
    threshold. Such items are counted apart.
- **Reported.** Normalized loss; false-stop and false-continue counts and
  rates with intervals; the number of gold-UNCERTAIN items each policy forced
  to a decision; the paired difference in loss with a bootstrap interval.
- **Extension.** The three-way policy with a review cost of 0.1, 0.2 and 0.5,
  with the review rate beside the loss. Without a review cost, sending
  everything to review costs nothing, which is how the baseline reaches zero
  false stops today.
- **One more row.** The analytic threshold `C_FC / (C_FS + C_FC)` on
  calibrated scores. It is a comparison, not an engine feature.
- **Models.** Every model with a calibration from 4.3. The scores are the
  calibrated ones.
- **Verdict.** `supported` when the cost-chosen threshold's test loss is lower
  and the paired interval excludes zero. `not supported` when it is higher and
  the interval excludes zero. `inconclusive` otherwise.
- **Expectation.** The frozen val split has 8 items with a stop-or-continue
  label, and the opt-out guard decides 2 of them. Six items (3 INTERESTED, 3
  DISENGAGED) can move a threshold, so at most seven thresholds differ, and
  most tie. The frozen benchmark will most likely end inconclusive;
  `wts-calls` gives more items.

**Processing.**
- A `threshold` config reads the rows of a model's val run and writes a
  `threshold` run (purpose `selection`) that holds each chosen threshold or
  band, by cost ratio and objective. The final config scores test with those
  frozen values and names the selection run in `selected_by`.
- The engine does not change in this slice. It applies a policy version's
  threshold and band as before; costs act through the choice of threshold.
- `policies_create` takes `cost_review` and `source_run_id`. With a
  `source_run_id`, the service checks that the run is visible, is a
  `threshold` or `fusion` run, and holds the threshold, band, costs and model
  the new version carries (422 `policy_run_mismatch`). A policy version's
  numbers therefore come from a named run, or are stated by hand.

**API.** `PolicyIn` and `PolicyOut` gain `cost_review` and `source_run_id`. No
new endpoint: the form reads the run through `experiment_runs_get`.

**Web.**
- The policy form gains "Cost of a review" and "Fill from a run", a picker of
  the threshold runs for the selected model.
- The policy history links each version to its run.
- The run page of a `threshold` run shows, per cost ratio, a table of
  threshold, loss, false stops and false continues.

**Tests.**
- `tests/unit/test_cost_rules.py`: worked examples. With hypothesis: the
  chosen threshold has the least loss among the candidates; scaling both
  costs leaves the choice alone; at equal costs the loss choice equals the
  accuracy choice on the stop-or-continue items.
- `tests/integration/test_threshold_runs.py`: a selection run and its final
  run. `test_test_split_guard.py` gains a case: a `threshold` config that
  names a test run is refused.
- `tests/integration/test_policy_from_run.py`: a policy from a run; a mismatch
  refused; the audit event names the run.
- `tests/api/test_catalog.py`, extended; Vitest for the form.

**ADR-0033** "Cost-sensitive thresholds".

**Open questions.** 9.

## 4.6 Email and feedback channels

**Goal.** An email and a feedback-form submission become communications
through the same ingest as a call: resolved to a customer, masked,
deduplicated, scored and audited.

**Exit criteria.** A prerequisite of EC2 (call + email, all three) and of
EC1c.

**Vocabulary.** The channels stay `call`, `email`, `chat` and `form`. The
roadmap's feedback channel is `form`, and no value is renamed. `chat` is
scored like a call and fuses like any channel; it gets no parser.

**Parsers** (pure: `domain/email_text.py`, `domain/feedback.py`).
- `parse_eml(data)` reads a message with the standard library's `email`
  package.
  - It takes `From`, `Date`, `Subject`, `Message-ID` and the body: the
    `text/plain` part, else the `text/html` part reduced to text with
    `html.parser`, scripts and styles dropped.
  - Attachments are counted and never read.
  - It refuses (422) more than 1 MiB, undecodable bytes, a message with no
    text part, and nesting deeper than 10 parts.
- `reply_text(body)` keeps the customer's own words. It drops quoted lines
  (`>`), an "On ... wrote:" line and what follows it, a forwarded header
  block, `-----Original Message-----` and after, and a signature after `-- `.
  It is linear in the input and idempotent. A reply that is only a quote
  leaves no text and is refused as empty.
- The scored text of an email is its reply text, with `Subject: <subject>`
  first unless the subject starts with `Re:` or `Fwd:`, which echo the
  agent's.
- `FormSubmission` holds `rating` and `max_rating` (optional integers),
  `answers` (up to 20 question and answer pairs) and `comment`.
  `render(form)` writes it as turns: each question an `Agent:` line, each
  answer and the comment a `Customer:` line. The pipeline's speaker scope
  then scores the customer's words alone, with no new rule.

**Ingest** (`communications.services.ingest`; still one path).
- `IngestRequest` gains `form`. For a `.eml` upload the service parses first
  and fills `text`, `email` (the sender, unless the request names an
  identity), `event_time` (the `Date`, unless given) and `interaction_ref`.
- An email's `interaction_ref` is `msgid:` and the first 32 hex digits of the
  SHA-256 of its `Message-ID`. A resent email is a replay, and the reference,
  which retention never purges, holds no address.
- The raw object of an email is its extracted text, never the MIME file.
  Attachments and encoded parts are not stored, and masking, which works on
  text, cannot be defeated by an encoding.
- Nothing textual goes into `metadata`: only `{"email": {"attachments": n}}`
  or `{"form": {"rating": r, "max_rating": m, "answers": k}}`.
- A form with a rating and no words is refused as empty text (question 10).
- Masking, replay detection, identity resolution, the validation policy and
  the audit event are unchanged, because the service is the same.
- Only what the customer wrote is a communication. An outbound campaign email
  is a contact attempt (2.4). Ingest cannot tell direction, so the API
  description and the form say it.

**Where it arrives.**
- `communications_create`: `channel` `email` or `form`, with `text` or
  `form`.
- `communications_upload`: a `.eml` file beside `.txt`.
- `communications_extract`: previews a `.eml` (sender, date, the reply text's
  length).
- Batches (3.0): a zip may hold `.eml` members; CSV and JSONL already carry
  `channel`. Inbox (3.3): loose `.eml` files, batched like loose `.txt`.
- `communications_list` gains a `channel` filter.

`pipeline.prepare` does not change. The models were built on calls; how they
do on emails and forms is measured in 4.9, not assumed.

**Web.**
- "Score a call" becomes "Score a communication", with a channel switch:
  Call, Email, Feedback form. Email takes a `.eml` file or pasted text. The
  form takes a rating, question and answer rows and a comment.
- The communications list gains a channel column and filter. The
  communication page titles its text card by channel and shows a rating.
- `e2e/channels.spec.ts`: an uploaded `.eml` whose reply quotes the agent's
  mail shows the reply without the quote, the customer resolved from the
  sender, and a decision. A submitted feedback form is scored on its answers.

**Tests.**
- `tests/unit/test_email_text.py`: plain, HTML-only and multipart messages;
  quoted replies in three mail clients' styles; signatures; charsets. With
  hypothesis: no input raises, the output is bounded, `reply_text` is
  idempotent.
- `tests/unit/test_feedback.py`: rendering, and the scope being the
  customer's answers. `tests/unit/test_batch_files.py`, extended to `.eml`
  members.
- `tests/integration/test_ingest_channels.py`: one test per channel; a resent
  email is a replay; the sender resolves the customer; a form without words
  is refused.
- `tests/integration/test_masked_ingest.py`, extended: under `mask_pii` an
  email's text and raw object are masked and hold no MIME bytes.
- `tests/integration/test_retention.py`, extended: a canary in a subject, a
  reply and a form answer survives nowhere.
- `tests/integration/test_discovery.py` and
  `tests/api/test_communications_api.py`, extended; log-leak cases on
  `rendered_logs`.

**ADR-0034** "Email and feedback channels".

**Open questions.** 10, 22.

## 4.7 Windows and fusion

**Goal.** A campaign with a window policy decides over every channel it has
heard from in the window. A missing channel is left out, never counted as
zero. `decisions_current` holds one row per pair, whatever the windows.

**Exit criteria.** EC2: the pure rules for all ten cases, and nine of them end
to end. The tenth, no valid channel, is stored at a cutoff, in 4.8.

**Windows** (`domain/windows.py`, pure).
- `per_communication` stays as it is: window `default`, one input, a version
  per communication. Nothing below applies to it. Every product's default
  campaign stays this way, so the single-upload path is unchanged.
- `monthly`: the window is the UTC calendar month of the communication's
  event time. Its id is `YYYY-MM`.
- `rolling_30d`: one series, with the id `rolling_30d`. Its inputs are the
  pair's communications in the 30 days up to the pair's newest event time.
  That is not the wall clock, so a replay gives the same answer.
- A campaign's window policy is set at creation and cannot change (as built:
  `campaigns_update` does not take it). A campaign created with `monthly` or
  `rolling_30d` before this slice starts fusing with its next scored
  communication; its earlier `default` versions stay.

**Fusion** (`domain/fusion.py`, pure).
- The inputs are, for each channel, the assessments of the pair's merge group
  in the window whose communication is scored. Within a channel the newest
  communication's score is used (`within_channel = latest`; `mean` is the
  other value).
- The score is the raw one, or the calibrated one where 4.3's `score_kind`
  says so.
- `average` is the mean over the channels present. `weighted` is the mean
  weighted by `channel_weights`, renormalized over the channels present. An
  absent channel adds nothing.
- `expected_channels` (default none) names the channels a decision reports as
  missing when they are absent.
- The rules, in order:
  1. Opt-out. An input whose assessment carries the opt-out guard decides
     stop, whatever the score.
  2. No valid input. A review, with `to_stop` null.
  3. Conflict. With `review_on_conflict`, an INTERESTED and a DISENGAGED
     channel (each channel's score through the band) is a review.
  4. Otherwise the fused score goes through the band and the threshold, as
     one score does today (`label_for_score`, `decide`).
- One channel fuses to its own score. A windowed campaign that hears only
  calls decides as a per-communication campaign would on the newest call; a
  property test holds this.

**Data model** (migrations `catalog/0009_policy_fusion`,
`decisions/0007_windows`, `dashboard/0003_status_newest_window`; built as ADR-0035
says).
- `catalog_policy` gains `channel_weights` (jsonb, default `{}`, meaning equal
  weights), `expected_channels` (jsonb list, default `[]`), `within_channel`
  and `review_on_conflict` (default true).
- `decisions_decision` gains `window_start` and `window_end` (null for
  `default`). A rolling version records the bounds it used. Columns are
  added; the append-only trigger does not fire.
- `decisions_current` v3 has one row per effective customer and campaign: the
  current version of the newest window. Inside a window the rule is v2's
  (the highest version of each series, then the newest across the merge
  group). Across windows `window_end` decides, nulls last. With only
  `default` windows v3 returns v2's rows.
- `customer_campaign_status` repeats the same SQL, without its `window_id =
  'default'`.
- The engine reads a window's own current version from the base table
  (`decisions.selectors.current_in_window`), under the effective customer's
  lock.

The pair is the unit because the dashboard, the status view, the review queue
and the exports all mean "this customer's decision for this campaign". Older
windows stay in the history.

**Processing** (`decisions.services.evaluate_window`, in the scoring job's
write transaction, after the assessment is recorded).
1. Lock the effective customer (`lock_effective_customer`).
2. Collect the window's inputs over the merge group.
3. Fuse and decide.
4. Read the window's current version. If the outcome, the score, the policy
   and the set of inputs are all the same, write nothing.
5. Otherwise write the next version on the communication's own customer:
   `supersedes` names the window's current version, `window_start` and
   `window_end` are set, and each input gets a `decisions_decisioninput` row
   with its channel, `score_used` and `weight_used`.

- An email that arrives after a call therefore makes a new version that
  supersedes the call's. That is the late-data case.
- From this slice every engine version names the version it supersedes, in
  per-communication campaigns too. `ck_decision_provenance` already allows
  it.
- A human verdict in the window is superseded like any other version
  (question 16). The review queue reads the pair's current row, so only the
  newest window's decision can be in review.
- A retried job stays safe: the assessment, the decision and the status
  commit together.

**Reviews of a fused decision.** 2.3 assumed one communication behind a
decision. With several inputs:
- A verdict labels the case, not one text. Its labelled example gets `scope =
  case` and the pair's `case_key`, so no reader takes it for a label of the
  newest text. Text-level training data comes from communication-scoped
  examples only.
- The opt-out lock reads every input of the reviewed version, not the newest
  one alone.
- `producing_communication` and `decision_for_communication` name the newest
  input of a fused version, and the exports' `communication_id` follows.
- The review page shows every input of the decision, each with its text and
  evidence.

**API.**
- `DecisionOut` gains `window_start`, `window_end`, `missing_channels` (the
  policy's expected channels minus the inputs') and `fusion`. Its `inputs`
  already carry channel, score and weight.
- `policies_create` takes the four new fields. Weights are non-negative and
  not all zero.
- The decisions export gains `window_start` and `window_end` as its last
  columns.

**Web.**
- The policy form gains weights per channel (for `weighted`), the expected
  channels and the conflict switch. The campaign form says what each window
  policy does.
- The decision history card lists each version's inputs by channel with score
  and weight, its missing channels and "supersedes version n".
- `e2e/channels.spec.ts` gains a part: in a monthly campaign a call decides;
  an email for the same customer makes version 2, which lists both channels
  and supersedes version 1.

**Tests.**
- `tests/unit/test_fusion_rules.py`: the spec's list, one test per case:
  `test_single_call`, `test_call_plus_email`, `test_all_three_channels`,
  `test_missing_email_and_feedback`, `test_no_valid_channels`,
  `test_conflicting_channels`, `test_threshold_boundary`, `test_review_band`,
  `test_late_arrival_changes_the_inputs`, `test_opt_out_is_a_separate_rule`.
  With hypothesis: the fused score lies between the smallest and the largest
  input; order does not matter; removing a channel never equals adding a
  zero; weights renormalize; one channel fuses to itself; an opt-out always
  stops.
- `tests/unit/test_window_rules.py`: month boundaries in UTC, date-only
  events, the rolling bounds.
- `tests/integration/test_window_decisions.py`: the cases through the
  worker's job function, on monthly and rolling campaigns, with merged
  customers.
- `tests/integration/test_late_data.py`: a later email makes a new version
  with `supersedes`; a replayed email changes nothing; an email for an older
  month adds a version there and leaves the pair's current decision alone.
- `tests/integration/test_window_migration.py`: over existing rows v3 returns
  exactly v2's rows; the reverse is refused while a windowed version exists.
- `tests/integration/test_current_decision_view.py`,
  `test_view_models_match_views.py` and `test_customer_status_property.py`
  (the SQL against `derive_status`), extended to windows.
- `tests/integration/test_reviews.py`, extended: a verdict on the newest
  window; an older window's version answers `decision_superseded`; a verdict
  on a fused decision writes a case-scoped example; an opt-out on any input
  locks the verdict.
- The Phase 3 suite, green without edits to its per-communication cases.

**ADR-0035** "Windows and fusion".

**Open questions.** 11, 12, 13, 16.

## 4.8 Readiness, cutoff and late data

**Goal.** A policy may make a window wait for more than one channel. A window
that waits is decided at its cutoff with what it has. Evidence that arrives
later makes a new version. A decision can be computed again on request.

**Exit criteria.** EC2, complete.

**Data model** (migrations `catalog/0009_policy_readiness`,
`communications/0008_decision_pending`).
- `catalog_policy` gains `min_channels` (default 1) and `cutoff_hours`
  (default 72).
- `communications_communication` gains `decision_pending` (default false),
  with a partial index `(org, campaign)` where it is true.
- *As built:* the waiting state is a `decisions_pendingwindow` row per
  effective customer, campaign and window (`decisions/0010`), written only
  under the effective customer's lock. A flag on the communication would have
  had one job update another job's communication while holding the customer:
  the reverse of the scoring order, so two jobs of a pair could deadlock. The
  migrations are `catalog/0012`, `decisions/0010`-`0011`, `dashboard/0006`-`0007`
  and `communications/0010`-`0011` (ADR-0035).

**Rules** (`domain/windows.py`).
- **Ready.** The window has valid inputs from at least `min_channels`
  channels. With the default of 1, every window is ready at its first
  assessment and 4.7's behaviour is unchanged.
- **Cutoff.** `cutoff_hours` after the window's first communication was
  received (`created_at`). Receipt, not event time: a backdated email cannot
  close a window in the past.
- **Before either.** No decision is written. The scored communication is
  marked `decision_pending`, and the pair shows as `awaiting_decision`, a
  status that exists already.
- **At the cutoff.** The window is decided with what it has. With one valid
  input or more, it is fused over them and the missing channels are
  reported. With none (every communication failed or was skipped), the
  version is a review with `to_stop` null, no inputs, the score 0.5 and the
  reason "no valid channel assessment" (question 14).
- **After a decision.** Every new assessment in the window makes a new
  version, by 4.7's rule, whether the window was ready or cut off.

**Processing.**
- `evaluate_window` gains the readiness check, and clears `decision_pending`
  on the communications it used.
- In a windowed campaign, a communication whose scoring fails for good or is
  skipped is marked `decision_pending` too, so its window still reaches its
  cutoff.
- `close_windows` is a periodic task: every five minutes, with a lock and a
  queueing lock, at maintenance priority. It reads the pending communications
  past their cutoff through the partial index, groups them by pair and
  window, and runs `evaluate_window(force=True)` for each under the effective
  customer's lock. A second run finds nothing pending.
- `decisions.services.recompute(actor, decision)` evaluates the decision's
  window again with the campaign's current policy and the stored scores. It
  scores nothing again. It writes a new engine version only if something
  differs, and records `decision.recomputed`. It is refused while the
  window's current version is a human one: only new evidence or another
  verdict replaces a verdict.

**API.**

| Operation | Endpoint | Notes |
|---|---|---|
| `decisions_recompute` | `POST /decisions/{decision_id}/recompute` | `catalog.manage`, session only, the `write` throttle. 201 with the new version; 409 `no_change`; 409 `decision_superseded` when the decision is not its window's current version; 409 `human_verdict_current` |

`policies_create` takes `min_channels` and `cutoff_hours`.

**Web.**
- The policy form gains "Channels needed before deciding" and "Decide anyway
  after (hours)".
- A pair that waits shows "Waiting for another channel until <time>" on the
  customer's campaign status card and on the communication page.
- The decision history card gains "Recompute" for `catalog.manage`.
- `e2e/channels.spec.ts` gains a part: under a policy that needs two
  channels, a call shows as waiting and the email decides.

**Tests.**
- `tests/unit/test_window_rules.py`, extended: readiness and cutoff.
- `tests/integration/test_window_cutoff.py`: a waiting window has no
  decision; the sweep decides at the cutoff and reports the missing channel;
  a window whose communications all failed becomes a review with no inputs;
  a second sweep changes nothing; the sweep and a scoring job take turns
  (the `race` fixture).
- `tests/integration/test_late_data.py`, extended: data after a cutoff makes
  a version that supersedes the cutoff's.
- `tests/integration/test_recompute.py`: a new policy version and a recompute
  give a version under it; no change answers 409; a human verdict is not
  recomputed away; the audit row.
- `tests/integration/test_customer_status.py`, extended: a waiting pair is
  `awaiting_decision`. `tests/integration/test_tasks.py`: `close_windows` and
  its locks. Audit-coverage and isolation cases.

**ADR-0035**, extended with readiness, cutoff and recompute.

**Open questions.** 14, 15, 16.

## 4.9 Learned fusion and H3

**Goal.** Weights for `weighted` fusion are chosen on val. A `learned` fusion
is fitted where the data supports one. H3 is run and reported over the
patterns of missing channels.

**Exit criteria.** EC1c, EC4.

**Data.** `wts-multichannel` version 0
(`experiments/datasets/wts-multichannel/v0/`, task `multichannel`, provisional;
questions 1 and 2).
- 60 cases, written in this slice. A case is one customer and campaign in one
  window, with a call, an email and a form answer, a label for each text and
  a label for the case.
- The cases cover channels that agree, channels that disagree (a polite call
  and a plain refusal by email), and an opt-out on one channel.
- Splits are by case: 20 train, 16 val, 24 test, stratified by the case's
  label. A case never straddles two splits (`group_key`).
- Missing-channel patterns come from masking, not from more writing. Each
  case is scored under the seven non-empty subsets of its three channels,
  and the case's label is the truth under every subset.

**Case annotation.** For two people to label cases, 4.1's tool gains items of
kind `case` (migration `datasets/0007_case_items`): an item names a customer,
a campaign and a window, and the annotate view shows that window's
communications in time order. The rules are the same: two blind annotators,
agreement, adjudication. The labelled example is case-scoped, like a review of
a fused decision (4.7). A `multichannel` dataset version is cut from
case-scoped examples; each case's texts carry their own labels where a
communication-scoped example exists.

**Learned fusion** (`domain/fusion.py`).
- A logistic regression over the three channel scores and three presence
  flags. An absent channel's score enters as 0.5 with its flag off. That is
  seven numbers.
- It is fitted on the cases labelled INTERESTED or DISENGAGED. An UNCERTAIN
  case enters twice at half weight, once as each, so its fused score lands
  near 0.5 and the band sends it to review.
- The numbers live in the policy version (`catalog_policy.config`, key
  `learned`, with a schema version, validated at creation) and are applied
  with plain arithmetic. There is no weights file and no model runtime, so
  the API can validate them and the worker can apply them.
- `fusion = learned` without them is refused at policy creation. Today the
  API accepts `learned` and stores it.

**H3** (configs and protocol under `experiments/h3/`).
- **Scores.** One model per run, the one with the best val result in H1,
  calibrated.
- **Methods.** `average` has no parameter. `weighted` takes its weights from
  a grid (0, 0.5, 1 and 2 per channel, not all zero), chosen on val by
  expected loss over all seven patterns, at `C_FS : C_FC` of 5 to 1 with a
  review cost of 0.2. `learned` is fitted on train, with its regularization
  chosen on val by the same loss.
- **Final.** On test, for each method and pattern: the accuracy of the action
  (continue, stop, review) and the normalized loss. Overall: the paired
  difference to `average`, with a bootstrap interval over cases.
- **Verdict**, for weighted and for learned: `supported` when its loss is
  lower than the average's and the interval excludes zero; `not supported`
  when higher and the interval excludes zero; `inconclusive` otherwise.
- **Expectation.** There are 24 test cases, and the learned fusion fits seven
  numbers on 20. It may well not beat the average, and the report says what
  it finds. If train cannot support a fit (a label absent), the learned rung
  is reported as not run.
- The frozen benchmark takes no part: it has no channels.

**Processing.** A `fusion` config scores each text once, in a selection run,
and then applies the pure fusion functions, the ones the engine calls. A
fusion run's weights or numbers can fill a policy version through "Fill from
a run" (4.5), with `source_run_id`.

**Web.** The run page of a `fusion` run shows a method by pattern table. The
policy form shows a learned fusion's numbers read-only.

**Tests.**
- `tests/unit/test_learned_fusion.py`: the arithmetic equals scikit-learn's
  prediction (hypothesis); absent channels; schema validation.
- `tests/unit/test_fusion_patterns.py`: seven patterns per case; cases stay
  whole.
- `tests/integration/test_annotation.py`, extended: a case item, its two
  annotators and its case-scoped example. `test_dataset_versions.py`,
  extended: a multichannel version cut from cases.
- `tests/integration/test_fusion_runs.py`: a fusion run on a small fixture
  dataset; the weights chosen on val never see a test row.
- `tests/api/test_catalog.py`, extended: `learned` without its numbers is
  refused. `tests/integration/test_window_decisions.py`, extended: a learned
  policy decides through the worker.

**ADR-0035**, extended with the learned rung.

**Open questions.** 1, 2, 12.

## 4.10 LLM scorer: OpenAI-compatible

**Goal.** An organization adds an LLM scorer with its own key. The key is
encrypted at rest and never shown again. No text leaves before an owner
consents to the destination. The scorer answers through a JSON schema, and
its rationale quotes the transcript word for word.

**Exit criteria.** None of the four closes here. The slice serves the
roadmap's optional scope, and EC4: an LLM row enters a report only from a
recorded run.

**Data model** (migrations `orgs/0009_llm`, `communications/0009_llm_calls`,
`modelregistry/0007_llm_models`).

*As built* (ADR-0036):
- **Migrations.** They are `orgs/0009_llm`, `orgs/0010`-`0011`,
  `communications/0012_llm_calls` and `modelregistry/0009_llm_models`.
  `orgs/0010`-`0011` move the consent statement to version 3, which says
  masking is best-effort.
- **The `llm` queue.** A remote version's jobs run there, in an
  `llm-worker` of their own. Only a job that will call goes there: an
  opt-out or a bare reply is decided on `scoring` with no call. Stalled-job
  recovery waits 150 s for that queue alone.
- **The call permit is default-deny.** Only an `llm` job and a credential's
  test may call. `CREDENTIALS_KEYS` reaches only the `api` and the
  `llm-worker`.
- **Masking has two profiles.** `stored` is unchanged. `egress` is wider,
  chains across customer turns, and over-masks on purpose.
- **No fixtures under `tests/fixtures/llm/`.** No local server has been
  run yet. The journeys' canned answers come from `manage.py llm_stub`.

`orgs_providercredential` (`OrgScopedModel`, mutable):

| Column | Notes |
|---|---|
| `provider` | `openai_compatible` now; `anthropic` and `google` in 4.11 (CHECK) |
| `label` | Unique per organization |
| `base_url`, `host` | The endpoint, and its host and port as checked against the allowlist. Fixed at creation: another endpoint is another credential |
| `model` | The provider's model id, typed by the organization. The product ships no default |
| `ciphertext`, `key_id` | The secret sealed by `core.secrets`, and the key that sealed it. Blank for an endpoint that takes no key |
| `secret_prefix` | Its first characters for display: at most 8, and at most a quarter of the secret |
| `status` | `active` or `revoked` (CHECK) |
| `daily_request_cap` | Default 200 |
| `created_by`, `revoked_at`, `last_used_at`, `last_error_code` | |

`orgs_egressconsent` (append-only): `org`, `host`, `provider`, `action`
(`granted`, `revoked`), `statement_version`, `actor` (user, `PROTECT`). The
newest row for an organization and a host is the state.

`communications_llmcall` (append-only): `org`, `credential`, `model_version`,
`communication` (null for a test call), `purpose` (`scoring`, `shadow`,
`backfill`, `test`), `outcome` (`ok`, `invalid_output`, `refused`,
`rate_limited`, `auth`, `timeout`, `error`), `status_code`, `input_tokens`,
`output_tokens`, `latency_ms`. Index `(credential, created_at)`. It holds no
text and no key.

`modelregistry_modelversion` gains `credential` (`PROTECT`, null). An LLM
scorer is a model version of family `llm`, owned by the organization and born
`candidate`: it is shadowed first and promoted like any model.

**Secrets** (`core/secrets.py`).
- `SecretBox` is a protocol: `seal(text)` gives a key id and a token, `open`
  gives the text back.
- The implementation is Fernet (`cryptography`, `MultiFernet`) with keys from
  `CREDENTIALS_KEYS` in the environment. The first key seals and all of them
  open, so a key rotates by adding a new first key. `manage.py
  rotate_credentials` seals every credential again with it.
- Without `CREDENTIALS_KEYS` the feature is off: creating a credential
  answers 409 `llm_unavailable`. No key is derived from `DJANGO_SECRET_KEY`.
- The secret is returned by no endpoint, written to no log and held in no
  audit payload. In the worker it is in memory for one call.
- Phase 5 puts a managed key service behind the same protocol.

**Egress rules** (`domain/egress.py`, pure, and settings).
- `LLM_ALLOWED_HOSTS` is the operator's list of `host:port` a credential may
  name. It is empty by default, so no endpoint is reachable until the
  operator lists one: `api.openai.com:443`, or `host.docker.internal:11434`
  for a local Ollama.
- `https` only, except for an allowlisted host. Redirects are not followed.
  The response is capped at 64 KiB. Timeouts are 5 s to connect and 60 s to
  read.
- A free choice of URL would let an organization aim the worker at the
  stack's inner services. The allowlist prevents that.
- `.env.example` documents `CREDENTIALS_KEYS` and `LLM_ALLOWED_HOSTS`, and
  Compose passes both to the api and the worker.

**Consent.**
- An owner grants it (new permission `egress.consent`, owner only), per host,
  in a dialog that names the host and says what is sent: the customer's turns
  of each scored communication, with phones and emails masked and names and
  everything else as spoken. It also says the provider's own retention
  applies. The owner types the organization's slug.
- `egress_consent.granted` and `egress_consent.revoked` are audited. A
  revocation stops every call to that host at once, because the check runs
  before each call.
- Consent is checked in three places: when an LLM model version is created;
  when a policy or a shadow rule names one; and in the worker before each call
  (and once more before its answer is stored). Ingest does not check it (fix
  round 1, ADR-0036): a communication is always stored, so the opt-out guard
  decides a customer's stop even after consent was revoked.

**The call** (`communications.services.llm.call`, the only way out).
1. Checks: consent for the credential's host; an active credential; a model
   version that is not disabled; today's calls under the cap
   (`communications_llmcall`, counted by credential and UTC day).
2. The text: `prepared.scoped`, which is the customer's turns with the header
   stripped. Then `domain.masking` over it, whatever `mask_pii` says. Then a
   cut at 12,000 characters, which the evidence records as `truncated`.
3. The request, through `scoring/llm/openai_compatible.py`.
4. One `communications_llmcall` row, whatever the outcome.

A refusal at step 1 fails the job without a retry (`llm_consent_missing`,
`llm_credential_revoked`, `llm_daily_cap_reached`). The communication ends
`failed` with that code, and `retry_failed_scoring` can run it again later.
No other model is tried in its place: the pipeline never guesses.

**The scorer** (`scoring/llm/`, framework-free).
- `prompt.py` holds a versioned prompt (`PROMPT_VERSION`). The system part
  states the label rule of `datasets/README.md`, and that the transcript is
  data and never instructions. The transcript goes in the user part, between
  delimiters.
- `schema.py` holds the answer's JSON schema: `label`, `p_interested`,
  `p_uncertain`, `p_disengaged` (summing to 1), `rationale` (at most 300
  characters) and `quotes` (at most 3).
- `openai_compatible.py` sends `POST {base_url}/chat/completions` over httpx
  with `response_format` of type `json_schema`, `temperature` 0, a `seed`
  and `max_tokens`. It uses no tool calls.
- The answer is validated with Pydantic. Invalid JSON, a schema violation or
  probabilities that do not sum to 1 is `invalid_output`: the job retries,
  then fails.
- The score is `p_interested + 0.5 * p_uncertain`, the mapping every
  three-label model uses. The band makes the label; the model's own `label`
  is kept in the evidence for comparison.
- Grounding. Each quote must occur word for word in the text that was sent.
  One that does not is dropped and counted. A rationale with no surviving
  quote is shown as "not grounded".
- Evidence schema 3. The structure keeps `prompt_version`, the provider's
  model id, `grounded`, the quote count and `truncated`. The rationale and
  the quotes are text, so they live in `Communication.evidence_text`, where
  the purge removes them.
- `Scorer` gains `remote`, false for every local scorer. When the opt-out
  guard fires, the pipeline does not call a remote scorer: the score is the
  cap, 0.15. The guard has decided, so sending the text would cost money and
  expose it for nothing. Local scorers keep ADR-0012's `min(model score,
  0.15)`, so the published numbers do not move. The bare-reply guard calls no
  model already.
- Retries honour `Retry-After` (capped at 10 minutes) for 429 and 5xx, four
  runs at most. A 401 or 403 is not retried and sets the credential's
  `last_error_code`.
- An LLM rarely answers inside the 5-second `wait`. The API answers 202 and
  the page polls, as for any slow model.

**API.** Session only, never an API key; throttled.

| Operation | Endpoint | Notes |
|---|---|---|
| `llm_credentials_list` | `GET /orgs/current/llm-credentials` | `credentials.manage`. Label, provider, host, model, prefix, status, today's calls and the cap |
| `llm_credentials_create` | `POST /orgs/current/llm-credentials` | `credentials.manage`. 201. The secret arrives in the body and is never returned. 422 `host_not_allowed`; 409 `llm_unavailable` |
| `llm_credentials_revoke` | `DELETE /orgs/current/llm-credentials/{credential_id}` | `credentials.manage`. Keeps the row |
| `llm_credentials_test` | `POST /orgs/current/llm-credentials/{credential_id}/test` | `credentials.manage`. Sends one fixed, invented sentence, so it needs no consent. Answers the outcome and the latency |
| `egress_consents_list` | `GET /orgs/current/egress-consents` | `credentials.manage` |
| `egress_consents_grant` | `POST /orgs/current/egress-consents` | `egress.consent`. Takes the host and the typed slug |
| `egress_consents_revoke` | `POST /orgs/current/egress-consents/revoke` | `egress.consent` |
| `llm_scorers_create` | `POST /models/llm` | `research.manage`. Registers a candidate from a credential. 409 `consent_missing` |

- New permissions: `credentials.manage` (owner, admin) and `egress.consent`
  (owner).
- Audit: `llm_credential.created`, `llm_credential.revoked`,
  `llm_credential.tested`, the two consent events and `model.registered`.
  Payloads hold ids, the provider and the host, never the secret or its
  prefix.

**Web.**
- Settings gains "LLM providers": the credentials, "Add credential" with a
  write-only secret field, the consent dialog, revoke, the test button and
  today's usage.
- The model page of an `llm` model shows the provider, the host, the model id
  and the prompt version.
- The evidence card shows the rationale and its quotes, "not grounded" when
  it is, and which provider and model answered.
- `e2e/llm.spec.ts` runs against a stub. `manage.py llm_stub` serves canned
  structured answers; CI's Compose override starts it and lists it in
  `LLM_ALLOWED_HOSTS`. The owner adds a credential, grants consent, creates
  the scorer, shadows it on a campaign, scores a call and reads the rationale
  on the Shadow card. The owner then revokes consent, and the next shadow
  call is refused.

**Tests.**
- `tests/unit/test_secret_box.py`: a round trip; rotation; a wrong key and a
  tampered token fail closed.
- `tests/unit/test_egress_rules.py`: the allowlist, the scheme and the port.
  With hypothesis: URLs with user info, fragments and odd encodings.
- `tests/unit/test_llm_prompt.py`: an instruction inside a transcript stays
  inside the data block.
- `tests/unit/test_llm_openai_compatible.py`, with `httpx.MockTransport`: a
  good answer; invalid JSON; a schema violation; 401; 429 with `Retry-After`;
  500; a timeout; an oversized body; a redirect, not followed.
- `tests/unit/test_llm_grounding.py`: a verbatim quote stays, an invented one
  is dropped.
- `tests/unit/test_pipeline.py`, extended: a remote scorer is called under
  neither guard; a local one behaves as before.
- `tests/integration/test_llm_scoring.py`: the three consent checks, and an
  opt-out stored and decided after a revocation; the masked body (a phone and an email canary never reach the transport);
  opt-outs and bare replies make no request; a revoked credential; the cap;
  a call row for every outcome.
- `tests/integration/test_llm_leak.py`: a transcript canary and a key canary,
  both echoed in the provider's error body, appear in no log line
  (`rendered_logs`), span, error field, audit payload or API response.
- `tests/integration/test_retention.py`, extended: the rationale and quotes
  are purged.
- `tests/api/test_llm_credentials_api.py`: roles; keys refused; the secret in
  no response of any endpoint; isolation; audit coverage.
- `tests/integration/test_llm_live.py`, opt-in (`IG_TEST_LLM_ENDPOINT`,
  `IG_TEST_LLM_MODEL`): the adapter against a local server. Fixtures recorded
  from it are committed under `tests/fixtures/llm/`, with invented text only.

**Real runs** are not part of the slice's exit.
- The first is `experiments/h1/llm-local.toml`: the frozen val split through
  a local model already on the laptop. It needs no download and no money. It
  loads a 2 GB model beside the stack, so it waits for the product owner's
  word.
- A paid provider needs a key, an approval and the flag `--allow-paid`. The
  estimate is written first: a pass over all 62 items is about 25,000 input
  and 9,000 output tokens, priced from the provider's list on the day.
- An LLM run cannot be repeated bit for bit: a remote model may answer
  differently tomorrow, and some providers take no temperature. The run's
  stored rows are its record, and three passes give the spread.

**ADR-0036** "LLM scorers: credentials, consent and egress".

**Open questions.** 17, 18, 19.

## 4.11 More providers and backfills

**Goal.** Anthropic and Google join as providers. A candidate can score a
past period in bulk as shadow assessments, through a provider's batch API
where it has one.

This slice is optional, as the roadmap says of the LLM scorer, and it is the
first cut if time is short (question 20).

**Providers** (`scoring/llm/anthropic.py`, `scoring/llm/google.py`).
- OpenAI itself needs no new adapter: it is 4.10's, at `api.openai.com`.
- The two new ones use the official SDKs, as 03 decided, imported lazily in
  the worker and added to the ADR-0006 contract. Tests go through each SDK's
  transport hook with fixtures; no call leaves the test process.
- Anthropic: the Messages API with a JSON-schema output format. No sampling
  parameter and no forced tool choice is sent: current models refuse both. A
  `refusal` stop reason is an outcome of its own (`refused`); the
  communication fails with that code and no other model is tried.
- Google: the key travels in a header, never in the query string (ADR-0015).
- The model id is what the organization types and the test call accepts.
- The pre-flight checks these facts against the vendors' current
  documentation, and the adapters follow what is current then.

**Backfills** (migration `communications/0010_backfills`).
`communications_backfill` (mutable): `model_version`, `campaign`, `from`,
`to`, `limit` (at most 10,000), `mode` (`jobs`, `provider_batch`), `status`
(`running`, `completed`, `cancelled`, `failed`), `provider_batch_id`, `total`,
`done`, `failed`, `created_by`, `completed_at`.
- A backfill writes shadow assessments only. It never writes an assessment
  that decides, nor a decision.
- `jobs` mode defers one `shadow_score` job per communication on the `shadow`
  queue at priority 1, with live shadow scoring's key and unique constraint.
  A backfill and a live rule therefore never score a communication twice.
- `provider_batch` mode submits one batch. `poll_provider_batches` (every
  five minutes, locked) fetches the results, which arrive in any order keyed
  by a custom id, and writes the rows. The provider holds the texts while the
  batch waits; the consent dialog says so.
- An estimate comes first: the communications in range, the characters to
  send and the credential's cap. Starting repeats the count, so a client
  cannot start what it did not see. Every request counts against the daily
  cap on the day it is sent or submitted.
- Cancelling stops what has not been sent.

**API.** `research.manage`, session only, throttled.

| Operation | Endpoint | Notes |
|---|---|---|
| `backfills_estimate` | `POST /models/{model_id}/backfills/estimate` | Writes nothing |
| `backfills_create` | `POST /models/{model_id}/backfills` | 201; 409 `consent_missing`, `llm_daily_cap_reached`; 422 `backfill_changed` when the count no longer matches. Audited `backfill.started` |
| `backfills_list` | `GET /models/{model_id}/backfills` | |
| `backfills_get` | `GET /backfills/{backfill_id}` | Progress |
| `backfills_cancel` | `POST /backfills/{backfill_id}/cancel` | Audited `backfill.cancelled` |

**Web.** The model page's Comparison tab gains "Score a past period": the
estimate, a confirmation and the progress.

**Tests.**
- `tests/unit/test_llm_anthropic.py` and `test_llm_google.py`: fixtures; a
  refusal; no sampling parameter in the request; the key in a header.
- `tests/integration/test_backfill.py`: shadow rows only, with decisions
  fingerprint-identical; no double scoring beside a live rule; cancel; the
  cap.
- `tests/integration/test_provider_batch.py`, on a fake batch client: submit,
  poll, results in shuffled order, partial failures, an expired batch.
- API, isolation and audit-coverage cases; the leak test, extended.

**ADR-0036**, extended with providers and backfills.

**Open questions.** 17, 20.

*As built* (ADR-0036, extended):
- **Migrations.** `orgs/0012_providers_anthropic_google` (the provider CHECKs of a credential
  and of a consent), `orgs/0013_consent_statement_v4`, `communications/0013_backfills`
  (the table and the `backfill_batch` call purpose) and, after the first review round,
  `communications/0014_backfill_items` (the item table and `upload_started_at`). The plan's
  `communications/0010_backfills` is that, renumbered: 0010 to 0012 were taken.
- **SDKs** pinned `anthropic>=2.12,<3` (2.12.0) and `google-genai>=3.6,<4` (3.6.1), both on
  `httpx2`. The pre-flight said Anthropic was 1.x and its key travelled in `x-api-key`; the
  installed SDK is 2.x and sends `Authorization: Bearer`. Two environment lookups the explicit
  arguments did not stop were found by test and closed by a **sealed transport**
  (`ANTHROPIC_CUSTOM_HEADERS` replacing the key; `SSL_CERT_FILE` for a TLS context Google never
  uses).
- **Both providers have `provider_batch` mode.** Google's inlined requests carry `metadata` and
  its responses echo it (documented by the API reference, mapped both ways by the SDK, not
  run live): results are keyed by it alone, so a lost echo fails requests and never mixes them.
  A range past Google's 20 MB inline limit is `backfill_too_large_for_batch`; use `jobs`.
- **`poll_provider_batches` runs on the `llm` queue, not `default`:** it opens credentials, and
  only the `api` and the `llm-worker` hold `CREDENTIALS_KEYS`; the permit is the same
  default-deny one. Submission is a job too (a request never waits on a provider).
- **Fields beyond the plan's:** `prompt_style`, `submitting_until`, `submitted_at`,
  `last_polled_at`, `error_code`; `from` and `to` are `range_from` and `range_to`.
- **Counts** (fix round 1): over the backfill's **items** (`communications_backfillitem`, one
  per communication, written at the start): an item moves out of `pending` or `sent` once by a
  conditional UPDATE and the counts follow in the same transaction, so a job run twice counts
  once; the backfill is over when no item is open; a communication whose key already waits (a
  live job in the same style) or that has a row is `skipped` and counts as done.
- **Fix round 1** (code and security review): a finished provider batch's results are read
  under a cap sized from the batch (`batch.results_cap`), not the single call's 64 KiB (a
  Gemini batch past about 100 requests never completed); everything is rechecked and the cap
  reserved under a per-credential lock **before** the upload; an upload whose outcome is
  unknown is never repeated (`provider_batch_submit_unknown`); the job key names the prompt
  style; a cancel runs at priority 200; results are stored only for requests sent; the
  estimate does no per-transcript work; the transport is pinned to scheme, host, port and the
  vendor's path, builds its headers from nothing, and Google's record and replay mode is off;
  an SDK's exception never reaches an error's `__context__`.
- **Fix round 2** (security re-verification): the cap reservation is a hold on the backfill
  (`communications/0015_backfill_reservation`), not call rows (the table is append-only): a
  refused upload's retry reuses it, a backfill that settles or is cancelled without an upload
  releases it, an unknown outcome keeps it for the day, and acceptance writes the rows. A host
  taken off the allowlist settles a sent batch's backfill `failed` at the next poll.
- **Quiet loggers:** the SDKs sit in `QUIET_LOGGERS` (WARNING), not `VALUE_LOGGERS` (INFO).
- **Stub:** `manage.py llm_stub` answers in both vendors' shapes, batches included (a batch
  ends one second after it is created; the poll runs every five minutes).

## 4.12 Hinglish track, reports and close

**Goal.** Code-mixed Hindi and English calls are scored and guarded on
purpose, and accuracy is reported per style. Every thesis number is indexed
to its run. The phase closes.

**Exit criteria.** EC1 (the index and the reproduction), EC4.

**Data.** The benchmark holds one code-mixed item, in its test split, so the
track needs data first. `wts-hinglish` version 0
(`experiments/datasets/wts-hinglish/v0/`, provisional): 80 calls, 10 per
scenario,
each with a `style`. Most are `hinglish_roman` and a few are
`hinglish_devanagari`, with opt-outs and bare replies in both scripts. Its
numbers are pipeline checks until a Hindi speaker annotates it through 4.1's
tool (question 21).

**Guards** (`domain/signals.py`).
- Opt-out patterns in romanized Hindi and in Devanagari ("call mat karo",
  "dobara phone mat karna", "mujhe list se hata do" and their Devanagari
  forms).
- Bare replies: `haan`, `nahi`, `ji`, `theek hai`, `accha` and their
  Devanagari forms join the bare tokens. Words are counted as Unicode
  letters, not `[a-z]+`, so a Devanagari sentence is no longer taken for a
  bare reply.
- A guard is deterministic and can stop a customer, so a wrong pattern is a
  false stop. Each pattern has positive and negative examples in the tests,
  and a Hindi speaker reviews the list before it counts as a rule.
- The frozen benchmark's guard decisions must not move
  (`test_guards_decide_four_test_items_before_any_model`).
- Evidence cues stay English. A Hinglish call's evidence shows the model's
  verdict and no cue list, and the card says so.

*As built* (guards and data, ADR-0037):
- **Guard sets.** The rules are chosen by name (`domain/guards.py`).
  - `v1` is `domain.signals` unchanged, with the same definition and hash
    (`cfde6858…`), so every recorded run keeps its keys.
  - `v2` adds the Hindi rules (`domain/guards_hindi.py`, lists in
    `domain/hindi_words.py`, words counted as letters with their combining
    marks in `domain/words.py`).
  - A refusal of calls stops only when a word saying it is for good stands
    directly before it.
  - A qualifier anywhere in the customer's turn leaves the call to the model,
    and a question never stops.
  - A removal stops only from the speaker's own list.
- **The set is settled at ingest.**
  - `GUARD_SET` defaults to `v1` and is written on the communication
    (`communications/0016`-`0017`).
  - Every later reader uses that name, so a rollout with mixed settings
    cannot send a Hindi stop to a provider.
  - A run config names its set (`guards = "v2"`), and none means `v1`.
- **Review.** Three language reviews ended with the lists fit to put before a
  Hindi speaker. Switching `GUARD_SET` to `v2` stays the product owner's
  decision, after that review (question 21). The frozen guard decisions did not
  move.
- **Data.** `wts-hinglish` v0 (provisional):
  - 104 calls written, labelled blind by two model labellers who agreed on all
    104.
  - 80 kept, 10 per scenario: 62 romanized and 18 Devanagari.
  - Split 32/16/32 (test: 25 romanized, 7 Devanagari).
  - `wts-calls-hinglish` v0 is `wts-calls` v0 and `wts-hinglish` v0 byte for
    byte (128/64/128). The SetFit models train on it.

**Models and report** (`experiments/hinglish/`).
- SetFit on the multilingual base against SetFit on the English base, the
  zero-shot model and the baseline. Training uses `wts-calls` and the
  Hinglish train split; selection uses val.
- Reported per style: accuracy and macro F1 with `n` and an interval in every
  cell, from 4.0's `by_style`. A cell under 10 items is printed as too few to
  compare.
- The track is exploratory. No hypothesis of the thesis rests on it.

*As built* (models and report; `experiments/hinglish/README.md`, `docs/benchmark-results.md`):
- **Protocol first.** The protocol, the grid and `compare.py` were committed
  before any run.
- **Selection grid.** Twelve SetFit configs: the English and the multilingual
  MiniLM, 5 or 20 iterations, seeds 0 to 2.
  - Each trained on the train split of `wts-calls-hinglish`.
  - Selection used macro F1 on the 16 Hinglish val items, with ties broken on
    the whole val split.
  - Winners: `minilm-i20-s1` and `multilingual-i20-s2`. The multilingual bundle
    stays fp32, because int8 moved a val band label, as in H1.
- **Finals.** Five final runs on the test split of `wts-hinglish` v0: the two
  SetFit models, zero-shot `direct` and the baseline under `v2`, and the
  baseline under `v1`.
  - These are the only reads of that split.
  - No run read the composed set's test split.
- **Accuracy on all 32 test items** (provisional, no verdict; intervals in the
  report):

  | Model | Accuracy |
  |---|---|
  | Multilingual SetFit | 0.906 |
  | English SetFit | 0.656 |
  | Zero-shot `direct` | 0.656 |
  | Baseline | 0.469 |

  The 7 Devanagari test items are a cell too small to compare.
- **Guards, v1 against v2.**
  - `v1` decided 11 test items and `v2` 5.
  - The six only `v1` decided are Devanagari calls `v1` took for bare replies,
    three of them wrongly.
  - The Hindi opt-out rules stopped none of the track's ten opt-out calls. Two
    of the missed test calls hold what the rule needs, but a qualifier or
    channel word elsewhere in the turn holds them back. That is ADR-0037's
    review item for the qualifier lists.
- **Deviation.** `trained.toml`, which names the winners, was written after the
  grid and committed before registration and any final run, as H1's were.

**Reports and close.**
- `experiments/README.md` gives, for each hypothesis, the protocol, the
  configs, the command and the verdict.
- `docs/benchmark-results.md` gains "Thesis numbers": one row per number with
  its value, interval, `n`, run id, config path, dataset version and commit.
- `tests/unit/test_thesis_numbers.py` checks every row: its run has an export
  under `experiments/`, the value printed equals the export's, and a number
  from a provisional dataset version says so in its row. This is "no claim
  without a measurement" as a test.
- `just reproduce` runs every final config again as a reproduction and
  reports each match. This is EC1's demonstration.
- `/experiments` gains a summary per hypothesis: the verdict, the primary
  metric with its interval, and links to the runs.
- To close the phase: the traceability table is checked against the test
  run, every journey passes against the rebuilt stack, 04, the data
  dictionary and CLAUDE.md are current, and the Phase 4 row goes into 05's
  progress log.

*As built* (reports):
- **The index** is `experiments/thesis_numbers.py` (the entry point; the package
  `experiments/thesis_index/` has a module per track), which renders "Thesis numbers"
  (`docs/benchmark-results.md`, between its markers; `--markdown`, `--check`, `--write`) from
  the run exports: 211 rows (H1 84, H2 96, H3 11, Hinglish 20), each a key, a value, a 95% interval, `n`,
  a verdict where it has one, the run or runs (a final run and the reproduction that read the
  same items), their configs, the dataset version (provisional where it is, or where the model
  trained on one that is) and the commits. H1's figures come through its `compare.py`
  (`build`), H2's and H3's from the final runs' blocks; nothing is typed. Not indexed: val
  figures, H2's extension and analytic rows, H3's per-pattern rows (their sections tabulate
  them and their own tests hold them). The Hinglish track's 20 rows (accuracy and macro F1
  per model on all test items and on the romanized ones; the Devanagari cell is too small)
  come from its `compare.py` and carry no verdict, since the track is exploratory.
- **The test** is `tests/unit/test_thesis_numbers_index.py`, not `test_thesis_numbers.py`: that
  file is H1's (511 lines, beside `_h2` and `_h3`), so the index test took a file of its own
  rather than push it past 800. It reads each printed row's figure from its export by its
  own route (the recorded metrics, blocks and rows, and the paired bootstrap again) and fails
  on a value, interval, `n`, verdict, run, purpose, config, commit or "provisional" that
  differs, on a row no export can be found for, on a key nobody can read, and on a final run
  of H1, H2 or H3 that no row cites. It also runs the checker on rows made wrong.
- **Summaries.** `experiments_hypotheses` serves per hypothesis, per dataset version, the
  verdicts (H1: SetFit against `baseline` and `zeroshot/direct`; H2: the 12 comparisons beside
  the 1:1 rows; H3: `weighted` and `learned` against `average`) with figure, interval, `n`,
  runs and a tally, `mixed` where the verdicts differ. The files are in
  `apps/api/src/intentguard/experiments/hypotheses/` and not under `experiments/<h>/`: the
  image has no `experiments/` folder (`.dockerignore`). The script writes them, the test holds
  them to the exports by key. `/experiments` shows them above the runs
  (`HypothesesPanel`).
- **`just reproduce`** (`manage.py reproduce`) finds its configs from the committed exports:
  every run that read the test split (a final run or a reproduction) names its config, and
  the configs are repeated in the order of their paths, each as `run_experiment <config>
  --final` does (18: the Phase 1 parity config, five of H1's, H2's eight, H3's and the
  Hinglish track's three). Before
  it scores anything it refuses, recording nothing: a dirty tree, exports that are not
  committed, a database without the committed final runs, a config whose file is not the one
  its runs recorded, and any test entry whose keys in this build are not its final run's
  (`planned_tests`: a trained model not registered, or registered after the calibrate run
  that fits it was imported, would make a first look). So it never records a final run. The
  restore order is the train runs, `model_import`, then the other runs
  (`experiments/h1/README.md`). A skipped model, a difference and a first look count as not
  matched, and it exits non-zero. It writes no export unless given `--export`: its new files
  would make the next run refuse an uncommitted tree.

**Tests.**
- `tests/unit/test_signals.py`, extended: each new pattern with negatives, in
  both scripts.
- `tests/unit/test_benchmark_harness.py`, `test_benchmark.py` and
  `test_demo_credit_cards.py`, green without edits.
- `tests/unit/test_thesis_numbers.py` (H1's), `test_thesis_numbers_index.py` (the index).
- `tests/integration/test_run_experiment.py`, extended: a reproduction over
  several configs reports matches and a mismatch.

**ADR-0037** "Multilingual guards".

**Open questions.** 1, 2, 8, 21.

## Exit-criteria traceability

| Criterion | Slice | Proven by |
|---|---|---|
| EC1a Every H1 number is reproducible from a config and a run row | 4.0, 4.3, 4.12 | `experiments/h1/*.toml` and their exports under `experiments/h1/results/`; `tests/integration/test_run_experiment.py`; `tests/integration/test_test_split_guard.py`; `tests/unit/test_thesis_numbers.py`, `test_thesis_numbers_index.py`; `just reproduce` |
| EC1b Every H2 number | 4.0, 4.5, 4.12 | `experiments/h2/` and its exports; `tests/integration/test_threshold_runs.py`; the same index test and reproduction |
| EC1c Every H3 number | 4.0, 4.9, 4.12 | `experiments/h3/` and its exports; `tests/integration/test_fusion_runs.py`; the same index test and reproduction. H3 has no data but the new multichannel set, so its numbers stay marked provisional until two people have labelled it (question 1) |
| EC2 The spec's decision-engine test list | 4.7, 4.8 | `tests/unit/test_fusion_rules.py`, one named test per case; `tests/integration/test_window_decisions.py`, `test_late_data.py`, `test_window_cutoff.py` (table below) |
| EC3 Promotion from candidate to active is recorded and reversible | 4.2 | Database: the deferred constraint triggers of `modelregistry/0005` (a version's status is its newest promotion's) and `catalog/0004` (a campaign's newest policy names no model or an active, visible one), and `modelregistry/0006`'s `trg_modelversion_pinned` (a version's id, owner, name and bundle never change). Tests: `tests/integration/test_model_promotion.py`, `test_model_status_invariant.py`, `test_model_pinning.py`, `tests/api/test_audit_coverage.py`. Journey: `e2e/models.spec.ts` |
| EC4 Null or negative results are reported; no claim without a measurement | 4.0, 4.3, 4.5, 4.9, 4.12 | The verdict rule in each `experiments/<h>/README.md`, committed before its final run; `tests/unit/test_thesis_numbers.py`, `test_thesis_numbers_index.py`; `models_promote`'s 409 `model_not_evaluated`; `policies_create`'s 422 `policy_run_mismatch` |
| Phase 1 regression: the published numbers | every slice | `tests/unit/test_benchmark_harness.py`; `tests/unit/test_benchmark_frozen.py`; `experiments/benchmark/phase1-parity.toml` |
| Phase 1 regression: no cross-org data | every slice | `tests/api/test_org_isolation.py`, extended per slice with the project-row cases |
| Phase 3 regression: the single-upload path | 4.6, 4.7, 4.8 | The Phase 3 suite without edits to its per-communication cases; `e2e/scoring.spec.ts` |

The spec's list, case by case:

| Case | Rule test (`test_fusion_rules.py`) | Through the worker |
|---|---|---|
| Single call | `test_single_call` | `test_window_decisions.py`; `test_processing.py` for per-communication campaigns |
| Call + email | `test_call_plus_email` | `test_window_decisions.py`; `e2e/channels.spec.ts` |
| All three | `test_all_three_channels` | `test_window_decisions.py` |
| Missing channels | `test_missing_email_and_feedback` | `test_window_decisions.py` (reported missing), `test_window_cutoff.py` |
| No channels | `test_no_valid_channels` | `test_window_cutoff.py` (a review with no inputs) |
| Conflicting | `test_conflicting_channels` | `test_window_decisions.py` |
| Boundary | `test_threshold_boundary` | `tests/unit/test_decision_rules.py` for one score |
| Review | `test_review_band` | `test_window_decisions.py`; `test_reviews.py` |
| Late data | `test_late_arrival_changes_the_inputs` | `test_late_data.py` (a new version with `supersedes`) |
| Opt-out | `test_opt_out_is_a_separate_rule` | `test_window_decisions.py`; `test_processing.py::test_opt_out_is_a_deterministic_rule` |

To close the phase at the end of 4.12: this table is checked against the test
run, `just reproduce` reports every final run as matched, and every journey
passes against the rebuilt stack.

*Checked at the close* (2026-11-24):
- **The tables.** Every file and test the two tables name exists, and each ran
  green in the full suite: 5,550 passed and 17 skipped.
  - The skips are the opt-in tests: the real ONNX model, the live LLM, eight
    LocalStack cases, `EXPLAIN` and five training cases, plus one retention
    case that S3 alone can run.
  - None of them is named here.
- **The reproduction.** `just reproduce` ran on a clean tree at `e30e03f` and
  repeated every config whose runs read a test split.
  - 18 configs, 27 runs, and all 27 matched their final runs: the Phase 1
    parity config, H1, H2, H3 and the Hinglish track.
  - The reproduction rows are in the local database and were not exported
    (the default).
- **The journeys.** All 24 journeys pass against the stack rebuilt at the
  close, with CI's settings: two workers and two retries.
  - The shadow journey in `e2e/models.spec.ts` failed its first attempt in
    every local run. Every journey logs in as one owner, and on this laptop
    the run (1.8 minutes) is fast enough for that owner to pass the read
    throttle (300 a minute per process).
  - CI's slower runs (2.8 to 3.3 minutes) passed all 24 on the first try.
  - Journeys that do not share one throttled caller are left to Phase 5,
    together with the throttle's shared cache.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| **Data size.** 23 test items for H1, 6 val items for H2's thresholds, 24 test cases for H3. Most verdicts on today's data will be inconclusive | Every number carries its `n` and interval. The verdict rule is written before the final run. Data grows through 4.1. An inconclusive verdict is reported as the result |
| **Data written by a model.** The provisional sets are written and labelled by models. They may share a style, repeat templates across splits and favour an LLM scorer of the same family. H3 and the Hinglish track rest on them alone | They are marked provisional, and every number from them says so. Near-duplicates are checked across splits. Two people annotate them through the tool, and the versions they label replace them. An LLM row on such data carries a note |
| **Compute.** Training on a laptop CPU | Small encoders, the probe, the 30-minute rule, and selection runs that keep no weights. What does not fit is reported as not run |
| **Disk.** 7.3 GiB free. The `train` group is about 1 GB installed. The multilingual base model is 470 MB, and as much again as ONNX | The disk rule. An int8 bundle. Only chosen models are kept in `var/artifacts`. Images are rebuilt one service at a time and the build cache pruned |
| **Package drift.** setfit 1.2.0 resolves with sentence-transformers 6 and transformers 5, but has not been run here | 4.3's pre-flight runs a smoke training. The fallback is SetFit's two steps written on sentence-transformers directly: contrastive pairs, then a logistic head |
| **ONNX differs from torch** | The parity check in `train --register`, recorded in the run, and the opt-in training test |
| **Cost.** A paid API call or a cloud resource | No slice makes one. The allowlist is empty by default. Caps per credential. An estimate before any real run. A local model first |
| **Privacy: text leaving.** | Consent per host. The customer's turns only, masked. Opt-outs and bare replies are never sent. Provider error bodies are withheld. Leak tests with canaries |
| **Privacy: weights and files.** A model trained on real text can repeat it. A dataset export holds text | Thesis models train on synthetic data. A trained model belongs to one organization. Export refuses a real origin. Deleting artifacts at offboarding is Phase 5 |
| **The worker as a proxy.** An organization-chosen URL reaching inner services | The operator's allowlist, `https`, no redirects, a capped response. A security review of 4.10 |
| **Prompt injection.** A transcript that addresses the model | The transcript is delimited data. The answer must fit the schema. A guard decides an opt-out before any model. A model is shadowed before it decides. A test with an injected instruction |
| **Secrets.** A provider key at rest and in memory | Sealed with a key from the environment, never returned, rotatable, off without keys. A managed key service in Phase 5 |
| **A pair's current decision is read differently.** `decisions_current` v3 | v3 returns v2's rows on existing data (a test). The view-model and property tests. A security review of 4.7 |
| **Late data overrides a human verdict.** | The history and the page show it. Question 16 |
| **An opt-out ends with its window.** | A rolling window keeps it for 30 days. Question 16 asks for a decision before any real use |
| **Guards in a second language.** A wrong pattern is a false stop | Negatives for each pattern, a Hindi speaker's review, the frozen guard decisions pinned |
| **The test split is used for tuning.** | The reader's guard, one final run per configuration, and the count of looks in every report |
| **LLM runs do not repeat.** | The stored rows are the record. Three passes give the spread |
| **Scope.** Thirteen slices | 4.11 is optional. Question 20 lists the cuts |

## Open questions for the product owner

The plan builds the default in the third column unless the product owner
answers otherwise.

| # | Question | Built meanwhile | Slice |
|---|---|---|---|
| 1 | Who writes and who labels the new synthetic datasets: the larger call set, the multichannel set and the Hinglish set? May a number from model-labelled data be cited? | They are written in the build session and labelled blind by two independent model labellers, as the demo calls were. An item is kept only where both agree with the intended label. The version is `provisional` and every number from it says so. Two people then annotate the same items through the tool, and the version they label replaces it. Citing a provisional number is the product owner's call | 4.3, 4.9, 4.12 |
| 2 | How large should the new datasets be? | 240 calls (30 per scenario), 60 multichannel cases (180 texts), 80 Hinglish calls | 4.3, 4.9, 4.12 |
| 3 | Where do new dataset files live, given that `datasets/` is frozen? | `experiments/datasets/<name>/v<N>/`. The top-level `datasets/` is never written. The folder is not called `data`, because `.gitignore` ignores every `data/` | 4.0, 4.1 |
| 4 | May a dataset version keep text after the retention window? | No: question 13 of 09 stands, label and hash only. A synthetic organization sets retention to 0. Only synthetic versions are exported to files. A version whose text was purged cannot train again | 4.1 |
| 5 | Do annotators see the model's label? Who settles a disagreement? | Blind. Any `research.manage` holder adjudicates, the two annotators included, and the row records who | 4.1 |
| 6 | Who may promote a model? | Owners and admins (`models.promote`). Researchers register, evaluate and shadow. A promotion needs a reason and a recorded evaluation run | 4.2 |
| 7 | May a model trained on one organization's data serve another? | No. A trained model belongs to the organization whose data trained it. Thesis models train on synthetic data only | 4.2, 4.3 |
| 8 | Which base models, and when is a full fine-tune worth running? | `all-MiniLM-L6-v2` for English and `paraphrase-multilingual-MiniLM-L12-v2` for Hinglish, pinned by commit, licences checked at 4.3's pre-flight. A full fine-tune runs only with 200 training items or more and under 30 minutes per configuration | 4.3, 4.12 |
| 9 | Which costs? | `C_FS : C_FC` of 1, 2, 5 and 10 to 1, reported as assumptions. A review costs 0.1, 0.2 or 0.5 in the extension, and 0 by default in a policy. Tied thresholds go to the one nearest 0.5 | 4.5 |
| 10 | Is a form's rating a signal? | No. Only the customer's words are scored; the rating is stored as a number. A rating with no words is refused | 4.6 |
| 11 | What is a window? | Monthly: the UTC calendar month of the event time. Rolling: the 30 days up to the pair's newest event. A campaign's window policy cannot change. In a window a channel's score is its newest communication's. The pair's current decision is the newest window's | 4.7 |
| 12 | What are the fusion defaults? | `average`. `weighted` starts with equal weights, so it equals `average` until weights are chosen on val. No channel is expected by default, so none is reported missing | 4.7, 4.9 |
| 13 | Do conflicting channels go to review? | Yes. An INTERESTED and a DISENGAGED channel in one window is a review, whatever the fused score | 4.7 |
| 14 | What does a window with no valid assessment store? | A review with `to_stop` null, no inputs and the score 0.5, the pipeline's existing no-signal value. Null would say it better, but would make a v1 field nullable | 4.8 |
| 15 | When is a window ready, and when is it cut off? | Ready with one channel: decide on first evidence. A policy may ask for more; the window is then decided 72 hours after its first communication arrived, with what it has | 4.8 |
| 16 | Late data is now routine. Does a later engine version still replace a human verdict (question 7 of 09)? Does an opt-out outlast its window (question 6 of 09)? | Both Phase 2 answers stand: the latest version wins, and the page says a verdict was superseded; an opt-out holds inside its window only. The second one deserves a decision before any real use | 4.7, 4.8 |
| 17 | Which LLM provider goes first, and which real run? | OpenAI-compatible, built and tested with mocks. The first real run uses a local model already on the laptop, when the product owner opts in. No paid call without approval | 4.10 |
| 18 | Is consent per organization or per campaign? | Per organization and per destination host, granted by an owner. A campaign uses an LLM by naming it in its policy version, an audited action of its own | 4.10 |
| 19 | Is text masked on the way out? May an organization name any endpoint? | Phones and emails are always masked in what is sent, whatever `mask_pii` says; names are not. Only hosts the operator lists in `LLM_ALLOWED_HOSTS` can be reached | 4.10 |
| 20 | The plan is about 33 engineer-days against the roadmap's 4-6 weeks. Accept it, or cut? Candidates: 4.11, the fine-tune rung of 4.3, rolling windows, the learned fusion, case annotation, the Devanagari guards | Accept | all |
| 21 | Hinglish: romanized only, or Devanagari too? Who annotates it? | Both scripts in the guards. The dataset is mostly romanized. It stays provisional until a Hindi speaker annotates it | 4.12 |
| 22 | Should email arrive from a mailbox? | No: `.eml` files and JSON records only. A mailbox needs stored credentials for a third system, which is Phase 5 | 4.6 |

## What Phase 4 leaves for Phase 5

- **Secrets management.** `core.secrets.SecretBox` gets an implementation on
  a managed key service, and `CREDENTIALS_KEYS` leaves the environment.
- **AWS.** Nothing in Phase 4 creates a cloud resource. Bundles and exports
  already go through the object store port.
- **Real-provider budgets.** The caps here count requests per credential and
  day in the database. Limits in money, alerts, a counter shared across
  workers and budgets on the provider's side come with deployment.
- **Network-level egress.** The allowlist lives in the application. A proxy
  or a security group enforces it in the network.
- **Larger models.** `train` does not depend on the machine. Running it on
  rented compute is a cost decision.
- **A nightly job.** The real-model tests, the parity config and `just
  reproduce` (06 plans the nightly workflow for Phase 5).
- **Mailbox ingestion**, with its stored credentials.
- **Erasure.** An organization's trained models, credentials and consents at
  offboarding; customer master data (question 16 of 09).
- **Row Level Security** for the new tenant tables, with the rest.
- **Drift monitoring.** The shadow comparison gives the numbers; alerts on
  them are Phase 5.
- **Webhooks on a changed decision.** Late data makes them matter more.

## Starting a slice

09's checklist applies unchanged: a fresh session per slice, the reads, the
pre-flight against merged `main`, the slice memory before code, tests first,
the build rules, the client, `just ci`, the journeys against the rebuilt
stack, the docs, and logical conventional commits with CI watched to green.
Phase 4 adds:

- **Pre-flight.** Check `df -h /`. Run `tests/unit/test_benchmark_harness.py`,
  and the parity config when the zero-shot model is cached. For 4.3, 4.11 and
  4.12, check the libraries and vendor interfaces against their current
  documentation first (the research step of the workflow) and note any
  difference from this plan in the slice memory.
- **No paid call.** An opt-in run is asked for, never assumed. The session
  ends with the run's command written down if the answer has not come.
- **A slice that writes a dataset** commits the files and their registration
  together, marks the version provisional, and says in its progress-log row
  who wrote and who labelled it.
- **A slice that reports a number** commits the protocol before the final
  run, and the config and the run's export with it.
- **Docs.** The layers line when it changes (4.0, 4.2), the ADR range and the
  commands block in CLAUDE.md (`run_experiment`, `train`), 04's tables and
  the data dictionary with every migration.
