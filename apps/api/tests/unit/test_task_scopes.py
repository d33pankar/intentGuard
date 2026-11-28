"""Every task declares its tenancy scope (ADR-0039).

A worker's process holds no scope, so a task that declared nothing would see no tenant row;
worse, a task someone wrapped in a broad scope by hand would see every tenant's. One
decorator, directly under `@app.task`, says which it is: `per_entity`, `per_org`,
`selects_work` or `no_tenant_data` (`core/task_scope.py`). This scan reads the source and
fails for a task without one, with two, or with one that is not what this file lists."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

from intentguard.core import task_scope, tenancy

REPO = Path(__file__).resolve().parents[4]
SRC = REPO / "apps" / "api" / "src" / "intentguard"

# Each task function and what it declares. A new task joins this list with its scope.
DECLARED = {
    "score_communication": "per_entity",  # the communication's organization
    "shadow_score": "per_entity",  # the communication's organization
    "submit_backfill_batch": "per_entity",  # the backfill's organization
    "cancel_backfill_batch": "per_entity",  # the backfill's organization
    "ingest_batch_record": "per_entity",  # the record's organization
    "discover_inbox_org": "per_org",  # its argument is the organization
    "poll_backfill_batches": "selects_work",  # the backfills at a provider, then one each
    "sweep_batches_task": "selects_work",  # the batches to complete or expire, then one each
    "close_windows_task": "selects_work",  # the due windows, then one each
    "purge_expired_text": "selects_work",  # the organizations past a window, then one each
    "discover_inbox": "selects_work",  # the organizations whose inbox is on; it queues jobs
    "retry_stalled_jobs": "selects_work",  # Procrastinate's tables; settles per organization
    "remove_old_jobs": "no_tenant_data",  # Procrastinate's tables
    "ping": "no_tenant_data",  # nothing at all
}


def _is_app_task(decorator: ast.expr) -> bool:
    """`@app.task(...)`, whatever the app is called."""
    return (
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr == "task"
    )


def _declaration(decorator: ast.expr) -> str | None:
    if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Name):
        return decorator.func.id if decorator.func.id in task_scope.DECLARATIONS else None
    return None


def _tasks() -> Iterator[tuple[Path, ast.FunctionDef | ast.AsyncFunctionDef]]:
    for path in sorted(SRC.rglob("*.py")):
        if "migrations" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and any(
                _is_app_task(decorator) for decorator in node.decorator_list
            ):
                yield path, node


def test_every_task_is_found() -> None:
    assert {node.name for _, node in _tasks()} == set(DECLARED)


def test_every_task_declares_its_scope_once_directly_under_app_task() -> None:
    problems: list[str] = []
    for path, node in _tasks():
        where = f"{path.relative_to(REPO)}:{node.lineno} {node.name}"
        decorators = node.decorator_list
        at = next(i for i, decorator in enumerate(decorators) if _is_app_task(decorator))
        declared = [name for name in map(_declaration, decorators) if name is not None]
        if len(declared) != 1:
            problems.append(f"{where}: declares {declared or 'no scope'}")
            continue
        # The scoped function is what the task registers: the declaration is the next
        # decorator down, and nothing sits between it and the function.
        below = decorators[at + 1 :]
        if len(below) != 1 or _declaration(below[0]) != declared[0]:
            problems.append(f"{where}: the declaration is not directly under @app.task")
        elif declared[0] != DECLARED.get(node.name):
            problems.append(f"{where}: declares {declared[0]}, listed {DECLARED.get(node.name)}")
    assert not problems, "\n".join(problems)


def test_an_async_task_declares_only_what_changes_nothing() -> None:
    """An async body runs on the event loop, which holds no connection: a scope entered
    there reaches the thread that runs the queries only as a context copy. So it may say
    `selects_work` or `no_tenant_data`, and its sync parts enter their own."""
    for _, node in _tasks():
        if isinstance(node, ast.AsyncFunctionDef):
            assert DECLARED[node.name] in ("selects_work", "no_tenant_data"), node.name

    async def job(entity_id: str) -> None: ...

    with pytest.raises(TypeError, match="sync task"):
        task_scope.per_entity(lambda _: None, "entity_id")(job)
    with pytest.raises(TypeError, match="sync task"):
        task_scope.per_org("entity_id")(job)
    assert task_scope.no_tenant_data()(job) is job


def test_a_declaration_sets_the_bodys_scope_whatever_the_thread_held() -> None:
    """No database here: no connection is open, so entering a scope sends nothing."""
    seen: list[tuple[str, object]] = []
    org_id = "0192f0c0-0000-7000-8000-000000000001"

    def body(context: object, org_id: str = "") -> None:
        scope = tenancy.current_scope()
        seen.append((scope.kind, scope.org_id))

    with tenancy.system_scope("a test: the scope a job inherits in a test's process"):
        task_scope.no_tenant_data()(body)(None)
        task_scope.selects_work("what a periodic task selects")(body)(None)
        task_scope.per_org("org_id")(body)(None, org_id=org_id)
        task_scope.per_org("org_id")(body)(None, org_id)  # by position too
        task_scope.per_org("org_id")(body)(None, org_id="not an id")
        assert tenancy.current_scope().kind == tenancy.SYSTEM  # and it is given back
    assert [kind for kind, _ in seen] == ["", "", "org", "org", ""]
    assert [str(org) for kind, org in seen if kind == "org"] == [org_id, org_id]


def test_selects_work_needs_its_reason() -> None:
    with pytest.raises(ValueError, match="reason"):
        task_scope.selects_work("  ")
