# Runbook: background jobs

Scoring, batch ingestion and maintenance run as Procrastinate jobs in
Postgres (ADR-0003, ADR-0025, ADR-0026). This runbook says how to read the
queue, what happens when a worker dies or the database goes away, and how to
retry what failed.

## The jobs

| Task | Queue | Priority | Key (lock and queueing lock) | When |
|---|---|---|---|---|
| `score_communication` | `scoring` | 100 for a single upload, 50 for a batch's communication | `score:<communication id>` | Queued with the communication |
| `ingest_batch_record` | `batches` | 10 | `batch-record:<record id>` | Queued when a batch is finalized |
| `score_communication` of an LLM version | `llm` (the `llm-worker`); `scoring` when a guard decides the text | 100 or 50, as above | `score:<communication id>` | Queued with the communication when its settled version is an LLM scorer and its text needs the model; an opt-out or a bare reply is decided by the guards with no call, so its job is queued on `scoring`; a job queued again (sweep, retries) goes to `llm` by its version alone, and the `llm-worker` decides such a stop with no call (ADR-0036) |
| `shadow_score` of a backfill | the same queues | **1**, the lowest | the same key (`shadow:<communication id>:<model version id>[:<prompt style>]`) | Queued, one per communication, by `backfills_create` in `jobs` mode (slice 4.11, ADR-0036); carries `backfill_id`; a job of a backfill that is no longer running makes no call; cancelling deletes the ones waiting |
| `submit_provider_batch` | `llm` | 1 | `submit_provider_batch:<backfill id>` | Queued by `backfills_create` in `provider_batch` mode, and again by the poller when its lease lapsed and no upload had begun; an upload that began and left no batch id is never repeated (`provider_batch_submit_unknown`) |
| `cancel_provider_batch` | `llm` | **200** | `cancel_provider_batch:<backfill id>` | Queued by `backfills_cancel` for a submitted batch; at the maintenance priority, so it waits behind none of the backfill's own jobs |
| `poll_provider_batches` | `llm` | 20 | `poll_provider_batches` | Every five minutes: where each unsettled provider batch stands; its results stored when it ended. On the `llm` queue because it opens a credential and calls a provider |
| `shadow_score` | `shadow` (the `shadow-worker`, one at a time); `llm` for an LLM version | 5 | `shadow:<communication id>:<model version id>[:<prompt style>]` (no suffix for the default style) | Queued with a scored call's decision, one per model a shadow rule samples it into (ADR-0032); an LLM shadow of a call a guard decided makes no call either |
| `sweep_batches` | `default` | 20 | `sweep_batches` | Every minute |
| `retry_stalled_jobs` | `default` | 200 | queueing lock `retry_stalled_jobs` only | Every minute |
| `close_windows` | `default` | 200 | `close_windows` | Every five minutes (ADR-0035; below) |
| `purge_expired_text` | `default` | 20 | `purge_expired_text` | 03:30 UTC (`docs/runbooks/retention.md`) |
| `remove_old_jobs` | `default` | 20 | `remove_old_jobs` | 04:15 UTC |

- Workers fetch the highest priority first, across queues. The stalled-job
  recovery goes before everything, so a backlog cannot hold it up. A single
  upload is scored ahead of the rest; a batch's scoring keeps pace with its own
  ingestion; maintenance is never starved by a batch's ingestion, though a
  backlog of scoring delays it.
- Every job's arguments are ids, never text.
- A key is both the job's lock (two runs never overlap) and its queueing lock
  (one waits at a time).
- Jobs are deferred in the transaction of the change they follow
  (`core/queue.py`), so a job never exists without its row, nor a row without
  its job.

## The cutoff sweep (`close_windows`)

A windowed campaign whose policy needs more than one channel (`min_channels`) leaves a
window with no version waiting: a `decisions_pendingwindow` row, with `cutoff_at`, the
policy's `cutoff_hours` after the window's first communication was received. Every five
minutes `close_windows` decides each window whose cutoff has come, with what it has (a
window with no assessment at all becomes a review with no inputs, `no_valid_input`). It
reads the due rows in batches of 500, decides each in its own transaction (the policy's
model, then the customer; never a communication), skips a window decided meanwhile, and
leaves one that fails to the next run, logged as `window_not_closed` with its id and the
error's type. Its `now` is the tick's time, so a run that started late decides what was
due at its tick and the next tick the rest. It writes no audit event.

Before the due windows, its **backstop** adopts what nothing would decide: a windowed
campaign's communication received in the last 744 hours (the longest cutoff and a day)
that is `failed` or `skipped`, whose window has neither a pending row nor a version (its
failure could not make the window wait: `window_wait_failed` in the logs). It gives the
window its wait, counted from receipt, and the due pass decides it at its cutoff. Logged
as `window_not_adopted` when one fails.

First of all, its **guard pass** runs the opt-out guard again for a communication of the
last 744 hours, in any campaign, whose scoring failed and whose guard could not run
either: its `error` starts with the fixed code `unguarded: ` (`failed_unguarded` in the
logs). An opt-out is then decided as a stop; a text with none clears the code, never to
be tried again; one that fails again stays, and is tried at the next run
(`guard_not_retried` with its id). Each retry that ran is logged as `guard_retried`.

Both the guard pass and the backstop look back 744 hours only. An older hole (one from
before slice 4.8's fix rounds included) is not adopted: heal it with a recompute of the
pair's decision (`POST /decisions/{id}/recompute`), or it heals with the pair's next
communication; an old `unguarded` opt-out is scored again with `manage.py
retry_failed_scoring` once the cause is fixed.

Its counter, `intentguard.windows.closed` (unit `{item}`; Grafana, the worker's
dashboard), counts by `outcome`: windows for `decided`, `no_input` (decided with no
assessment: a review) and `skipped` (decided or merged meanwhile); communications for
`adopted` (the backstop gave its window a wait) and `guard_retried` (its guard ran
again); `failed` either. `failed` that keeps rising is a window or a communication the
sweep cannot settle: find it in the logs by `pending_window_id` or `communication_id`.
`adopted` above 0 means failures whose window step failed: look for
`window_wait_failed`.

```sql
-- what waits, soonest cutoff first, and what is overdue (more than one tick late)
SELECT window_id, cutoff_at, now() - cutoff_at AS overdue FROM decisions_pendingwindow
 ORDER BY cutoff_at LIMIT 50;
SELECT count(*) FROM decisions_pendingwindow WHERE cutoff_at < now() - interval '10 minutes';
```

A communication whose scoring fails for good still meets the opt-out guard: an opt-out
is recorded and decided (`scoring_settled_by_guard` in the logs), never left `failed`; a
purged text, or a guard step that raised (then `unguarded`, retried as above), is logged
as `failed_unguarded`.

## Reading the queue

In the admin (`/internal/admin/`, staff only), Procrastinate's pages list
jobs and their events. Workers and their heartbeats are in SQL only.

The same in SQL (`docker compose --env-file .env -f infra/compose.yaml exec
db psql -U intentguard`):

```sql
-- queue depth by task and status
SELECT task_name, status, count(*) FROM procrastinate_jobs
 GROUP BY 1, 2 ORDER BY 1, 2;

-- the oldest waiting job per queue
SELECT queue_name, min(scheduled_at) FROM procrastinate_jobs
 WHERE status = 'todo' GROUP BY 1;

-- workers and their heartbeats
SELECT id, last_heartbeat, now() - last_heartbeat AS silent FROM procrastinate_workers;

-- the dead letter by queue: shadow jobs apart, so a broken candidate's failures never
-- bury real ones (kept 30 days)
SELECT queue_name, task_name, count(*) FROM procrastinate_jobs
 WHERE status = 'failed' GROUP BY 1, 2 ORDER BY (queue_name = 'shadow'), 1, 2;

-- the dead letter of the decision path: jobs that used up their runs
SELECT id, task_name, args, attempts, scheduled_at FROM procrastinate_jobs
 WHERE status = 'failed' AND queue_name <> 'shadow' ORDER BY id DESC LIMIT 50;

-- the shadow jobs that failed, by the model they shadow (a broken candidate shows here)
SELECT args->>'model_version_id' AS model_version_id, count(*) FROM procrastinate_jobs
 WHERE status = 'failed' AND queue_name = 'shadow' GROUP BY 1 ORDER BY 2 DESC;

-- running jobs whose worker has been gone for more than five minutes: the recovery
-- should have moved them; look at the worker logs for stalled_job_not_recovered
SELECT j.id, j.task_name, j.attempts, w.last_heartbeat FROM procrastinate_jobs j
  LEFT JOIN procrastinate_workers w ON w.id = j.worker_id
 WHERE j.status = 'doing'
   AND (w.id IS NULL OR w.last_heartbeat < now() - interval '5 minutes');
```

If that last query keeps returning a job, finish it by hand so its lock goes
(the batch sweep queues its record or communication again):

```sql
SELECT procrastinate_finish_job_v1(<id>, 'failed', false);
```

A batch's own state is on its page (`/batches/<id>`) and in `GET
/api/v1/batches/<id>`: records by outcome and its communications by scoring
status.

## When a worker dies

- **Killed (SIGKILL, out of memory, a lost host).** Its running jobs stay
  `doing` and keep their locks. Every worker beats every 10 seconds. Every
  minute `retry_stalled_jobs` runs again the jobs of workers silent for 60
  seconds (`WORKER_STALLED_AFTER_SECONDS`: longer when
  `WORKER_SHUTDOWN_TIMEOUT` is raised past 30), so recovery takes one to two
  minutes. A job on the `llm` queue waits 150 s instead
  (`LLM_STALLED_AFTER_SECONDS`: the `llm-worker`'s 120 s graceful shutdown plus
  three heartbeats, ADR-0036), so a call the stopping worker lets finish is never
  made twice. A worker's row is dropped (by the recovery, and by a starting
  worker) only once it has been silent past the longer threshold, since a dropped
  worker's jobs count as stalled at once.
  - A stalled periodic job whose next tick already waits is finished `failed`
    (`stalled_job_superseded`): the waiting one does its work.
  - A job the recovery cannot move is logged as `stalled_job_not_recovered`
    with its id, and tried again at the next pass.
  - Nothing is lost or done twice. A record's `created` outcome commits with
    its communication. A scoring run commits its assessment, its decision
    version and the communication's `scored` status together. A re-run finds
    either all of it or none.
  - `tests/integration/test_worker_kill.py` kills a real worker mid-batch and
    checks this.
- **A job that keeps killing its worker** (a poison record) is given up after
  four runs, as a failing job is. It ends `failed`, and its record or
  communication is settled `failed` with "the worker stopped while running it,
  N times", so the batch sweep does not queue it again.
- **A shadow job** (ADR-0032) is nothing anyone waits for: a batch completes
  without it, the sweep never queues one, and a failed or given-up one settles
  nothing (its call stays as its scoring left it). It is logged as
  `shadow_failed` by the communication's and the version's ids and the error's
  type, and counted in `intentguard.shadow.outcomes`. A failed shadow job left in
  the queue needs no action.
- **Shadow jobs run apart.** The stack's `shadow-worker` runs the `shadow` queue
  alone, one job at a time; `worker` runs every other queue. A candidate that hangs
  or crashes its process takes the shadow worker down (Compose restarts it, and the
  stalled-job recovery runs the job again, then gives it up), never the decision
  path. On a laptop run `just dev-shadow-worker` beside `just dev-worker`; with no
  shadow worker running, shadow jobs simply wait.
- **A hung shadow job** holds the shadow worker's only slot: Procrastinate has no
  per-job timeout and the worker keeps beating, so the stalled-job recovery never
  takes the job for dead, and the `shadow` queue grows behind it (a `doing` shadow
  job that never ends, `intentguard.jobs` for `shadow` rising). Decisions are
  unaffected. Restart the shadow worker (`docker compose --env-file .env -f
  infra/compose.yaml restart shadow-worker`): the job is then recovered as stalled,
  run again and given up after its runs. Then stop the rule, or disable the model, so
  its jobs stop coming.
- **One process on every queue** (a laptop's `scoring_worker --queues
  scoring,batches,default,builtin,shadow`) keeps shadow bundles in a pool of their
  own, but a built-in's first load (the zero-shot model, when it is not warmed) takes
  the one built-in load lock that decisions use too. Run the two workers apart, as the
  stack does, when that matters.
- **A broken candidate** (its shadow jobs failing call after call, the query above
  by model) is stopped by stopping its rule: the campaign's "Shadow models" card,
  `DELETE /api/v1/campaigns/<campaign id>/shadow-rules/<rule id>`, or, for every
  campaign at once, `manage.py model_status disable --name <slug> --version <text>
  --reason "<why>"` (a disabled model's rules queue nothing and its waiting jobs
  score nothing). Its failed jobs age out with the rest.
- **Stopped (SIGTERM, `docker compose stop`, a deploy).** Running jobs get
  `WORKER_SHUTDOWN_TIMEOUT` seconds (default 30) to finish. Compose waits 45
  seconds before it kills the worker, and whatever was still running is
  recovered as stalled.
- **The database goes away (a restart, a failover, connections cut).** The
  jobs that were using the lost connections fail, roll back and are retried by
  their strategy. Then either the pool opens new connections and the worker
  goes on, or the worker stops on the database error ("Database error.") and
  Compose restarts it (`restart: unless-stopped`); what it was running is then
  recovered as stalled. `tests/integration/test_connection_loss.py` cuts the
  worker's connections mid-batch and checks that the batch completes exactly
  once either way.

## Retrying

- **A batch's failures.** On the batch page, "Retry failed records", or `POST
  /api/v1/batches/<id>/retry` (`communications.ingest`). Records that ended
  `failed` or `identity_conflict` and still hold their text are queued again;
  for conflicts, resolve them in the review queue first. The batch's `failed`
  communications are scored again. One `batch.retried` audit event records the
  counts.
- **Failed scoring outside batches.** `manage.py retry_failed_scoring [--org
  SLUG] [--since HOURS] [--dry-run]` scores again the communications whose
  scoring failed, after the cause (a model that would not load, a database
  outage) is fixed. It works in chunks of 500, each committed with a
  `scoring.retried` event. It leaves a batch's communications to the batch's
  retry and says how many batches hold some.
- **A job removed by hand, or a final failure that could not be written.** The
  minute `sweep_batches` queues again any pending record or batch communication
  that no job waits for or runs, and logs `batch_work_requeued`.

## Scaling

- `WORKER_CONCURRENCY` (default 4) is how many jobs one worker runs at once,
  and `WORKER_SHUTDOWN_TIMEOUT` (default 30) how long a stopping worker lets
  them finish. The heartbeat (10 seconds) and the stall threshold are
  settings, not variables.
  Sync jobs run on threads, so CPU-bound scoring scales with cores up to
  about the core count.
- Add workers (more `worker` replicas) for more throughput; every worker
  takes every queue. Each worker holds up to `DATABASE_POOL_MAX` connections.
- The zero-shot model needs about 1.5 GB of memory per worker
  (`WORKER_WARM_SCORERS=baseline` skips it).

## Cleanup

`remove_old_jobs` deletes finished jobs a week after they end, and failed,
cancelled or aborted ones after 30 days. The tables are Procrastinate's, outside the
application's history: records, communications, assessments and decisions are
never deleted with their jobs.
