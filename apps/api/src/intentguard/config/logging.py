"""structlog configuration shared by the API, the worker and the commands.

Django's own LOGGING_CONFIG is disabled; everything flows through structlog's
stdlib formatter so third-party loggers render the same way.

Exceptions render as Python prints them, except database and SMTP errors. A
database error's message repeats the values that failed (`DETAIL: Key (org_id,
kind, value_normalized)=(..., phone, +91...)`, `Failing row contains (...)`), so it
shows its SQLSTATE and constraint instead; an SMTP error's names the recipient (a
refusal's args are a dict keyed by the address), so it shows its reply code. The
formatter does this for every logger, including the ones this code does not call:
Procrastinate logs a failed job with its exception, Django and django-structlog log
an error that escapes a view, and uvicorn one that escapes the app (its loggers are
routed to the root handler for this).

Django's own lines about a 4xx or 5xx response name its path, which may hold a secret
(a token); the formatter shows that as the request log lines do. The loggers that print
values or credentials at DEBUG stay at INFO (`VALUE_LOGGERS`): Django's, which print SQL
with its parameters and template contexts; botocore's, which print each signed request
with its headers, the session token of temporary credentials among them; and boto3's,
s3transfer's and urllib3's, which print object keys (an inbox file's name). httpx and
httpcore, which print an LLM provider's request headers (its key) and bodies at DEBUG and
each request line at INFO, stay at WARNING (`QUIET_LOGGERS`).

Django's dispatcher logs a receiver that fails in `Signal.send_robust` with the
exception's message and traceback (`django.dispatch`), and a receiver's error may repeat
a row's values: the line keeps the receiver's name and the exception's type alone
(`RobustSignalFailures`). The retention purge sends `text_purged` that way.
"""

from __future__ import annotations

import logging
import textwrap
import traceback
from collections.abc import Iterator
from typing import Literal

import structlog
from django.http import HttpRequest
from structlog.typing import EventDict, ExcInfo, WrappedLogger

from intentguard.core.db import database_error_summary, is_database_error
from intentguard.core.mail import is_smtp_error, smtp_error_summary
from intentguard.core.request_logging import hide_secret_parameters

# What Python prints between chained exceptions (see `traceback.format_exception`).
_CAUSE = "\nThe above exception was the direct cause of the following exception:\n\n"
_CONTEXT = "\nDuring handling of the above exception, another exception occurred:\n\n"

# uvicorn configures its loggers before it imports the app, so before this runs (in
# `Config.__init__`, and again in each reload or worker process). "uvicorn" keeps a
# handler of its own and does not propagate, and "uvicorn.error", where uvicorn logs an
# exception that escapes the app, propagates only that far: both hand their records to
# the root handler instead. "uvicorn.access" is left alone and off (`--no-access-log`):
# its lines carry the query string, which joining the root handler would bring back.
UVICORN_LOGGERS = ("uvicorn", "uvicorn.error")

# Loggers that write values or credentials at DEBUG (ADR-0015), kept at INFO or
# LOG_LEVEL if that is higher. Under DEBUG=True the debug cursor logs every statement
# with its parameters on "django.db.backends" (a transcript, a phone); the template
# engine logs a variable it fails to resolve with an exception that repeats the whole
# context (a mail's recipient and password reset link); botocore logs each signed
# request's canonical form ("botocore.auth") and headers ("botocore.endpoint"), the
# session token of temporary credentials (a deployment's task role) among them; boto3,
# s3transfer and urllib3 (each request's line, its path the object's key) log keys, and
# an inbox file's key is its name, which may carry a number (ADR-0027).
# `connection.queries` and `CaptureQueriesContext` read the debug cursor's
# `queries_log`, not its logger.
VALUE_LOGGERS = (
    "django.db.backends",
    "django.template",
    "botocore",
    "boto3",
    "s3transfer",
    "urllib3",
)
# Loggers kept at WARNING (or LOG_LEVEL if higher): httpx and httpcore, through which an
# LLM scorer reaches its provider (ADR-0036), log each request's headers and the bytes they
# send and receive at DEBUG (the provider's key in `Authorization`, the transcript), and
# httpx logs every request line at INFO (`POST <url>`, a path the organization chose). So do
# the vendors' SDKs and the HTTP library they run on (slice 4.11): `anthropic` logs its
# request options, the transcript among them, at DEBUG (and switches itself on from
# `ANTHROPIC_LOG`: `scoring.llm.sdk.quiet_sdk_loggers` holds it down again after its import),
# `google_genai` its requests and retries, `httpx2` and `httpcore2` what httpx and httpcore do.
QUIET_LOGGERS = (
    "httpx",
    "httpcore",
    "anthropic",
    "google_genai",
    "google.genai",
    "httpx2",
    "httpcore2",
)


class RobustSignalFailures(logging.Filter):
    """`django.dispatch`'s line about a receiver that failed in `send_robust`, reduced to
    the receiver's name and the exception's type: no message, no traceback."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 2 and isinstance(args[1], BaseException):
            record.args = (args[0], type(args[1]).__name__)
            record.exc_info = None
            record.exc_text = None
        return True


def configure_logging(*, fmt: Literal["console", "json"], level: str) -> None:
    timestamper = structlog.processors.TimeStamper(fmt="iso", utc=True)
    shared: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        timestamper,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.UnicodeDecoder(),
    ]
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    renderer: structlog.types.Processor
    if fmt == "json":
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer()
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=[*shared, hide_request_secrets],
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.ExceptionRenderer(render_exception),
            renderer,
        ],
    )
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in UVICORN_LOGGERS:
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers[:] = []
        uvicorn_logger.propagate = True
    for noisy in ("django.utils.autoreload", "watchfiles"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # A logger's own level, not the root's, filters what reaches the root handler.
    for name in VALUE_LOGGERS:
        logging.getLogger(name).setLevel(max(logging.INFO, root.level))
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(max(logging.WARNING, root.level))
    dispatch = logging.getLogger("django.dispatch")
    if not any(isinstance(f, RobustSignalFailures) for f in dispatch.filters):
        dispatch.addFilter(RobustSignalFailures())


def hide_request_secrets(
    logger: WrappedLogger, method_name: str, event_dict: EventDict
) -> EventDict:
    """Django logs each 4xx and 5xx response as "<reason>: <path>", with the request on
    the record (`log_response`): a secret path parameter there shows as its name, as in
    the request log lines (core/request_logging.py)."""
    request = getattr(event_dict.get("_record"), "request", None)
    event = event_dict.get("event")
    if isinstance(request, HttpRequest) and isinstance(event, str):
        event_dict["event"] = hide_secret_parameters(event, request)
    return event_dict


def render_exception(exc_info: ExcInfo) -> str:
    """The traceback of `exc_info` as Python prints it, except that each error in it
    whose message is withheld (`is_withheld`) shows its type and what can be said
    about it instead: a database error's SQLSTATE and constraint, an SMTP error's
    reply code."""
    error = exc_info[1]
    if involves_withheld_error(error):
        lines: Iterator[str] = _withholding(error, set())
    else:
        lines = iter(traceback.format_exception(*exc_info))
    return "".join(lines).removesuffix("\n")


def is_withheld(error: BaseException) -> bool:
    """Whether `error`'s message is never rendered, in logs or spans: a database error's
    repeats the values that failed, and an SMTP error's names the recipient."""
    return is_database_error(error) or is_smtp_error(error)


def involves_withheld_error(error: BaseException) -> bool:
    """Whether an error whose message is withheld appears anywhere in `error`'s chain:
    `error` itself, what it was raised from or during, or a member of a group among
    them. Safety, not labelling: whichever links they are, their messages are withheld."""
    return _involves_withheld_error(error, set())


def withheld_message(error: BaseException) -> str:
    """What a withheld message is replaced with: what the database said about a
    database error, an SMTP error's reply code."""
    said = database_error_summary(error) if is_database_error(error) else smtp_error_summary(error)
    return f"{said} (message withheld)" if said else "(message withheld)"


def _involves_withheld_error(error: BaseException, seen: set[int]) -> bool:
    """Whether `error`, what it was raised from or during, or a member of a group
    among them is an error whose message is withheld."""
    if id(error) in seen:
        return False
    seen.add(id(error))
    related = [error.__cause__, error.__context__]
    if isinstance(error, BaseExceptionGroup):
        related.extend(error.exceptions)
    return is_withheld(error) or any(
        other is not None and _involves_withheld_error(other, seen) for other in related
    )


def _withholding(error: BaseException, seen: set[int]) -> Iterator[str]:
    """`traceback.format_exception`'s lines without withheld messages. The members of
    an exception group follow it, numbered and indented."""
    for separator, link in _chain(error, seen):
        yield separator
        if link.__traceback__ is not None:
            yield "Traceback (most recent call last):\n"
            yield from traceback.format_tb(link.__traceback__)
        if is_withheld(link):
            yield _withheld_line(link)
        else:
            yield from traceback.format_exception_only(link)
        if isinstance(link, BaseExceptionGroup):
            for number, member in enumerate(link.exceptions, start=1):
                yield f"  +---------------- {number} ----------------\n"
                yield textwrap.indent("".join(_withholding(member, seen)), "  | ")


def _chain(error: BaseException, seen: set[int]) -> list[tuple[str, BaseException]]:
    """`error` and the exceptions it was raised from or during, innermost first as
    Python prints them, each with the separator printed before it."""
    links: list[tuple[str, BaseException]] = []
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        separator, earlier = "", None
        if current.__cause__ is not None:
            separator, earlier = _CAUSE, current.__cause__
        elif current.__context__ is not None and not current.__suppress_context__:
            separator, earlier = _CONTEXT, current.__context__
        if earlier is not None and id(earlier) in seen:
            separator, earlier = "", None
        links.append((separator, current))
        current = earlier
    return links[::-1]


def _withheld_line(error: BaseException) -> str:
    """A withheld error's last traceback line: its type and what can be said about it."""
    return f"{type(error).__module__}.{type(error).__qualname__}: {withheld_message(error)}\n"
