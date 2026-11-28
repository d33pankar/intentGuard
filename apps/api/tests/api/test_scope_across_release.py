"""A request keeps its scope across a connection it handed back (ADR-0039).

Three paths give the thread's pooled connection back in the middle of their work: the
`wait` on a create polls between sleeps, a batch's event stream releases after every read,
and a credential's test releases while it waits on the provider. Each then takes a
connection again, which may be one another tenant's request just returned. Every checkout
made while one of them runs is recorded here, with the scope the thread was in and what the
session held right after: the request's organization, each time."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.db import connection
from django.db.backends.signals import connection_created
from django.test import AsyncClient, Client

from intentguard.communications.models import Communication, LlmCall
from intentguard.communications.services import BatchDefaults, create_batch
from intentguard.core import sse, tenancy
from intentguard.decisions import api as decisions_api
from intentguard.domain.batch_files import RecordFields
from support import tenancy as scopes
from support.batches import record
from support.llm import credential

if TYPE_CHECKING:
    from support.llm import Provider

pytestmark = pytest.mark.django_db(transaction=True)

JSON = "application/json"
Checkout = tuple[str, tuple[str, str]]


@pytest.fixture
def alpha(clean_queue: None) -> scopes.Tenant:
    tenant, _ = scopes.two_tenants()
    return tenant


@pytest.fixture
def checkouts() -> Iterator[list[Checkout]]:
    """Every checkout from here on: the scope of the thread that made it and what its
    session held once the checkout's receivers had run."""
    made: list[Checkout] = []

    def note(sender: object, connection: Any, **kwargs: object) -> None:
        made.append((tenancy.current_scope().kind, tenancy.session_settings(connection)))

    connection_created.connect(note)  # after the tenancy receiver: it sees what that left
    try:
        yield made
    finally:
        connection_created.disconnect(note)


def _hand_back() -> None:
    """Close the connection of the thread this runs in. Looked up here, in that thread:
    `connection.close` taken on the event loop would be another thread's wrapper."""
    connection.close()


def _held(tenant: scopes.Tenant) -> Checkout:
    return ("org", (str(tenant.org.pk), "org"))


def test_wait_on_a_create_keeps_its_scope(
    alpha: scopes.Tenant, checkouts: list[Checkout], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = Client()
    client.force_login(alpha.owner.user)
    real_sleep = asyncio.sleep
    released: list[bool] = []

    async def sleep_without_a_connection(seconds: float) -> None:
        """The wait between two polls, with the connection handed back as a busy server's
        pool would have it taken: the next poll is a checkout."""
        await sync_to_async(_hand_back)()
        released.append(True)
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", sleep_without_a_connection)
    monkeypatch.setattr(decisions_api, "POLL_INTERVAL_SECONDS", 0.01)
    body = {
        "text": scopes.TEXT + " Reference 7.",
        "product_code": "gold-card",
        "customer": {"phone": "+91 98765 10007"},
    }
    checkouts.clear()
    with tenancy.no_scope():  # the server's thread holds no scope of its own
        response = client.post("/api/v1/communications?wait=0.2", body, content_type=JSON)
    assert response.status_code == 202, response.json()  # nobody scored it meanwhile
    assert len(released) >= 2 and len(checkouts) >= 2
    assert set(checkouts) == {_held(alpha)}
    created = response.json()["data"]["communication"]["id"]
    with tenancy.org_scope(alpha.org.pk):
        assert Communication.objects.filter(pk=created).exists()


def test_a_batchs_event_stream_keeps_its_scope_read_after_read(
    alpha: scopes.Tenant, checkouts: list[Checkout], monkeypatch: pytest.MonkeyPatch
) -> None:
    with tenancy.org_scope(alpha.org.pk):
        batch = create_batch(
            actor=alpha.owner,
            defaults=BatchDefaults(),
            records=[RecordFields.model_validate(record(1))],
            finalize=True,
        )
    monkeypatch.setattr(sse, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(sse, "KEEPALIVE_SECONDS", 0.03)  # the access check runs too
    monkeypatch.setattr(sse, "STREAM_SECONDS", 0.3)

    async def read() -> str:
        client = AsyncClient()
        await sync_to_async(client.force_login)(alpha.owner.user)
        checkouts.clear()
        response = await client.get(f"/api/v1/batches/{batch.pk}/events")
        assert response.status_code == 200
        text = ""
        async for chunk in response.streaming_content:  # type: ignore[attr-defined]
            text += chunk.decode() if isinstance(chunk, bytes) else chunk
        return text

    with tenancy.no_scope():
        body = async_to_sync(read)()
        assert scopes.session_scope() == ("", "")  # nothing of the stream's is left behind
    assert "event: progress" in body and ": keepalive" in body
    in_the_stream = [made for made in checkouts if made[0] == "org"]
    assert len(in_the_stream) >= 5, "every read after the first took a connection of its own"
    assert set(in_the_stream) == {_held(alpha)}
    # The others are the request's own, before a scope was known: never another tenant's.
    assert {made for made in checkouts if made[0] != "org"} <= {("", ("", ""))}


@pytest.mark.usefixtures("llm_enabled")
def test_a_credentials_test_keeps_its_scope_across_the_providers_wait(
    alpha: scopes.Tenant, checkouts: list[Checkout], provider: Provider
) -> None:
    with tenancy.org_scope(alpha.org.pk):
        chosen = credential(alpha.owner)
    client = Client()
    client.force_login(alpha.owner.user)
    checkouts.clear()
    with tenancy.no_scope():
        response = client.post(f"/api/v1/orgs/current/llm-credentials/{chosen.pk}/test")
    assert response.status_code == 200, response.json()
    assert len(provider.requests) == 1
    # The connection went back while the provider answered, so the row was written on a
    # checkout of its own, in the organization's scope.
    assert checkouts and set(checkouts) == {_held(alpha)}
    with tenancy.org_scope(alpha.org.pk):
        assert LlmCall.objects.get().purpose == "test"
