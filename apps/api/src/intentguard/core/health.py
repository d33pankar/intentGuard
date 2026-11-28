"""Readiness checks: database reachable, connected as a role that obeys row security with
row security on, migrations applied, job table present."""

from __future__ import annotations

from collections.abc import Callable

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from intentguard.core.db_role import current_role, refusal


def check_database() -> str:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return "ok"


def check_role() -> str:
    """`ok`, or why this process must not serve: it is connected as a superuser or a role
    with BYPASSRLS (ADR-0038), or its session has `row_security` off (ADR-0039)."""
    return refusal(current_role()) or "ok"


def check_migrations() -> str:
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return "ok" if not plan else f"{len(plan)} pending"


def check_queue() -> str:
    tables = set(connection.introspection.table_names())
    return "ok" if "procrastinate_jobs" in tables else "missing"


CHECKS: tuple[tuple[str, Callable[[], str]], ...] = (
    ("database", check_database),
    ("role", check_role),
    ("migrations", check_migrations),
    ("queue", check_queue),
)


def readiness() -> tuple[bool, dict[str, str]]:
    checks: dict[str, str] = {}
    for name, fn in CHECKS:
        try:
            checks[name] = fn()
        except Exception as exc:
            checks[name] = f"error: {type(exc).__name__}"
    return all(v == "ok" for v in checks.values()), checks
