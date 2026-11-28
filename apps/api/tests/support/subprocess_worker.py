"""A real worker in a process of its own, against the test database, that a test can
kill; and the stalled-job recovery run as the worker's periodic task runs it.

The worker's connections carry `WORKER_APPLICATION_NAME`, so a test can cut them and
only them. It connects as the suite's role (the schema owner), which may end its own sessions."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from asgiref.sync import async_to_sync
from django.db import connection
from procrastinate.contrib.django import app
from procrastinate.contrib.django.django_connector import DjangoConnector

from intentguard.worker.tasks import RecoveryReport, recover_stalled

API_DIR = Path(__file__).resolve().parents[2]
WORKER_APPLICATION_NAME = "intentguard-test-worker"


def database_url() -> str:
    """The test database's URL as the suite's role: what a process of its own connects to."""
    settings = connection.settings_dict
    user, password = quote(settings["USER"], safe=""), quote(settings["PASSWORD"], safe="")
    return (
        f"postgresql://{user}:{password}@{settings['HOST']}:{settings['PORT']}/"
        f"{quote(settings['NAME'], safe='')}"
    )


@contextmanager
def worker_process(
    tmp: Path, *, concurrency: int = 4, task_modules: tuple[str, ...] = ()
) -> Iterator[subprocess.Popen[bytes]]:
    """`manage.py procrastinate worker` on the test database (whose name pytest-django
    chose), with the test settings; its raw objects and logs go under `tmp`. The test
    settings define no tenancy scope, so it starts with none, as a deployed worker does
    (ADR-0039). `task_modules` are modules of `tests/` it also imports for their tasks
    (`IG_TEST_TASK_MODULES`, read by the test settings alone)."""
    url = database_url()
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "intentguard.config.settings.test",
        # The test settings connect with OWNER_DATABASE_URL (ADR-0038): the suite's own role,
        # here to the test database, never the one the shell or .env names.
        "OWNER_DATABASE_URL": url,
        "DATABASE_URL": url,
        "TMPDIR": str(tmp),
        "WORKER_WARM_SCORERS": "baseline",
        "LOG_LEVEL": "WARNING",
        "PGAPPNAME": WORKER_APPLICATION_NAME,  # libpq names the worker's connections with it
    }
    if task_modules:
        env["IG_TEST_TASK_MODULES"] = ",".join(task_modules)
        env["PYTHONPATH"] = os.pathsep.join(
            [str(API_DIR / "tests"), *filter(None, [os.environ.get("PYTHONPATH")])]
        )
    log = (tmp / "worker.log").open("wb")
    process = subprocess.Popen(  # noqa: S603 - our own interpreter and manage.py
        [sys.executable, "manage.py", "procrastinate", "worker", "--concurrency", str(concurrency)],
        cwd=API_DIR,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=30)
        log.close()


def wait_until(condition: Callable[[], bool], *, timeout: float, what: str) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.05)


def recover_stalled_jobs(*, seconds: float = 0, llm_seconds: float | None = None) -> RecoveryReport:
    """The stalled-job recovery as the periodic task runs it, on a worker's connector,
    with jobs counted stalled after `seconds` of silence (0: at once; the stack's
    threshold is a minute), and the `llm` queue's after `llm_seconds` (`seconds` when
    None; the stack's is 150 s)."""
    connector = app.connector
    assert isinstance(connector, DjangoConnector)
    worker_connector = connector.get_worker_connector()

    async def run() -> RecoveryReport:
        await worker_connector.open_async()
        try:
            with app.replace_connector(worker_connector):
                return await recover_stalled(
                    app.job_manager, seconds=seconds, llm_seconds=llm_seconds
                )
        finally:
            await worker_connector.close_async()

    return async_to_sync(run)()


def drain_queue(timeout: float = 90.0) -> None:
    """The in-process worker until no job waits, retries scheduled a few seconds ahead
    included (a worker without `wait` stops when nothing is due at once)."""
    from django.utils import timezone
    from procrastinate.contrib.django.models import ProcrastinateJob

    connector = app.connector
    assert isinstance(connector, DjangoConnector)
    deadline = time.monotonic() + timeout
    with app.replace_connector(connector.get_worker_connector()):
        while True:
            app.run_worker(
                wait=False, install_signal_handlers=False, listen_notify=False, concurrency=4
            )
            waiting = ProcrastinateJob.objects.filter(status="todo")
            if not waiting.exists():
                return
            if time.monotonic() > deadline:
                raise AssertionError("jobs still waiting after the drain's timeout")
            due = waiting.order_by("scheduled_at").values_list("scheduled_at", flat=True).first()
            delay = (due - timezone.now()).total_seconds() if due is not None else 0.0
            time.sleep(min(max(delay, 0.0) + 0.05, 5.0))
