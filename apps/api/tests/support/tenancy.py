"""The tenancy scope in tests (ADR-0039): two organizations with a communication each, and
what a connection's session really holds.

`session_scope` reads the two settings through the driver's own cursor, so layer 4 (the
`execute_wrapper`) cannot repair the session before the test looks at it; `seen` counts
through the ORM's unfiltered manager, as a query that forgot its filter would.

`written` and `scopes_at` are the spies of the periodic services' tests: system scope sees
every row, so a unit of work widened to it changes no outcome, and only the scope its
writes ran in tells."""

from __future__ import annotations

import contextvars
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from django.db import connection

from intentguard.accounts.models import User
from intentguard.catalog.services import create_product
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core import tenancy
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization

PASSWORD = "correct-horse-battery-staple"
TEXT = "Agent: Hello, calling about the card. Customer: Yes, send me the details please."


@dataclass(frozen=True, slots=True)
class Tenant:
    org: Organization
    owner: Membership
    communication: Communication


def make_tenant(slug: str, *, phone: str) -> Tenant:
    """An organization, its owner, a product and one ingested communication."""
    user = User.objects.create_user(email=f"owner@{slug}.example", password=PASSWORD)
    org = create_organization(name=slug.title(), slug=slug, owner=user)
    owner = Membership.objects.select_related("org", "user").get(org=org, user=user)
    with tenancy.org_scope(org.pk):
        create_product(actor=owner, code="gold-card", name="Gold Card")
        result = ingest(
            actor=owner,
            request=IngestRequest(text=TEXT, product_code="gold-card", phone=phone, source="ui"),
        )
    return Tenant(org=org, owner=owner, communication=result.communication)


def two_tenants() -> tuple[Tenant, Tenant]:
    with tenancy.system_scope("a test's two organizations"):
        return (
            make_tenant("alpha", phone="+91 98765 00001"),
            make_tenant("bravo", phone="+91 98765 00002"),
        )


def session_scope() -> tuple[str, str]:
    """(`app.org_id`, `app.scope`) as this thread's session holds them now."""
    connection.ensure_connection()
    return tenancy.session_settings(connection)


def seen() -> set[uuid.UUID]:
    """The communications an unfiltered query returns in the scope the thread is in."""
    return set(Communication.objects.values_list("pk", flat=True))


def backend_pid() -> int:
    connection.ensure_connection()
    return int(connection.connection.info.backend_pid)


def empty_context() -> contextvars.Context:
    """The context of a thread nobody gave a scope: `threading.Thread(context=...)`."""
    return contextvars.Context()


WRITE = re.compile(r'^\s*(INSERT INTO|UPDATE|DELETE FROM)\s+"?([a-z_0-9]+)"?', re.IGNORECASE)
# Not a tenant's: the queue's own tables, which a job writes in whatever scope it is in.
NOT_TENANT = ("procrastinate_", "django_")


@dataclass(frozen=True, slots=True)
class Write:
    """One INSERT, UPDATE or DELETE, with the scope its thread was in."""

    table: str
    kind: str
    org_id: uuid.UUID | None


@contextmanager
def written() -> Iterator[list[Write]]:
    """Every write this thread's connection sends to a tenant table inside the block."""
    writes: list[Write] = []

    def spy(execute: Callable[..., Any], sql: Any, params: Any, many: bool, context: Any) -> Any:
        found = WRITE.match(sql) if isinstance(sql, str) else None
        if found is not None and not found.group(2).startswith(NOT_TENANT):
            scope = tenancy.current_scope()
            writes.append(Write(found.group(2), scope.kind, scope.org_id))
        return execute(sql, params, many, context)

    with connection.execute_wrapper(spy):
        yield writes


def scopes_at(
    monkeypatch: pytest.MonkeyPatch, module: object, name: str
) -> list[tuple[tuple[Any, ...], tenancy.Scope]]:
    """`module.name` spied on: each call's positional arguments and the scope it ran in."""
    calls: list[tuple[tuple[Any, ...], tenancy.Scope]] = []
    real = getattr(module, name)

    def spied(*args: Any, **kwargs: Any) -> Any:
        calls.append((args, tenancy.current_scope()))
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, spied)
    return calls


def in_org(scope: tenancy.Scope, org_id: uuid.UUID) -> bool:
    """Whether `scope` is the organization's own: neither wider nor another's."""
    return (scope.kind, scope.org_id) == (tenancy.ORG, org_id)
