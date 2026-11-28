# H4 local baseline (Phase 3, slice 3.4)

Throughput, latency and recovery of the Compose stack on one machine: the local half of
H4, which Phase 5 repeats on AWS with the same experiments (EC3 in
`docs/plan/10-phase-3-plan.md`).

## What ran where

| | |
|---|---|
| Machine | Apple M4, 10 cores, 16 GiB, macOS 27 |
| Docker | Engine 29.7.2; the VM had 10 CPUs and 7.7 GiB |
| Stack | `infra/compose.yaml` behind Caddy on :8088: Postgres 18, one API (uvicorn), one worker (concurrency 4), web |
| Code | commit `92f3985`, clean. The last batch ran on `0ab6840`, after the batch-records counter fix, for the screenshot |
| Telemetry | on (`just up-observability`): traces and the worker's metrics went to the `otel-lgtm` container during every run |
| Model | baseline (TF-IDF and logistic regression) unless the row says zero-shot (ONNX) |
| When | 2026-11-21, 11:42 to 11:51 UTC. The host also ran other projects' containers |

Each run wrote `results/<UTC time>-<experiment>.json`. The file holds the numbers beside
the configuration they ran under, read from the running stack:
- the image ids;
- the commit, and whether the tree had uncommitted changes;
- the worker's concurrency, CPU limit and telemetry setting.

## How to run it

```bash
just up-observability     # or `just up`
just bootstrap-stack
just h4-local             # every experiment below, one after another
```

The harness (`harness.py`) is a black-box client: it talks to the stack over HTTP with
API keys, which it creates in an `h4` organization through `manage.py shell`. It reads
the database only to count and time jobs (psql in the `db` container), and it fails the
run if a batch's exactly-once check does not hold. `dashboard.mjs` times the dashboard
in a real browser (Playwright).

## Results against the budgets (06-engineering-standards.md)

| Budget | Target | Measured | |
|---|---|---|---|
| Read endpoints, p95 at 50 requests/s on the Compose stack | < 200 ms | **47.7 ms** (p50 19.0, p99 99.0; 3,000 of 3,000 answered 200) | met |
| Baseline scoring in the worker, p95 per communication | < 300 ms | **50.3 ms** (p50 25.8) | met |
| Zero-shot ONNX scoring on 4 vCPU, p95 | < 2 s | **922 ms** with the worker capped at 4 CPUs (511 ms uncapped) | met |
| Dashboard first render on the Compose stack | < 1.5 s | **449 ms**, the slowest of 10 warm loads (p50 431) | met |
| Batch of 1,000 records end to end, one worker, baseline | < 10 min | **21.8 s** (46 records/s) | met |

How each was measured:
- **Per communication.** The worker's own time for one scoring job, from
  Procrastinate's `started` to `succeeded` events, without the wait in the queue.
  Measured from a communication's creation to its scoring, queue included, the p95 was
  69 ms.
- **Percentiles.** They are nearest-rank, rounded up, so with ten dashboard loads the
  p95 is the slowest one.
- **Reads.** They came from 13 API keys, so that each stayed under the per-caller read
  throttle (300 a minute) and the stack was measured, not the throttle.
- **The dashboard.** It is "usable" once the KPI cards show numbers. That is one of the
  four requests the page makes, so a chart may still be loading.

## Batches

| Run | Records | End to end | Records/s | Scoring job p95 | Ingest job p95 | Exactly once |
|---|---|---|---|---|---|---|
| `batch` (baseline) | 1,000 | 21.8 s | 45.9 | 50.3 ms | 72.7 ms | held |
| `batch --model zeroshot` | 100 | 10.6 s | 9.4 | 511 ms | 185 ms | held |
| `batch --model zeroshot --worker-cpus 4` | 100 | 22.8 s | 4.4 | 922 ms | 377 ms | held |
| `batch` (baseline, after the counter fix) | 1,000 | 24.2 s | 41.3 | 45.6 ms | 69.7 ms | held |

"Held" means three things, counted in the database:
- every record created its own communication;
- every communication has exactly one assessment;
- every communication has one engine decision version.

## Recovery (EC2b on the stack)

| Run | What happened at 30% of the records | Progress again | Batch complete | Docker restarts | Exactly once |
|---|---|---|---|---|---|
| `recovery` | `docker kill` (SIGKILL) of the worker, then `docker start` | 3.2 s after the restart | 113 s after the restart | 0 | held |
| `db-restart` | `docker restart` of Postgres | 8.2 s after the restart | 20.2 s after the restart | 1 (the worker) | held |

Times count from the moment the interruption's command returned: the container is back,
or the database restarted.

- **A killed worker.**
  - The restarted worker took up the queue within a few seconds.
  - The killed worker's running jobs waited for the stalled-job recovery: its heartbeat
    had to stay silent for 60 s, and the recovery runs once a minute (ADR-0026). That
    is the 113 s to completion, in line with ADR-0026's one to two minutes.
- **A restarted database.**
  - The jobs using the old connections failed (the dashboard's "Failures" panel shows
    them) and were retried.
  - The worker exited on the database error, and Compose's restart policy started it
    again. Docker counted one restart, which is the stop-and-restart path ADR-0026
    describes.
- **An unplanned finding.** A first version of the `recovery` run only killed the
  worker.
  - Docker counts `docker kill` as a stop by hand, so `restart: unless-stopped` left the
    worker down, and the batch waited for 12 minutes.
  - Once the worker was started, the batch completed in 20 s, exactly once.
  - The restart policy covers a worker that crashes or that the kernel kills (out of
    memory), not one an operator kills. The harness now starts the worker again, as a
    supervisor would. On AWS that supervisor is ECS.

## The dashboard

`just up-observability` provisions "IntentGuard jobs" (`infra/grafana/`) in Grafana on
http://localhost:3100.

![IntentGuard jobs over the final runs](grafana-intentguard-jobs.png)

The screenshot covers 11:41 to 11:51 UTC, these runs. It shows:
- queue depth back at 0 after each batch;
- the zero-shot runs' durations;
- the restarted database's failed scoring runs;
- the last batch's records by outcome.

Running the harness also found and fixed three metric bugs:
- An emptied queue went on reporting its last depth for five minutes. The gauges now
  report 0.
- A worker's first failures were invisible to `rate()`. The counters now start at 0.
- The batch-records counter never counted. Its enum value and the seeded string were
  two series with the same labels; it is fixed in `0ab6840`.

## What to keep in mind

- **Load from other work.** The numbers come from a laptop that was also running other
  work. Runs differ:
  - the 1,000-record batch took 21.8 s here, 24.2 s ten minutes later;
  - an earlier round, before the review fixes, took 36.8 s;
  - reads were 19.9 ms p95 in that round.
  The earlier round is not kept: the review found its recovery timing measured the
  wrong interval.
- **One run each.** Each experiment ran once.
- **The read mix.** Reads went to five list and summary endpoints of one organization
  holding 5,700 communications (the `h4` organization keeps every run's batches).
  Larger organizations will be slower.
- **The CPU cap.** The zero-shot budget names 4 vCPU. The cap was `--worker-cpus 4`
  (`docker update --cpus 4` on the worker for the run), with four scorings in parallel.
  That is not a 4-vCPU machine: the database and the API still had the VM's other CPUs.
