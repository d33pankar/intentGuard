"""Server-sent events for long-lived reads (ADR-0025): one stream of whole snapshots.

A stream reads its subject once a second, sends a snapshot when it changes, a comment
every 15 seconds so proxies keep the connection, and a final `end` once the subject is
done; it closes after five minutes and the client subscribes again. Each read borrows a
database connection from the pool and gives it back, so a stream never holds one
between reads. At every keepalive the caller's access is checked again, so a member
removed or a key revoked mid-stream stops receiving. Streams are capped per caller and
per process: each costs a thread and a read a second. A database error ends the
stream cleanly; the client subscribes again.

A stream is read after the view and the middleware have returned, so the request's tenancy
scope is gone by then (ADR-0039): every read and every access check enters the
organization's scope itself (`in_org`), in the thread that runs it, and hands its
connection back before it leaves the scope.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

import structlog
from asgiref.sync import sync_to_async
from django.db import connection

from intentguard.core.db import database_error_fields, is_database_error
from intentguard.core.errors import DomainError
from intentguard.core.tenancy import org_scope

log = structlog.get_logger(__name__)

POLL_SECONDS = 1.0
KEEPALIVE_SECONDS = 15.0
STREAM_SECONDS = 300.0
RETRY_MILLISECONDS = 3000
MAX_STREAMS_PER_CALLER = 10
MAX_STREAMS = 200


class TooManyStreamsError(DomainError):
    code = "rate_limited"
    title = "Too many open streams"
    status = 429


@dataclass(frozen=True, slots=True)
class Snapshot:
    data: str  # one line of JSON
    final: bool  # the subject is done: the stream ends after this one


class _Slots:
    """Open streams per caller and in all, in this process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_caller: dict[str, int] = {}
        self._total = 0

    def check(self, caller: str) -> None:
        with self._lock:
            if (
                self._total >= MAX_STREAMS
                or self._by_caller.get(caller, 0) >= MAX_STREAMS_PER_CALLER
            ):
                raise TooManyStreamsError("Too many open streams; close one or poll instead")

    def take(self, caller: str) -> None:
        with self._lock:
            self._by_caller[caller] = self._by_caller.get(caller, 0) + 1
            self._total += 1

    def give_back(self, caller: str) -> None:
        with self._lock:
            left = self._by_caller.get(caller, 0) - 1
            if left > 0:
                self._by_caller[caller] = left
            else:
                self._by_caller.pop(caller, None)
            self._total = max(self._total - 1, 0)

    @property
    def total(self) -> int:
        return self._total


slots = _Slots()


def released[T](read: Callable[[], T]) -> Callable[[], T]:
    """`read`, then the connection back to the pool (inside a test's transaction the
    connection stays: closing it would end the test)."""

    def run() -> T:
        try:
            return read()
        finally:
            _release()

    return run


def _release() -> None:
    if not connection.in_atomic_block:
        connection.close()


def in_org[T](org_id: uuid.UUID, read: Callable[[], T]) -> Callable[[], T]:
    """`read` in the organization's scope, its connection back to the pool before the
    scope is left: the next read's checkout starts from the scope of whoever makes it."""

    def run() -> T:
        with org_scope(org_id):
            return released(read)()

    return run


def event(name: str, data: str, event_id: int) -> str:
    return f"id: {event_id}\nevent: {name}\ndata: {data}\n\n"


async def stream(
    read: Callable[[], Snapshot],
    *,
    first: Snapshot,
    still_allowed: Callable[[], bool],
    caller: str,
    org_id: uuid.UUID,
) -> AsyncIterator[str]:
    """The events of one stream: `progress` while the subject changes, `end` when it is
    done. `read` and `still_allowed` are sync and run on the request's thread, each in
    the scope of the organization `org_id` and giving its connection back; the caller has
    checked `slots` first."""
    slots.take(caller)
    try:
        await sync_to_async(_release)()  # whatever the request phase left open
        yield f"retry: {RETRY_MILLISECONDS}\n\n"
        yield event("end" if first.final else "progress", first.data, 0)
        if first.final:
            return
        async for chunk in _follow(in_org(org_id, read), first, in_org(org_id, still_allowed)):
            yield chunk
    finally:
        slots.give_back(caller)


async def _follow(
    read: Callable[[], Snapshot], first: Snapshot, still_allowed: Callable[[], bool]
) -> AsyncIterator[str]:
    """Reads until the subject is done or the stream's time is up. The caller's access
    is checked every 15 seconds whatever the subject does, a busy stream included. Both
    callables enter their scope and release their connection themselves (`in_org`)."""
    data = first.data
    started = quiet_since = checked_at = time.monotonic()
    event_id = 0
    while time.monotonic() - started < STREAM_SECONDS:
        await asyncio.sleep(POLL_SECONDS)
        try:
            now = time.monotonic()
            if now - checked_at >= KEEPALIVE_SECONDS:
                if not await sync_to_async(still_allowed)():
                    return
                checked_at = now
            latest = await sync_to_async(read)()
            if latest.final:
                yield event("end", latest.data, event_id + 1)
                return
            if latest.data != data:
                event_id += 1
                data, quiet_since = latest.data, now
                yield event("progress", data, event_id)
            elif now - quiet_since >= KEEPALIVE_SECONDS:
                quiet_since = now
                yield ": keepalive\n\n"
        except Exception as exc:
            _log_end(exc)
            return


def _log_end(exc: Exception) -> None:
    """A stream that cannot read ends; the database's own words stay out of the log."""
    if is_database_error(exc):
        log.warning("stream_ended", **database_error_fields(exc))
    else:
        log.warning("stream_ended", error_type=type(exc).__name__)
