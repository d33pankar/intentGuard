"""Run the Procrastinate worker with the scorers warm (ADR-0006).

The default scorer loads before the worker starts; heavier scorers warm in the
background so the first jobs are not held up by a model download.

`--queues` names what the worker runs: by default every queue but `shadow` and `llm`, the
decision path's; the stack runs shadow jobs in a worker of its own (`--queues shadow
--concurrency 1`, ADR-0032) and remote (LLM) versions' jobs in another (`--queues llm`,
ADR-0036), and one process may run every queue by naming them all.
"""

from __future__ import annotations

import threading
from typing import Any

from django.core.management import call_command
from django.core.management.base import CommandError, CommandParser
from procrastinate.contrib.django import app

from intentguard.config.env import env
from intentguard.config.telemetry import setup_telemetry
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.db_role import require_runtime_role
from intentguard.scoring import registry
from intentguard.worker.metrics import worker_metrics
from intentguard.worker.tasks import DEFAULT_QUEUE, LLM_QUEUES, MAIN_QUEUES, SHADOW_QUEUES

KNOWN_QUEUES = (*MAIN_QUEUES, *SHADOW_QUEUES, *LLM_QUEUES)


def prepare_worker(queues: tuple[str, ...] = MAIN_QUEUES) -> None:
    """Traces and the worker's metrics, when OTEL_ENABLED (slice 3.4): the middleware that
    times every job, added once, and the queue's gauges, read by the worker that runs the
    periodic tasks' queue only (one reading of the whole queue per stack)."""
    setup_telemetry()
    if DEFAULT_QUEUE in queues:
        worker_metrics.watch_queue()
    worker_metrics.seed(app.tasks)
    middleware = app.worker_defaults.setdefault("worker_middleware", [])
    if worker_metrics.job_middleware not in middleware:
        middleware.append(worker_metrics.job_middleware)


def worker_queues(given: str) -> tuple[str, ...]:
    """The queues named, each a known one: a misspelt queue would run nothing, silently."""
    queues = tuple(dict.fromkeys(name.strip() for name in given.split(",") if name.strip()))
    unknown = [name for name in queues if name not in KNOWN_QUEUES]
    if not queues or unknown:
        msg = f"--queues names unknown queues {unknown}; known: {', '.join(KNOWN_QUEUES)}"
        raise CommandError(msg)
    return queues


class Command(ScopedCommand):
    help = "Warm the scoring models, then run the Procrastinate worker on every queue"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--concurrency", type=int, default=None)
        parser.add_argument(
            "--queues",
            default=",".join(MAIN_QUEUES),
            help=(
                "Comma-separated queues to run (default: every queue but shadow and llm; the "
                f"known ones: {', '.join(KNOWN_QUEUES)})"
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        # Checked first, before a warm-up (the zero-shot model's download included) is paid
        # for: a misspelt queue, then a database role that skips row security and the
        # database's rules (ADR-0038).
        queues = worker_queues(options["queues"])
        require_runtime_role()
        wanted = tuple(env.worker_warm_scorers) or tuple(registry.SPECS)
        unknown = [n for n in wanted if n not in registry.SPECS]
        if unknown:
            self.stderr.write(f"unknown scorers in WORKER_WARM_SCORERS: {', '.join(unknown)}")
        wanted = tuple(n for n in wanted if n in registry.SPECS)
        first = tuple(n for n in wanted if n == registry.DEFAULT_SCORER)
        rest = tuple(n for n in wanted if n != registry.DEFAULT_SCORER)
        self._report(registry.warm(first))
        if rest:
            threading.Thread(
                target=lambda: self._report(registry.warm(rest)), name="warm-scorers", daemon=True
            ).start()
        extra = ["--queues", ",".join(queues)]
        if options["concurrency"]:
            extra += ["--concurrency", str(options["concurrency"])]
        prepare_worker(queues)
        call_command("procrastinate", "worker", *extra)

    def _report(self, outcome: dict[str, str | None]) -> None:
        for name, error in outcome.items():
            if error is None:
                self.stdout.write(self.style.SUCCESS(f"scorer warm: {name}"))
            else:
                self.stderr.write(f"scorer NOT loaded: {name} ({error}); jobs for it will fail")
