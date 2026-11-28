"""The tenancy scope a job declares (ADR-0039): one decorator on every task.

A worker's process holds no scope, and Procrastinate copies the caller's context into each
job's thread, so a job starts with none. Its task says what it works in:

- `per_entity(org_of, argument)`: a job for one entity. One read of the entity's organization
  in system scope, then the body in that organization's scope.
- `per_org(argument)`: a job for one organization, named by its id.
- `selects_work(reason)`: a periodic task that crosses organizations. Its body starts with no
  scope; the service it calls enters system scope only for the query that selects its work,
  and each unit of work runs in its organization's scope.
- `no_tenant_data()`: a task that touches no tenant table.

On a sync task each sets the body's scope whatever the thread held before, so a job run
in a test's process (whose thread is in the test's scope) meets what a deployed worker's
job meets. `tests/unit/test_task_scopes.py` fails for a task without one.

An async task's body runs on the event loop, which holds no connection: a scope entered
there would reach the thread that runs its queries only as a context copy (`core/tenancy.py`).
So an async task may only declare `selects_work` or `no_tenant_data`, the declaration changes
nothing (in a test's process its body keeps the test's scope; the worker subprocess of
`test_rls_worker.py` is where it runs with none), and its sync parts enter their own scope
(`entity_scope`).
"""

from __future__ import annotations

import functools
import inspect
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from typing import Any, Final

from intentguard.core.tenancy import no_scope, org_scope, system_scope

# The four declarations, as `tests/unit/test_task_scopes.py` reads them off the source.
DECLARATIONS: Final = ("per_entity", "per_org", "selects_work", "no_tenant_data")
ENTITY_LOOKUP: Final = "a job's entity: one read of the organization it belongs to"

type OrgOf = Callable[[uuid.UUID], uuid.UUID | None]
type Enter = Callable[[Mapping[str, Any]], AbstractContextManager[None]]


def _as_uuid(value: object) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


@contextmanager
def entity_scope(org_of: OrgOf, entity_id: object) -> Iterator[None]:
    """The scope of the organization `entity_id` belongs to: `org_of` reads it in system
    scope, the one read a job makes there. An entity that is not there (or an id that is
    none) leaves no scope: the body sees nothing, as it would have found nothing."""
    entity = _as_uuid(entity_id)
    org_id: uuid.UUID | None = None
    if entity is not None:
        with system_scope(ENTITY_LOOKUP):
            org_id = org_of(entity)
    with no_scope() if org_id is None else org_scope(org_id):
        yield


def _organization_scope(value: object) -> AbstractContextManager[None]:
    org_id = _as_uuid(value)
    return no_scope() if org_id is None else org_scope(org_id)


def _declare[F: Callable[..., Any]](
    kind: str, enter: Enter, *, sync_only: bool
) -> Callable[[F], F]:
    def decorate(task: F) -> F:
        if inspect.iscoroutinefunction(task):
            if sync_only:
                msg = f"{kind} needs a sync task: an async task's sync parts enter their own scope"
                raise TypeError(msg)
            task.tenancy_scope = kind  # type: ignore[attr-defined]
            return task
        signature = inspect.signature(task)

        @functools.wraps(task)
        def scoped(*args: Any, **kwargs: Any) -> Any:
            with enter(signature.bind(*args, **kwargs).arguments):
                return task(*args, **kwargs)

        scoped.tenancy_scope = kind  # type: ignore[attr-defined]
        return scoped  # type: ignore[return-value]

    return decorate


def per_entity[F: Callable[..., Any]](org_of: OrgOf, argument: str) -> Callable[[F], F]:
    """A job for the entity its `argument` names; `org_of` is the owning slice's selector
    that reads the entity's organization."""
    return _declare(
        "per_entity", lambda given: entity_scope(org_of, given.get(argument)), sync_only=True
    )


def per_org[F: Callable[..., Any]](argument: str) -> Callable[[F], F]:
    """A job for the organization whose id its `argument` holds."""
    return _declare(
        "per_org", lambda given: _organization_scope(given.get(argument)), sync_only=True
    )


def selects_work[F: Callable[..., Any]](reason: str) -> Callable[[F], F]:
    """A task that selects its work across organizations (`reason` says what) and does each
    unit in its organization's scope: the body starts with none, and the service enters
    both."""
    if not reason.strip():
        msg = "selects_work needs a reason: what the task selects across organizations"
        raise ValueError(msg)
    return _declare("selects_work", lambda given: no_scope(), sync_only=False)


def no_tenant_data[F: Callable[..., Any]]() -> Callable[[F], F]:
    """A task that reads and writes no tenant table: no scope."""
    return _declare("no_tenant_data", lambda given: no_scope(), sync_only=False)
