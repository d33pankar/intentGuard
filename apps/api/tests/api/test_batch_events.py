"""A batch's progress as server-sent events, and stopping a batch (slice 3.1)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.db import OperationalError, connection
from django.test import AsyncClient, Client

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications import api as batch_api
from intentguard.communications.models import Batch, BatchRecord, Communication
from intentguard.communications.services import (
    BatchDefaults,
    cancel_batch,
    create_batch,
    ingest_record,
)
from intentguard.core import sse
from intentguard.domain.batch_files import RecordFields
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization, issue_api_key
from support.batches import drain, record

pytestmark = pytest.mark.django_db

Event = tuple[str, dict[str, Any] | None]


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sse, "POLL_SECONDS", 0.01)


def _batch(owner: Membership, *numbers: int, finalize: bool = True) -> Batch:
    return create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(record(n)) for n in numbers],
        finalize=finalize,
    )


def _parse(text: str) -> list[Event]:
    """The events of a stream's text: `(name, data)`, or `(":", None)` for a comment."""
    events: list[Event] = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        if block.startswith(":"):
            events.append((":", None))
            continue
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"])))
    return events


def _stream(
    user: User | None,
    batch_id: uuid.UUID,
    *,
    after_first: Callable[[], object] | None = None,
    stop_after: int = 10,
    headers: dict[str, str] | None = None,
) -> tuple[int, str, list[Event]]:
    """Read a batch's stream: its status, content type and events; `after_first` runs
    once the first event arrived (in the test's thread, inside its transaction)."""

    async def read() -> tuple[int, str, list[Event]]:
        client = AsyncClient()
        if user is not None:
            await sync_to_async(client.force_login)(user)
        response = await client.get(f"/api/v1/batches/{batch_id}/events", headers=headers)
        if response.status_code != 200:
            return response.status_code, response["Content-Type"], []
        events: list[Event] = []
        text = ""
        async for chunk in response.streaming_content:  # type: ignore[attr-defined]
            text += chunk.decode() if isinstance(chunk, bytes) else chunk
            events = _parse(text)
            named = [e for e in events if e[0] != ":"]
            if len(named) == 1 and after_first is not None:
                await sync_to_async(after_first)()
            if any(name == "end" for name, _ in named) or len(events) >= stop_after:
                break
        return response.status_code, response["Content-Type"], events

    return async_to_sync(read)()


def test_progress_until_the_end(owner: Membership, product: Product) -> None:
    batch = _batch(owner, 1, 2)
    ran: list[bool] = []

    def work() -> None:
        if not ran:
            ran.append(True)
            drain(batch)

    status, content_type, events = _stream(owner.user, batch.pk, after_first=work)

    assert status == 200 and content_type.startswith("text/event-stream")
    names = [name for name, _ in events if name != ":"]
    assert names[0] == "progress" and names[-1] == "end"
    first, last = events[0][1], events[-1][1]
    assert first is not None and last is not None
    assert first["progress"]["records"]["pending"] == 2 and first["status"] == "processing"
    assert last["status"] == "completed" and last["progress"]["scoring"]["scored"] == 2


def test_a_terminal_batch_ends_at_once(owner: Membership, product: Product) -> None:
    batch = _batch(owner, 1)
    drain(batch)
    _, _, events = _stream(owner.user, batch.pk)
    assert [name for name, _ in events] == ["end"]


def test_a_quiet_stream_keeps_alive_and_closes(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sse, "KEEPALIVE_SECONDS", 0.02)
    monkeypatch.setattr(sse, "STREAM_SECONDS", 0.2)
    batch = _batch(owner, 1)  # nothing runs its jobs: it never changes
    _, _, events = _stream(owner.user, batch.pk, stop_after=1000)
    assert events[0][0] == "progress"
    assert (":", None) in events  # keepalives while nothing changed
    assert all(name in ("progress", ":") for name, _ in events)  # closed without an end


def test_another_organizations_batch_is_not_found(owner: Membership, product: Product) -> None:
    batch = _batch(owner, 1)
    outsider = User.objects.create_user(email="outsider@example.com", password="x" * 12)
    create_organization(name="Elsewhere", slug="elsewhere", owner=outsider)
    status, _, events = _stream(outsider, batch.pk)
    assert status == 404 and events == []


def test_a_key_streams_and_no_credentials_get_401(org: Organization, product: Product) -> None:
    owner = Membership.objects.get(org=org)
    batch = _batch(owner, 1)
    drain(batch)
    issued = issue_api_key(org=org, name="crm", scopes=[], created_by=None)
    status, _, events = _stream(
        None, batch.pk, headers={"Authorization": f"Bearer {issued.secret}"}
    )
    assert status == 200 and [name for name, _ in events] == ["end"]
    status, _, _ = _stream(None, batch.pk)
    assert status == 401


def test_open_streams_are_capped_per_caller(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sse, "MAX_STREAMS_PER_CALLER", 1)
    batch = _batch(owner, 1)
    sse.slots.take(f"member:{owner.pk}")  # one stream already open
    try:
        status, _, _ = _stream(owner.user, batch.pk)
    finally:
        sse.slots.give_back(f"member:{owner.pk}")
    assert status == 429
    status, _, _ = _stream(owner.user, batch.pk, stop_after=1)
    assert status == 200
    assert sse.slots.total == 0  # every stream gave its slot back


def test_a_member_removed_mid_stream_stops_receiving(
    owner: Membership, analyst: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sse, "KEEPALIVE_SECONDS", 0.02)
    batch = _batch(owner, 1)  # never runs: the stream would otherwise go on

    def remove() -> None:
        Membership.objects.filter(pk=analyst.pk).delete()

    _, _, events = _stream(analyst.user, batch.pk, after_first=remove, stop_after=1000)
    assert [name for name, _ in events] == ["progress"]  # then nothing, and no end


def test_a_cancelled_batch_ends_once_its_communications_are_scored(
    owner: Membership, product: Product
) -> None:
    batch = _batch(owner, 1, 2)
    first = BatchRecord.objects.filter(batch=batch).order_by("position").first()
    assert first is not None
    ingest_record(first.pk)  # created, waiting for scoring
    cancel_batch(actor=owner, batch_id=batch.pk)
    scored: list[bool] = []

    def score() -> None:
        if not scored:
            scored.append(True)
            drain(batch)

    _, _, events = _stream(owner.user, batch.pk, after_first=score)
    named = [(name, data) for name, data in events if name != ":"]
    assert named[0][0] == "progress"  # cancelled, but its communication still scoring
    assert named[0][1] is not None and named[0][1]["status"] == "cancelled"
    assert named[-1][0] == "end"
    last = named[-1][1]
    assert last is not None and last["progress"]["scoring"]["scored"] == 1


def test_a_database_error_ends_the_stream_cleanly(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch = _batch(owner, 1)
    real = batch_api._snapshot
    calls: list[int] = []

    def failing(org: object, batch_id: uuid.UUID) -> sse.Snapshot:
        calls.append(1)
        if len(calls) > 1:
            raise OperationalError("SQLSTATE 57P01 terminating connection")
        return real(org, batch_id)  # type: ignore[arg-type]

    monkeypatch.setattr(batch_api, "_snapshot", failing)
    status, _, events = _stream(owner.user, batch.pk, stop_after=1000)
    assert status == 200 and [name for name, _ in events] == ["progress"]
    assert sse.slots.total == 0


@pytest.mark.django_db(transaction=True)
def test_a_read_gives_its_connection_back_to_the_pool(owner: Membership, product: Product) -> None:
    """Outside a transaction (as in production) every read closes its connection, so a
    stream never holds one of the pool's between reads."""
    batch = _batch(owner, 1)
    snapshot = sse.released(lambda: batch_api._snapshot(owner.org, batch.pk))()
    assert snapshot.final is False
    assert connection.connection is None


# ---- cancel ---------------------------------------------------------------------------------


def test_cancel_stops_pending_records_and_keeps_what_was_created(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    batch = _batch(owner, 1, 2, 3)
    first = BatchRecord.objects.filter(batch=batch).order_by("position").first()
    assert first is not None
    ingest_record(first.pk)

    response = owner_client.post(f"/api/v1/batches/{batch.pk}/cancel")

    assert response.status_code == 200, response.content
    data = response.json()["data"]
    assert data["status"] == "cancelled" and data["cancelled_at"]
    assert data["progress"]["records"] == {
        "pending": 0,
        "created": 1,
        "duplicate": 0,
        "rejected": 0,
        "identity_conflict": 0,
        "failed": 0,
        "cancelled": 2,
    }
    cancelled = BatchRecord.objects.filter(batch=batch, outcome="cancelled")
    assert {(r.payload, r.error_code) for r in cancelled} == {(None, "cancelled")}
    # The queued jobs find their records settled and write nothing.
    for row in cancelled:
        assert ingest_record(row.pk) is None
    drain(batch)
    assert Communication.objects.filter(batch=batch, status="scored").count() == 1
    batch.refresh_from_db()
    assert batch.status == "cancelled"  # never completed afterwards
    [event] = AuditEvent.objects.filter(action="batch.cancelled")
    assert event.context == {"cancelled": 2} and event.subject_id == batch.pk
    again = owner_client.post(f"/api/v1/batches/{batch.pk}/cancel")
    assert again.status_code == 200
    assert AuditEvent.objects.filter(action="batch.cancelled").count() == 1


def test_cancel_refusals(owner: Membership, owner_client: Client, product: Product) -> None:
    done = _batch(owner, 1)
    drain(done)
    finished = owner_client.post(f"/api/v1/batches/{done.pk}/cancel")
    assert finished.status_code == 409 and finished.json()["error"]["code"] == "batch_finished"
    assert owner_client.post(f"/api/v1/batches/{uuid.uuid4()}/cancel").status_code == 404
    reviewer = User.objects.create_user(email="reviewer@example.com", password="x" * 12)
    Membership.objects.create(org=owner.org, user=reviewer, role="reviewer")
    reviewer_client = Client()
    reviewer_client.force_login(reviewer)
    open_batch = _batch(owner, 2, finalize=False)
    assert reviewer_client.post(f"/api/v1/batches/{open_batch.pk}/cancel").status_code == 403


def test_another_member_may_stop_a_batch(
    owner: Membership, analyst: Membership, analyst_client: Client, product: Product
) -> None:
    """Cancelling ingests nothing on the creator's behalf, so any ingest holder may."""
    batch = _batch(owner, 1, finalize=False)
    response = analyst_client.post(f"/api/v1/batches/{batch.pk}/cancel")
    assert response.status_code == 200 and response.json()["data"]["status"] == "cancelled"
    [event] = AuditEvent.objects.filter(action="batch.cancelled")
    assert event.actor_user_id == analyst.user_id
