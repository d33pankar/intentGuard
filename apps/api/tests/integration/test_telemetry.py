"""Traces follow the logging privacy rule (config/telemetry.py), end to end.

A request goes through the real Django and psycopg instrumentation into the SDK's
in-memory exporter. Its query string carries a search term, and the write it makes
fails with a unique violation whose DETAIL line repeats a stored phone. Neither may
leave the process; the path, the SQLSTATE and the constraint do. A secret in the path
leaves it only as its name (`/plain/links/{token}`, a route of this module: no API
route takes a secret in its path).

Instrumentation is global (Django's middleware setting, psycopg's `connect`), so each
test instruments and uninstruments itself. The database settings use a connection
pool whose connections predate the test: it is closed on both sides, so the request
connects through the instrumented driver (as the server does, which instruments
before it connects) and later tests do not trace into this provider.
"""

from collections.abc import Iterator
from urllib.parse import quote

import psycopg
import pytest
from django.conf import settings
from django.db import DEFAULT_DB_ALIAS, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper as PostgresDatabaseWrapper
from django.http import HttpRequest, HttpResponse, HttpResponseNotFound
from django.test import Client
from django.urls import path
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from intentguard.config import telemetry
from intentguard.customers.models import Customer, CustomerIdentifier
from intentguard.orgs.models import Organization

pytestmark = pytest.mark.django_db(transaction=True)

# A stored phone: Postgres repeats it in the unique violation's DETAIL line.
CANARY_PHONE = "+14155550133"
CANARY_DIGITS = CANARY_PHONE.removeprefix("+")
# A search term in the query string.
CANARY_TERM = "canary.trace@example.org"
WITHHELD = "SQLSTATE 23505, constraint uniq_identifier_org_kind_value (message withheld)"
PATH = "/plain/duplicate-phone"
# A token in the path.
CANARY_TOKEN = "canary-token-3f6a0d9b2c71"


def give_the_canary_phone_again(request: HttpRequest) -> HttpResponse:
    """A plain Django view (like the admin and allauth ones): its error reaches Django's
    handler, and the instrumentation records it on the request span."""
    customer = Customer.objects.get(pk=request.GET["customer_id"])
    with transaction.atomic():
        CustomerIdentifier.objects.create(
            org=customer.org,
            customer=customer,
            kind="phone",
            value_normalized=CANARY_PHONE,
            value_raw=CANARY_PHONE,
            position=2,
        )
    return HttpResponse()


def look_up_by_token(request: HttpRequest, token: str) -> HttpResponse:
    """Looks the token up as a credential is looked up: in a query, as its parameter."""
    if not Customer.objects.filter(mid=token).exists():
        return HttpResponseNotFound()
    return HttpResponse()


urlpatterns = [
    path(PATH.removeprefix("/"), give_the_canary_phone_again),
    path("plain/links/<token>", look_up_by_token),
]


@pytest.fixture
def canary_customer(org: Organization) -> Customer:
    customer = Customer.objects.create(org=org, mid="MID-TRACE")
    CustomerIdentifier.objects.create(
        org=org,
        customer=customer,
        kind="phone",
        value_normalized=CANARY_PHONE,
        value_raw=CANARY_PHONE,
        position=1,
    )
    return customer


def reconnect_on_next_query() -> None:
    database = connections[DEFAULT_DB_ALIAS]
    assert isinstance(database, PostgresDatabaseWrapper)
    database.close()
    database.close_pool()


@pytest.fixture
def exporter(canary_customer: Customer) -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = telemetry.tracer_provider(SimpleSpanProcessor(exporter))
    telemetry.instrument(provider)
    reconnect_on_next_query()
    try:
        yield exporter
    finally:
        telemetry.uninstrument()
        reconnect_on_next_query()
        provider.shutdown()
    # Nothing outlives the test: later requests and connections are not traced.
    assert not any(entry.startswith("opentelemetry.") for entry in settings.MIDDLEWARE)
    assert not hasattr(psycopg.connect, "__wrapped__")


def everything_exported(spans: tuple[ReadableSpan, ...]) -> str:
    """Names, attributes, events and statuses: what an exporter would send."""
    return "\n".join(span.to_json(indent=None) for span in spans)


@pytest.mark.urls(__name__)
@pytest.mark.parametrize(
    ("environ", "url_attribute", "expected"),
    [
        ({}, "http.url", f"http://testserver{PATH}"),
        ({"REQUEST_URI": "{target}"}, "http.target", PATH),  # as gunicorn and uWSGI pass it
    ],
    ids=["url", "target"],
)
def test_a_failed_request_exports_neither_its_query_nor_the_database_values(
    canary_customer: Customer,
    exporter: InMemorySpanExporter,
    environ: dict[str, str],
    url_attribute: str,
    expected: str,
) -> None:
    target = f"{PATH}?customer_id={canary_customer.pk}&q={quote(CANARY_TERM)}"
    extra = {key: value.format(target=target) for key, value in environ.items()}

    res = Client(raise_request_exception=False).get(target, **extra)  # type: ignore[arg-type]

    assert res.status_code == 500
    spans = exporter.get_finished_spans()
    exported = everything_exported(spans)
    assert CANARY_DIGITS not in exported
    assert "canary.trace" not in exported and "customer_id=" not in exported

    [request_span] = [span for span in spans if span.kind is SpanKind.SERVER]
    assert request_span.attributes is not None
    assert request_span.attributes[url_attribute] == expected
    assert request_span.status.status_code is StatusCode.ERROR
    assert request_span.status.description == f"IntegrityError: {WITHHELD}"
    [raised] = [event for event in request_span.events if event.name == "exception"]
    assert raised.attributes is not None
    assert raised.attributes["exception.type"] == "django.db.utils.IntegrityError"
    assert raised.attributes["exception.message"] == WITHHELD
    stacktrace = str(raised.attributes["exception.stacktrace"])
    assert ", in give_the_canary_phone_again\n" in stacktrace  # the frames stay
    assert f"psycopg.errors.UniqueViolation: {WITHHELD}" in stacktrace
    assert stacktrace.endswith(f"django.db.utils.IntegrityError: {WITHHELD}")

    [failed_insert] = [span for span in spans if span.kind is SpanKind.CLIENT and span.events]
    assert failed_insert.attributes is not None  # its statement has placeholders, not values
    assert str(failed_insert.attributes["db.statement"]).endswith(
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    [driver_error] = failed_insert.events
    assert driver_error.attributes is not None
    assert driver_error.attributes["exception.type"] == "psycopg.errors.UniqueViolation"
    assert driver_error.attributes["exception.message"] == WITHHELD
    assert failed_insert.status.description == f"UniqueViolation: {WITHHELD}"
    assert failed_insert.parent is not None
    assert failed_insert.parent.trace_id == request_span.context.trace_id


@pytest.mark.urls(__name__)
@pytest.mark.parametrize(
    ("environ", "url_attribute", "expected"),
    [
        ({}, "http.url", "http://testserver/plain/links/{token}"),
        ({"REQUEST_URI": "{target}"}, "http.target", "/plain/links/{token}"),
    ],
    ids=["url", "target"],
)
def test_a_token_in_the_path_is_exported_by_its_name(
    exporter: InMemorySpanExporter, environ: dict[str, str], url_attribute: str, expected: str
) -> None:
    target = f"/plain/links/{CANARY_TOKEN}?q={quote(CANARY_TERM)}"
    extra = {key: value.format(target=target) for key, value in environ.items()}

    res = Client().get(target, **extra)  # type: ignore[arg-type]

    assert res.status_code == 404  # nothing has it: the lookup still ran
    spans = exporter.get_finished_spans()
    exported = everything_exported(spans)
    assert CANARY_TOKEN not in exported and "canary.trace" not in exported

    [request_span] = [span for span in spans if span.kind is SpanKind.SERVER]
    assert request_span.name == "GET plain/links/<token>"
    assert request_span.attributes is not None
    assert request_span.attributes[url_attribute] == expected
    assert request_span.attributes["http.route"] == "plain/links/<token>"
    # The lookup's query is traced, with the token as a parameter it never exports.
    statements = [
        str((span.attributes or {}).get("db.statement"))
        for span in spans
        if span.kind is SpanKind.CLIENT
    ]
    assert [s for s in statements if '"customers_customer"."mid" = %s' in s] != []
