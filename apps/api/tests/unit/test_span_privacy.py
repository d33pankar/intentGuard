"""Spans follow the logging privacy rule (config/telemetry.py).

The SDK records an exception on a span with its message and traceback, and sets the
span status to "Type: message". A database error's message repeats the values that
failed (`DETAIL: Key (...)=(...)`) and an SMTP error's names the recipient, so spans
show what the logs show instead (`render_exception`): what the database said, or the
SMTP reply code. URL attributes carry the query string, where a customer search
puts a phone, email or name, so they keep the path only; and a path may hold a secret
(`/plain/links/{token}` among this module's routes; no API route takes one), which
they show by its name as the request log lines do. Spans are read back from the SDK's
in-memory exporter.
"""

import smtplib
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager

import psycopg
import pytest
from django.db import IntegrityError
from django.db.transaction import TransactionManagementError
from django.http import HttpRequest, HttpResponse
from django.urls import clear_script_prefix, include, path, register_converter, set_script_prefix
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Status, StatusCode

from intentguard.config import telemetry

CANARY_PHONE = "+14155550188"
CANARY_DIGITS = CANARY_PHONE.removeprefix("+")
MESSAGE = (
    'duplicate key value violates unique constraint "uniq_identifier_org_kind_value"\n'
    f"DETAIL:  Key (value_normalized)=({CANARY_PHONE}) already exists."
)
# A driver error built here has the class's SQLSTATE but no server diagnostics.
WITHHELD = "SQLSTATE 23505 (message withheld)"
SEARCH = f"q={CANARY_PHONE}&limit=5"
CANARY_TOKEN = "canary-token-9e27b4c1d6f0"
# An SMTP refusal names the recipient in its args and in the server's reply.
CANARY_EMAIL = "canary.span-recipient@example.org"
CANARY_LOCAL_PART = CANARY_EMAIL.partition("@")[0]
REFUSED = "SMTP reply 550 (message withheld)"


class FailingLookup:
    """A path converter whose lookup fails other than by not matching (a ValueError),
    so Django's own resolution of the path fails the same way."""

    regex = "[^/]+"

    def to_python(self, value: str) -> str:
        raise LookupError("the token store is unavailable")

    def to_url(self, value: str) -> str:
        return value


def plain_ok(request: HttpRequest, **parameters: object) -> HttpResponse:
    return HttpResponse()


register_converter(FailingLookup, "spans_failing_lookup")
urlpatterns = [
    path("plain/invitations/<spans_failing_lookup:token>", plain_ok),
    path("plain/numbered/<int:token>", plain_ok),
    # The token is captured inside an include, as an API route's parameters are.
    path("plain/links/", include([path("<token>", plain_ok), path("<token>/accept", plain_ok)])),
]


def unique_violation() -> IntegrityError:
    """A database error as Django raises it: its own class, from the driver's error."""
    try:
        try:
            raise psycopg.errors.UniqueViolation(MESSAGE)
        except psycopg.Error as driver_error:
            raise IntegrityError(*driver_error.args) from driver_error
    except IntegrityError as error:
        return error


def recipients_refused() -> smtplib.SMTPRecipientsRefused:
    """A refusal as smtplib raises it: its args are a dict keyed by the address, and the
    server's reply quotes the address too."""
    reply = f"5.1.1 <{CANARY_EMAIL}>: Recipient address rejected".encode()
    try:
        raise smtplib.SMTPRecipientsRefused({CANARY_EMAIL: (550, reply)})
    except smtplib.SMTPRecipientsRefused as error:
        return error


@pytest.fixture
def exporter() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def tracer(exporter: InMemorySpanExporter) -> Iterator[trace.Tracer]:
    provider = telemetry.tracer_provider(SimpleSpanProcessor(exporter))
    yield provider.get_tracer(__name__)
    provider.shutdown()


def only_span(exporter: InMemorySpanExporter) -> ReadableSpan:
    [span] = exporter.get_finished_spans()
    assert_no_canary(span)
    return span


def assert_no_canary(span: ReadableSpan) -> None:
    exported = span.to_json(indent=None)
    assert CANARY_DIGITS not in exported and CANARY_LOCAL_PART not in exported


def exception_event(span: ReadableSpan) -> dict[str, object]:
    [event] = [event for event in span.events if event.name == "exception"]
    return dict(event.attributes or {})


# How the instrumentations use spans: the dbapi one with `start_as_current_span`, the
# Django one with `use_span` around a started span; code may also use a span itself.
SpanUse = Callable[[trace.Tracer], AbstractContextManager[object]]
SPAN_USES: dict[str, SpanUse] = {
    "start_as_current_span": lambda tracer: tracer.start_as_current_span("write"),
    "use_span": lambda tracer: trace.use_span(tracer.start_span("write"), end_on_exit=True),
    "span_as_context_manager": lambda tracer: tracer.start_span("write"),
}


def test_url_attributes_keep_the_path_without_the_query(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    started = {"http.url": f"https://app.example/api/v1/customers?{SEARCH}", "url.query": SEARCH}
    with tracer.start_as_current_span("GET", attributes=started) as span:
        span.set_attribute("http.target", f"/api/v1/customers?{SEARCH}")
        span.set_attribute("url.query", SEARCH)
        span.set_attributes(
            {
                "url.full": f"https://app.example/api/v1/customers?{SEARCH}#results",
                "url.path": "/api/v1/customers",
                "http.route": "api/v1/customers",
            }
        )

    assert dict(only_span(exporter).attributes or {}) == {
        "http.url": "https://app.example/api/v1/customers",
        "http.target": "/api/v1/customers",
        "url.full": "https://app.example/api/v1/customers",
        "url.path": "/api/v1/customers",
        "http.route": "api/v1/customers",
    }


@pytest.mark.urls(__name__)
def test_a_secret_path_parameter_is_shown_by_its_name(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    accept = f"/plain/links/{CANARY_TOKEN}/accept"
    started = {"http.url": f"https://app.example{accept}?{SEARCH}", "url.path": accept}
    with tracer.start_as_current_span("POST", attributes=started) as span:
        span.set_attribute("http.target", f"{accept}?{SEARCH}")
        span.set_attributes(
            {
                "url.full": f"https://app.example/plain/links/{CANARY_TOKEN}",
                "http.route": "plain/links/<token>/accept",
            }
        )

    finished = only_span(exporter)
    assert CANARY_TOKEN not in finished.to_json(indent=None)
    assert dict(finished.attributes or {}) == {
        "http.url": "https://app.example/plain/links/{token}/accept",
        "url.path": "/plain/links/{token}/accept",
        "http.target": "/plain/links/{token}/accept",
        "url.full": "https://app.example/plain/links/{token}",
        "http.route": "plain/links/<token>/accept",
    }


@pytest.mark.urls(__name__)
def test_a_url_under_a_script_prefix_is_resolved_without_it(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    """Behind a script prefix, a URL's path is the prefix and then the path the routes
    match (`request.path_info`)."""
    set_script_prefix("/intentguard/")
    try:
        url = f"https://app.example/intentguard/plain/links/{CANARY_TOKEN}"
        with tracer.start_as_current_span("GET", attributes={"http.url": url}):
            pass
    finally:
        clear_script_prefix()

    finished = only_span(exporter)
    assert CANARY_TOKEN not in finished.to_json(indent=None)
    assert dict(finished.attributes or {}) == {
        "http.url": "https://app.example/intentguard/plain/links/{token}"
    }


def test_a_path_no_route_matches_is_kept(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    with tracer.start_as_current_span("GET") as span:
        span.set_attributes(
            {"http.url": f"https://app.example/not/a/route?{SEARCH}", "url.path": "/not/a/route"}
        )

    assert dict(only_span(exporter).attributes or {}) == {
        "http.url": "https://app.example/not/a/route",
        "url.path": "/not/a/route",
    }


@pytest.mark.urls(__name__)
def test_a_path_that_fails_to_resolve_is_withheld(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    """Resolving the path fails as Django's own resolution does: the span still ends
    and is exported, without the path."""
    target = f"/plain/invitations/{CANARY_TOKEN}"
    started = {"http.url": f"https://app.example{target}", "url.path": target}
    with tracer.start_as_current_span("GET", attributes=started) as span:
        span.set_attribute("http.target", target)

    finished = only_span(exporter)
    assert CANARY_TOKEN not in finished.to_json(indent=None)
    assert dict(finished.attributes or {}) == {
        "http.url": "https://app.example/(path withheld)",
        "url.path": "(path withheld)",
        "http.target": "(path withheld)",
    }


@pytest.mark.urls(__name__)
def test_a_secret_whose_text_a_converter_changed_is_withheld(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    """The path holds `007` and the route's parameter is 7: which text to hide is not
    known, so the whole path is withheld."""
    with tracer.start_as_current_span("GET", attributes={"url.path": "/plain/numbered/007"}):
        pass

    assert dict(only_span(exporter).attributes or {}) == {"url.path": "(path withheld)"}


@pytest.mark.parametrize("use", SPAN_USES.values(), ids=SPAN_USES.keys())
def test_a_database_error_is_recorded_as_the_logs_show_it(
    tracer: trace.Tracer, exporter: InMemorySpanExporter, use: SpanUse
) -> None:
    with pytest.raises(IntegrityError), use(tracer):
        raise unique_violation()

    span = only_span(exporter)
    assert span.status.status_code is StatusCode.ERROR
    assert span.status.description == f"IntegrityError: {WITHHELD}"
    recorded = exception_event(span)
    assert recorded["exception.type"] == "django.db.utils.IntegrityError"
    assert recorded["exception.message"] == WITHHELD
    # The traceback render_exception logs: the frames, and what the database said.
    stacktrace = str(recorded["exception.stacktrace"])
    assert stacktrace.startswith("Traceback (most recent call last):\n")
    assert ", in unique_violation\n" in stacktrace
    assert f"psycopg.errors.UniqueViolation: {WITHHELD}" in stacktrace
    assert "The above exception was the direct cause of the following exception" in stacktrace
    assert stacktrace.endswith(f"django.db.utils.IntegrityError: {WITHHELD}")


def test_other_exceptions_are_recorded_as_the_sdk_records_them(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    with pytest.raises(RuntimeError), tracer.start_as_current_span("score"):
        raise RuntimeError("scorer unavailable")

    span = only_span(exporter)
    assert span.status.description == "RuntimeError: scorer unavailable"
    recorded = exception_event(span)
    assert recorded["exception.message"] == "scorer unavailable"
    stacktrace = str(recorded["exception.stacktrace"])
    assert stacktrace.startswith("Traceback (most recent call last):\n")
    assert ", in test_other_exceptions_are_recorded_as_the_sdk_records_them\n" in stacktrace
    assert stacktrace.endswith("RuntimeError: scorer unavailable\n")


def test_an_error_raised_from_a_database_error_keeps_only_its_own_message(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    with pytest.raises(RuntimeError), tracer.start_as_current_span("score"):
        raise RuntimeError("could not record the assessment") from unique_violation()

    span = only_span(exporter)
    assert span.status.description == "RuntimeError: could not record the assessment"
    recorded = exception_event(span)
    assert recorded["exception.message"] == "could not record the assessment"
    stacktrace = str(recorded["exception.stacktrace"])
    assert f"django.db.utils.IntegrityError: {WITHHELD}" in stacktrace
    assert stacktrace.endswith("RuntimeError: could not record the assessment")


def test_a_database_error_that_never_reached_the_server_is_withheld_too(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    with pytest.raises(TransactionManagementError), tracer.start_as_current_span("write"):
        raise TransactionManagementError(f"while writing {CANARY_PHONE}")

    span = only_span(exporter)
    assert span.status.description == "TransactionManagementError: (message withheld)"
    assert exception_event(span)["exception.message"] == "(message withheld)"


def test_a_status_set_while_handling_a_database_error_says_what_the_database_said(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    """`use_span` sets "Type: message" while it handles the error, even when it records
    no exception event; code that handles one may describe it too."""
    with (
        pytest.raises(IntegrityError),
        tracer.start_as_current_span("write", record_exception=False),
    ):
        raise unique_violation()
    with tracer.start_as_current_span("write") as span:
        try:
            raise unique_violation()
        except IntegrityError as error:
            span.set_status(StatusCode.ERROR, f"could not write: {error}")

    first, second = exporter.get_finished_spans()
    for finished in (first, second):
        assert_no_canary(finished)
        assert finished.status.description == f"IntegrityError: {WITHHELD}"
        assert not finished.events


@pytest.mark.parametrize("use", SPAN_USES.values(), ids=SPAN_USES.keys())
def test_an_smtp_error_is_recorded_by_its_type_and_reply_code(
    tracer: trace.Tracer, exporter: InMemorySpanExporter, use: SpanUse
) -> None:
    with pytest.raises(smtplib.SMTPRecipientsRefused), use(tracer):
        raise recipients_refused()

    span = only_span(exporter)
    assert span.status.description == f"SMTPRecipientsRefused: {REFUSED}"
    recorded = exception_event(span)
    assert recorded["exception.type"] == "smtplib.SMTPRecipientsRefused"
    assert recorded["exception.message"] == REFUSED
    stacktrace = str(recorded["exception.stacktrace"])
    assert ", in recipients_refused\n" in stacktrace
    assert stacktrace.endswith(f"smtplib.SMTPRecipientsRefused: {REFUSED}")


def test_an_error_raised_from_an_smtp_error_keeps_only_its_own_message(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    with pytest.raises(RuntimeError), tracer.start_as_current_span("invite"):
        raise RuntimeError("could not send the invitation") from recipients_refused()

    span = only_span(exporter)
    assert span.status.description == "RuntimeError: could not send the invitation"
    recorded = exception_event(span)
    assert recorded["exception.message"] == "could not send the invitation"
    stacktrace = str(recorded["exception.stacktrace"])
    assert f"smtplib.SMTPRecipientsRefused: {REFUSED}" in stacktrace
    assert stacktrace.endswith("RuntimeError: could not send the invitation")


def test_a_status_set_while_handling_an_smtp_error_gives_its_reply_code(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    with tracer.start_as_current_span("send") as span:
        try:
            raise recipients_refused()
        except smtplib.SMTPRecipientsRefused as error:
            span.set_status(StatusCode.ERROR, f"could not send: {error}")

    finished = only_span(exporter)
    assert finished.status.description == f"SMTPRecipientsRefused: {REFUSED}"
    assert not finished.events


def test_a_status_set_outside_an_error_keeps_its_description(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    with tracer.start_as_current_span("call") as span:
        span.set_status(Status(StatusCode.ERROR, "upstream timed out"))

    assert only_span(exporter).status.description == "upstream timed out"


def test_attributes_given_with_an_exception_cannot_bring_its_message_back(
    tracer: trace.Tracer, exporter: InMemorySpanExporter
) -> None:
    error = unique_violation()
    with tracer.start_as_current_span("write") as span:
        span.record_exception(error, attributes={"exception.message": str(error), "attempt": 2})

    recorded = exception_event(only_span(exporter))
    assert recorded["exception.message"] == WITHHELD
    assert recorded["attempt"] == 2
