"""Whose rows a thread may see (ADR-0039): the tenancy scope, and how the database session
carries it.

A thread works in one scope at a time, held in a context variable. The default, in every
process, is none: no tenant row is seen and none is written. Nothing here reads a setting or
the environment to choose a scope.

| Scope | Sees | Writes |
|---|---|---|
| none | no tenant row | nothing |
| `org`, with an id | that organization's rows | that organization's rows |
| `auth` | the identity tables only (their policies arrive in 5.2) | nothing |
| `system`, with a reason | every row | every row |

The session carries the scope as two settings, `app.org_id` and `app.scope`, which the
policies read (`intentguard_org()`, `intentguard_scope()`, `core/0001`). They are session
settings, not `SET LOCAL`: Django runs each query outside `atomic()` in a transaction of its
own, and a request cannot be wrapped in one (three views are async). So the pool must never
hand a session on with them. Four layers keep the session and the thread in step:

1. every checkout applies the scope the thread is in, none included (`connection_created`,
   which Django sends on every `connect()`, and with a pool that is a checkout);
2. entering a scope applies it at once to the connection the thread holds, and leaving
   restores the one before;
3. the pool's `reset` clears both settings when a connection returns (`clear_session`), and
   a connection it cannot clear is discarded;
4. before every statement an `execute_wrapper` compares what was last applied to the
   connection with the thread's scope, in Python, and applies it again when they differ. In
   the suite (`TENANCY_FAIL_OUT_OF_STEP`) a known difference fails the test instead.

Postgres undoes a `SET` made in a transaction or savepoint that rolls back, and Python's
record does not see that happen. So a scope applied inside a transaction is recorded with a
witness in that transaction's commit hooks, which Django drops when the transaction ends or
a savepoint that was open rolls back: once the witness is gone the record is unknown, and
the next statement applies the scope again. A rollback that Django's transaction API did not
make is seen only as a statement: the record is also forgotten after any statement whose
text names `ROLLBACK` or `ABORT`, and after any statement that is not plain text. A rollback
sent on the driver's own connection is seen by nothing, which is why live code has no
hand-written transaction control (`tests/unit/test_transaction_control_reach.py`).

The scope statements go through the driver's own cursor, never Django's: they are not
queries of the code under test, so a query count does not see them.

Change the scope in sync code, on the thread that runs the queries. A scope entered on the
event loop reaches the thread only as a context copy, so layer 4 would have to repair it.
"""

from __future__ import annotations

import functools
import inspect
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Final

import structlog
from django.conf import settings
from django.db import connections
from django.db.backends.base.base import NO_DB_ALIAS, BaseDatabaseWrapper
from django.db.backends.signals import connection_created
from psycopg.pq import TransactionStatus

from intentguard.core.db import row_security_refusal
from intentguard.core.tenancy_session import CLEARED, SET_SCOPE, SessionSettings

log = structlog.get_logger(__name__)

NONE: Final = ""
ORG: Final = "org"
AUTH: Final = "auth"
SYSTEM: Final = "system"

_RECORD: Final = "_intentguard_tenancy"
_VENDOR: Final = "postgresql"
# A statement that may have undone a `SET`: the word anywhere in its text, so a comment
# before it, a second statement after a `;` and `ROLLBACK TO SAVEPOINT` are all met. A match
# costs one statement (the scope is applied again), so a word in a comment or a literal is
# harmless.
_UNDOING: Final = ("ROLLBACK", "ABORT")
_UNDOES: Final = re.compile(r"\b(?:ROLLBACK|ABORT)\b")


@dataclass(frozen=True, slots=True)
class Scope:
    """What a thread may see. `reason` says why a system scope was entered; it stays in
    the process and is never sent to the database."""

    kind: str = NONE
    org_id: uuid.UUID | None = None
    reason: str = ""

    @property
    def settings(self) -> SessionSettings:
        """The session's two settings for this scope."""
        return ("" if self.org_id is None else str(self.org_id), self.kind)


NO_SCOPE: Final = Scope()
assert NO_SCOPE.settings == CLEARED  # noqa: S101 - what the pool's reset leaves is no scope
_scope: ContextVar[Scope] = ContextVar("intentguard_tenancy_scope", default=NO_SCOPE)


class ScopeOutOfStepError(RuntimeError):
    """The session held another scope than the thread's before a statement (layer 4), where
    a difference must fail (`TENANCY_FAIL_OUT_OF_STEP`). Not a database error: nothing that
    handles those may swallow it."""


# Every difference layer 4 refused in this process, as (held, wanted): the suite fails a
# test that left one, whoever caught the error. Only where a difference fails
# (`TENANCY_FAIL_OUT_OF_STEP`): a deployment repairs and logs, and keeps no list that a
# recurring difference would grow without bound.
out_of_step: list[tuple[SessionSettings, SessionSettings]] = []


def current_scope() -> Scope:
    return _scope.get()


# ---- entering and leaving -----------------------------------------------------------------


@contextmanager
def _entered(scope: Scope) -> Iterator[None]:
    """Layer 2: `scope` for the block, applied at once to the connections this thread
    holds; the scope before it afterwards, applied the same way."""
    previous = _scope.get()
    _scope.set(scope)
    try:
        _apply_to_held_connections(scope, leaving=False)
        yield
    finally:
        _scope.set(previous)
        _apply_to_held_connections(previous, leaving=True)


def _organization(org_id: object) -> Scope:
    """The scope of the organization `org_id` names. Anything but a UUID is refused, None
    above all: no scope must never be reached by passing nothing."""
    if not isinstance(org_id, uuid.UUID):
        msg = "an organization's scope takes the organization's id (a UUID)"
        raise TypeError(msg)
    return Scope(kind=ORG, org_id=org_id)


def org_scope(org_id: uuid.UUID) -> AbstractContextManager[None]:
    """One organization's rows, for the block."""
    return _entered(_organization(org_id))


def auth_scope() -> AbstractContextManager[None]:
    """The identity tables only, read-only: the lookups that find the organization."""
    return _entered(Scope(kind=AUTH))


def system_scope(reason: str) -> AbstractContextManager[None]:
    """Every row, for the block. `reason` is required, and `tests/integration/
    test_scope_reach.py` holds every call site to a list."""
    if not reason.strip():
        msg = "system_scope needs a reason"
        raise ValueError(msg)
    return _entered(Scope(kind=SYSTEM, reason=reason))


def no_scope() -> AbstractContextManager[None]:
    """No tenant row, for the block: a task that touches none says so with it."""
    return _entered(NO_SCOPE)


def starts_unscoped[F: Callable[..., Any]](function: F) -> F:
    """`function`, its body started in no scope whatever its caller held. For the entry of
    work that crosses organizations (a periodic service, the recovery's settling): it enters
    system scope to select and an organization's to work, and a scope its caller happened to
    hold (a test's, a command's) must never stand in for one it forgot to enter. Sync only: a
    scope is changed on the thread that runs the queries."""
    if inspect.iscoroutinefunction(function):
        msg = "starts_unscoped needs a sync function: change a scope in its sync parts"
        raise TypeError(msg)

    @functools.wraps(function)
    def unscoped(*args: Any, **kwargs: Any) -> Any:
        with no_scope():
            return function(*args, **kwargs)

    return unscoped  # type: ignore[return-value]


# ---- a request's scope ----------------------------------------------------------------------
# A request's scope is entered by whoever learns its organization: the middleware for a
# session, the API-key auth class for a key, which is not a block around the view. So the
# middleware opens a boundary around the request, and whatever was entered inside it is left
# when the boundary ends.

_in_request: ContextVar[bool] = ContextVar("intentguard_tenancy_request", default=False)


@contextmanager
def request_boundary() -> Iterator[None]:
    """The scope before the request, restored when it ends, whatever entered one inside."""
    previous = _scope.get()
    was_in_request = _in_request.get()
    _in_request.set(True)
    try:
        yield
    finally:
        _in_request.set(was_in_request)
        _scope.set(previous)
        _apply_to_held_connections(previous, leaving=True)


def enter_request_org(org_id: uuid.UUID) -> bool:
    """The organization's scope for the rest of the request, applied at once: True. Only
    inside `request_boundary`, which leaves it. Outside one nothing would ever leave the
    scope, so none is entered and the answer is False: the caller's request goes on with
    no scope, which sees no tenant row."""
    scope = _organization(org_id)
    if not _in_request.get():
        return False
    _scope.set(scope)
    _apply_to_held_connections(scope, leaving=False)
    return True


# ---- the session ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Applied:
    """What a connection's session was last given. `witness` is None for a scope applied
    outside a transaction, which nothing undoes; else the commit hook that stands for the
    transaction it was applied in."""

    raw: object
    settings: SessionSettings
    witness: Callable[[], None] | None


def _witness() -> Callable[[], None]:
    """A commit hook that does nothing: it is looked for, never run for an effect."""

    def applied_in_this_transaction() -> None:
        return None

    return applied_in_this_transaction


def _forget(wrapper: BaseDatabaseWrapper) -> None:
    setattr(wrapper, _RECORD, None)


def _held(wrapper: BaseDatabaseWrapper) -> SessionSettings | None:
    """The settings the connection's session is known to hold, or None when that is not
    known: nothing was applied to this checkout, or the transaction it was applied in has
    ended, or a savepoint that was open then rolled back."""
    record: _Applied | None = getattr(wrapper, _RECORD, None)
    if record is None or record.raw is not wrapper.connection:
        return None
    if record.witness is None:
        # Applied in autocommit. Under manual transaction management a rollback may have
        # undone it with no hook to say so: never trusted there.
        return record.settings if wrapper.autocommit or wrapper.in_atomic_block else None
    hooks: list[tuple[Any, ...]] = wrapper.run_on_commit
    if any(hook[1] is record.witness for hook in reversed(hooks)):
        return record.settings
    _forget(wrapper)
    return None


def _usable(wrapper: BaseDatabaseWrapper) -> bool:
    """Whether a statement can run on the connection now: open, and not inside a
    transaction that already failed (only a rollback is accepted there)."""
    raw = wrapper.connection
    if raw is None or raw.closed or wrapper.needs_rollback:
        return False
    return bool(raw.pgconn.transaction_status != TransactionStatus.INERROR)


def _apply(wrapper: BaseDatabaseWrapper, scope: Scope) -> None:
    """Give the connection's session `scope`, and record it with the transaction it was
    applied in. Through the driver's cursor: not a query of the code under test."""
    _forget(wrapper)
    raw = wrapper.connection
    with wrapper.wrap_database_errors, raw.cursor() as cursor:
        cursor.execute(SET_SCOPE, scope.settings)
    witness: Callable[[], None] | None = None
    if wrapper.in_atomic_block:
        witness = _witness()
        wrapper.on_commit(witness)
    elif not wrapper.autocommit:
        return  # manual transaction management: a rollback there leaves no trace to read
    setattr(wrapper, _RECORD, _Applied(raw=raw, settings=scope.settings, witness=witness))


def _apply_to_held_connections(scope: Scope, *, leaving: bool) -> None:
    """Layer 2. A connection that cannot take a statement now (closed, or in a failed
    transaction) is left unknown: layer 4 applies before its next statement. While leaving,
    a database error is met the same way, so it never hides the block's own."""
    for wrapper in connections.all(initialized_only=True):
        if wrapper.vendor != _VENDOR or wrapper.connection is None:
            continue
        if _held(wrapper) == scope.settings:
            continue
        if not _usable(wrapper):
            _forget(wrapper)
            continue
        try:
            _apply(wrapper, scope)
        except Exception as exc:
            _forget(wrapper)
            if not leaving:
                raise
            log.warning("tenancy_scope_not_restored", error_type=type(exc).__name__)


def _on_checkout(sender: object, connection: BaseDatabaseWrapper, **kwargs: object) -> None:
    """Layer 1: a connection just taken (from the pool, or new) starts with the scope the
    thread is in, whatever its session held. The wrapper of layer 4 is installed first, at
    the front, so no later wrapper runs before it."""
    if connection.vendor != _VENDOR or connection.alias == NO_DB_ALIAS:
        return
    if _in_step not in connection.execute_wrappers:
        connection.execute_wrappers.insert(0, _in_step)
    _apply(connection, _scope.get())


def _in_step(
    execute: Callable[..., Any], sql: Any, params: Any, many: bool, context: dict[str, Any]
) -> Any:
    """Layer 4: no statement runs while the session's scope is not the thread's. The
    comparison is in Python. A record that is unknown is applied again; a known difference
    is repaired and logged, or fails where `TENANCY_FAIL_OUT_OF_STEP` says so."""
    wrapper: BaseDatabaseWrapper = context["connection"]
    wanted = _scope.get()
    held = _held(wrapper)
    if held != wanted.settings and _usable(wrapper):
        if held is not None:
            _met_out_of_step(held, wanted)
        _apply(wrapper, wanted)
    try:
        return execute(sql, params, many, context)
    except Exception as exc:
        table = row_security_refusal(exc)
        if table is not None:
            # It can only be a bug: a write outside the scope it runs in. The table's name
            # is all Postgres's message holds.
            log.error("tenancy_refused", table=table, scope=wanted.kind or "none")
        raise
    finally:
        if _may_undo(sql):
            _forget(wrapper)


def _may_undo(sql: object) -> bool:
    """Whether a statement may have rolled back a savepoint or a hand-made transaction, and
    with it a `SET` made inside. A statement that is not plain text (a composed one) cannot
    be read, so it is taken for one. Read on every statement: two substring searches of the
    upper-cased text (under a microsecond for a query of the ORM's, 0.1 ms for a 180 kB
    bulk insert; a regular expression over the text itself took five to fifteen times as
    long), and the word boundary only for a text that holds one of the two."""
    if not isinstance(sql, str):
        return True
    text = sql.upper()
    if _UNDOING[0] not in text and _UNDOING[1] not in text:
        return False
    return _UNDOES.search(text) is not None


def _met_out_of_step(held: SessionSettings, wanted: Scope) -> None:
    fields = {"held": held[1] or "none", "wanted": wanted.kind or "none"}
    if getattr(settings, "TENANCY_FAIL_OUT_OF_STEP", False):
        out_of_step.append((held, wanted.settings))
        log.error("tenancy_scope_out_of_step", **fields)
        msg = (
            f"the session held scope {fields['held']!r} while the thread is in "
            f"{fields['wanted']!r}: a scope was changed off the thread that runs the queries"
        )
        raise ScopeOutOfStepError(msg)
    log.warning("tenancy_scope_repaired", **fields)


def connect_layers() -> None:
    """Layers 1 and 4, connected once at start-up (`CoreConfig.ready`)."""
    connection_created.connect(_on_checkout, dispatch_uid="intentguard.tenancy.checkout")


def session_settings(wrapper: BaseDatabaseWrapper) -> SessionSettings:
    """What the connection's session holds, read from the database through the driver (so
    layer 4 does not repair it first): for tests and the runbook's checks."""
    with wrapper.wrap_database_errors, wrapper.connection.cursor() as cursor:
        cursor.execute(
            "SELECT COALESCE(current_setting('app.org_id', true), ''),"
            " COALESCE(current_setting('app.scope', true), '')"
        )
        row = cursor.fetchone()
    return (str(row[0]), str(row[1]))
