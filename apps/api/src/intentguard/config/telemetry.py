"""OpenTelemetry setup. Vendor-neutral: OTLP over HTTP to whatever collector
`OTEL_EXPORTER_OTLP_ENDPOINT` points at (local Grafana LGTM, Logfire, ...).

Spans follow the logging privacy rule (config/logging.py):

- An exception is recorded as the logs show it. A database error's message repeats
  the values that failed (Postgres' DETAIL line quotes the key or the whole row), and
  an SMTP error's names the recipient. So when one is in an exception's chain, the
  exception event carries the traceback `render_exception` logs; such an error's
  message is what the database said (SQLSTATE and constraint) or the SMTP reply code,
  and so is the span status the SDK words as "Type: message".
- URL attributes keep the path without the query string, where a customer search
  sends a phone, email or name (`GET /api/v1/customers?q=...`). A secret path
  parameter (a `{token}`, say) shows as its name, as in the request log lines
  (core/request_logging.py). The path is resolved to find it, and a path whose
  resolution fails is withheld.

The SDK records an exception from the exception object, inside `trace.use_span` and
`Span.__exit__`; an exporter only ever sees the strings it rendered, with the DETAIL
line or the recipient already in them. So the provider hands out spans that clean
what they are given before the SDK stores it: each SDK span is wrapped through the
public API (`trace.Tracer`, `trace.Span`). Nothing in the SDK or the instrumentations
is patched.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, override
from urllib.parse import unquote, urlsplit

from django.urls import get_script_prefix
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.semconv.attributes.exception_attributes import (
    EXCEPTION_MESSAGE,
    EXCEPTION_STACKTRACE,
)
from opentelemetry.trace import Link, SpanContext, SpanKind, Status, StatusCode

from intentguard.config.env import env
from intentguard.config.logging import (
    involves_withheld_error,
    is_withheld,
    render_exception,
    withheld_message,
)
from intentguard.core.request_logging import secret_parameters, shown_path

if TYPE_CHECKING:
    from types import TracebackType

    from opentelemetry.context import Context
    from opentelemetry.sdk.trace import SpanProcessor
    from opentelemetry.util.types import Attributes, AttributeValue

# Attributes holding a URL or a request target, in whichever semantic conventions the
# instrumentation speaks (`OTEL_SEMCONV_STABILITY_OPT_IN`): `http.url` and `http.target`
# (the default), `url.full` (stable). `url.path` holds the decoded path alone, and
# `url.query` nothing but the query.
URL_ATTRIBUTES = frozenset({"http.url", "http.target", "url.full"})
PATH_ATTRIBUTES = frozenset({"url.path"})
QUERY_ATTRIBUTES = frozenset({"url.query"})


def shown_attributes(attributes: Attributes) -> dict[str, AttributeValue]:
    """`attributes` as a span keeps them: each URL cut back to its path, a secret path
    parameter in a URL or a path shown as its name, and the query attributes dropped."""
    return {
        key: _shown(key, value)
        for key, value in (attributes or {}).items()
        if key not in QUERY_ATTRIBUTES
    }


def _shown(key: str, value: AttributeValue) -> AttributeValue:
    if not isinstance(value, str):
        return value
    if key in PATH_ATTRIBUTES:
        return _shown_path(value, decoded=value, path_info=value)
    if key in URL_ATTRIBUTES:
        url = urlsplit(value)
        decoded = unquote(url.path)
        # Behind a script prefix, the routes match what follows it (`request.path_info`).
        path_info = "/" + decoded.removeprefix(get_script_prefix())
        path = _shown_path(url.path, decoded=decoded, path_info=path_info)
        return url._replace(path=path, query="", fragment="").geturl()
    return value


def _shown_path(path: str, *, decoded: str, path_info: str) -> str:
    """`path` as it is when the route `path_info` resolves to has no secret parameter;
    otherwise `decoded`, escaped, with each secret shown as its name, or withheld."""
    secrets = secret_parameters(path_info)
    if secrets is not None and not secrets:
        return path
    return shown_path(decoded, secrets)


def exception_attributes(exception: BaseException) -> dict[str, str]:
    """What the exception event shows in place of the SDK's rendering when an error
    whose message is withheld (a database or SMTP error) is anywhere in `exception`'s
    chain: the traceback the logs show, and for such an error what can be said about
    it instead of its message. Anything else is recorded as the SDK records it."""
    if not involves_withheld_error(exception):
        return {}
    shown = {
        EXCEPTION_STACKTRACE: render_exception(
            (type(exception), exception, exception.__traceback__)
        )
    }
    if is_withheld(exception):
        shown[EXCEPTION_MESSAGE] = withheld_message(exception)
    return shown


def describe(error: BaseException) -> str:
    """A span status description for `error`, worded as the SDK words it ("Type:
    message"), with a database or SMTP error's message withheld."""
    message = withheld_message(error) if is_withheld(error) else str(error)
    return f"{type(error).__name__}: {message}"


class PrivateSpan(trace.Span):
    """An SDK span whose URL attributes, exceptions and error statuses follow the
    logging privacy rule. The instrumentations read SDK-only attributes such as
    `kind`; those are the wrapped span's."""

    def __init__(
        self, span: trace.Span, *, record_exception: bool, set_status_on_exception: bool
    ) -> None:
        self._span = span
        self._record_exception = record_exception
        self._set_status_on_exception = set_status_on_exception

    def __getattr__(self, name: str) -> object:
        if name.startswith("__") or name == "_span":
            raise AttributeError(name)
        return getattr(self._span, name)

    @override
    def end(self, end_time: int | None = None) -> None:
        self._span.end(end_time)

    @override
    def get_span_context(self) -> SpanContext:
        return self._span.get_span_context()

    @override
    def set_attributes(self, attributes: Mapping[str, AttributeValue]) -> None:
        self._span.set_attributes(shown_attributes(attributes))

    @override
    def set_attribute(self, key: str, value: AttributeValue) -> None:
        for kept, kept_value in shown_attributes({key: value}).items():
            self._span.set_attribute(kept, kept_value)

    @override
    def add_event(
        self, name: str, attributes: Attributes = None, timestamp: int | None = None
    ) -> None:
        self._span.add_event(name, attributes, timestamp)

    @override
    def add_link(self, context: SpanContext, attributes: Attributes = None) -> None:
        self._span.add_link(context, attributes)

    @override
    def update_name(self, name: str) -> None:
        self._span.update_name(name)

    @override
    def is_recording(self) -> bool:
        return self._span.is_recording()

    @override
    def set_status(self, status: Status | StatusCode, description: str | None = None) -> None:
        """`use_span` describes the error it is handling ("Type: message") from inside
        its handler, whether or not it records the exception, and so may code that
        handles one: while a database or SMTP error is being handled, an error
        description is what can be said about it (`describe`)."""
        if isinstance(status, StatusCode):
            status = Status(status, description)
        handled = sys.exception()
        if status.description is not None and handled is not None and is_withheld(handled):
            status = Status(status.status_code, describe(handled))
        self._span.set_status(status)

    @override
    def record_exception(
        self,
        exception: BaseException,
        attributes: Attributes = None,
        timestamp: int | None = None,
        escaped: bool = False,
    ) -> None:
        shown = {**(attributes or {}), **exception_attributes(exception)}
        self._span.record_exception(exception, shown, timestamp, escaped)

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """What the SDK span does when used as a context manager: record the error
        that ends it, as the flags it was started with say, and end it."""
        if exc_val is not None and self.is_recording():
            if self._record_exception:
                self.record_exception(exc_val, escaped=True)
            if self._set_status_on_exception:
                self._span.set_status(Status(StatusCode.ERROR, describe(exc_val)))
        self.end()


class PrivateTracer(trace.Tracer):
    """An SDK tracer whose spans are `PrivateSpan`s."""

    def __init__(self, tracer: trace.Tracer) -> None:
        self._tracer = tracer

    @override
    def start_span(
        self,
        name: str,
        context: Context | None = None,
        kind: SpanKind = SpanKind.INTERNAL,
        attributes: Attributes = None,
        links: Sequence[Link] | None = None,
        start_time: int | None = None,
        record_exception: bool = True,
        set_status_on_exception: bool = True,
    ) -> trace.Span:
        span = self._tracer.start_span(
            name,
            context,
            kind,
            shown_attributes(attributes),
            links,
            start_time,
            record_exception,
            set_status_on_exception,
        )
        return PrivateSpan(
            span, record_exception=record_exception, set_status_on_exception=set_status_on_exception
        )

    # The instrumentations use it in `with` statements. The API's own decorator, which
    # also times `async def` functions when used as one, is private (opentelemetry.util).
    @override
    @contextmanager
    def start_as_current_span(  # type: ignore[override]
        self,
        name: str,
        context: Context | None = None,
        kind: SpanKind = SpanKind.INTERNAL,
        attributes: Attributes = None,
        links: Sequence[Link] | None = None,
        start_time: int | None = None,
        record_exception: bool = True,
        set_status_on_exception: bool = True,
        end_on_exit: bool = True,
    ) -> Iterator[trace.Span]:
        span = self.start_span(
            name,
            context,
            kind,
            attributes,
            links,
            start_time,
            record_exception,
            set_status_on_exception,
        )
        with trace.use_span(
            span,
            end_on_exit=end_on_exit,
            record_exception=record_exception,
            set_status_on_exception=set_status_on_exception,
        ) as current:
            yield current


class PrivateTracerProvider(TracerProvider):
    """The SDK's provider, handing out `PrivateTracer`s."""

    @override
    def get_tracer(
        self,
        instrumenting_module_name: str,
        instrumenting_library_version: str | None = None,
        schema_url: str | None = None,
        attributes: Attributes = None,
    ) -> trace.Tracer:
        return PrivateTracer(
            super().get_tracer(
                instrumenting_module_name, instrumenting_library_version, schema_url, attributes
            )
        )


def tracer_provider(processor: SpanProcessor) -> TracerProvider:
    """The provider `setup_telemetry` installs, sending finished spans to `processor`."""
    provider = PrivateTracerProvider(
        resource=Resource.create({"service.name": env.otel_service_name})
    )
    provider.add_span_processor(processor)
    return provider


def instrument(provider: TracerProvider) -> None:
    from opentelemetry.instrumentation.django import DjangoInstrumentor
    from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor

    DjangoInstrumentor().instrument(tracer_provider=provider)
    PsycopgInstrumentor().instrument(tracer_provider=provider)


def uninstrument() -> None:
    from opentelemetry.instrumentation.django import DjangoInstrumentor
    from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor

    DjangoInstrumentor().uninstrument()
    PsycopgInstrumentor().uninstrument()


def setup_telemetry() -> None:
    """Traces, and the metrics a process registers (the worker's, slice 3.4), exported
    over OTLP to `OTEL_EXPORTER_OTLP_ENDPOINT` when `OTEL_ENABLED`."""
    if not env.otel_enabled:
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = tracer_provider(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    instrument(provider)
    _setup_metrics()


METRICS_INTERVAL_MS = 15_000  # how often instruments are read and sent


# The only attributes a metric may carry (ADR-0015): never an organization, a customer
# or a file.
METRIC_ATTRIBUTES = frozenset({"task", "outcome", "queue", "status"})


def meter_provider(reader: MetricReader) -> MeterProvider:
    """The provider `setup_telemetry` installs: IntentGuard's own instruments, with the
    allowed attributes only, and nothing an instrumentation library might add."""
    from opentelemetry.sdk.metrics.view import DropAggregation, View

    return MeterProvider(
        resource=Resource.create({"service.name": env.otel_service_name}),
        metric_readers=[reader],
        views=[
            View(instrument_name="intentguard.*", attribute_keys=set(METRIC_ATTRIBUTES)),
            View(instrument_name="*", aggregation=DropAggregation()),
        ],
    )


def _setup_metrics() -> None:
    from opentelemetry import metrics
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader

    reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(), export_interval_millis=METRICS_INTERVAL_MS
    )
    metrics.set_meter_provider(meter_provider(reader))
