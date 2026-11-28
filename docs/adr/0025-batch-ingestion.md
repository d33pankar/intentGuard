# ADR-0025: Batch ingestion

Status: accepted · Date: 2026-11-21

## Context
Phase 3 makes ingestion unattended. Integrators submit hundreds or thousands
of transcripts at once, and the roadmap asks for JSONL, CSV and zip-of-txt
files with per-record validation and partial acceptance, per-record jobs with
retries and idempotency, and a batch summary on completion
(`10-phase-3-plan.md`). The exit criteria say a batch of 1,000 records
completes with a correct summary (EC2a), that ingesting the same input again
creates no duplicates (EC1), and that the single-upload path stays unchanged
(EC4).

Two things the system already does set the shape:
- `communications.services.ingest` resolves identity, finds replays, applies
  the validation policy, masks, writes the raw object, queues scoring and
  audits.
- The Procrastinate worker already scores one communication per job, with
  retries.

## Decision
- **Every record goes through `ingest`.** A batch record is mapped to the
  same `IngestRequest` a single upload builds, with source `batch`. Identity,
  replay detection, masking, validation and audit are never re-implemented,
  and a record gets the answer a single submission of it would get.
- **Batches live in the `communications` app.** `communications_batch` and
  `communications_batchrecord` are models of the app that owns ingestion,
  because the two need foreign keys both ways: a record names the
  communication it created (or the one it repeated), and a communication
  names its batch, which the completion probe needs. The layers line is
  unchanged.
  - `communications/services.py` became a package: `ingestion`, `retention`
    and `batches`, re-exported by its `__init__`. Every caller of
    `communications.services.<name>` is unchanged.
  - Pure parsing is in `domain/batch_files.py`.
- **Records are staged, with their text, until settled.**
  - Creating or appending (JSON, 1 to 1,000 records per request, at most
    10,000 per batch) or uploading a file stages one `BatchRecord` per record
    with its fields in `payload`.
  - A record that cannot be read alone is staged `rejected` at once, without
    its text: a JSONL line that is not an object, a CSV row of the wrong
    width, a zip member that is not UTF-8 text, a field over its limit.
  - A file that cannot be read at all is refused (422) and nothing is stored:
    a header with unknown columns, a CSV quoting error, more than 50 MiB or
    10,000 records, an archive that expands past 200 MiB.
  - The payload is emptied in the transaction that writes a final outcome.
    The retryable outcomes, `failed` and `identity_conflict`, keep it until a
    retry or the retention window.
  - A CHECK (`ck_batchrecord_settled_without_payload`) keeps the rule in the
    database.
- **Communication import format v1.**
  - CSV and JSONL carry the columns `text`, `channel`, `product_code`,
    `product_id`, `campaign_id`, `event_time`, `date_of_call`, `mid`,
    `phone`, `email`, `full_name`, `address`, `interaction_ref`,
    `idempotency_key`, `model` and `prompt_style`. A file may hold any subset
    that includes `text`, and JSONL may add a `metadata` object.
  - A zip holds `.txt` transcripts. Each member is read with a bounded read
    whatever its header claims, and its fields come from the transcript's
    header block as the score page's preview reads them.
  - The batch's defaults fill what a record leaves out. The product and
    campaign apply only to a record that names none of the three, so a
    default never contradicts a record.
  - Validation messages name fields, lines and limits, never a value.
- **Jobs are queued through Django's connection** (`core/queue.py`, the task
  port of ADR-0003). `manage.py procrastinate worker` swaps Procrastinate's
  app connector for a pooled psycopg one while it runs. A job deferred through
  the app from inside a task therefore commits at once on its own connection,
  before, or even without, the transaction that needs it. A record's job runs
  `ingest`, so its communication's scoring job could run before the
  communication existed (found by the review).
  - Every service defers through a `JobManager` bound to a `DjangoConnector`
    instead, so jobs commit or roll back with the caller's transaction in the
    API and in the worker alike.
  - A job's key is both its lock and its queueing lock: `score:<id>` for
    scoring, `batch-record:<id>` for a record. One job waits per key, two runs
    never overlap, and a live job is found through Procrastinate's partial
    unique indexes.
  - Each defer runs in a savepoint of its own, so a caller may catch
    `AlreadyQueued` and carry on in its transaction.
- **One job per record; the outcome commits with its effect.**
  - Finalizing defers one `ingest_batch_record(record_id)` job per pending
    record, in its transaction, in chunks of 1,000.
  - The created outcome is written by `ingest` itself, in the transaction
    that creates the communication. That transaction first claims the record
    `FOR UPDATE`, which refuses a record a cancel settled first. A worker that
    dies at any instant therefore leaves both or neither.
  - Every other outcome is written after `ingest` returns or raises, in a
    conditional UPDATE on `outcome = 'pending'`: `duplicate` for a replay,
    `identity_conflict` with its conflict, `rejected` with the `DomainError`'s
    code and fields, or `failed` from the last run, with the 2.0 safe error.
  - A re-run of a record's job finds it settled, or replays the same answer.
- **Jobs act as the batch's creator.** A record's job rebuilds the actor at
  run time: the member's current membership while the user is active, or the
  API key while it is not revoked. A creator who can no longer ingest gets the
  remaining records `rejected` as `forbidden`. Only the creator (the same
  member, or the same key) adds records to an open batch or finalizes it.
- **Completion is probed after the commit, and swept.**
  - `finish_batch_if_done` runs after every record outcome and after every
    scoring run of a batch communication. Each call follows the commit of the
    work it follows, so the last of several concurrent finishers sees every
    other's commit.
  - It probes two partial indexes (`ix_batchrecord_pending`,
    `ix_comm_batch_pending`), then checks again under the batch's `FOR NO KEY
    UPDATE` lock before it writes `completed`. `completed_at` is when the
    last record or communication became final, and `batch.completed` (system
    actor `batches`) carries the summary counts.
  - A complete batch therefore means every record is settled and every
    communication it created is scored, skipped or failed.
  - `sweep_batches`, every minute under a lock, is the backstop.
    - It queues again any pending record or batch communication that no job
      waits for or runs: a final failure that could not be written, a job
      removed by hand.
    - It completes what a dead worker never finished.
    - It expires batches left open for 24 hours.
    - A job stuck `doing` on a dead worker keeps its lock; that is 3.2's
      stalled-job recovery.
  - A scoring job whose communication does not exist is retried and then
    failed, never counted a success.
- **Interactive work goes first.** Procrastinate fetches jobs by priority
  across queues:
  - scoring of a single upload: 100;
  - scoring of a batch's communication: 50;
  - batch ingestion: 10.

  A single upload is scored ahead of any queued batch, and a batch's scoring
  keeps pace with its own ingestion. The periodic maintenance tasks (the
  batch sweep, the retention purge) run at 20, so a long batch's ingestion
  never starves them; a backlog of scoring delays them, and the stalled-job
  recovery runs at 200 for that reason (ADR-0026). The single-upload path is
  otherwise unchanged.
- **Limits and privacy.**
  - A JSON body may hold 10 MiB (`DATA_UPLOAD_MAX_MEMORY_SIZE`), and Caddy
    refuses any request body over 60 MB.
  - Parsing counts what it walks as it walks it: at most 100,000 lines or rows
    (blank ones included) and 30,000 zip entries (skipped ones included: a
    macOS archive of 10,000 files holds as many resource forks).
  - A zip's central directory is checked against its end record before
    `zipfile` reads it: at most 4 MiB, and no ZIP64 record. `zipfile` would
    take a ZIP64 record's counts, found through the locator before the end
    record, over the end record's own, and no archive under 50 MiB needs one.
  - An archive expands to at most 100 MiB.
  - Records are inserted in statements of at most 500 rows and about 4 MiB of
    text.
  - Locks name `OF self`, so a record's claim never locks its batch and a
    batch lock never locks its organization.
  - A NUL anywhere in a record rejects that record with the field named. A NUL
    in a batch or communication input, at any depth (the check is iterative),
    is a 422 naming the field.
  - Any other NUL the database refuses becomes a 422 `invalid_input` through
    one API handler: psycopg's client-side refusal of a NUL in a text
    parameter, or Postgres' SQLSTATE 22P05 for `\u0000` in jsonb. This covers
    every endpoint, including the single path, which returned a 500 before.
  - The batch list filters are typed enums.
  - Refusals no longer repeat a submitted model, prompt style or channel; this
    changes the single path's messages as well.
  - Batch file names and zip member names are masked when the organization
    masks.
  - Audit rows label a batch by its format only.
  - The retention purge empties staged payloads, member names and batch file
    names past the window, in chunks with one `retention.purged` event each.
    A pending record then becomes `cancelled` (`purged`).
- **API.**
  - Endpoints: `batches_create`, `batches_records_add`, `batches_finalize`
    (idempotent), `batches_upload` (202), `batches_list`, `batches_get` (with
    progress: records by outcome, the batch's communications by status) and
    `batches_records_list`, in file order.
  - Writes need `communications.ingest`, by session or key.
  - `communications_list` gains `batch_id`, and communications carry it.
  - Audit actions: `batch.created`, `batch.records_added`,
    `batch.finalized`, `batch.completed`, `batch.expired`, and from 3.1
    `batch.cancelled`.
- **Progress as server-sent events (3.1).** `batches_events` is an async view
  that streams whole `BatchOut` snapshots (`core/sse.py`).
  - It reads once a second and sends `progress` when the batch changes, a
    comment every 15 seconds, and `end` when the batch is done. A cancelled
    batch is done only once the communications it created are scored.
  - A stream closes after five minutes without `end`. The generated client
    stops at a normal close, so the web hook subscribes again until `end`.
  - Each read returns its database connection to the pool, so a stream holds
    none between reads.
  - The caller's access is re-checked every 15 seconds (membership and an
    active user, or an unrevoked key), and the stream stops when it lapses.
  - Open streams are capped per member or key (10) and per process (200), with
    429 `rate_limited`. A database error ends the stream cleanly.
  - uvicorn gives open streams 5 seconds when the API stops
    (`--timeout-graceful-shutdown`).
- **Cancel (3.1).** `batches_cancel` stops an open or processing batch. Its
  pending records become `cancelled`, and their queued jobs find them settled
  and return.
  - Records that ended `failed` or `identity_conflict` give up their text; a
    cancelled batch is never retried.
  - Communications already created stay and are scored.
  - Any ingest holder may cancel, since it ingests nothing on the creator's
    behalf. A record whose identity was resolved just before the cancel may
    leave its new customer behind, as a refused submission does.

## Consequences
- EC2a holds by `tests/integration/test_batch_thousand.py`: 1,000 records
  with duplicates, rejections and identity conflicts mixed in by
  construction complete with the exact summary. Communications, assessments,
  inputs and decision versions all equal the created count.
- EC1 for a file holds by `tests/integration/test_batch_replay.py`: the same
  JSONL, CSV or zip uploaded again settles as duplicates, and the history
  tables are fingerprint-identical.
- `tests/integration/test_batch_worker.py` runs a batch through the real
  worker one job at a time. A single upload queued last is scored first, and
  a batch's scoring runs before its next record is ingested.
- A 10,000-record batch is 10,000 ingest jobs plus their scoring jobs; jobs
  carry ids only, never text. Old succeeded jobs are cleaned up in 3.2.
- Duplicates within one batch are found by `ingest`'s replay rules, so two
  identical records give one `created` and one `duplicate`, whichever commits
  first.
- A record's error repeats a value only where the caller sent it as a
  product code (`Product 'x' not found`), as the contact import's report
  does, and only to that caller.
- `tests/integration/test_batch_worker.py` runs 40 records at concurrency 4,
  holding the first record's transaction open while the other slots work.
  Every job runs exactly once; with the old app-level defer the test fails.
  `test_batch_ingest.py` swaps a refusing connector into the app to prove no
  job goes around the caller's transaction.
