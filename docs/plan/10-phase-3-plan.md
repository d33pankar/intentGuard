# 10 - Phase 3 plan: batch ingestion and reliability

Status: plan · Date: 2026-11-21 · Base: `main` at `f5f09c2` (Phase 2 complete) · Scope and exit criteria: `05-roadmap.md`, Phase 3

## Overview

Phase 3 makes ingestion unattended. Integrators send hundreds or thousands of
transcripts at once, as JSON records or as files. Operators drop files into an
inbox that is read every hour. Everyone can follow the work and retry what
failed. Workers survive being killed. The phase ends with measured local
numbers for the H4 comparison.

It ships as five slices. Each takes one session and ships on its own:
migrations, API, regenerated client, UI, tests, docs and a green CI.

The rules that run through the plan:
- **One path into the data.** Every batch record goes through
  `communications.services.ingest`, the same service the single upload uses.
  Identity resolution, replay detection, masking, validation and audit are
  never re-implemented for batches. The manual single-upload path stays
  byte-for-byte the same (EC4).
- **A record's outcome commits with its effect.** The record that creates a
  communication is marked `created` in the transaction that creates it. A
  worker that dies at any instant leaves either both or neither, and a re-run
  of a record's job is a no-op or a replay.
- **Text has two homes, and the second is temporary.** A staged record holds
  its transcript only until it reaches a final outcome, or, for a retryable
  outcome, until a retry or the retention window. Retention (ADR-0024) covers
  staged records, batch file names and inbox files.
- **Interactive work goes first.** A single upload's scoring job outranks every
  queued batch job, so a 10,000-record batch never delays the person waiting
  on the score page.

The estimate is about 10 engineer-days, against the roadmap's 2-3 weeks.

Exit criteria from 05, with the labels used below:
- **EC1**: re-running the same input directory creates no duplicate
  communications, assessments or decisions.
- **EC2a**: a batch of 1,000 synthetic records completes with a correct
  summary.
- **EC2b**: a worker killed mid-batch loses no records after restart.
- **EC3**: throughput, latency and recovery time are recorded, with
  configuration details, in `experiments/h4/local/`.
- **EC4**: the manual single-upload path still works unchanged.

Versions this plan relies on (from `uv.lock`):
- Procrastinate 3.10.0: job `priority` (fetched `priority DESC, id ASC` across
  queues), `queueing_lock`, `lock`, `batch_defer`, worker heartbeats with
  `JobManager.get_stalled_jobs(seconds_since_heartbeat=...)` and
  `retry_job`, `shutdown_graceful_timeout`, `builtin_tasks.remove_old_jobs`.
- `@hey-api/openapi-ts` 0.99.0: SSE operations (`text/event-stream`) are
  generated as `client.sse` calls.
- httpx 0.28 (a runtime dependency already), for the H4 harness. No load tool
  is added (k6 and locust were the roadmap's suggestions). An open-loop
  asyncio generator over httpx measures p95 at a fixed rate without
  coordinated omission, and the batch and recovery experiments drive the API
  and Docker anyway.

## Slices

| Slice | Name | Goal | Depends on | Days |
|---|---|---|---|---|
| 3.0 | Batch ingestion | Batches over the API (JSON records, or a `.jsonl`, `.csv` or `.zip` file), staged records, one ingest job per record with its outcome atomic, a summary on completion, interactive scoring before batch work | 2.8 | 2.5 |
| 3.1 | Batch progress and screens | A live SSE progress stream, cancel, the Batches screens and a journey | 3.0 | 1.5 |
| 3.2 | Job reliability | Stalled-job recovery, graceful shutdown, dead letter and retry, restart policies, failure injection, old-job cleanup, the jobs runbook | 3.0 | 2 |
| 3.3 | Inbox discovery | Hourly pickup from the organization's inbox (filesystem or S3) with a manifest; scan now; retention of inbox files | 3.0, 3.2 | 2 |
| 3.4 | Observability, load and the H4 local baseline | Queue and job metrics over OTLP, a Grafana dashboard, the load and recovery harness, the numbers in `experiments/h4/local/` | 3.0-3.3 | 2 |
| | Total | | | 10 |

## Rules for every slice

Every rule in 09's "Rules for every slice" still holds: tenancy, writes, audit,
endpoints, permissions, privacy, property tests and the web rules. Phase 3
adds these:

- **Where batches live.** Batches, their staged records and the inbox
  manifest are models of the `communications` app. A batch is a set of
  communications ingested together, and the two need foreign keys both ways:
  a record names its communication, and a communication names its batch. The
  layers line does not change. `communications/services.py` and
  `selectors.py` become packages (`services/ingest.py`, `retention.py`,
  `batches.py`, `discovery.py`), and their `__init__` re-exports the public
  names, so `communications.services.ingest` and every caller keep working.
  Pure parsing of batch files lives in `domain/batch_files.py`, with no
  Django.
- **Jobs.**
  - Jobs are deferred through `core/queue.py`, on Django's connection, so they
    commit with the caller's transaction even inside a worker's job.
    Procrastinate's app connector is the worker's own pool while a worker
    runs (3.0 review).
  - Each job is idempotent and keyed by its entity: one record or one
    communication, with the key `<kind>:<id>` as both its lock and its
    queueing lock.
  - Retries use the exponential `RetryStrategy` from scoring. Only the run
    that no retry follows writes a final failure (the 2.0 rule).
  - Jobs run at a fixed priority: interactive scoring 100, batch scoring 50,
    batch ingest 10, maintenance 0.
  - A periodic task holds both `lock` and `queueing_lock`.
  - Job arguments are ids, never text.
- **Staged text.**
  - `BatchRecord.payload` is emptied in the transaction that gives the record
    a final outcome. Retryable outcomes (`failed`, `identity_conflict`) keep
    the payload until a retry or the retention window.
  - Retention empties payloads, member names and batch file names past the
    window. Every slice extends the EC5 canary test
    (`tests/integration/test_retention.py`) to the text it stores.
- **Actors.**
  - A batch's jobs act as the batch's creator, rebuilt at run time: the
    member's current membership, or the API key if it is not revoked. A
    creator who can no longer ingest gets the remaining records `rejected` as
    `forbidden`.
  - Discovery acts as a system actor (`SystemActor`, 3.3) holding
    `communications.ingest` only. Its audit rows name it as
    `AuditActor.system("discovery")`.
- **Errors in records** name the fields at fault and a code, never the values,
  like every problem detail (ADR-0010, ADR-0015).

## 3.0 Batch ingestion

**Goal.** An integrator or analyst submits up to 10,000 communications in one
batch, through the JSON API or as a file. Every record gets an outcome, and
the batch reports a correct summary once every record is final and every
communication it created has been scored.

**Exit criteria.** EC2a; EC1 for re-uploading the same file (directory re-runs
in 3.3); EC4.

**Data model** (migration `communications/0005_batches`; data dictionary in
the same commit).

`communications_batch` (`OrgScopedModel`, mutable):

| Column | Notes |
|---|---|
| `source` | `api`, `upload`, `discovery` (CHECK) |
| `format` | `json`, `jsonl`, `csv`, `zip`, `txt` (CHECK) |
| `status` | `open`, `processing`, `completed`, `cancelled`, `expired`, `failed` (CHECK). `open` takes records (JSON flow only). `processing` is finalized. `completed`: every record final and no created communication pending. `cancelled` (3.1). `expired`: open for more than 24 hours. `failed`: a file that could not be read at all |
| `name` | A label the caller gives (blank allowed); never derived from a file name |
| `source_name` | The uploaded or discovered file's name, masked under `mask_pii`, emptied by retention |
| `defaults` | jsonb: `channel`, `product_code`, `product_id`, `campaign_id`, `model`, `prompt_style`, applied to records that leave them out; validated when the batch is created |
| `record_count` | Records staged so far, at most 10,000 |
| `error` | Why a file could not be read (a safe message: "Row 12 has 3 values; the header has 5"), blank otherwise |
| `created_by` (user, `SET_NULL`), `api_key` (`SET_NULL`), `actor_display` | Who the jobs act for, and how the UI names them |
| `finalized_at`, `completed_at`, `cancelled_at` | `completed_at` is when the last record or communication became final, not when the sweeper noticed |

Indexes: `(org, -created_at)` and `(org, status)`.

`communications_batchrecord` (`OrgScopedModel`, mutable):

| Column | Notes |
|---|---|
| `batch` | `PROTECT` |
| `position` | 1-based order in the batch; unique with `batch` |
| `line` | Where the record started in its file (a JSONL line; for CSV the line, counting the header as line 1, like `core/tabular.py`), or null |
| `member` | The zip member's name, masked under `mask_pii` and emptied by retention; blank for other formats |
| `payload` | jsonb or null: the record's fields (text included) until a final outcome |
| `outcome` | `pending`, `created`, `duplicate`, `rejected`, `identity_conflict`, `failed`, `cancelled` (CHECK) |
| `communication` | `PROTECT`, null: the communication the record created, or the stored one a duplicate repeats (CHECK: set for `created` and `duplicate`) |
| `conflict` | `customers.IdentityConflict`, `PROTECT`, null (CHECK: set for `identity_conflict`) |
| `error_code`, `errors`, `error` | The `DomainError` code, the `[{field, message}]` list and a safe message; never values |
| `attempts`, `finished_at` | |

Indexes: a partial index `(batch)` where `outcome = 'pending'` (completion),
and `(batch, outcome, position)` (the records list).

`communications_communication` gains `batch` (`PROTECT`, null). A partial
index `(batch)` where `status = 'pending'` and `batch` is not null keeps the
completion check to two index probes.

**Formats** (communication import format v1, `domain/batch_files.py`).

- **CSV and JSONL** carry the columns `text` (required), `channel`,
  `product_code`, `product_id`, `campaign_id`, `event_time`, `date_of_call`,
  `mid`, `phone`, `email`, `full_name`, `address`, `interaction_ref`,
  `idempotency_key`, `model` and `prompt_style`.
  - A file may carry any subset of the columns that includes `text`. An
    unknown or missing required column refuses the file (422), as do
    undecodable bytes, more than 10,000 records and more than 50 MiB.
  - A single bad row becomes a `rejected` record with its line, and the other
    rows go ahead: a JSONL line that is not an object, or a CSV row whose width
    differs from the header's. A CSV quoting error desynchronises everything
    after it, so it refuses the file.
  - The 2.4 formula guard is stripped from CSV cells.
  - A JSONL object may also carry `metadata` (an object).
  - Empty values count as absent.
- **zip** holds `.txt` transcripts, each UTF-8 and at most 200 KiB
  uncompressed (read with a bounded read, never trusting the header sizes).
  - Limits: 10,000 members and 200 MiB uncompressed in total.
  - Directories, `__MACOSX/` and dot-files are skipped silently. Other members
    become `rejected` records ("only .txt members are read"). An encrypted
    member is rejected, and a file that is not a zip refuses the upload.
  - Fields come from each transcript's header block (`extract_fields`, as the
    UI's preview does), and the batch defaults fill the product and campaign.
- **JSON records** (`batches_create`, `batches_records_add`) are
  `CommunicationIn` objects, 1 to 1,000 per request, with the same fields as
  `communications_create`.

**Processing.**
1. Creating or appending stages records with their payloads (`bulk_create`)
   and checks the limits under the batch's row lock (`FOR NO KEY UPDATE`).
2. Finalizing moves the batch to `processing` and defers one
   `ingest_batch_record(record_id)` job per record with `batch_defer`, in the
   finalize transaction. Queue `batches`, priority 10, queueing lock
   `batch-record:<id>`.
3. The job reads the record under `FOR UPDATE SKIP LOCKED`. A record that is
   not `pending` returns at once. The job then rebuilds the actor, maps the
   payload to an `IngestRequest` (source `batch`, the batch's defaults applied,
   header extraction for `zip`/`txt`) and calls `ingest`.
   - **created:** `ingest` takes the record into its write transaction. The
     communication gets `batch`, and the record gets `created`, its
     communication and an empty payload in the same commit.
   - **duplicate:** a replay (`created=False`) marks the record `duplicate`
     of the stored communication. Two records with the same content in one
     batch give one `created` and one `duplicate`, whichever commits first.
   - **identity_conflict:** a 409 marks it with its conflict and keeps the
     payload.
   - **rejected:** any other `DomainError` marks it with the code and fields.
   - Anything else is retried with backoff and marked `failed` on the final
     run, with the payload kept.
4. Scoring jobs of batch communications run at priority 50; single uploads
   at 100.
5. **Completion.** After every record outcome, and after every scoring run of
   a batch communication, `finish_batch_if_done(batch)` probes the two partial
   indexes. If nothing is pending, it moves the batch to `completed` with one
   conditional `UPDATE` and writes the `batch.completed` event (system actor
   `batches`) with the summary counts. The probe always runs after the commit
   of the work it follows, so the last finisher sees every other finisher's
   commit. A periodic `sweep_batches` (every minute, locked) is the backstop
   for a worker that died between its commit and the probe; it also expires
   open batches older than 24 hours, cancelling their records and emptying
   their payloads.

**API.**

| Operation | Endpoint | Notes |
|---|---|---|
| `batches_create` | `POST /batches` | Takes `name`, `defaults`, optional `records` (0-1,000) and `finalize`. 201 |
| `batches_records_add` | `POST /batches/{id}/records` | Takes 1-1,000 records. 409 `batch_not_open`; 422 `batch_too_large` past 10,000 |
| `batches_finalize` | `POST /batches/{id}/finalize` | Idempotent for a batch already processing. 409 for cancelled or expired. 422 `batch_empty` |
| `batches_upload` | `POST /batches/upload` | Multipart: a `.jsonl`, `.csv` or `.zip` file of at most 50 MiB, plus the defaults as form fields. Parsed in the request, staged, finalized. 202 |
| `batches_list` | `GET /batches` | `status`, `source`; newest first, keyset |
| `batches_get` | `GET /batches/{id}` | The batch with `progress`: records by outcome, and created communications by status |
| `batches_records_list` | `GET /batches/{id}/records` | `outcome`; by position, keyset |

- `communications_list` gains a `batch_id` filter, and `CommunicationOut`
  gains `batch_id`.
- Permissions: writes need `communications.ingest`, by session or key (each
  joins `KEY_WRITES`). Reads need `org.view`.
- Throttles: `write` and `read`.
- Audit: `batch.created` (source, format, record count),
  `batch.records_added`, `batch.finalized`, `batch.completed`,
  `batch.expired`. Every created communication still writes its own
  `communication.ingested`. Payloads hold counts and ids, never names.

**Tests.**
- `tests/unit/test_batch_files.py`: the v1 columns round-trip through CSV and
  JSONL (hypothesis); bad rows become rejections with their lines; header,
  size and count errors refuse the file; zip limits, bounded reads, skipped
  and rejected members.
- `tests/integration/test_batch_ingest.py`, one test per outcome:
  - created, and duplicates (within the batch and of an earlier upload);
  - rejected with fields, and identity conflict with its id;
  - failed after retries, with the payload kept.
  - Atomicity: a failure inside the write transaction leaves the record
    `pending`, and a re-run is a no-op.
  - A creator who lost the right to ingest gets the rest `forbidden`.
  - The finisher and the sweeper.
- `tests/integration/test_batch_thousand.py` (EC2a): 1,000 synthetic records
  run through the real job functions. Some duplicates, rejections and
  conflicts are seeded by construction. The summary must match exactly, and
  communications, assessments and decision versions must equal the created
  count.
- `tests/integration/test_batch_replay.py` (EC1): the same file uploaded
  twice. The second batch is all `duplicate`, and the communications,
  assessments, decisions and inputs tables are fingerprint-identical.
- `tests/integration/test_job_priority.py` (EC4): a single upload's scoring
  job is fetched before queued batch jobs.
- `tests/api/test_batches_api.py`: every endpoint, its limits and its error
  codes; roles and keys. Isolation, audit-coverage, key-CSRF and log-leak
  cases. The EC5 canary in a staged payload, a member name and a batch file
  name.

**ADR-0025** "Batch ingestion".

## 3.1 Batch progress and screens

**Goal.** People watch a batch fill in live, find what went wrong in each
record, and stop a batch that was a mistake.

**API.**
- `batches_events`: `GET /batches/{id}/events`, an async view that returns
  `text/event-stream`.
  - It sends a `progress` event, the `BatchOut` JSON, whenever the batch
    changes (it reads every second) and a `: keepalive` comment every 15
    seconds.
  - At a terminal status it sends an `end` event and closes. A stream lasts at
    most 5 minutes, and `retry: 3000` makes the browser reconnect. Each event
    is a full snapshot, so `Last-Event-ID` needs no replay.
  - It is throttled as one `read`.
- `batches_cancel`: `POST /batches/{id}/cancel`, for an open or processing
  batch.
  - The batch becomes `cancelled`. Its pending records are cancelled in one
    UPDATE (10,000 records take about 80 ms), with their payloads emptied, and
    their queued jobs return at once when they run.
  - Communications already created stay and are scored.
  - It writes `batch.cancelled` with the count.

**Web.**
- A "Batches" sidebar item.
- `/batches`: the list, with status pills in neutral tones, a progress bar,
  counts, source and creator, and an "Upload batch" button for ingest holders.
- `/batches/new`: a file picker (`.jsonl`, `.csv`, `.zip`), the defaults
  (campaign, model, prompt style), a CSV template download, and a link to the
  format.
- `/batches/[id]`: the summary, updated live through the generated SSE
  function. The records table has an outcome filter, fields at fault for
  rejections, links to the conflict or the communication, and the line or
  member. A "Cancel batch" confirmation, and a link to the batch's
  communications.
- The communications list reads `?batch=`.
- `e2e/batches.spec.ts`: upload a JSONL of four records (new, duplicate of the
  first, rejected, new) and watch it complete. The counts read 2 created, 1
  duplicate and 1 rejected, and the created records open their communications.

**Tests.**
- The SSE stream: snapshots, the `end` event and closing, keepalives, a
  foreign batch answering 404.
- Cancel: records, jobs and audit.
- Vitest for the progress hook and the records table.

## 3.2 Job reliability

**Goal.** No record or communication is lost or done twice when a worker is
killed, the database drops its connections, or a container restarts. What
exhausts its retries is visible and can be retried.

**Scope.**
- **Stalled jobs.** A periodic `retry_stalled_jobs` runs every minute, with a
  queueing lock and no lock, at a priority above scoring. It retries the
  `doing` jobs of workers whose heartbeat is older than 60 seconds (heartbeat
  every 10 seconds), job by job, prunes those workers, and logs ids only. A
  stalled run whose successor already waits under its key ends `failed`.
- **Graceful shutdown.** `shutdown_graceful_timeout` is 30 seconds: SIGTERM
  lets running jobs finish and then aborts them for retry. Compose sets
  `stop_grace_period: 45s` for the worker and `restart: unless-stopped` for
  api, worker and web.
- **Worker settings.** `WORKER_CONCURRENCY` (default 4) and
  `WORKER_SHUTDOWN_TIMEOUT` come from the environment, the same in Compose,
  `dev-worker` and CI. The heartbeat and the stall threshold are settings,
  the threshold derived from the shutdown timeout.
- **Dead letter.**
  - A job that exhausts its retries stays `failed` in `procrastinate_jobs`,
    and its record or communication says `failed` with a safe error.
  - `batches_retry` (`POST /batches/{id}/retry`, `communications.ingest`)
    re-queues the batch's `failed` and `identity_conflict` records. It also
    re-queues the scoring of its `failed` communications, and writes
    `batch.retried` with the counts.
  - For operators, `manage.py retry_failed_scoring [--org] [--since HOURS]
    [--dry-run]` scores again the communications whose scoring failed (a
    record's failures are retried per batch).
- **Cleanup.** A daily `remove_old_jobs` removes succeeded jobs older than 7
  days and failed ones older than 30.
- **Failure injection.**
  - `tests/integration/test_worker_kill.py` (EC2b): a real worker subprocess
    runs against the test database and gets SIGKILL mid-batch. The recovery
    task runs as a surviving worker would run it, and a second worker (in the
    test's process) completes the batch. Every record has one outcome, with
    no duplicate communications, assessments or decision versions.
  - `tests/integration/test_connection_loss.py`: `pg_terminate_backend`
    drops the worker's connections mid-batch. The jobs using them fail and
    are retried. Either the pool reconnects and the worker goes on, or the
    worker stops and is replaced, as its container would restart it; the
    batch completes exactly once either way.
  - A database restart is exercised against the stack in 3.4.
- **Runbook.** `docs/runbooks/jobs.md`: queue state in SQL and the admin,
  retrying, stalled jobs, scaling workers, what a kill or a restart does.

**ADR-0026** "Job reliability".

## 3.3 Inbox discovery

**Goal.** Files dropped into an organization's inbox are ingested every hour,
unattended, exactly once per version of a file.

**Data model.**
- `orgs/0008`: `Organization.inbox_enabled` (default off) and
  `inbox_scanned_at`. The inbox is the prefix `inbox/<org id>/` of the
  `objects` storage, in the local folder or the S3 bucket.
- `communications_ingestedfile` is the manifest:

  | Column | Notes |
  |---|---|
  | `key_sha256` | The diff key, with `etag` |
  | `name` | For display; masked under `mask_pii`, emptied by retention |
  | `etag`, `size`, `modified_at` | |
  | `status` | `ingested`, `failed`, `skipped`, with a `reason` |
  | `batch` | |
  | `created_at` | When the version was first seen (no column of its own) |

  It is unique on `(org, key_sha256, etag)`.
- `core/objects.list_objects(prefix)` returns `ObjectInfo` (key, size, etag,
  modified), streamed (`iter_objects`). `read_listed` and `delete_listed` act
  on the key exactly as listed and only on the version listed.
  - Filesystem: `os.scandir`, regular files only (no link is followed), with
    the etag built from mtime and size, and arrival from the later of mtime
    and ctime.
  - S3: a `list_objects_v2` paginator through the storage's client, and the
    client itself (not the storage API, which cleans names) for reads and
    deletes, with `If-Match`.

**Processing.**
1. A periodic `discover_inbox` runs on `DISCOVERY_CRON` (default hourly),
   locked. For each enabled organization it lists the inbox and skips files
   modified in the last 60 seconds, which may still be arriving.
2. Unsupported types and files over 50 MiB are recorded as `skipped`.
3. The listing is diffed against the manifest by `(key_sha256, etag)`.
4. Batches are created with source `discovery` as the system actor
   `discovery` (`orgs.context.SystemActor`, `org.view` and
   `communications.ingest` only): one per `.jsonl`, `.csv` or `.zip`, and
   one for the run's loose `.txt` files, split at 10,000 files or 100 MiB.
   Each batch's manifest rows commit in its transaction. A file that cannot
   be read is a `failed` batch with the reason. A file that could not be
   fetched gets no row and waits for the next scan. Dot files and
   `__MACOSX/` are left alone.

- A changed file (new etag) is a new version and a new batch. Record-level
  replay detection makes its unchanged records `duplicate`.
- Discovery never moves or deletes a file. The purge deletes inbox objects
  past the retention window and empties their manifest names.
  - A file's age counts from when discovery first saw that version.
  - A file never read counts from its arrival, and only while the inbox is
    off.
  - No row refers to an inbox file, so no outbox is needed: a run that stops
    halfway leaves the rest to the next.
  - An inbox that cannot be listed is logged by type and does not stop the
    other organizations' purge.
- A scan records at most 10,000 files and queues the next at once. A file
  whose batch cannot be stored becomes a `failed` batch with a safe reason;
  only a lost database connection fails a scan, which runs again.

**API and UI.**
- `inbox_scan`: `POST /orgs/current/inbox/scan`, for owners and admins
  (session only), defers discovery for the organization now (audited
  `inbox.scan_requested`; 409 `inbox_disabled` while it is off).
- `inbox_files_list`: `GET /orgs/current/inbox/files`, the manifest, so a
  member can see why a file was skipped or failed.
- Both endpoints are served by the communications slice: the orgs slice cannot
  import it.
- `orgs_update` takes `inbox_enabled`, and `OrgOut` shows `inbox_prefix` and
  `inbox_scanned_at`.
- `manage.py discover_inbox [--org]`.
- Settings → Organization gains an Inbox card: a switch, where to drop files,
  the last scan, and a "Scan now" button.

**Tests.**
- `tests/integration/test_discovery.py` (EC1), on the filesystem and on moto
  S3:
  - running twice over the same directory changes nothing (fingerprints of
    communications, assessments, decisions and inputs);
  - a changed file creates only its new records;
  - an unsettled file waits;
  - oversized and unsupported files are skipped;
  - a disabled organization is never read.
- The retention canary covers inbox files and manifest names.

**ADR-0027** "Inbox discovery".

## 3.4 Observability, load and the H4 local baseline

**Goal.** Queue depth, job failures and throughput are visible on a dashboard.
The roadmap's local numbers for H4 are measured and written down.

**Scope.**
- **Metrics** (OpenTelemetry, OTLP when `OTEL_ENABLED`; no new vendor),
  `worker/metrics.py`, set up by `manage.py scoring_worker`:
  - observable gauges `intentguard.jobs` (by queue and status) and
    `intentguard.jobs.oldest_age` (by queue). Both report 0 for an empty queue:
    a series that stops being reported keeps its last value in Prometheus for
    minutes;
  - a Procrastinate `worker_middleware` for `intentguard.job.duration` (a
    histogram in seconds with second-scale buckets, by task and outcome) and
    `intentguard.job.outcomes`;
  - `intentguard.batch.records` by outcome;
  - none of them carries an org id, a customer or a file.
- **Dashboard.** `infra/grafana/` holds a provisioned dashboard, "IntentGuard
  jobs", for the `observability` profile's LGTM container: queue depth,
  failures, throughput and job duration percentiles. `just up-observability`
  starts it with telemetry on.
- **Harness.** `experiments/h4/local/harness.py` (httpx, asyncio):
  - `reads`: open-loop 50 requests/s for 60 seconds over the read endpoints
    with an API key, reporting p50, p95, p99 and errors;
  - `batch`: N synthetic records uploaded, waited on, with throughput and the
    per-communication `created_at`→`scored_at` distribution;
  - `recovery`: `docker kill` of the worker mid-batch, then `docker start`.
    Docker counts a kill as a stop by hand, so the restart policy would leave
    the worker down. The experiment measures the time to recover, with no
    loss;
  - `db-restart`: a database restart mid-batch;
  - `dashboard`: the dashboard's first render, timed in a browser
    (`dashboard.mjs`, Playwright);
  - `batch --model zeroshot`: the zero-shot budget, with the worker capped at
    4 CPUs for the run.
  - Each run writes `results/<date>-<experiment>.json` with the machine, CPU,
    memory, Docker resources, image digests, worker concurrency, model and
    batch size.
- **Recipe.** `just h4-local`.
- **Budgets.** `06-engineering-standards.md` "Performance budgets" is checked
  against the numbers, and any miss is reported as a miss.

**Exit criteria.** EC3; EC2b again, on the stack.

## Exit-criteria traceability

| Criterion | Slice | Proven by |
|---|---|---|
| EC1 Re-running the same input directory creates no duplicates | 3.0 (same file), 3.3 (same directory) | `tests/integration/test_batch_replay.py`, `tests/integration/test_discovery.py::test_rerunning_the_same_directory_changes_nothing` |
| EC2a 1,000 records complete with a correct summary | 3.0 | `tests/integration/test_batch_thousand.py`; the `batch` experiment in 3.4 |
| EC2b A worker killed mid-batch loses no records | 3.2; on the stack in 3.4 | `tests/integration/test_worker_kill.py`; the `recovery` experiment |
| EC3 Throughput, latency and recovery recorded | 3.4 | `experiments/h4/local/README.md` and `results/` |
| EC4 The single-upload path is unchanged | every slice | The 1136 Phase 2 API tests, `e2e/scoring.spec.ts`, `tests/integration/test_job_priority.py` |

## Open questions for the product owner

The plan builds the default in the third column unless the product owner
answers otherwise.

| # | Question | Built meanwhile | Slice |
|---|---|---|---|
| 1 | Does a batch count as complete only once its communications are scored, or once every record is ingested? | Once scored | 3.0 |
| 2 | Should records refused for an identity conflict be retryable after a reviewer resolves it, keeping their text until then (bounded by retention)? | Yes | 3.0, 3.2 |
| 3 | Should CSV and JSONL records fall back to the transcript's header for fields they leave empty, as `.txt` and zip members do? | No: columns are explicit | 3.0 |
| 4 | When a batch's creator loses the right to ingest (or a key is revoked), should the rest of the batch stop? | Yes: the remaining records are rejected as `forbidden` | 3.0 |
| 5 | Is the inbox a prefix of IntentGuard's own storage (a folder locally, the bucket on AWS), or should organizations point discovery at their own bucket with their own credentials? | IntentGuard's storage; external buckets need secrets management (Phase 5) | 3.3 |
| 6 | Should discovery move or delete files after ingesting them? | Neither; retention deletes them after the window | 3.3 |
| 7 | Is hourly the right default, with 60 seconds to settle? Should loose `.txt` files of one run share one batch? | Hourly, 60 seconds; yes | 3.3 |
| 8 | Are the job priorities right (interactive scoring, then batch scoring, then batch ingest)? | Yes | 3.0 |

## Starting a slice

09's checklist applies unchanged: a fresh session per slice, the reads, the
pre-flight against merged `main`, the slice memory before code, tests first,
the build rules, the client, `just ci`, the journeys against the rebuilt
stack, the docs, and logical conventional commits with CI watched to green.
