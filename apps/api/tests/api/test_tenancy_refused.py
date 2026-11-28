"""A write a row-security policy refuses answers 500 and is logged as `tenancy_refused`
with the table's name (ADR-0039).

It can only be a bug: a write outside the scope it runs in. Postgres reports it as
SQLSTATE 42501, the code of a missing privilege too, so the two are told apart by the
policy's message alone, and a missing privilege stays the `unhandled_api_error` it was
(ADR-0038, "Left for 5.1a"). Neither the response nor the log carries the row."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from django.db import connection, transaction
from django.http import HttpRequest
from ninja import NinjaAPI
from ninja.testing import TestClient

from intentguard.api.handlers import register_exception_handlers
from intentguard.communications.models import Communication
from intentguard.core import tenancy
from support import tenancy as scopes

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

api = NinjaAPI(urls_namespace="test-tenancy-refused")
register_exception_handlers(api)
CANARY = "canary-idempotency-key-5d1a"


MOVE: dict[str, uuid.UUID] = {}  # what the test asks the buggy endpoint to do


@api.post("/move", auth=None)
def move(request: HttpRequest) -> None:
    """A bug: a row of the request's organization written into another one."""
    row = Communication.objects.get(pk=MOVE["communication"])
    with tenancy.org_scope(row.org_id), transaction.atomic():
        Communication.objects.filter(pk=row.pk).update(org_id=MOVE["to"], idempotency_key=CANARY)


@api.post("/denied", auth=None)
def denied(request: HttpRequest) -> None:
    """A missing privilege: the suite's role may not read a server file."""
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT pg_read_file('/etc/hostname')")


client = TestClient(api)


def test_a_policys_refusal_is_a_500_logged_as_tenancy_refused_with_the_table(
    rendered_logs: RenderedLogs,
) -> None:
    alpha, bravo = scopes.two_tenants()
    MOVE.update(communication=alpha.communication.pk, to=bravo.org.pk)
    response = client.post("/move")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "communications_communication" not in response.content.decode()
    refusals = rendered_logs.named("tenancy_refused")
    # Where it happened (the scope it ran in), and the request it failed (its path).
    assert [event["table"] for event in refusals] == ["communications_communication"] * 2
    assert refusals[0]["scope"] == "org" and str(refusals[1]["path"]).endswith("/move")
    assert rendered_logs.named("unhandled_api_error") == []
    assert CANARY not in rendered_logs.text and str(bravo.org.pk) not in rendered_logs.text
    alpha.communication.refresh_from_db()
    assert alpha.communication.org_id == alpha.org.pk  # nothing moved


def test_a_missing_privilege_stays_an_unhandled_error(rendered_logs: RenderedLogs) -> None:
    response = client.post("/denied")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    [logged] = rendered_logs.named("unhandled_api_error")
    assert logged["sqlstate"] == "42501"
    assert rendered_logs.named("tenancy_refused") == []
