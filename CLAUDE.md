# IntentGuard v2 — working notes for Claude Code

IntentGuard scores customer communications for interest versus disengagement
and recommends whether an outreach campaign should keep contacting a customer
(the "When-To-Stop" decision). This repository is the greenfield v2 rebuild of
a prototype; the prototype is reference material only and lives elsewhere.

Read `docs/plan/README.md` first, then the progress log at the top of
`docs/plan/05-roadmap.md` to see where the work stands. Work to the phase exit
criteria in that file and append a row to the progress log when a slice lands.
Decisions are ADRs in `docs/adr/` (0001–0040); add one when you make a new one.
Operator procedures are runbooks in `docs/runbooks/`.

## Stack and layout

| Part | What | Where |
|---|---|---|
| API | Django 6.1 + Django Ninja, django-allauth (headless), django-unfold admin | `apps/api` |
| Worker | Procrastinate (Postgres-native queue), same package and image as the API | `apps/api/src/intentguard/worker` |
| Web | Next.js 16 (Cache Components), shadcn/ui on Base UI, TanStack Query, react-hook-form + zod 4 | `apps/web` |
| Client | TypeScript SDK and query hooks generated from the API's OpenAPI with hey-api | `packages/api-client` (never edit `src/generated*`) |
| Data | PostgreSQL 18 only; frozen synthetic benchmark | `datasets/` (byte-identical, never edit) |
| Infra | One Compose file for the laptop, CI and the test server, behind Caddy on 127.0.0.1:8080 (`CADDY_PORT`, `BIND_ADDRESS`), with overlays for the LLM stub, LocalStack (S3 mode) and Grafana; Dockerfiles (the Caddyfile, the role scripts and Mailpit's start-up check are built into images); CI; the Hetzner test server's Terraform and its runbook (ADR-0040, `docs/runbooks/test-server.md`) | `infra/`, `infra/terraform/`, `.github/workflows/` |

Python 3.14 with uv (workspace), Node 24 with npm workspaces (not pnpm, by
decision). `just` wraps the common commands; the justfile is the source of
truth for how things run.

## Commands

```bash
just install                 # uv sync --all-packages --all-extras; npm ci
just db && just migrate      # Postgres in Docker (a new volume makes the database roles; the root .env may set POSTGRES_PORT=5433); migrate runs as OWNER_DATABASE_URL
just db-roles                # the two roles (intentguard_owner, intentguard_app) in a running database, idempotent: once on a volume made before slice 5.0 (ADR-0038, docs/runbooks/database-roles.md)
just bootstrap               # owner e2e@intentguard.local / e2e-password-change-me, org "lab", reviewer e2e-reviewer@intentguard.local / e2e-reviewer-password-1
just seed-demo | seed-demo-stack   # demo cards, customers, calls and the candidate model (cli/demo, idempotent); waits for the worker
just model-import-stack <bundle.zip> <org> <name> <version>   # register a candidate model inside the stack
just reset                   # asks, then deletes local data volumes (not the model cache) for a clean demo
just dev-api | dev-web | dev-worker | dev-shadow-worker | dev-llm-worker   # shadow jobs (ADR-0032); LLM calls (ADR-0036)
just api-lint                # ruff, mypy (strict), import-linter, makemigrations --check, check --deploy
just api-test                # pytest on a real Postgres, coverage gate 80%, warnings are errors
just web-lint | web-test     # Biome + tsc / Vitest
just gen-client              # export OpenAPI and regenerate packages/api-client (CI fails if stale)
just up && just bootstrap-stack   # full stack on http://localhost:8080 (or the root .env's CADDY_PORT)
just up-e2e                  # the stack with the LLM stub (infra/compose.e2e.yaml), as CI's e2e job
just up-s3 | localstack      # S3 mode on LocalStack Pro (LOCALSTACK_AUTH_TOKEN in .env)
E2E_BASE_URL=http://localhost:8080 npm run e2e -w web   # Playwright against the stack (same port)
python3 infra/edge_check.py http://localhost:8080   # the edge against the running stack: the admin's fence, the security headers, failed logins per client and per account, the scheme (ADR-0040; --edge cloudflare for TRUSTED_EDGE=cloudflare)
python3 infra/withheld_check.py [-f infra/compose.e2e.yaml]   # no service holds a secret it does not use: the Compose file rendered as a laptop and as Coolify run it, made-up secrets (ADR-0040)
cd apps/api && uv run manage.py eval --split val --models baseline,zeroshot --styles direct,literal,role   # train or val only
cd apps/api && uv run manage.py run_experiment experiments/benchmark/phase1-parity.toml --final   # a config's runs, test split included
cd apps/api && uv run manage.py run_experiment experiments/<name>/<calibrate>.toml [--org <slug>]   # a calibrate config: one calibration per version and style
cd apps/api && uv run manage.py dataset_register datasets/synthetic --name wts-synthetic   # committed files only; dataset_verify re-hashes every registered folder
cd apps/api && uv run manage.py dataset_export <dataset> <version> --org <slug> --out experiments/datasets/<name>/v<N>/   # synthetic versions only
cd apps/api && uv run manage.py export_runs && uv run manage.py import_runs experiments   # the committed exports, ids kept
cd apps/api && uv run manage.py model_import <bundle.zip> --org <slug> --name <slug> --version <text> [--run <run id>]   # a candidate, as the system
cd apps/api && uv run manage.py model_import var/artifacts/<sha256>.zip --project --name <slug> --version <text> --run <project val run id>   # restore a project trained model after a reset (import its train run first)
cd apps/api && uv run manage.py model_status disable|enable --name <slug> [--version <text>] [--org <slug>] --reason "<text>"   # as the system
just train experiments/<name>/<config>.toml [--probe] [--register [--org <slug>]] [--download] [--allow-dirty]   # uv run --group train (torch: check df -h / first); the project's candidate unless --org
just tf-init | tf-plan | tf-apply | tf-output   # the Hetzner test server (infra/terraform, ADR-0040): HCLOUD_TOKEN in infra/terraform/.env, aws sso login --profile personal first; tf-apply bills
```

Before every commit run `just ci` (api-lint, api-test, web-lint, web-test,
gen-client-check). Run the recipes one per `just` call if you need them apart:
`api-test` takes pytest arguments, so it would swallow the recipe names after
it, and `gen-client-check` diffs the working tree against the index, so stage
the regenerated client first (`git add packages/api-client`). Commits use conventional types (`feat:`, `fix:`, `docs:`,
`test:`, `chore:`, `refactor:`, `ci:`) with no AI attribution lines.

## Architecture rules (enforced, do not work around)

- **Layers** are checked by import-linter (`apps/api/pyproject.toml`):
  `cli > api | worker > exports | reviews | experiments > dashboard > decisions | datasets >
  communications | contacts > customers | catalog > modelregistry > orgs > accounts > audit >
  core > scoring > domain`. `domain` and `scoring` import no Django. A slice reaches
  another slice only through its `services.py` / `selectors.py`.
- **Inside a slice**: `api.py` and `admin.py` are thin; `services.py` owns
  writes and transactions; `selectors.py` owns reads. Nothing else touches the ORM.
  A slice whose services outgrow one file makes `services` a package whose
  `__init__` re-exports the public names (`communications.services`:
  `ingestion`, `batches`, `sweep`, `recovery`, `discovery`, `actors`,
  `retention`); patch a name in the module that uses it.
- **Tenancy**: every tenant model extends `OrgScopedModel`; selectors always
  call `.for_org(org)`; new list and detail endpoints get a case in
  `tests/api/test_org_isolation.py`. The research registries (`datasets_dataset`,
  `experiments_experimentrun`; ADR-0028) and the model registry
  (`modelregistry_modelversion`; ADR-0030) extend `ProjectOrOrgModel` instead: `org`
  null is the project's row (a built-in model too), readable by every organization
  and written only by the command line. Their selectors read with `.visible_to(org)`
  and look up what they write with `.owned_by(org)`; each of their endpoints gets
  two isolation cases (the project's row visible, another organization's not).
- **Tenancy scope** (ADR-0039, slice 5.1a): row security is the second line; a selector
  still filters. Every process starts with **no scope** (no setting names one), and with none a
  table under a policy shows no row and takes none. `core/tenancy.py`: `org_scope(org_id)`,
  `auth_scope()` (the identity lookups, read-only), `system_scope(reason)`; the session
  carries it as `app.org_id` and `app.scope` (session settings, never `SET LOCAL`), kept in
  step with the thread by four layers (the checkout, entering and leaving, the pool's
  `reset`, and an `execute_wrapper` that repairs in a deployment and raises in the suite).
  Enter a scope in sync code on the thread that runs the queries, never on the event loop,
  and leave it after the transaction it wrote in (a deferred trigger reads under the scope
  held at commit). `tests/integration/test_scope_reach.py` closes the wide scopes: every
  reference to `system_scope` and `auth_scope` (under any name), the two sites that enter a
  request's scope, and the commands that opt into `system`; `org_scope` may be entered
  anywhere (`core/sse.in_org` does, per read of a stream). The list: `OrgContextMiddleware`
  (`system` only for a staff user **under `/internal/admin/`**), `ApiKeyAuth`, the `auth`
  lookups of `orgs.selectors` (they return rows, never a queryset), `create_organization`,
  and the services that cross organizations, which enter `system` only to select their work
  and handle each unit in its organization's scope; their entries start with no scope
  (`@starts_unscoped`), and a spy holds each unit's writes to its organization
  (`test_periodic_scopes.py`). Transactions are `atomic()` only and threads start only
  where listed (`tests/unit/test_transaction_control_reach.py`, `test_thread_reach.py`).
  Every task carries one declaration directly under `@app.task`
  (`core/task_scope.py`: `per_entity(selector, argument)`, `per_org`, `selects_work(reason)`,
  `no_tenant_data`; `tests/unit/test_task_scopes.py`). A command extends `ScopedCommand` and
  has no scope unless its class says `tenancy_scope = "system"`; `scoring_worker` never
  does, since every job's thread copies its context. A test's own work runs in `system`
  (`tests/conftest.py`). `communications_communication` is under a forced policy
  (`communications/0018`, `0019`: the comparison with `'system'` stays inside its subquery,
  for the planner's estimate); a new tenant table ships its policy, with `FORCE`, in the
  migration that creates it. A refused write is SQLSTATE 42501 with the policy's message
  (`core.db.row_security_refusal`, never every 42501), logged `tenancy_refused`. A function
  that reads a table takes a fixed `search_path` and names the table `public.`. No
  transaction-mode pooler may sit between the application and Postgres.
- **Research runs** (ADR-0028): a run is evidence. `experiments_experimentrun`,
  `datasets_datasetversion` and `datasets_datasetitem` are append-only; a run
  records its config path and hash, commit, dataset version and verified
  checksum, split hash and keys. The test split is read only by
  `run_experiment --final`: a final run follows its configuration's clean val
  run, one per owner per dataset version and `config_key` and per test items
  and `method_key`, and later runs are reproductions. Recording and importing
  share one rule set (`experiments.services.rules`). Configs and data must be
  tracked and equal to HEAD. `eval` scores train and val, and downloads a model
  only with `--download`. Texts come only through `FileDataset.records`
  (`tests/unit/test_text_readers.py`). Configs live under `experiments/<name>/`,
  their runs' exports in `results/` beside them, new dataset files in
  `experiments/datasets/<name>/v<N>/`; `datasets/` is never written. Every number the
  thesis cites is a row of "Thesis numbers" (`docs/benchmark-results.md`), rendered by
  `experiments/thesis_numbers.py` from the exports (`--write`, `--check`) and read from
  them again by `tests/unit/test_thesis_numbers_index.py` (value, interval, `n`, verdict,
  run, commit, and "provisional" for a provisional dataset version or a model trained on
  one); the same script writes the hypotheses' summaries in `intentguard/experiments/
  hypotheses/` (the package, since the image has no `experiments/`), which
  `experiments_hypotheses` serves to `/experiments`. `just reproduce` (`manage.py
  reproduce`) repeats every config of a committed export that read the test split, in the
  order of their paths, through the same guard. Before it scores anything it refuses,
  recording nothing, a dirty tree, uncommitted exports, a database without the committed
  final runs, a config changed since its runs and any test entry whose keys in this build
  are not its final run's (it would be a first look: restore the trained models' train
  runs, then `model_import`, then `import_runs experiments`, `experiments/h1/README.md`);
  it prints one line per run (`matched` or what differs), writes exports only with
  `--export`, and exits non-zero unless all matched.
- **Merges redirect** (ADR-0017): a merged customer's rows stay where they are
  and its identity resolves to `merged_into` (flat, one hop). The only writer is
  `customers.services.merge_customers` (ADR-0022: `customers.merge`, owners and
  admins, after a conflict resolved as `same_customer`; both rows locked
  `FOR NO KEY UPDATE` in primary-key order). Anything that
  filters by customer goes through `customers.selectors` (`effective_customer`,
  `owner_of_identifier`, `merge_group_ids_of`); `customers_of` hides merged
  customers. Every writer of a decision version calls
  `decisions.services.lock_effective_customer` (the survivor's row, `FOR NO
  KEY UPDATE`), and a `select_for_update()` on a queryset with joins names
  `of=("self",)`, because `FOR UPDATE` without `OF` locks every joined row.
  Decision versions carry `source`, `created_by` and `supersedes` (ADR-0018):
  the engine writes `engine`, a human verdict is a new version, every version names
  the one it supersedes (the engine's too, from 4.7), and the current one is the
  newest across the merge group of the pair's newest window (`decisions_current` v5:
  one row per effective customer and campaign, ADR-0035).
- **History is append-only**: `catalog_policy`, `communications_assessment`,
  `decisions_decision`, `decisions_decisioninput`, `audit_auditevent`,
  `reviews_review`, `datasets_labeledexample`, `datasets_annotation`,
  `datasets_adjudication`, `datasets_datasetversion`, `datasets_datasetitem`,
  `experiments_experimentrun`, `modelregistry_modelpromotion`,
  `modelregistry_calibration` and `communications_shadowassessment` have database
  triggers that reject UPDATE and DELETE; current state is a view (`decisions_current`). A column added to one
  is `ADD COLUMN ... DEFAULT` (no row version written), never a backfill.
- **Windows and fusion** (ADR-0035): a campaign's `window_policy` is set at creation
  and never changes (a trigger refuses it, `catalog/0010`). `per_communication` (every
  default campaign) keeps `record_decision` and `engine_decision` as they were (window
  `domain.windows.DEFAULT_WINDOW`, the one constant). `monthly` (the UTC month of the
  event time) and `rolling_30d` (the 30 days up to the pair's newest event, never the
  clock) go through `decisions.services.evaluate_window` in the scoring transaction:
  under the effective customer's lock, `decide_window` decides each window the
  communication reaches (an opt-out is effective on receipt: it also decides the month
  of its `created_at`, and a rolling window holds one received after its start). The
  candidates are chosen in SQL (`communications.selectors.window_assessments`: each
  channel's newest usable scored communication, at most `MEAN_INPUTS_PER_CHANNEL` under
  `mean`, a bare reply or an inactive model's score only when nothing else, and one
  opt-out witness); `domain/fusion.py` fuses them (pure: an opt-out stops; no valid input
  is a review with the no-signal 0.5; an INTERESTED and a DISENGAGED channel is a review
  with `review_on_conflict`; else the band through `engine_decision`, never a second
  band). A version is written only when the inputs changed, or, for the engine's own
  current version, the policy, outcome or score: a policy change never supersedes a
  verdict. A person decided the window, so new evidence there that fuses to another
  outcome goes back to a person, and stays with one until a person decides: while the
  verdict holds (`decisions.selectors.verdict_holder`: the newest human version, every
  version after it a contested review) the window is compared by inputs alone, and
  disagreeing evidence writes a review with `to_stop` null and its new inputs
  `verdict_contested` (an opt-out still stops; agreeing evidence writes the engine
  version, which ends the contest). It records `scored_communication_id` (the job's
  communication, never read off timestamps), `fusion_method` (what was applied), the
  bounds, `supersedes` and an input row per input (`availability` held to
  `domain.fusion.AVAILABILITIES`). A merge fuses again, in its own transaction under
  both customers' locks, only the windows holding a merged-away customer's
  communication (`fuse_again_after_merge`, connected by `decisions.apps`; the
  `customer.merged` event lists the versions written), taking no other lock; fusion
  never locks beyond the per-communication order (communication, the version's fair
  queue and row, the effective customer). `decisions_current` v5 ranks a monthly window
  by `window_end`, a `default` version by `created_at` and a rolling one by
  `GREATEST(window_end, created_at)`. Weights are 0 or 1e-6 to 1e6 (a strict jsonpath
  check). The SQL candidate choice has a pure specification (`domain.fusion.
  representatives`, `usable`, `domain.windows.holds_receipt`) that a property test holds
  it to. Ingest refuses events before 1990. A verdict on a
  windowed version writes a `case`-scoped example (`case_key`, a rolling window's end in
  it; a check ties key and scope), which text-level readers skip; the opt-out lock reads
  every input; the shadow replay reads window `default` only (`fused_not_replayed`). The
  fusion fields are not part of a threshold run's match.
  **Learned fusion** (4.9): `fusion = learned` reads `config["learned"]` (schema 1: an
  intercept and a score and a presence coefficient per named channel;
  `domain.fusion.learned_problem`, total, never raising; 422 `learned_config_invalid`;
  `ck_policy_learned_shape`; a `learned` version from before 4.9 has none and fuses as
  `average`) and fuses to the sigmoid of the intercept plus each named channel's terms
  (an absent channel 0.5 with presence 0, an unnamed one `unweighted`), after rules 1 to
  3; `weight_used` stays `average`'s shares, so the fused score is not their weighted sum.
  Only a `fusion` run fits it (`scoring/fusion_fit.py`, scikit-learn lazily, on the train
  rows that reach rule 4; `scoring/fusion_choices.py` chooses `weighted`'s weights and C
  on val, by a loss that sees no UNCERTAIN case), and only a `fusion` config reads a
  `multichannel` version. Its block is computed again on record and import (an import's
  refit within 3e-6 of the recorded numbers, the rest from the recorded ones), and a
  version naming that run carries its model, score kind, band, `latest`, review on
  conflict and numbers (`catalog.services.policy_rules`).
- **Readiness and cutoff** (4.8, ADR-0035): a windowed policy's `min_channels` (1 to 4)
  and `cutoff_hours` (1 to 720) make a window wait; at 1 it is ready at its first
  assessment (4.7 unchanged), above 1 a channel counts only with a `present` input, and
  an opt-out never waits. Waiting state is a `decisions_pendingwindow` row per effective
  customer, campaign and window, written and deleted only under the effective customer's
  lock: no writer updates another communication's row, so the lock order stays
  communication, the version's fair queue and row, the effective customer, then the
  pending row. The cutoff counts from the first communication's receipt; a merge keeps
  the earlier one. `close_windows` (every five minutes, priority 200, locked and keyed,
  `now` a parameter) decides each due window through `decide_window(force=True)` under
  the policy's model, then the customer, re-reading the row; a window with no valid input
  is a review with no inputs, 0.5 and `no_valid_input` on the version; a backstop pass
  adopts failed or skipped windowed communications of the last 744 hours whose window has
  neither a version nor a pending row. A final scoring failure (the job's last run and
  `settle_abandoned`) still runs `scoring.pipeline.opt_out_guard` over the stored text,
  so an opt-out is decided as a stop rather than settled `failed`; a guard step that
  raises settles `failed` with the `unguarded: ` prefix, and `close_windows` retries those
  first (every campaign, 744 hours, the row `SKIP LOCKED` then the customer, no model
  lock). `decisions.services.
  recompute` (`catalog.manage`, session only, `decision.recomputed`) decides a window
  again from the stored scores and is refused (409) as `no_change`, `decision_superseded`,
  `human_verdict_current` (`verdict_holder`), `model_inactive`, `legacy_decision` (a
  `default` version of a windowed campaign) or `window_waiting`. The status view puts
  `needs_review`, then a standing stop, then `awaiting_decision`.
- **Human verdicts are new versions** (ADR-0019): the review queue is the
  `decisions_current` rows in review, so only a pair's newest window can be in review
  and an older window's version answers `decision_superseded` (no queue table;
  assignments are the only mutable review state). A verdict goes through `reviews.services.record_review`,
  one transaction that writes the human version (`decisions.services.
  record_human_decision`), the labelled example, the review and the audit
  event. Deferred constraint triggers refuse, at commit, a human version
  without its review and a review without its audit event, so tests never
  insert `source <> 'engine'` rows directly (pytest-django's teardown runs
  `check_constraints()`). Review notes are free text: never in logs, audit
  payloads or error messages.
- **Audit events** (ADR-0016): every service an API write reaches calls
  `audit.services.record` inside its own transaction, with
  `orgs.context.audit_actor(actor)`, computing `changes` from the row read
  again under its lock; payloads never hold a customer's personal data
  (`domain.audit.changes_between(..., pii=...)`). A new mutating endpoint
  joins `AUDITED` or `NOT_AUDITED` in `tests/api/test_audit_coverage.py`.
  Endpoints added from 2.1 on take `throttle=[ActorRateThrottle(scope)]`
  (`core/throttling.py`; 429 `rate_limited`).
- **Exports are audited reads** (ADR-0023): `exports.services.download` checks
  `data.export`, builds the rows in memory under `exports.selectors.MAX_ROWS`
  (422 `export_too_large`), renders them through `core/tabular.py` (CSV with the
  formula guard, or lossless JSONL) and writes one `export.downloaded` event in
  its own transaction before the file goes out. No export carries a customer's
  phone or email, transcript text or a review note; the contact-attempt export
  is import format v1 with the effective MID, so it re-imports as duplicates.
- **Batches** (ADR-0025): every batch record goes through
  `communications.services.ingest` as the batch's creator (rebuilt per job:
  the member's current membership, or the key while active); records are
  staged in `communications_batchrecord` with their text in `payload` until
  settled, and the `created` outcome commits in `ingest`'s write transaction
  (`IngestRequest.batch_record_id`, the record claimed `FOR UPDATE` first);
  every other outcome is a conditional UPDATE on `outcome = 'pending'`. Jobs
  are deferred through `core/queue.py` (Django's connection), never through
  Procrastinate's app: the worker swaps the app's connector for its own pool,
  so an app-level defer inside a task would commit before its transaction.
  Jobs carry ids only, their key (`score:<id>`, `batch-record:<id>`) is both
  lock and queueing lock, and they run by priority: single-upload scoring 100,
  batch scoring 50, batch ingest 10, shadow scoring 5. `finish_batch_if_done` runs after the commit of the work it
  follows; `sweep_batches` (every minute) is the backstop. Retention empties
  staged payloads, member names and batch file names past the window.
- **Job reliability** (ADR-0026): every job is keyed and idempotent, so a
  re-run is safe. `retry_stalled_jobs` (every minute, priority 200, no lock)
  runs again, job by job, the jobs of workers silent for
  `WORKER_STALLED_AFTER_SECONDS` (60), finishes `failed` a stalled run whose
  successor already waits under its key, and gives up on a job that already
  used its runs, settling its record or communication `failed` first
  (`settle_abandoned`), so the batch sweep cannot loop on a poison job. Cut
  database connections fail the jobs using them, which retry; then the pool
  reconnects, or the worker stops and its container restarts it (`restart:
  unless-stopped`): both happen. Retries defer through
  `core.queue.defer_missing` (a statement per 500, waiting keys kept).
  Failure-injection tests run a real worker subprocess against the test
  database (`tests/support/subprocess_worker.py`, its connections named for
  `pg_terminate_backend`); their recovery calls `recover_stalled(seconds=0)`
  directly, never a patched threshold.
- **Inbox discovery** (ADR-0027): `discover_inbox` (`DISCOVERY_CRON`, hourly)
  queues one `discover_inbox_org` job per enabled organization (key
  `inbox:<org id>`). Each lists `inbox/<org id>/` in the object store
  (`core/objects.list_objects`) and compares it with
  `communications_ingestedfile` by key hash and etag. New versions become
  batches as the system actor `discovery` (`orgs.context.SystemActor`; a
  request is a `RequestActor`, services take `Actor`), with manifest rows
  committed in each batch's transaction (`create_discovered_batch(claim=...)`).
  Logs name files by key hash only: a file name may carry a number. Never
  read or delete an object someone else put in the store through the storage
  API (it cleans names, so a key can reach another organization's object): use
  `core.objects.read_listed` / `delete_listed` with the listed `ObjectInfo`.
- **Metrics** (slice 3.4): the worker's OpenTelemetry instruments live in
  `worker/metrics.py` (`worker_metrics`, set up by `manage.py
  scoring_worker`). They are no-ops unless `OTEL_ENABLED`. Attributes are
  task, queue, status and outcome only: never an organization, a customer or
  a file. Gauges report 0 for an empty queue, since Prometheus keeps a series
  that stopped reporting at its last value. `just up-observability` shows
  them in Grafana (`infra/grafana/`). `just h4-local` runs the load and
  recovery harness (`experiments/h4/local/`).
- **Annotation** (ADR-0029): two people label each item, blind. Until an item
  has two annotations no payload, list or audit event shows another person's
  label, and the annotate views carry the text alone: never a model's label,
  score or evidence, the communication's metadata (a seeded `expected`) or its
  id. An annotation or adjudication locks the item's communication, then the
  item (`FOR NO KEY UPDATE`), counts the annotations under that lock and reads
  the task's status after it; it never locks the task. A close locks the task,
  then its items in id order, as the purge's `text_purged` receiver does (sent
  with `send_robust`; connect receivers with `connect_purge_receiver`, which
  gives each a savepoint of its own, so one that fails takes back only its own
  writes; a failure is logged by type).
  Agreement covers every item holding two annotations, whatever its state. A
  communication's `origin` is stamped at ingest and never changed: examples,
  the version's consent rule and `dataset_export` read the stamp, never the
  organization's flag. The rules (`domain/annotation.py`), agreement
  (`domain/agreement.py`, no scikit-learn), near-duplicates, splits and leakage
  checks (`domain/near_duplicates.py`, `splits.py`, `leakage.py`) are pure;
  `cut_version` pins every earlier version's splits, registered-test copies and
  baseline probe copies to test and baseline training-line copies to train (a
  copy needs five tokens), bars from test the texts the organization's other
  datasets train or validate on (test is one set across its datasets; its cuts
  take turns under an advisory lock), leaves out unpinned items before any
  pinned one (`bridge`: each joined to two settled splits, then those joined to the
  split fewer of them reach; sound, not always the fewest items), lets
  earlier versions decide a component's split before text pins, and leaves out
  by key (`provenance.excluded`) only the items pinned elsewhere. A cut that
  leaves a split empty is refused (`dataset_split_empty`), and one that strands
  more than a quarter of its items (registered test texts an earlier version
  trained on; `provenance.stranded`) is refused (`dataset_stranded`);
  `preview_version` (`dataset_versions_preview`) is the dry run, which writes
  nothing and so fixes no test set. Only texts
  that cover each other join a component; containment is reported
  (`leakage_report.reported`), never joined. Only
  synthetic versions leave the database (`dataset_export`), and
  `dataset_register` takes only files tracked and equal to HEAD.
  A task is of one kind: `communication`, or `case` (4.9; `datasets/0007` to `0009`),
  created empty and given cases one by one (`annotation_items_create`, at most 2,000): a
  customer (the effective one), a windowed campaign and a window. A case's texts are what
  the engine holds: event time in the window, plus opt-outs received in it (the engine's
  predicates), in event-time order, at most 50, never saying why. A case's adder read
  its decision: they never annotate it (409 `adder_not_blind`), but may adjudicate. It
  is served in a secret order (`order_key`, an HMAC keyed from `SECRET_KEY`), shown as a
  rank. Its view carries `texts_digest`; a reading sends it back and is refused once the
  texts changed (409 `case_changed`), and its row keeps it. A case annotation locks the
  case's communications in id order, then the item; `next` skips a case nobody can read
  whole (a purged text, over 50), and a refused reading makes it unavailable. Its example is case-scoped with 4.7's key
  (`domain.cases.case_key`). A `multichannel` version is cut from closed case tasks only
  (no review's example: a period is refused), split by case with one customer's cases
  together, one item per text (blank text labels allowed); its readings' digests must
  equal each other and the texts at the cut (`case_changed`).
- **Retention and masking** (ADR-0024): evidence quotes live in the mutable
  `Communication.evidence_text` (keyed by assessment id); the append-only
  assessment row keeps the structure only (`evidence_structure`, column
  `evidence`), and `Assessment.evidence` joins the two, so a selector that
  serializes assessments loads `communication`. The purge
  (`communications/retention.py`, `manage.py purge_expired`, the nightly task)
  is a transactional outbox: batches of 500 under `SKIP LOCKED`, one
  `retention.purged` row per batch, raw objects deleted after the commit from
  `raw_object_pending_delete`. With `mask_pii` on, `ingest` masks phones and
  emails (`domain/masking.py`, the conservative `stored` profile) after identity
  resolution and hashes the original; notes are masked before their rules run.
  Forward-only.
- **Emails and feedback forms** (ADR-0034): every channel goes through `ingest`;
  only what the customer wrote is a communication. A `.eml` (an upload, a zip's
  member, a loose inbox file) is read by `domain/email_text.parse_eml`, which treats
  it as hostile. The standard parser is super-linear on its own (it re-reads a part's
  headers for every child, and decodes an RFC 2231 boundary with the charset it names),
  so it builds parts through a counting message factory whose parts refuse, as they are
  built, the 101st part, the 1,001st header, a `Content-*` header over 4,096 characters,
  nesting past 10, and an RFC 2231 boundary charset that is not a mail charset; keep
  those bounds inside the parse, never only before or after it. The charset is checked
  before any payload is read and the payload read only as bytes
  (`get_payload(decode=True)`); unknown charsets are refused, never guessed; an HTML
  part is at most 256 KiB; attachments are counted, never read; every failure is an
  `EmailRefusedError` with a fixed message. `domain/email_reply` keeps the sender's
  words: a `>` quote goes with the attribution that introduces it, the sender's lines
  around it stay; `email_words` (idempotent; ingest applies it to every `email` text)
  also turns every turn label's colon into RATIO, since an email is all its sender's
  (wherever the label occurs, and again after masking); NFKC's expansion is capped as
  soon as it returns (`normalize_text(max_chars=...)`), never after.
  `interaction_ref` is `msgid:` and 32 hex of the SHA-256 of the sender and the
  Message-ID: a resent email is a replay, a hit must be the same customer's (409
  otherwise), and an email with a reference is never a replay by its words. The raw
  object of an email is its stored text, never the MIME file; `metadata` holds counts
  only (`{"email": {"attachments", "quoted_lines"}}`, `{"form": {"rating",
  "max_rating", "answers"}}`); an email's product comes from its subject, never its
  body; a `Date` before 1990 is refused. A form (`domain/feedback`) renders as
  `Agent:` questions and `Customer:` answers with no turn label left in a value; a form
  with no words is refused. The file endpoints check `communications.ingest` before
  reading and are throttled. A sender, subject, header or body never reaches a log, an
  error, an audit payload or a metric.
- **Database roles** (ADR-0038): `intentguard` is the bootstrap superuser, the operator's alone.
  `intentguard_owner` owns the schema and runs migrations and the test suite (`OWNER_DATABASE_URL`;
  `DATABASE_ROLE=owner` makes a process use it: `just migrate`, Compose's `migrate`, CI's migration
  step); `intentguard_app` is what the API, the workers and the dev loop connect as (`DATABASE_URL`):
  rows only, no `CREATE`, `ALTER`, `TRUNCATE`, `DISABLE TRIGGER` or `session_replication_role`.
  `infra/postgres/roles.sql` makes them (idempotent, passwords from the environment through psql's
  `\getenv`) and includes `grants.sql`, plain SQL that the suite also runs as the owner in its own
  database; **no migration names a role**: default privileges set by the script grant the runtime
  role what the owner creates, which for a view includes DML until the script runs again (default
  privileges cannot tell a view from a table; no view is auto-updatable, a test holds it), so
  run `just db-roles` after a migration that creates or replaces a view. `manage.py check_database_role` (the API's start command,
  `scoring_worker`, `just dev-api`) and `/ready`'s `role` check refuse a superuser, `BYPASSRLS`, and
  a session with `row_security` off (ADR-0039); `tests/conftest.py` refuses to run the suite as
  either of the first two. A test database an earlier run made as the
  superuser must be dropped by the superuser once (`just drop-test-db`: the owner cannot drop it).
  The role scripts are inside the `db` image (`infra/docker/postgres.Dockerfile`; `just db` and
  `just db-roles` rebuild it), and on a volume it initialises the superuser ends with **no
  password** (ADR-0040; no `POSTGRES_PASSWORD` anywhere, the image makes a random one for its
  own initialisation): reach it through the container's socket (`compose exec db psql -U
  intentguard`), never over the network.
- **The edge** (ADR-0040, `infra/docker/Caddyfile`): Caddy is the one way to the API, and it
  says who the client is. A forwarding header counts only from a peer with a private address
  (our own proxies), `X-Forwarded-For` is read from the right, and Caddy writes the answer into
  `X-Real-IP` over whatever was sent; the API reads that header alone (`TRUSTED_CLIENT_IP_HEADER`
  in Compose, feeding `ALLAUTH_TRUSTED_CLIENT_IP_HEADER`; unset in the dev loop and the tests,
  where the peer is the client). Anything that needs the address asks `core/client.py`, never
  `REMOTE_ADDR` or a header; a request without the header is refused (403), not counted with
  everyone's. `TRUSTED_EDGE=cloudflare` makes Caddy read `CF-Connecting-IP` and `CF-Visitor`
  instead, and is set only once Cloudflare's tunnel is the one way in. **The admin's fence**:
  everything under `/internal/` but `/internal/static/` is served to an address in
  `ADMIN_ALLOWED_CIDRS` (private ranges), never to a request a proxy passed on for a private
  address, and to a private client only when it asked for this machine by name (`localhost`),
  else 404; so it answers `http://localhost:<port>/internal/admin/` on the machine and through
  an SSH tunnel, and nothing through a proxy. A path with a `.` or `..` segment or a backslash
  is refused (Caddy matches the cleaned path, Django routes the written one). `rewrites()` in
  `next.config.ts` exist only in `next dev`: a built web server must pass nothing on to the
  API. `PUBLIC_URL` is the
  browser's one address (Compose makes it `FRONTEND_URL` and the CSRF origin, and the API adds
  its host to `ALLOWED_HOSTS`); when it is not this machine, `prod.py` refuses the dev-only
  defaults (`Env.public_deployment_problems`) and Mailpit refuses to start without
  `MAILPIT_UI_AUTH`. A new Compose variable takes a name the dev loop's `.env` does not use
  (Compose reads the same file). **Headers**: Caddy writes `X-Content-Type-Options`,
  `Referrer-Policy`, `Cross-Origin-Opener-Policy` and `Permissions-Policy` over every answer
  and drops `Server` and `X-Powered-By`; `X-Frame-Options` only where the upstream gave none
  (`?`: Unfold frames two of its own views, `test_admin_frames.py`), and
  `Strict-Transport-Security` on the web app's answers alone, on a private peer's
  `X-Forwarded-Proto` (Django's own answers keep Django's). The values are Django's:
  `tests/unit/test_edge_headers.py` holds the Caddyfile to them, so change a header in both
  places. A request has 10 s for its headers and 10 min in all; no write timeout (event
  streams). **Limits**: `ACCOUNT_RATE_LIMITS` spells out every allauth limit at allauth's own
  value (`test_login_rate_limit.py` compares them); failed logins are `10/m/ip,5/5m/key`,
  the address first, counted in the default cache (100,000 entries, so other traffic does
  not push an account's count out) under the login alone
  (`AccountAdapter._get_login_attempts_cache_key`: allauth's own key holds the `Host` header,
  one count per spelling of it). `infra/edge_check.py` proves the fence, the paths, the
  headers, both limits and the scheme against a running stack; CI's `e2e` job runs it.
  **Withheld secrets**: Coolify adds its `.env`, with every variable, to every service, so
  every service of `infra/compose.yaml` merges `x-withheld`: the five secrets the server sets
  (`COMPOSE_DJANGO_SECRET_KEY`, `COMPOSE_CREDENTIALS_KEYS`, `INTENTGUARD_OWNER_PASSWORD`,
  `INTENTGUARD_APP_PASSWORD`, `MAILPIT_UI_AUTH`) as the word `withheld` (`environment` beats
  `env_file`; never empty, which Coolify fills in, never missing). No process reads those
  names: a service gets what it uses under the name it reads, built for it alone; only `db`
  keeps the two role passwords. A new secret takes a Compose-level name and joins the block
  and `infra/withheld_check.py`, which CI's `docker` job runs for every stack
  (`docs/runbooks/test-server.md` has the check for the server).
- **No SQLite, no runtime DDL, no string-built SQL**. Every schema change is a
  migration; views and triggers are `RunSQL` with reverse SQL; data migrations
  are `RunPython` with a reverse.
- **Models load only in the worker** (ADR-0006). scikit-learn, onnxruntime,
  tokenizers and torch are imported lazily inside `Scorer.load()` and are an
  import-linter contract; the API process never loads weights. A trained model
  is a bundle of numbers in JSON or ONNX, never a pickle: the `tfidf` family is
  scored in plain Python (`scoring/tfidf.py`), and `scoring.bundles`,
  `scoring.tfidf` and `scoring.keys` are in the contract too.
- **Training** (ADR-0031): `manage.py train` (`just train`, `uv run --group
  train`; the `train` group, torch, transformers and onnx, is never in `just
  install`, CI or the image) trains a `tfidf`, `setfit` (the SetFit method on our
  own code: seeded pairs, cosine-similarity tuning, a logistic-regression head in
  `head.json`) or `finetune` (200+ items, always probed) rung on train only,
  through `FileDataset.records`, texts as `pipeline.prepare` scopes them and guard
  items left out, on the CPU with the config's seed; `scoring/training/` imports
  its packages inside the trainers (the ADR-0006 contract ignores exactly those
  edges). `--register` exports `onnx_classifier` bundles with `torch.onnx.export`
  (opset 17, `dynamo=False`), refuses an export without parity (labels equal,
  probabilities within 1e-4 on train and val), keeps a copy in
  `var/artifacts/<sha256>.zip`, and records the run with `artifacts.bundle_sha256`
  from the bundle as built and verified, in the transaction that registers the
  candidate: the project's (a model belongs to whoever owns the data that trained
  it; the repository's datasets are the project's; `modelregistry/0008` lets it
  start as a candidate, and it is never promoted), its run exported, or with
  `--org` the organization's, its run not exported. An `eval` entry names a
  trained model by name and `version` (`entry_models`): `run_experiment` loads
  its bundle through the registry's verified path and records that checksum; with
  `--org` the run is the organization's, the promotion evidence. The worker's `onnx_classifier`
  scorer (`scoring/onnx_classifier.py`) loads onnxruntime and tokenizers in
  `load()`, bounds `head.json` before parsing it, refuses a graph naming
  external data (`location`), and applies the head in plain arithmetic. Base
  models are pinned `HubArtifact`s, downloaded only with `--download`; the
  command stops under 5 GiB free.
- **Model versions and promotion** (ADR-0030): an organization's version is
  registered from a bundle (`manage.py model_import`; no upload endpoint) as a
  `candidate`, which never decides; `scoring/bundles.py` treats a bundle as
  hostile (the family's members only, bounded reads and a structure bounded
  before JSON is parsed, no zip name used as a path, the SHA-256 verified before
  every first use; registration copies the input first and stores that copy; the
  worker caches it in `MODEL_CACHE_DIR/bundles/<sha256>/`, opened only as a
  regular file, and the API mounts the cache read-only). What a version is never
  changes (`trg_modelversion_pinned`: owner, name, version, family, bundle). A
  name means the organization's one active version, else the project's; the
  version that scores a communication is settled at ingest
  (`requested_model_version`: the request's, else its campaign's current policy
  version's, else the default) and the worker scores with exactly it, failing
  the job (`ModelVersionInactiveError`) when it is no longer active; rows from
  before it (null) resolve their name. `promote` (`models.promote`: owners and
  admins) needs a reason and a recorded val or test `eval` run of the version
  that scored its bytes (`artifacts.bundle_sha256`; the experiments slice
  connects its reader at start-up, `connect_evidence_reader`); `demote`, and an
  operator's disable, are refused while a campaign's current policy names the
  model. Every writer of a version first joins its fair queue, a
  transaction-level advisory lock (`serving.queue_for_version`, over
  `core.db.transaction_lock`): a status change exclusive, then the row `FOR NO
  KEY UPDATE`; a policy version (before its campaign, as a decision reaches
  the campaign after the version) and the decision's write transaction
  (`hold_active`) shared, then the row `FOR SHARE`
  (`serving.share_lock_status`, parameterized SQL). Shared holders never wait
  for each other, and one that comes after a waiting status change waits
  behind it, so decisions never starve a demotion (row locks alone would). A
  pin that is not the organization's or the project's fails the job. Deferred constraint triggers hold, at commit, a version's status to
  its newest promotion (`modelregistry/0005`) and a campaign's newest policy to
  no model or an active, visible one (`catalog/0004`); the services run them
  early (`SET CONSTRAINTS ... IMMEDIATE`) and catch the refusals by name
  (`model_in_use`). A run names the project's models or its owner's only.
  Promotion reasons are staff's free text: never in logs or audit payloads, and
  withheld (empty) on a built-in's rows, which every organization reads.
- **Calibration** (ADR-0031): one per model version and prompt style
  (`modelregistry_calibration`, `modelregistry/0007`), never replaced, owned as
  its version is (a trigger holds it: a built-in's is the project's), written
  only by the command line: `run_experiment` on a `calibrate` config (train for a
  built-in, val for a trained model with `--org`, never test) records the run and
  the calibration in one transaction, and `import_run` gives a project run's back.
  scikit-learn fits (`scoring/calibration_fit.py`, lazily; the figures are out of
  fold and follow from the run's rows); `scoring/calibration.py` applies it in
  plain arithmetic. Both the run path and an import meet `check_fit` (the run is
  the model's owner's; train for a built-in, val for a trained model); a project
  calibration never takes `--allow-dirty`. `catalog_policy.score_kind`
  (`raw`/`calibrated`) says which score the band reads; `calibrated` names its
  model and needs that model's calibration for its prompt style (422). The worker
  writes `calibrated_score` whenever the scoring version has one, records the
  kind in `decisions_decisioninput.score_kind`, never calibrates a guard's score,
  and when a calibrated policy meets a version with none (a call settled before
  the policy changed, or a request's other model or style) keeps the model's own
  label on the assessment and sends the decision to review (`review_reason`
  `calibration_missing` or `calibration_missing_for_style`, logged by ids as
  `scoring_sent_to_review`, counted in `intentguard.scoring.review_reasons`, shown
  on the queue item), never failing the job. `record_calibration` reads its run
  through the reader `experiments.apps` connects (`connect_run_reader`).
  `decisions_decision.aggregate_score` stays on the raw scale. Calibrations never
  change, so nothing locks them.
- **Cost-sensitive thresholds** (ADR-0033): the engine never reads a policy's
  costs; they act through the threshold a `threshold` run chose. The rules
  (`domain/costs.py`) decide every item through `domain.decisions.engine_decision`
  (a guard's item keeps the guard's decision under every threshold and is counted
  apart), search 0, 1 and the midpoints of the model-judged scores (bands: their
  pairs), compare losses exactly (fractions), and break ties to the candidate nearest
  0.5, then the lower. The block (`scoring/thresholds.py`) is computed the same way
  when a run is recorded and when it is imported. A `threshold` val entry reads the
  rows of a clean `eval` val run of its model, policy and dataset version, the
  project's or its owner's, whose key is this build's `eval` key for the model (the
  block keeps it as `source_config_key`, which an import checks instead; `source_run`;
  a test run is refused by the split guard), its settings the config's `[thresholds]`
  or the defaults,
  its scores calibrated when the model has a calibration for the style; its test
  entry scores test and applies what its selection froze (`selected_by`).
  `catalog_policy.cost_review` and `source_run_id` (`catalog/0007`, `ADD COLUMN ...
  DEFAULT`; `catalog/0008` holds the costs finite): a version that names a run must carry one of its two-way or three-way
  choices (threshold, band, costs, score kind), its model and that model's default
  style (422 `policy_run_mismatch`); the run is read through the reader
  `experiments.apps` connects (`connect_source_run_reader`), and the event's context
  names it.
- **Shadow scoring** (ADR-0032): a campaign's shadow rules (`catalog_shadowrule`, at
  most three enabled, counted under the campaign's `FOR NO KEY UPDATE`) have other
  versions (a candidate or an active one, by id, never through `resolve_model`) score a
  stable sample of its calls (`domain.shadow.samples_in`) into
  `communications_shadowassessment`, which no decision reads (decision inputs name
  `communications_assessment` only). `process_communication` queues the jobs in its
  write transaction through `core/queue.py` (`defer_shadow_jobs`), never for a disabled
  model nor for the version and style that just decided the call; queue `shadow`,
  priority 5, key `shadow:<communication id>:<model version id>`. The deferral runs in a
  savepoint: any database error there (Procrastinate's `ConnectorException` or the
  ORM's) is logged by type, SQLSTATE and constraint and the decision commits; only a
  savepoint that cannot be rolled back (a dead connection) re-raises, so the scoring job
  fails and retries rather than committing a silent rollback. The job (`score_shadow`,
  `serving.shadow_scorer`, loading into `registry.SHADOWS`, a bundle pool with its own
  bound and lock) reads the policy the decision read, takes none of the decision path's
  locks (no `hold_active`, no customer, no campaign), and files its evidence text under
  `shadow:<id>` in `Communication.evidence_text` only while the text is there
  (`file_evidence`, leaving `updated_at`). Its failures are logged by ids and type and
  raised as the type's name; no batch, sweep or stalled-job recovery waits for or
  settles anything by a shadow job. The stack runs the `shadow` queue in a worker of its
  own (`shadow-worker`, concurrency 1) and every other queue in `worker`
  (`worker.tasks.MAIN_QUEUES`). The comparison (`experiments.selectors.compare`, served
  under `/models`) aggregates in SQL over the owning slices' selectors, never rows in
  memory: it leaves out calls the shadowed version decided itself (`self_scored`),
  computes agreement, the confusion and accuracy against people over model-judged calls
  (`guard_decided` apart), reports people per source (annotations first), and its
  replay (`decisions.selectors.replayed_outcome`) is held to `domain.decisions.decide`
  by a property test; its disagreements are ids, labels and scores, never text.
- **LLM scorers** (ADR-0036): `communications.services.llm.call` is the only way out
  to a provider, and it holds no lock: it runs before the scoring job's write
  transaction (short reads check the credential, `LLM_ALLOWED_HOSTS`, the owner's
  consent, the version and the UTC day's cap; then the request under a 90 s wall-clock
  deadline; then one `communications_llmcall` row in its own transaction), and the write
  transaction re-checks the version (`hold_active`), the credential and the consent
  after (`test_llm_no_lock_during_call.py`). A call needs a permit
  (`communications.services.llm.remote_calls`), and the default is no: only a job of the
  `llm` queue (the worker sets it per job) and a credential's test in the API hold one; a
  shell, a script, a test or another queue's job is refused, `llm_wrong_queue`. A remote
  version's job goes to the `llm` queue, in the `llm-worker`, only when it will call: an
  opt-out and a bare reply are decided by the guards with no call, so their scoring jobs
  stay on `scoring`, at the same priority, and a stop never waits for a provider
  (`pipeline.needs_model`, asked at ingest alone, its cost one pass: the two `.*list`
  opt-out patterns are `signals._GapRule`s, which decide what the regular expressions do
  and keep the guards' hash; the sweep and the retries route an LLM-pinned communication
  to `llm` by SQL alone, no text read, and the `llm-worker`'s own guards decide a stop
  that lands there with no call; an LLM shadow of such a call stays on `llm`, where it
  sends nothing). `CREDENTIALS_KEYS`
  reaches the `api` and the `llm-worker` alone (Compose, which takes it as
  `COMPOSE_CREDENTIALS_KEYS`; CI checks each rendered stack).
  A person's refusal before the call (`llm_consent_missing`,
  `llm_credential_revoked`, `llm_daily_cap_reached`) sends nothing, writes no row and is
  final; an operator's (`llm_unavailable`, `llm_host_not_allowed`) retries
  (`CallAwareRetry`); only 408, 425, 429, 5xx and transport failures retry, never sooner
  than the backoff; errors and stored fields are fixed codes, never the provider's body. Secrets: `core.secrets`
  (`MultiFernet` over `CREDENTIALS_KEYS`, never `SECRET_KEY`), opened per call, the
  `Authorization` header built inside the adapter; never in a response, log, span,
  audit payload or error (`test_llm_leak.py`). URLs go through `domain.egress` once, at
  creation (rebuilt, pinned by trigger); the client follows no redirect, reads no
  environment, caps the body at 64 KiB, and never raises. What leaves is the customer's
  scoped turns, masked always by the egress profile of `domain.masking` (spoken forms,
  number words, long digit runs, codes, also dictated over customer turns and past a
  filler or an answer ("yes") turn; numbers are masked before addresses are read, and an
  address reads a number's mask as part of it, in both profiles; it over-masks rate lists
  and timestamps on purpose, where the stored profile, which `mask_pii` keeps, stays
  conservative; both are held to linear time on 200,000 characters,
  `test_masking_egress.py`), cut to head 2,000
  and tail 10,000 (a text past 60,000 characters is masked at its two ends only, and whole
  when masking shrinks an end to within 2,000 characters of what is sent),
  between unforgeable delimiters; a remote scorer (`Scorer.remote`) is
  never called once a guard decided. Consent (current statement version, 3: masking is
  best-effort, names and addresses are not detected) is checked at
  registration, a policy or shadow rule naming the model, and every call; never at
  ingest, so an opt-out is always stored and decided. Tests
  use `httpx.MockTransport` (`provider`, `llm_enabled` fixtures; a test that calls
  `process_communication` or `score_shadow` on an LLM version asks for the permit with
  `llm_calls_allowed`) or `manage.py llm_stub`; never a real provider.
- **Providers and backfills** (slice 4.11, ADR-0036): a credential's `provider` is
  `openai_compatible` (hand-written, httpx), `anthropic` or `google` (the vendors' SDKs, which
  need a key). The SDKs are imported inside the call only (`scoring/llm/anthropic.py`,
  `google.py`; ADR-0006's contract forbids `anthropic` and `google` elsewhere and ignores
  exactly those two edges) and are handed everything: the key, the base URL, `max_retries=0`,
  and an HTTP client of ours (`scoring/llm/sdk.py`: no redirect, `trust_env=False`) over a
  **sealed transport** that holds each request to the credential's scheme, `host:port` and the
  vendor's API path (Anthropic `/v1/messages`, its batches `/v1/messages/batches`, Google
  `/v1beta/`; a batch's provider-supplied `results_url` is held to it too), builds its headers
  from nothing (a fixed set, every value set by the transport, the key and the API version
  last: the environment is inert, `test_llm_sdk_environment.py` runs every SDK variable and a
  hostile profile in fresh interpreters, and Google's record and replay mode is switched off by
  an explicit `DebugConfig`), forces identity encoding and cuts a body at a bound as it is read:
  64 KiB for a call, `batch.results_cap(provider, expected)` for a finished batch's results
  (the floor plus a share per request owed, never past a ceiling: a finished Gemini job's GET
  carries every answer, and under the single call's cap a batch past about 100 requests never
  completed). An outcome is made from what the transport saw (`Seen`), never from an SDK
  exception, and the fixed error is raised outside the handler (`run_sdk_call`), so it has no
  `__cause__` or `__context__`: no provider body reaches a log, an error or a field. Every SDK exchange runs under `exchange.run_exchange`, 4.10's one deadline. Anthropic
  gets no `temperature`, `top_p`, `top_k`, `tool_choice`, `thinking` or `fallbacks` (the version
  that scores is pinned); Google's version and base URL are pinned and the key is in a header.
  A refusal (`stop_reason` `refusal`, a Gemini block) is `llm_refused`: never retried, no other
  model tried. The SDK loggers are in `QUIET_LOGGERS`. A test transport is `httpx2`'s for these
  two providers (`call_path.TRANSPORT`), `httpx`'s for the first. A **backfill**
  (`communications_backfill`, `communications/services/backfills.py`) has a model version score
  a campaign's past communications as shadow assessments **only**: never an assessment that
  decides, never a decision (a fingerprint test holds the decision tables). The estimate writes
  nothing, reads no transcript (an upper bound from stored lengths, `characters_sampled`) and
  hands a `count_token` (64 hex characters, a 422 on the field otherwise); `start` counts again
  (422 `backfill_changed`), needs consent (409) and cap room (409), writes one
  `communications_backfillitem` per communication (`total` is fixed then) and queues one
  `shadow_score` job per communication in its own transaction at **priority 1** with the live
  shadow key, which names the **prompt style** (`job_key(c, m, style)`; no suffix for the
  default), on `shadow` or, for a remote version, `llm`. **Progress is counted over the items**
  (`backfill_items.py`): an item leaves `pending` or `sent` once, by a conditional UPDATE, and
  `done` and `failed` follow in the same transaction, so a job run twice counts once; the
  backfill is over when no item is open; never read-then-written. Cancelling deletes the
  waiting jobs (`queue.drop_waiting`). **Provider-batch mode** is run by `llm`-queue jobs
  (`provider_batches.py`, `batch_poll.py`): `submit` (a lease column, the requests built from
  the pending items as a call builds them, items covered by a row or a waiting live job
  `skipped`, guard-decided texts scored at once; then **everything is rechecked just before the
  upload**, in the transaction that **holds the cap** under `llm.cap:<credential>` (the backfill's
  `reserved_requests`, counted by `selectors.cap_used_today` with the day's calls; no call row,
  since that table is append-only: a refused upload keeps the hold for its retry, a backfill
  that settles or is cancelled without an upload releases it, an unknown outcome keeps it for
  the day, acceptance writes the `backfill_batch` rows and releases it) and sets
  `upload_started_at`; then one batch keyed by communication id, outside any transaction; **an upload whose outcome is
  unknown is never repeated**: `provider_batch_submit_unknown`), `poll_provider_batches` (every
  five minutes on the `llm` queue, because only it holds the keys and the permit; results in any
  order stored by key through `shadow.store_batched`, which re-reads credential and consent, and
  only for an item `sent` in the batch) and `cancel_provider_batch` (priority 200). A revoked
  credential, withdrawn consent or a host off the allowlist is final: the batch is not read and
  the backfill settles `failed` at the next poll; a repeated poll counts once. Consent
  statement version 4 says what a provider keeps of a batch. Fixed codes only
  (`provider_batch_*`), logs by counts.
- **Guards before models** (ADR-0012): `scoring/pipeline.py` runs the opt-out
  rule, then the bare-reply rule, then the scorer, then the calibration, then
  the campaign policy band. Scorers return a score and their evidence parts only. The worker's
  scorer loads only when a text needs it (`serving.JobScorer`), so an opt-out
  (its score the cap) and a bare reply are decided when the model cannot be
  loaded; a non-finite score never decides (`NonFiniteScoreError`). A model's
  failure (`ScorerError`) is stored by its type and fixed `title`, never its
  message (`worker.tasks.safe_error`). **Guard sets** (ADR-0037, `domain/guards.py`): the
  rules are chosen by name. `v1` is `domain.signals` as it was (its `guard_definition()` and
  hash, `cfde6858...`, are in every recorded key: never edit those patterns, a new rule is a
  new set); `v2` is `v1` plus the Hindi rules (`domain/guards_hindi.py`, lists in
  `domain/hindi_words.py`): opt-outs in romanized Hindi and Devanagari: a refusal of calls stops only with a word that
  says it is for good directly before it ("dobara call mat karna", "aage se", "phir se", "ab se",
  "kabhi bhi"; a marker elsewhere in the sentence, or a bare "call mat karo", is the model's), and
  any request is left to the model when its customer turn (not only its sentence) holds a
  qualifier (a time, how often, a situation, a condition, a scope, another person, number or
  device, another channel asked for, a question word, reported or denied speech), a question
  ("?") never stops, a removal stops only from the speaker's own list (no source, or a contact
  list) and never gives "nikal" or a "dnd" list its meaning (English's "don't
  call me now" stops, Hindi's "mujhe abhi call mat karo" does not); bare replies with the Hindi
  tokens ("theek hai" bare, a "nahi" that negates a word counted, two words enough for a Hindi
  reply), words counted as letters plus their combining marks (`domain/words.py`: never `\w`
  or `\b` on Devanagari). A pattern repeats
  with a bound, and `tests/unit/test_guards_hindi.py` checks it and the growth. A run config
  names its set (`guards = "v2"`; none means `v1`, so recorded keys stand: `test_guard_keys.py`
  recomputes every committed export's); ingest reads `GUARD_SET` (default `v1`) once
  (`core.guards.configured_guards`), routes the job by it and writes it on the communication
  (`Communication.guard_set`, never updated); every later reader (worker, shadow, guard retry,
  provider batch) uses `core.guards.guards_named(communication.guard_set)`, never its own
  setting, so a rollout with mixed settings cannot send a Hindi stop to a provider
  (`test_guard_set_settled.py`, and `test_guard_reach.py` scans live code for any other way
  to the rules); each assessment records the set that read it (`guard_set`;
  `docs/runbooks/guard-sets.md`). v2 is not the default until a Hindi speaker has reviewed its lists
  (question 21): switching `GUARD_SET` is the product owner's decision. A Hindi or code-mixed
  call under v2 has no English cue list (`Evidence.cues_skipped`).
- **Errors** are typed `DomainError` subclasses mapped to the `{success,
  data, error, meta}` envelope with RFC 9457 problem details; messages never
  include transcript text. No transcript text in logs (a test checks).
- **Privacy in logs, traces and URLs** (ADR-0015). Database error messages
  (Postgres' `DETAIL` repeats the row's values) and SMTP error messages (they
  name the recipient) never reach logs, traces or stored error fields: the
  root log formatter (`config/logging.py::render_exception`) withholds them
  for every logger that reaches it, uvicorn's included (its access log stays
  off with `--no-access-log`, as `next dev`'s request log does with
  `logging.incomingRequests: false`), and code logs or stores `core/db.py`'s
  type, SQLSTATE and constraint instead, and logs a failed email by type and
  `core/mail.py`'s reply code (allauth's mails go through
  `AccountAdapter.send_mail`, which logs `account_email_failed`). Compose's
  Postgres runs with `log_error_verbosity=terse` and
  `log_min_error_statement=panic`, and `django.db.backends`,
  `django.template`, `botocore` (signed requests' headers, session
  tokens included), `boto3`, `s3transfer` and `urllib3` (object keys: an
  inbox file's name) stay at INFO under `LOG_LEVEL=DEBUG` (`VALUE_LOGGERS`).
  Request lines and span URLs keep the path without the query string and
  show a secret path parameter as `{name}` (`core/request_logging.py`,
  `logged_path` for any other logged path). Django's dispatcher logs a receiver
  that fails in `send_robust` by its name and the exception's type alone
  (`config/logging.py::RobustSignalFailures`).
  Telemetry's `PrivateTracerProvider` (`config/telemetry.py`) wraps tracers
  and spans, so exceptions and URLs are redacted before export. Secrets
  travel in request bodies or headers, never in URLs (invitation tokens).
  Log-leak tests capture with the `rendered_logs` fixture
  (`tests/conftest.py`), which renders through the configured formatter;
  caplog does not (a structlog record reaches it without its exception).
  They also assert that the lines they search were captured, so they cannot
  pass on empty output. Never switch to `dict_tracebacks` or rich tracebacks
  with locals.
- **API conventions**: `/api/v1`, keyset cursor pagination (`core/pagination.py`),
  `Status(code, body)` for non-200 responses (never tuples), operation ids on
  every endpoint (they name the generated client functions). Session auth for
  the web app, `Authorization: Bearer ig_…` API keys for integrators; both
  become an `Actor` via `orgs/context.py` and services call `require(actor, Permission.X)`.
  Session auth (`core/auth.py`) checks CSRF whenever the session cookie is
  sent and steps aside without it, so key requests need no token; a new
  write that accepts keys joins `KEY_WRITES` in `tests/api/test_api_key_csrf.py`.
- **Ninja schemas** are re-validated from their own attributes whenever they
  are nested or returned, so they must validate identically from an ORM row and
  from a schema instance: expose model `@property` accessors instead of
  `resolve_*` methods that need ORM-only attributes, and hand ORM objects to
  schemas rather than nesting already-built schema instances.
- **Identity**: the MID is system-assigned, never trusted from input; phones
  are stored in E.164 read against the organization's `default_region`;
  conflicts are recorded and refused with 409, nothing else written.

## Frontend conventions

- Server Components read the session through `lib/session.ts` (`requireSession`,
  `activeMembership`) and pass role-derived booleans (`lib/permissions.ts`
  mirrors the backend table) into client components. Dynamic pages await
  `connection()` or `params` inside Suspense (Cache Components).
- Client components use the generated hooks (`xxxOptions`, `xxxMutation`,
  `xxxInfiniteOptions` with `initialPageParam: { query: {} }`, plus the path
  for an operation with path parameters: `{ path: { batch_id }, query: {} }`)
  and the shared browser client, which primes CSRF. Live progress comes from
  the generated SSE functions (`batchesEvents`), which stop at a normal close:
  subscribe again until the `end` event.
- Every mutation registers what it leaves stale on other screens as a
  `STALE_AFTER` entry in `lib/api/invalidate.ts` (product lists feed the
  scoring form) and calls `invalidateAfter(queryClient, "<write>")` on
  success; `invalidateAfter` also marks the audit trail
  (`auditEventsList`) stale after every write, so a write that leaves nothing
  else stale registers an empty entry; a screen refetches the queries only it reads (its detail, the
  members or API-key lists) itself. Writes that change the session's user or
  organization (login, logout, org switch, creating an org, accepting an
  invitation, leaving) call `queryClient.clear()` and `router.refresh()`
  instead.
- Forms: react-hook-form + zod + the `Field` components; API field errors map
  through `fieldMessages`, everything else through `problemMessage`.
- shadcn `NativeSelect` takes the `<select>` props itself (`id`, `value`,
  `onChange`, `register`); never nest a `<select>` inside it.
- Palette 2 tokens in `globals.css` (`--brand-navy/blue/sky/ink/mist`), light
  theme only, no dark mode. Status colours (emerald/red/amber) are reserved
  for decision pills.
- Playwright journeys live in `apps/web/e2e`; use unique codes and phone
  numbers per run (parallel workers). Every journey comes from one address and
  most sign in as the owner, so a journey never fails a sign-in as a real
  account: five failures in five minutes lock that account for all of them,
  ten in a minute the address (`auth.spec.ts` guesses at a login nobody has).
  Restarting the api container clears the counts.

## Testing conventions

- Unit tests for `domain/` and `scoring/` are framework-free (pytest + hypothesis);
  integration and API tests run on Postgres through pytest-django.
- A test's own work runs in `system` scope (the autouse `_tenancy_scope` fixture, set up
  before every other fixture), and a thread a test starts keeps its starter's scope and
  nothing else. To act as a process starts, wrap the call in `tenancy.no_scope()`; to prove
  isolation, read through an unfiltered manager and the session through
  `support.tenancy.session_scope()` (the driver's cursor, which layer 4 cannot repair first).
  A session found holding another scope than its thread's fails the test.
- Transactional tests (`django_db(transaction=True)`) flush tables, which drops
  migration-seeded rows and leaves Procrastinate's unmanaged queue tables
  behind: the registry self-heals (`resolve_model`), scope job assertions by
  `communication_id`, and clear `procrastinate_jobs` before running the real worker.
- The benchmark harness must keep reproducing the published numbers
  (`tests/unit/test_benchmark_harness.py`, `docs/benchmark-results.md`); the
  test split is never used for tuning.
- Real-model tests are opt-in: `IG_TEST_REAL_MODELS=1` with the ONNX artifact
  cached under `MODEL_CACHE_DIR` (default `var/models`).
- Object storage has one contract suite (`tests/integration/test_object_storage.py`):
  the filesystem and S3 through moto always run; `IG_TEST_S3_ENDPOINT=http://localhost:4566`
  adds a live LocalStack (`just localstack`).

## Local gotchas

- `.env` (gitignored) is read by the API and Compose from the repo root;
  `.env.example` documents every variable. `next dev` never reads it: the web
  app's own optional overrides go in `apps/web/.env.local` (see
  `apps/web/.env.example`; the defaults already match the dev loop).
- Docker image builds have failed on transient package downloads: check the
  build output before trusting an end-to-end run against the stack.
- The stack's ports are published on 127.0.0.1 (`BIND_ADDRESS=0.0.0.0` opens
  them to your network). `infra/compose.yaml` mounts nothing from the
  repository: after changing the Caddyfile, `infra/postgres/` or Mailpit's
  entrypoint, rebuild (`just up` does).
- The `objects` and `models` volumes must be owned by uid 1000 (the image
  creates them that way); recreate the volumes if they predate that.
- The zero-shot model (about 740 MB) downloads into the worker's volume on
  first start; `WORKER_WARM_SCORERS=baseline` skips it (CI does this).
- S3 mode (`just up-s3`, `just localstack`) needs `LOCALSTACK_AUTH_TOKEN` in
  `.env`. LocalStack persists to the `localstackdata` volume; after a LocalStack
  image upgrade it may refuse the old snapshot, so remove that volume (the
  bucket hook recreates the bucket at start).

## When finishing a slice

1. `just ci` green, journeys green against the rebuilt stack, client regenerated.
2. Update `docs/plan/04-architecture.md` tables for new models or endpoints,
   add an ADR for a new decision, append to the roadmap progress log.
   `docs/data-dictionary.md` changes in the same commit as any migration.
3. Commit in logical conventional commits, push, and watch CI to green.
