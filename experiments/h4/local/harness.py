"""H4 local baseline: throughput, latency and recovery of the Compose stack (Phase 3, EC3).

A black-box client of the running stack (`just up`, then `just bootstrap-stack`):
nothing here imports the application. Each run writes `results/<UTC time>-<name>.json`
with the configuration it ran under (machine, Docker's VM, image ids, commit, worker
concurrency, model) beside the numbers, so the AWS runs of Phase 5 compare like with
like.

    uv run python experiments/h4/local/harness.py batch --records 1000
    uv run python experiments/h4/local/harness.py batch --records 100 --model zeroshot
    uv run python experiments/h4/local/harness.py reads --rate 50 --seconds 60
    uv run python experiments/h4/local/harness.py recovery --records 1000
    uv run python experiments/h4/local/harness.py db-restart --records 1000
    uv run python experiments/h4/local/harness.py dashboard --runs 10

`setup` (run by every experiment) creates, inside the stack, an `h4` organization with
a product and API keys, through `manage.py shell`; keys are kept in memory only.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import random
import statistics
import subprocess
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
RESULTS = HERE / "results"
COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    str(REPO / ".env"),
    "-f",
    str(REPO / "infra/compose.yaml"),
]
TERMINAL = {"completed", "cancelled", "expired", "failed"}

SETUP = """
import json
from django.utils import timezone
from intentguard.accounts.models import User
from intentguard.catalog.models import Product
from intentguard.catalog.services import create_product
from intentguard.orgs.models import ApiKey, Membership, Organization
from intentguard.orgs.services import create_organization, issue_api_key
owner = User.objects.get(email="e2e@intentguard.local")
org = Organization.objects.filter(slug="h4").first() or create_organization(
    name="H4 baseline", slug="h4", owner=owner)
membership = Membership.objects.get(org=org, user=owner)
product = Product.objects.filter(org=org, code="h4-card").first() or create_product(
    actor=membership, code="h4-card", name="H4 Card")
ApiKey.objects.filter(org=org, name__startswith="h4-harness", revoked_at__isnull=True).update(
    revoked_at=timezone.now())
keys = [issue_api_key(org=org, name=f"h4-harness-{n}", scopes=["org.view",
    "communications.ingest"], created_by=None).secret for n in range(KEYS)]
print(json.dumps({"keys": keys, "product_code": product.code}))
"""

INTERESTED = (
    "Agent: Hello, calling about the card offer. Customer: Yes, I'm very interested, sign me up."
)
NOT_INTERESTED = (
    "Agent: Hello, calling about the card offer. Customer: No thanks, I'm not interested."
)


# ---- the stack -----------------------------------------------------------------------


def _run(command: list[str], *, check: bool = True, stdin: str | None = None) -> str:
    done = subprocess.run(  # noqa: S603 - fixed commands, no shell
        command, input=stdin, capture_output=True, text=True, check=False
    )
    if check and done.returncode != 0:
        raise SystemExit(f"{' '.join(command[:4])} failed: {done.stderr.strip()[-400:]}")
    return done.stdout.strip()


def container(service: str) -> str:
    """The running container of a Compose service, by id: names differ between setups."""
    found = _run([*COMPOSE, "ps", "-q", service])
    if not found:
        raise SystemExit(f"no running {service} container: start the stack first")
    return found.splitlines()[0]


def restarts(service: str) -> int:
    """How many times Docker restarted the service's container (its restart policy)."""
    return int(_run(["docker", "inspect", container(service), "--format", "{{.RestartCount}}"]))


def worker_setting(name: str) -> str:
    """A variable as the worker container has it (the harness's own environment may
    differ)."""
    out = _run(["docker", "exec", container("worker"), "printenv", name], check=False)
    return out or "(unset)"


def setup(keys: int) -> tuple[list[str], str]:
    script = SETUP.replace("KEYS", str(keys))
    out = _run([*COMPOSE, "exec", "-T", "api", "python", "manage.py", "shell", "-c", script])
    data = json.loads(out.splitlines()[-1])
    return list(data["keys"]), str(data["product_code"])


def psql(sql: str, **variables: str) -> str:
    """A query through psql in the database container. The SQL goes in on stdin, where
    psql interpolates variables (it does not in `-c`); values travel as `-v` variables."""
    assignments = [part for name, value in variables.items() for part in ("-v", f"{name}={value}")]
    command = [*COMPOSE, "exec", "-T", "db", "psql", "-U", "intentguard", "-d", "intentguard"]
    return _run([*command, "-tA", *assignments, "-f", "-"], stdin=sql)


def configuration(model: str, worker_cpus: float | None) -> dict[str, Any]:
    """What a number is worth only with: the machine, Docker's VM, the images, the code
    (and whether it had uncommitted changes)."""

    def sysctl(name: str) -> str:
        return _run(["sysctl", "-n", name], check=False)

    def memory() -> int:
        found = sysctl("hw.memsize")  # macOS; Linux below
        if found:
            return int(found)
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))

    dirty = bool(
        _run(["git", "-C", str(REPO), "status", "--porcelain", "--untracked-files=no"], check=False)
    )

    images = {
        name: _run(
            ["docker", "image", "inspect", f"intentguard-{name}:latest", "--format", "{{.Id}}"],
            check=False,
        )
        for name in ("api", "worker", "web")
    }
    return {
        "machine": {
            "platform": platform.platform(),
            "cpu": sysctl("machdep.cpu.brand_string") or platform.processor(),
            "cores": os.cpu_count(),
            "memory_bytes": memory(),
        },
        "docker": {
            "server": _run(["docker", "version", "--format", "{{.Server.Version}}"], check=False),
            "vm_cpus": _run(["docker", "info", "--format", "{{.NCPU}}"], check=False),
            "vm_memory_bytes": _run(["docker", "info", "--format", "{{.MemTotal}}"], check=False),
        },
        "images": images,
        "commit": _run(["git", "-C", str(REPO), "rev-parse", "HEAD"], check=False),
        "uncommitted_changes": dirty,
        "worker_concurrency": worker_setting("WORKER_CONCURRENCY"),
        "worker_cpu_limit": worker_cpus or "none (the Docker VM's CPUs)",
        "telemetry": worker_setting("OTEL_ENABLED"),
        "worker_replicas": 1,
        "model": model,
        "database": "postgres:18 in Compose",
    }


def write(name: str, config: dict[str, Any], results: dict[str, Any]) -> Path:
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS / f"{stamp}-{name}.json"
    path.write_text(
        json.dumps({"experiment": name, "configuration": config, "results": results}, indent=2)
        + "\n"
    )
    return path


# ---- numbers -------------------------------------------------------------------------


def percentiles(values: list[float]) -> dict[str, float]:
    """Nearest-rank percentiles, rounded up: with 10 values, p90 and above are the
    slowest one."""
    if not values:
        return {}
    ordered = sorted(values)

    def at(q: float) -> float:
        return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 2)

    return {
        "count": len(ordered),
        "p50": at(0.50),
        "p90": at(0.90),
        "p95": at(0.95),
        "p99": at(0.99),
        "max": round(ordered[-1], 2),
        "mean": round(statistics.fmean(ordered), 2),
    }


def _parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


# ---- batches -------------------------------------------------------------------------


def records(count: int, product_code: str) -> bytes:
    run = uuid.uuid4().hex[:8]
    base = random.randint(10_000, 89_999)  # noqa: S311 - test data, not a secret
    lines = []
    for n in range(count):
        text = (INTERESTED if n % 2 else NOT_INTERESTED) + f" Reference {run}-{n}."
        lines.append(
            json.dumps(
                {
                    "text": text,
                    "product_code": product_code,
                    "phone": f"+91 9{base % 10}{(base // 10) % 1000:03d} {n:05d}",
                    "interaction_ref": f"h4-{run}-{n}",
                }
            )
        )
    return ("\n".join(lines) + "\n").encode()


@dataclass
class BatchRun:
    batch_id: str
    record_count: int
    uploaded_at: float
    upload_seconds: float
    samples: list[dict[str, Any]] = field(default_factory=list)


def upload(client: httpx.Client, product_code: str, count: int, model: str) -> BatchRun:
    data = records(count, product_code)
    started = time.monotonic()
    response = client.post(
        "/api/v1/batches/upload",
        files={"file": ("h4.jsonl", data, "application/jsonl")},
        data={"name": f"H4 {count} records ({model})", "model": model},
    )
    response.raise_for_status()
    batch = response.json()["data"]
    return BatchRun(batch["id"], count, started, round(time.monotonic() - started, 3))


def follow(
    client: httpx.Client,
    run: BatchRun,
    *,
    timeout: float,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Read the batch every half second until it is terminal; keep a sample per read."""
    deadline = time.monotonic() + timeout
    while True:
        if time.monotonic() > deadline:
            raise SystemExit(f"batch {run.batch_id} not done after {timeout} s")
        try:
            response = client.get(f"/api/v1/batches/{run.batch_id}")
        except httpx.HTTPError:
            time.sleep(1)  # the API restarting, with the database or alone
            continue
        if response.status_code != 200:
            time.sleep(1)
            continue
        batch = response.json()["data"]
        progress = batch["progress"]
        run.samples.append(
            {
                "t": round(time.monotonic() - run.uploaded_at, 2),
                "settled": progress["settled"],
                "scored": progress["scoring"]["scored"],
            }
        )
        if on_progress is not None:
            on_progress(batch)
        if batch["status"] in TERMINAL:
            return batch
        time.sleep(0.5)


def scoring_latencies(client: httpx.Client, batch_id: str) -> list[float]:
    """Per communication: seconds from its creation (record ingested) to its scoring."""
    latencies: list[float] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"batch_id": batch_id, "limit": 200}
        if cursor:
            params["cursor"] = cursor
        page = client.get("/api/v1/communications", params=params).json()["data"]
        for item in page["items"]:
            created, scored = _parse_time(item["created_at"]), _parse_time(item["scored_at"])
            if created and scored:
                latencies.append((scored - created).total_seconds() * 1000)
        cursor = page["next_cursor"]
        if not cursor:
            return latencies


# Counted in the database; `:'batch'` is psql's quoted variable, set with -v.
CHECKS = {
    "communications": "select count(*) from communications_communication where batch_id = :'batch'",
    "created_records": "select count(*) from communications_batchrecord "
    "where batch_id = :'batch' and outcome = 'created'",
    "communications_with_other_than_one_assessment": "select count(*) from ("
    "select c.id from communications_communication c "
    "left join communications_assessment a on a.communication_id = c.id "
    "where c.batch_id = :'batch' group by c.id having count(a.id) <> 1) x",
    "engine_decisions": "select count(*) from decisions_decisioninput i "
    "join communications_assessment a on a.id = i.assessment_id "
    "join communications_communication c on c.id = a.communication_id "
    "where c.batch_id = :'batch'",
}


# How long each job of the batch ran, from its last start to its success, in ms: the
# worker's own time, queue waits excluded. `:'batch'` as above.
JOB_DURATIONS = {
    "score_communication": "select extract(epoch from max(s.at) - max(st.at)) * 1000 "
    "from procrastinate_jobs j "
    "join communications_communication c on c.id::text = j.args->>'communication_id' "
    "join procrastinate_events st on st.job_id = j.id and st.type = 'started' "
    "join procrastinate_events s on s.job_id = j.id and s.type = 'succeeded' "
    "where j.task_name = 'score_communication' and c.batch_id = :'batch' group by j.id",
    "ingest_batch_record": "select extract(epoch from max(s.at) - max(st.at)) * 1000 "
    "from procrastinate_jobs j "
    "join communications_batchrecord r on r.id::text = j.args->>'record_id' "
    "join procrastinate_events st on st.job_id = j.id and st.type = 'started' "
    "join procrastinate_events s on s.job_id = j.id and s.type = 'succeeded' "
    "where j.task_name = 'ingest_batch_record' and r.batch_id = :'batch' group by j.id",
}


def job_durations(batch_id: str) -> dict[str, dict[str, float]]:
    batch = str(uuid.UUID(batch_id))
    found: dict[str, dict[str, float]] = {}
    for task, sql in JOB_DURATIONS.items():
        rows = [line for line in psql(sql, batch=batch).splitlines() if line.strip()]
        found[task] = percentiles([float(row) for row in rows])
    return found


def exactly_once(batch_id: str, records: int) -> dict[str, Any]:
    """One creator per communication, one assessment and one engine decision version
    per communication, whatever interrupted the batch; `held` says whether all of it
    held, and a run where it did not exits non-zero."""
    batch = str(uuid.UUID(batch_id))
    counts: dict[str, Any] = {
        name: int(psql(sql, batch=batch) or 0) for name, sql in CHECKS.items()
    }
    counts["held"] = (
        counts["communications"] == counts["created_records"] == records
        and counts["communications_with_other_than_one_assessment"] == 0
        and counts["engine_decisions"] == counts["communications"]
    )
    return counts


def batch_summary(client: httpx.Client, run: BatchRun, final: dict[str, Any]) -> dict[str, Any]:
    created = _parse_time(final["created_at"])
    completed = _parse_time(final["completed_at"])
    end_to_end = (completed - created).total_seconds() if created and completed else None
    first_full_settle = next(
        (s["t"] for s in run.samples if s["settled"] >= run.record_count), None
    )
    return {
        "batch_id": run.batch_id,
        "records": run.record_count,
        "status": final["status"],
        "upload_seconds": run.upload_seconds,
        "end_to_end_seconds": round(end_to_end, 2) if end_to_end else None,
        "records_per_second": round(run.record_count / end_to_end, 1) if end_to_end else None,
        "all_records_settled_at_seconds": first_full_settle,
        "outcomes": final["progress"]["records"],
        "scoring": final["progress"]["scoring"],
        "scoring_latency_ms": percentiles(scoring_latencies(client, run.batch_id)),
        "job_duration_ms": job_durations(run.batch_id),
        "exactly_once": exactly_once(run.batch_id, run.record_count),
        "samples": run.samples,
    }


# ---- experiments ---------------------------------------------------------------------


def experiment_batch(args: argparse.Namespace) -> dict[str, Any]:
    keys, product = setup(1)
    with httpx.Client(
        base_url=args.base_url, headers={"Authorization": f"Bearer {keys[0]}"}, timeout=120
    ) as client:
        run = upload(client, product, args.records, args.model)
        final = follow(client, run, timeout=args.timeout)
        return batch_summary(client, run, final)


def _interrupt(args: argparse.Namespace, act: Callable[[], None], label: str) -> dict[str, Any]:
    """A batch with an interruption once 30% of its records are settled: the time it took
    to make progress again, and the batch's end-to-end numbers and exactly-once check."""
    keys, product = setup(1)
    marks: dict[str, float] = {}
    restarts_before = restarts("worker")
    with httpx.Client(
        base_url=args.base_url, headers={"Authorization": f"Bearer {keys[0]}"}, timeout=120
    ) as client:
        run = upload(client, product, args.records, args.model)

        def watch(batch: dict[str, Any]) -> None:
            done = batch["progress"]["settled"] + batch["progress"]["scoring"]["scored"]
            now = time.monotonic()
            if "acted" not in marks and batch["progress"]["settled"] >= args.records * 0.3:
                act()  # blocks until the interruption is over (the container is back)
                marks["acted"] = time.monotonic()
            elif "acted" in marks and "at" not in marks:
                marks["at"] = done  # the first read after it: what the old process left
            elif "at" in marks and "resumed" not in marks and done > marks["at"]:
                marks["resumed"] = now

        final = follow(client, run, timeout=args.timeout, on_progress=watch)
        finished = time.monotonic()
        summary = batch_summary(client, run, final)
    summary["interruption"] = {
        "what": label,
        "at_settled_fraction": 0.3,
        "seconds_from_interruption_to_progress": round(marks["resumed"] - marks["acted"], 2)
        if "resumed" in marks
        else None,
        "seconds_from_interruption_to_completion": round(finished - marks["acted"], 2)
        if "acted" in marks
        else None,
        "worker_restarts_by_docker": restarts("worker") - restarts_before,
    }
    return summary


def experiment_recovery(args: argparse.Namespace) -> dict[str, Any]:
    """SIGKILL the worker, then start it again at once, as a supervisor would: Docker's
    restart policy restarts a worker that crashes or is killed by the kernel (out of
    memory), but counts `docker kill` as a stop by hand and leaves it down."""

    def kill_and_restart() -> None:
        worker = container("worker")
        _run(["docker", "kill", worker])
        _run(["docker", "start", worker])

    return _interrupt(
        args,
        kill_and_restart,
        "docker kill (SIGKILL) of the worker, then docker start, as a supervisor would",
    )


def experiment_db_restart(args: argparse.Namespace) -> dict[str, Any]:
    return _interrupt(
        args, lambda: _run(["docker", "restart", container("db")]), "docker restart of Postgres"
    )


async def _reads(args: argparse.Namespace, keys: list[str]) -> dict[str, Any]:
    paths = [
        "/api/v1/batches",
        "/api/v1/communications?limit=50",
        "/api/v1/dashboard/summary",
        "/api/v1/customer-status?limit=50",
        "/api/v1/decisions?limit=50",
    ]
    total = int(args.rate * args.seconds)
    latencies: dict[str, list[float]] = {path: [] for path in paths}
    statuses: dict[int, int] = {}
    errors = 0
    limits = httpx.Limits(max_connections=400, max_keepalive_connections=100)
    clients = [
        httpx.AsyncClient(
            base_url=args.base_url,
            headers={"Authorization": f"Bearer {key}"},
            timeout=30,
            limits=limits,
        )
        for key in keys
    ]

    async def one(n: int, scheduled: float) -> None:
        nonlocal errors
        path = paths[n % len(paths)]
        client = clients[n % len(clients)]
        try:
            response = await client.get(path)
            statuses[response.status_code] = statuses.get(response.status_code, 0) + 1
            if response.status_code == 200:
                # From the scheduled start: a slow server delays nothing that follows.
                latencies[path].append((loop.time() - scheduled) * 1000)
        except httpx.HTTPError:
            errors += 1

    loop = asyncio.get_running_loop()
    start = loop.time() + 0.5
    pending = []
    for n in range(total):
        scheduled = start + n / args.rate
        await asyncio.sleep(max(0.0, scheduled - loop.time()))
        pending.append(asyncio.create_task(one(n, scheduled)))
    await asyncio.gather(*pending)
    for client in clients:
        await client.aclose()
    every = [value for values in latencies.values() for value in values]
    return {
        "rate_per_second": args.rate,
        "seconds": args.seconds,
        "requests": total,
        "callers": len(keys),
        "statuses": statuses,
        "transport_errors": errors,
        "latency_ms": percentiles(every),
        "latency_ms_by_endpoint": {path: percentiles(values) for path, values in latencies.items()},
    }


def experiment_reads(args: argparse.Namespace) -> dict[str, Any]:
    # Many callers, as integrators and members would be: each stays under the per-caller
    # read throttle (300 a minute), so the stack, not the throttle, is measured.
    keys, _ = setup(max(1, int(args.rate * 60 / 250) + 1))
    return asyncio.run(_reads(args, keys))


def experiment_dashboard(args: argparse.Namespace) -> dict[str, Any]:
    """The dashboard's first render, timed in a browser by `dashboard.mjs`."""
    out = _run(
        ["node", str(HERE / "dashboard.mjs"), "--base-url", args.base_url, "--runs", str(args.runs)]
    )
    measured = json.loads(out.splitlines()[-1])
    usable = [float(run["usable_ms"]) for run in measured["timings"]]
    return {
        "runs": measured["runs"],
        "usable_ms": percentiles(usable),
        "timings": measured["timings"],
    }


EXPERIMENTS = {
    "batch": experiment_batch,
    "dashboard": experiment_dashboard,
    "reads": experiment_reads,
    "recovery": experiment_recovery,
    "db-restart": experiment_db_restart,
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("experiment", choices=sorted(EXPERIMENTS))
    parser.add_argument(
        "--base-url", default=f"http://localhost:{os.environ.get('CADDY_PORT', '8080')}"
    )
    parser.add_argument("--records", type=int, default=1000)
    parser.add_argument("--rate", type=float, default=50.0)
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--model", default="baseline", help="the batch's scorer")
    parser.add_argument("--runs", type=int, default=10, help="dashboard loads to time")
    parser.add_argument(
        "--worker-cpus", type=float, default=None, help="cap the worker's CPUs for the run"
    )
    args = parser.parse_args()
    config = configuration(args.model, args.worker_cpus)
    worker = container("worker")
    if args.worker_cpus:
        _run(["docker", "update", "--cpus", str(args.worker_cpus), worker])
    try:
        results = EXPERIMENTS[args.experiment](args)
    finally:
        if args.worker_cpus:
            _run(["docker", "update", "--cpus", "0", container("worker")])
    path = write(args.experiment, config, results)
    hidden = ("samples", "latency_ms_by_endpoint", "timings")
    shown = {k: v for k, v in results.items() if k not in hidden}
    print(json.dumps(shown, indent=2))  # noqa: T201 - a command-line report
    print(f"written: {path.relative_to(REPO)}")  # noqa: T201
    if not results.get("exactly_once", {}).get("held", True):
        raise SystemExit("exactly-once did not hold: see the results file")


if __name__ == "__main__":
    main()
