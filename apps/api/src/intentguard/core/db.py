"""What the database said about an error, without the values it repeated.

Django re-raises driver errors as its own exception classes with the psycopg
error as their cause, and psycopg exposes the server's diagnostics. Services
use `violated_constraint` to tell a unique-constraint race from a real failure.
Error logs, a failed call's stored error and trace spans say what the database
said (`database_error_fields`, `database_error_summary`) instead of the message,
whose DETAIL line quotes the conflicting values (phones, emails).

`advisory_lock` claims a name for the length of a block across processes, for work
too long for one transaction (a final research run's scoring, ADR-0028).

`release_connection` hands a thread's pooled connection back before a long wait on
something that is not the database (a provider's answer, ADR-0036): the pool holds a few
connections, and a request that waits holding one takes it from the others.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TypedDict

import psycopg
from django.db import Error as DjangoDatabaseError
from django.db import connection
from django.db.models import BooleanField, CharField, Func


class DatabaseErrorFields(TypedDict):
    """The fields a log line carries for a database error instead of its message."""

    error_type: str
    sqlstate: str | None
    constraint: str | None


def release_connection() -> bool:
    """Return this thread's connection to the pool, for a wait of seconds or more on
    something else; the next query takes one again. Not while a transaction holds it (a
    caller's, a test's): that one is not ours to end, and it stays. Whether it was
    released. Call it only after every read the wait does not need to be repeated for: an
    ORM object already loaded stays usable, one not yet loaded reconnects when read."""
    if connection.in_atomic_block:
        return False
    connection.close()
    return True


def is_database_error(exc: BaseException) -> bool:
    """Whether `exc` is one of Django's database errors (TransactionManagementError
    included) or one of the driver's: its message may repeat the values that failed."""
    return isinstance(exc, DjangoDatabaseError | psycopg.Error)


def _driver_error(exc: BaseException) -> psycopg.Error | None:
    """The psycopg error `exc` is, or was explicitly raised from.

    Only `__cause__` is followed: Django raises a driver error as its own class `from`
    the psycopg error, and ruff's B904 makes our own re-raises explicit too. An
    exception's `__context__` is merely what was being handled when it was raised, so
    a database error raised while handling another one (a TransactionManagementError
    during an IntegrityError) is not labelled with the other's SQLSTATE and constraint.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, psycopg.Error):
            return current
        seen.add(id(current))
        current = current.__cause__
    return None


def violated_constraint(exc: BaseException) -> str | None:
    """The name of the constraint the database reported as violated, if any."""
    error = _driver_error(exc)
    return error.diag.constraint_name if error is not None else None


def sqlstate(exc: BaseException) -> str | None:
    """The five-character SQLSTATE of a database error, if it reached the database."""
    error = _driver_error(exc)
    return error.sqlstate if error is not None else None


def database_error_fields(exc: BaseException) -> DatabaseErrorFields:
    """The type of `exc` and what the database said about it, for a log line."""
    error = _driver_error(exc)
    return DatabaseErrorFields(
        error_type=type(exc).__name__,
        sqlstate=error.sqlstate if error is not None else None,
        constraint=error.diag.constraint_name if error is not None else None,
    )


def database_error_summary(exc: BaseException) -> str:
    """What the database said about `exc` in words: "SQLSTATE 23505, constraint
    uniq_customer_org_mid", "SQLSTATE 22012", or "" if it never reached the database."""
    fields = database_error_fields(exc)
    said = [f"SQLSTATE {code}"] if (code := fields["sqlstate"]) else []
    if constraint := fields["constraint"]:
        said.append(f"constraint {constraint}")
    return ", ".join(said)


# untranslatable_character: Postgres refuses `\u0000` in jsonb (and in text input).
NUL_SQLSTATE = "22P05"


def is_nul_refusal(exc: BaseException) -> bool:
    """A NUL the database will not store: psycopg refuses one in a text parameter before
    sending it (a `DataError` without SQLSTATE), and Postgres refuses `\u0000` in jsonb
    (SQLSTATE 22P05). The message is read here to classify the error, never logged."""
    if not is_database_error(exc):
        return False
    if sqlstate(exc) == NUL_SQLSTATE:
        return True
    cause = exc.__cause__
    return isinstance(cause, psycopg.DataError) and "NUL (0x00)" in str(cause)


# insufficient_privilege: a missing privilege, and a policy's refusal. They are told apart by
# the message alone, which Postgres words in English unless `lc_messages` says otherwise.
INSUFFICIENT_PRIVILEGE = "42501"
_ROW_SECURITY = re.compile(r'row-level security policy\b.* for table "(?P<table>[^"]+)"')


def row_security_refusal(exc: BaseException) -> str | None:
    """The table whose row-security policy refused a statement, or None for any other
    error: SQLSTATE 42501 with one of Postgres's row-security messages, never every 42501,
    since a missing privilege is 42501 too. That is "new row violates row-level security
    policy ... for table" (a row written outside the scope it ran in, with the policy's
    name or "(USING expression)" in between for some commands) and "query would be affected
    by row-level security policy for table" (any statement on the table while the session's
    `row_security` is off, which `check_database_role` refuses to serve with). The message
    is read here to classify the error, never logged; the table's name is all it holds."""
    error = _driver_error(exc)
    if error is None or error.sqlstate != INSUFFICIENT_PRIVILEGE:
        return None
    found = _ROW_SECURITY.search(error.diag.message_primary or "")
    return found.group("table") if found else None


def lock_key(name: str) -> int:
    """A signed 64-bit key for `name`; two names that share one only wait for each other."""
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big", signed=True)


# The transaction-level advisory locks, exclusive and shared; one parameter, the key.
EXCLUSIVE_TRANSACTION_LOCK = "SELECT pg_advisory_xact_lock(%s)"
SHARED_TRANSACTION_LOCK = "SELECT pg_advisory_xact_lock_shared(%s)"


def transaction_lock(name: str, *, shared: bool = False) -> None:
    """Wait for, then hold until the transaction ends, the transaction-level advisory
    lock named `name`: writes that must see each other's commits take turns. Shared
    holders hold it together and wait only for an exclusive one. PostgreSQL's lock
    manager queues requests in order: a shared request that comes after a waiting
    exclusive one waits behind it, so a stream of shared holders never starves an
    exclusive one (a row's `FOR SHARE` lets a new share jump a waiting writer). Inside
    a transaction only (outside one, the lock would end with the statement)."""
    if not connection.in_atomic_block:
        msg = "transaction_lock is held until the transaction ends: open one first"
        raise RuntimeError(msg)
    with connection.cursor() as cursor:
        cursor.execute(
            SHARED_TRANSACTION_LOCK if shared else EXCLUSIVE_TRANSACTION_LOCK, [lock_key(name)]
        )


@contextmanager
def advisory_lock(name: str) -> Iterator[bool]:
    """Try to hold the session-level advisory lock named `name` for the block. Yields
    at once whether it is held: False when another session holds it, so the caller
    refuses instead of waiting. It is released when the block ends, whatever the
    transactions inside it did.

    Take it outside any transaction, as the research commands do: inside one, the
    lock is gone at the block's end while the work it guarded may not be committed
    yet, so another session can take it before that work is visible. What must hold
    even then needs a constraint as well (the final runs' unique indexes)."""
    key = lock_key(name)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [key])
        row = cursor.fetchone()
    held = bool(row and row[0])
    try:
        yield held
    finally:
        if held:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [key])


class JsonbTypeof(Func):
    """`jsonb_typeof(value)`, for a check that a jsonb column holds an object or an
    array (`catalog/0009`); migrations name it here, so it must not move."""

    function = "jsonb_typeof"
    output_field = CharField()


class JsonbPathExists(Func):
    """`jsonb_path_exists(value, path)`, for a check that no member of a jsonb value
    breaks a rule (`catalog/0010`); migrations name it here, so it must not move."""

    function = "jsonb_path_exists"
    output_field = BooleanField()
