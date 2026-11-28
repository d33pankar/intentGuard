"""Procrastinate tasks owned by core (auto-discovered from `tasks.py`)."""

from __future__ import annotations

import structlog
from procrastinate.contrib.django import app

from intentguard.core.task_scope import no_tenant_data

log = structlog.get_logger(__name__)


@app.task(name="core.ping", queue="default")
@no_tenant_data()
def ping(value: int = 0) -> int:
    """Smoke task used by health checks and tests."""
    log.info("ping", value=value)
    return value + 1
