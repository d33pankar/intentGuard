# ADR-0026: Job reliability

Status: accepted · Date: 2026-11-21

## Context
Phase 3 runs unattended ingestion on Procrastinate workers (ADR-0003,
ADR-0025). The roadmap's exit criterion EC2b says a worker killed mid-batch
loses no records after restart. Slice 3.2 also asks that what exhausts its
retries be visible and retryable, that a database restart or a dropped
connection lose nothing, and that a container stop let running work finish.

Two facts of the existing design carry most of the weight:
- **A record's outcome commits with its effect**, so a re-run is a no-op or a
  replay (ADR-0025).
- **A scoring run commits** its assessment, its decision version and the
  communication's `scored` status in one transaction; a re-run of a scored
  communication returns `already_scored`.

What was missing is getting a job whose worker died running again, and
bounding that.

## Decision
- **Heartbeats and stalled jobs.**
  - Workers beat every 10 seconds. A worker silent for
    `WORKER_STALLED_AFTER_SECONDS` is taken for dead. That is 60 seconds, or the
    graceful shutdown plus three heartbeats when that is longer: a stopping
    worker's heartbeat ends before its shutdown does, so a live job is never
    taken for a stalled one. The recovery and a starting worker's pruning
    (`stalled_worker_timeout`) use the same threshold, because a pruned worker's
    running jobs count as stalled at once.
  - From slice 4.10 (ADR-0036) the threshold is per queue: a job on the `llm` queue
    waits three heartbeats past the `llm-worker`'s longer graceful shutdown
    (`LLM_STALLED_AFTER_SECONDS`, 150 s), so a call it lets finish is never run
    twice; every other job keeps `WORKER_STALLED_AFTER_SECONDS` (60 s), so a killed
    worker's jobs still recover in one to two minutes. Workers are pruned, by the
    recovery and at a worker's start, only past the longer of the two.
  - Every minute, `retry_stalled_jobs` (queueing lock, priority 200: above
    scoring, so a backlog of scoring cannot hold it up) asks Procrastinate for
    the running jobs of the dead workers (`get_stalled_jobs`) and retries them,
    then prunes those workers. A killed worker's work is running again within
    one to two minutes.
  - Each job is handled on its own. One that cannot be moved (it finished
    meanwhile, or the database refused) is logged by id and left to the next
    pass, and the rest still are.
  - A stalled run whose successor already waits under its key (a periodic
    task's next tick, or a key queued again) cannot go back to the queue: a key
    has one waiting job. It is finished `failed`, which frees its lock, and the
    waiting job does the work.
  - The recovery takes no lock of its own. A recovery killed mid-run would
    otherwise hold that lock, and nothing would recover it. Two passes at once
    are safe: a job moved by one is skipped by the other.
- **A poison job is given up.**
  - A stalled job that already used its runs (as many as a failing job gets:
    the scoring retry strategy's 3 retries) is finished `failed` instead of
    retried.
  - What it was for is settled the way its last failed run would have been,
    before the job is finished: the record `failed`, or the communication
    `failed` and its batch probed. A crash between the two leaves the job
    stalled, and the next pass settles it again, which changes nothing.
  - The message is "the worker stopped while running it, N times". Without
    this, a record that kills its worker would loop through the batch sweep
    forever.
- **Graceful stop.** `WORKER_SHUTDOWN_TIMEOUT` (default 30 seconds) is the
  worker's `shutdown_graceful_timeout`. SIGTERM lets running jobs finish for
  that long, then the worker leaves them to the stalled-job recovery. Compose
  gives the worker `stop_grace_period: 45s` and every long-running service
  `restart: unless-stopped`.
- **Cut connections are survived, or the worker is restarted.**
  - When the database terminates a worker's connections (a failover, an idle
    timeout, an operator), the jobs using them fail, roll back and are retried
    by their strategy.
  - What the worker does next depends on which connection meets the cut first;
    both happen in the tests:
    - its pool discards the dead connections, opens new ones, and the worker
      goes on;
    - or the worker stops on the database error, its container restarts it
      (`restart: unless-stopped`), and what it was running is recovered as
      stalled.
  - No reconnect logic is added to the worker. The pool reconnects, and the
    container's restart policy (on AWS, the orchestrator's) is the supervisor.
    A database restart against the stack is the 3.4 `db-restart` experiment.
- **Dead letter and retry.**
  - A job that exhausts its retries stays `failed` in `procrastinate_jobs` for
    30 days (`remove_old_jobs`, daily; succeeded jobs go after 7). Its record
    or communication says `failed` with a safe error.
  - `batches_retry` (`POST /batches/{id}/retry`, `communications.ingest`,
    audited `batch.retried`) queues again a batch's `failed` and
    `identity_conflict` records that still hold their text, and scores again
    its `failed` communications.
  - `manage.py retry_failed_scoring` does the same for communications outside
    batches, in chunks of 500, each committed with its `scoring.retried` event.
    A batch's communications are retried with their batch, which keeps its
    counts and `completed_at` right, and the command says how many batches hold
    some.
  - Retries queue their jobs a statement per 500 (`core.queue.defer_missing`).
    A chunk that meets a key already waiting is queued job by job, so the
    waiting job is kept.
  - The batch sweep (ADR-0025) re-queues pending work that no job waits for or
    runs.
- **Concurrency is configuration.** `WORKER_CONCURRENCY` (default 4) is the
  worker's concurrency. Sync jobs run on threads, and every job is keyed, so
  two runs of one record or one communication never overlap while their
  workers beat. A worker that stops beating but keeps running (a host frozen
  past the threshold) can overlap with the run that replaces it. The record's
  claim, the unique constraints and the scored re-check under lock make that
  second run a no-op.

## Consequences
- EC2b holds by `tests/integration/test_worker_kill.py`. A real worker process
  runs an 80-record batch at concurrency 4 and is killed with SIGKILL mid-batch
  with jobs running. The stalled-job task recovers them, another worker
  finishes, and every record has one outcome and every communication exactly
  one assessment and one decision version.
- `tests/integration/test_connection_loss.py` terminates the worker's
  connections mid-batch with `pg_terminate_backend`. Whether the same worker
  goes on or stops and is replaced, the batch completes exactly once.
- `tests/integration/test_recovery.py` covers the rest:
  - a stalled run with a waiting successor gives way to it, and the jobs after
    it in the pass are still recovered;
  - a live worker's jobs are left alone at the real threshold;
  - a poison job is given up with its record.
- Recovery takes up to two minutes after a kill. A faster recovery would need a
  shorter heartbeat timeout, at the cost of false positives on a busy host.
- A poison job costs four worker restarts before it is given up. Each restart
  re-runs the other jobs that worker held, which is safe because they are keyed
  and idempotent.
- The queue tables stay bounded: a week of finished jobs, and a month of
  failed, cancelled and aborted ones.
