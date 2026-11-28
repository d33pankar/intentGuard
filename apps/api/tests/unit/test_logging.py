"""How the log formatter renders exceptions (config/logging.py).

Every logger goes through it, including the ones this code does not call:
Procrastinate logs a failed job with its exception, and Django and django-structlog
log an error that escapes a view. A database error's message repeats the values
that failed (`DETAIL: Key (...)=(...)`, `Failing row contains (...)`), so the
formatter keeps its frames and shows its SQLSTATE and constraint instead. An SMTP
error's message names the recipient, so it shows its reply code instead.
"""

import json
import logging
import smtplib
import traceback
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

import psycopg
import pytest
import structlog
import uvicorn
from django.db import IntegrityError
from django.db.transaction import TransactionManagementError
from structlog.typing import ExcInfo

from intentguard.config.logging import configure_logging, render_exception

if TYPE_CHECKING:
    from conftest import RenderedLogs

log = structlog.get_logger("tests.logging")

CANARY_PHONE = "+14155550177"
CANARY_DIGITS = CANARY_PHONE.removeprefix("+")
MESSAGE = (
    'duplicate key value violates unique constraint "uniq_identifier_org_kind_value"\n'
    f"DETAIL:  Key (value_normalized)=({CANARY_PHONE}) already exists."
)


def exc_info(error: BaseException) -> ExcInfo:
    return type(error), error, error.__traceback__


def unique_violation() -> IntegrityError:
    """A database error as Django raises it: its own class, from the driver's error."""
    try:
        try:
            raise psycopg.errors.UniqueViolation(MESSAGE)
        except psycopg.Error as driver_error:
            raise IntegrityError(*driver_error.args) from driver_error
    except IntegrityError as error:
        return error


def test_other_exceptions_render_as_python_renders_them() -> None:
    try:
        raise RuntimeError("scorer unavailable")
    except RuntimeError as error:
        rendered = render_exception(exc_info(error))
        expected = "".join(traceback.format_exception(error)).removesuffix("\n")
    assert rendered == expected


def test_a_database_error_keeps_its_frames_and_sqlstate_but_not_its_message() -> None:
    rendered = render_exception(exc_info(unique_violation()))

    assert CANARY_DIGITS not in rendered and "DETAIL" not in rendered
    assert rendered.startswith("Traceback (most recent call last):\n")
    assert ", in unique_violation\n" in rendered
    assert "psycopg.errors.UniqueViolation: SQLSTATE 23505 (message withheld)" in rendered
    assert "The above exception was the direct cause of the following exception" in rendered
    assert rendered.endswith("django.db.utils.IntegrityError: SQLSTATE 23505 (message withheld)")


def test_an_error_raised_while_handling_one_keeps_its_own_message() -> None:
    try:
        try:
            raise unique_violation()
        except IntegrityError:
            raise RuntimeError("could not record the assessment")  # noqa: B904
    except RuntimeError as error:
        rendered = render_exception(exc_info(error))

    assert CANARY_DIGITS not in rendered
    assert "During handling of the above exception, another exception occurred" in rendered
    assert rendered.endswith("RuntimeError: could not record the assessment")


def test_a_database_error_inside_an_exception_group_is_withheld_too() -> None:
    try:
        raise ExceptionGroup("jobs failed", [unique_violation(), ValueError("bad input")])
    except ExceptionGroup as group:
        rendered = render_exception(exc_info(group))

    assert CANARY_DIGITS not in rendered
    assert "ExceptionGroup: jobs failed (2 sub-exceptions)" in rendered
    assert "django.db.utils.IntegrityError: SQLSTATE 23505 (message withheld)" in rendered
    assert "ValueError: bad input" in rendered


def test_a_cycle_in_the_chain_is_rendered_once() -> None:
    error = unique_violation()
    cause = error.__cause__
    assert cause is not None
    cause.__context__ = error  # a loop: the cause's context is the error it caused

    rendered = render_exception(exc_info(error))

    assert CANARY_DIGITS not in rendered
    assert rendered.count("IntegrityError: SQLSTATE 23505") == 1
    assert rendered.count("UniqueViolation: SQLSTATE 23505") == 1


def test_a_database_error_raised_while_handling_one_is_withheld_with_its_own_label() -> None:
    """Withholding covers every database error in the chain (safety). The label is the
    error's own: the one raised during the IntegrityError never reached the server."""
    try:
        try:
            raise unique_violation()
        except IntegrityError:
            raise TransactionManagementError(f"rollback failed for {CANARY_PHONE}")  # noqa: B904
    except TransactionManagementError as error:
        rendered = render_exception(exc_info(error))

    assert CANARY_DIGITS not in rendered
    assert "django.db.utils.IntegrityError: SQLSTATE 23505 (message withheld)" in rendered
    assert "During handling of the above exception, another exception occurred" in rendered
    assert rendered.endswith("django.db.transaction.TransactionManagementError: (message withheld)")


def test_a_database_error_that_never_reached_the_server_is_withheld_too() -> None:
    try:
        raise TransactionManagementError(f"while writing {CANARY_PHONE}")
    except TransactionManagementError as error:
        rendered = render_exception(exc_info(error))

    assert CANARY_DIGITS not in rendered
    assert rendered.endswith("django.db.transaction.TransactionManagementError: (message withheld)")


def test_rendered_logs_show_an_exception_message_a_records_message_lacks(
    rendered_logs: RenderedLogs, caplog: pytest.LogCaptureFixture
) -> None:
    """A structlog record's message carries `exc_info=True`, not the exception: a leak
    test that reads records' messages never sees an exception's text. The shared fixture
    holds the lines the configured formatter writes, traceback included."""
    try:
        raise RuntimeError(f"scorer failed on {CANARY_PHONE}")
    except RuntimeError:
        log.exception("scoring_failed")

    assert f"RuntimeError: scorer failed on {CANARY_PHONE}" in rendered_logs.text
    assert [event["event"] for event in rendered_logs.events] == ["scoring_failed"]
    [record] = [r for r in caplog.records if r.name == "tests.logging"]
    assert CANARY_DIGITS not in f"{record.getMessage()} {record.msg!r} {record.args!r}"


def test_rendered_logs_withhold_what_the_configured_formatter_withholds(
    rendered_logs: RenderedLogs,
) -> None:
    try:
        raise unique_violation()
    except IntegrityError:
        log.exception("write_failed")

    assert "write_failed" in rendered_logs.text
    assert CANARY_DIGITS not in rendered_logs.text and "DETAIL" not in rendered_logs.text
    assert "django.db.utils.IntegrityError: SQLSTATE 23505 (message withheld)" in rendered_logs.text


# ---- SMTP errors ----------------------------------------------------------------------

CANARY_EMAIL = "canary.recipient@example.org"
CANARY_LOCAL_PART = CANARY_EMAIL.partition("@")[0]
REFUSAL = "smtplib.SMTPRecipientsRefused: SMTP reply 550 (message withheld)"


def recipients_refused() -> smtplib.SMTPRecipientsRefused:
    """A refusal as smtplib raises it: its args are a dict keyed by the address, and the
    server's reply quotes the address too."""
    reply = f"5.1.1 <{CANARY_EMAIL}>: Recipient address rejected".encode()
    try:
        raise smtplib.SMTPRecipientsRefused({CANARY_EMAIL: (550, reply)})
    except smtplib.SMTPRecipientsRefused as error:
        return error


def refused_alone() -> BaseException:
    return recipients_refused()


def raised_from_a_refusal() -> BaseException:
    try:
        raise RuntimeError("could not send the invitation") from recipients_refused()
    except RuntimeError as error:
        return error


def raised_while_handling_a_refusal() -> BaseException:
    try:
        try:
            raise recipients_refused()
        except smtplib.SMTPRecipientsRefused:
            raise RuntimeError("could not send the invitation")  # noqa: B904
    except RuntimeError as error:
        return error


def a_refusal_in_a_group() -> BaseException:
    try:
        raise ExceptionGroup("emails failed", [recipients_refused(), ValueError("bad template")])
    except ExceptionGroup as group:
        return group


PLACEMENTS: dict[str, Callable[[], BaseException]] = {
    "alone": refused_alone,
    "as-the-cause": raised_from_a_refusal,
    "as-the-context": raised_while_handling_a_refusal,
    "in-an-exception-group": a_refusal_in_a_group,
}


@pytest.mark.parametrize("raised", PLACEMENTS.values(), ids=PLACEMENTS.keys())
def test_an_smtp_error_shows_its_type_and_reply_code_wherever_it_sits(
    raised: Callable[[], BaseException],
) -> None:
    rendered = render_exception(exc_info(raised()))

    assert CANARY_LOCAL_PART not in rendered
    assert REFUSAL in rendered
    assert ", in recipients_refused\n" in rendered  # its frames stay


def test_the_error_that_carries_a_refusal_keeps_its_own_message() -> None:
    rendered = render_exception(exc_info(raised_from_a_refusal()))

    assert CANARY_LOCAL_PART not in rendered
    assert "The above exception was the direct cause of the following exception" in rendered
    assert rendered.endswith("RuntimeError: could not send the invitation")


@pytest.mark.parametrize(
    ("error", "last_line"),
    [
        (
            smtplib.SMTPDataError(554, f"5.7.1 <{CANARY_EMAIL}>: rejected".encode()),
            "smtplib.SMTPDataError: SMTP reply 554 (message withheld)",
        ),
        (
            smtplib.SMTPSenderRefused(553, b"5.7.1 sender rejected", CANARY_EMAIL),
            "smtplib.SMTPSenderRefused: SMTP reply 553 (message withheld)",
        ),
        (
            smtplib.SMTPServerDisconnected(f"lost the server while sending to {CANARY_EMAIL}"),
            "smtplib.SMTPServerDisconnected: (message withheld)",
        ),
    ],
    ids=["data-error", "sender-refused", "disconnected"],
)
def test_every_smtp_error_is_withheld_with_its_reply_code_if_it_has_one(
    error: smtplib.SMTPException, last_line: str
) -> None:
    try:
        raise error
    except smtplib.SMTPException as raised:
        rendered = render_exception(exc_info(raised))

    assert CANARY_LOCAL_PART not in rendered
    assert rendered.startswith("Traceback (most recent call last):\n")
    assert rendered.endswith(last_line)


def test_rendered_logs_withhold_an_smtp_errors_message(rendered_logs: RenderedLogs) -> None:
    try:
        raise recipients_refused()
    except smtplib.SMTPRecipientsRefused:
        log.exception("invitation_email_failed")

    assert "invitation_email_failed" in rendered_logs.text
    assert REFUSAL in rendered_logs.text
    assert CANARY_LOCAL_PART not in rendered_logs.text


# ---- uvicorn's own loggers ------------------------------------------------------------

LOGGERS_UVICORN_CONFIGURES = ("uvicorn", "uvicorn.error", "uvicorn.access")
# Loggers that write values or credentials at DEBUG: SQL with its parameters, template
# contexts, each signed request with its headers (a session token among them).
VALUE_LOGGERS = (
    "django.db.backends",
    "django.template",
    "botocore",
    "boto3",
    "s3transfer",
    "urllib3",
)


# The HTTP libraries and the vendors' SDKs an LLM call goes through (ADR-0036, slice 4.11).
QUIET_SDK_LOGGERS = (
    "httpx",
    "httpcore",
    "httpx2",
    "httpcore2",
    "anthropic",
    "google_genai",
    "google.genai",
)


@pytest.fixture
def logging_as_configured() -> Iterator[None]:
    """Puts back what uvicorn's logging setup and `configure_logging` change: the root
    handler and level, the uvicorn loggers, the levels of the loggers that write values
    or credentials at DEBUG, and structlog's configuration."""
    root = logging.getLogger()
    root_handlers, root_level = list(root.handlers), root.level
    loggers = [
        logging.getLogger(name)
        for name in (*LOGGERS_UVICORN_CONFIGURES, *VALUE_LOGGERS, *QUIET_SDK_LOGGERS)
    ]
    saved = [(logger, list(logger.handlers), logger.propagate, logger.level) for logger in loggers]
    structlog_config = structlog.get_config()
    try:
        yield
    finally:
        root.handlers[:] = root_handlers
        root.setLevel(root_level)
        for logger, handlers, propagate, level in saved:
            logger.handlers[:] = handlers
            logger.propagate = propagate
            logger.setLevel(level)
        structlog.configure(**structlog_config)


@pytest.mark.usefixtures("logging_as_configured")
def test_uvicorn_logs_an_escaped_exception_through_the_root_formatter(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """uvicorn logs an exception that escapes the app (one raised while a streaming
    response's body is sent, say) to "uvicorn.error". uvicorn configures its loggers
    before it imports the app, whose settings then call `configure_logging`; left as
    uvicorn configures them, its handler would print the database error's message."""
    uvicorn.Config("intentguard.config.asgi:application", access_log=False)  # --no-access-log
    configure_logging(fmt="json", level="INFO")

    try:
        raise unique_violation()
    except IntegrityError as error:
        # As uvicorn's HTTP protocols log it (`RequestResponseCycle.run_asgi`).
        logging.getLogger("uvicorn.error").error("Exception in ASGI application\n", exc_info=error)

    printed = capsys.readouterr()
    assert CANARY_DIGITS not in printed.out + printed.err and "DETAIL" not in printed.err
    assert printed.out == ""
    [line] = printed.err.splitlines()
    event = json.loads(line)
    assert (event["logger"], event["level"]) == ("uvicorn.error", "error")
    assert event["exception"].endswith(
        "django.db.utils.IntegrityError: SQLSTATE 23505 (message withheld)"
    )
    # The access log stays off: joining the root handler would bring it back, query and all.
    assert not logging.getLogger("uvicorn.access").hasHandlers()


# ---- Loggers that write values or credentials at DEBUG --------------------------------


@pytest.mark.usefixtures("logging_as_configured")
@pytest.mark.parametrize(
    ("level", "kept_at"),
    [("DEBUG", logging.INFO), ("INFO", logging.INFO), ("WARNING", logging.WARNING)],
)
def test_loggers_that_write_values_at_debug_stay_at_info_or_log_level(
    level: str, kept_at: int
) -> None:
    """LOG_LEVEL=DEBUG leaves them at INFO (integration/test_debug_logging.py shows what
    they would print); a stricter LOG_LEVEL is not loosened for them, since a logger's
    own level decides what reaches the root handler."""
    configure_logging(fmt="json", level=level)

    levels = {name: logging.getLogger(name).level for name in VALUE_LOGGERS}
    assert levels == dict.fromkeys(VALUE_LOGGERS, kept_at)


@pytest.mark.usefixtures("logging_as_configured")
@pytest.mark.parametrize("level", ["DEBUG", "INFO"])
def test_the_vendors_sdks_and_their_http_libraries_write_no_request_lines(level: str) -> None:
    """The SDKs log request options (the transcript) and headers (the key) at DEBUG, and
    their request lines at INFO: they stay at WARNING with their children, as httpx does."""
    configure_logging(fmt="json", level=level)

    for name in (
        "anthropic",
        "anthropic._base_client",
        "google_genai",
        "google_genai.models",
        "google_genai._api_client",
        "httpx2",
        "httpcore2",
        "httpcore2.http11",
    ):
        assert logging.getLogger(name).getEffectiveLevel() == logging.WARNING, name
        assert not logging.getLogger(name).isEnabledFor(logging.INFO), name


@pytest.mark.usefixtures("logging_as_configured")
@pytest.mark.parametrize("level", ["DEBUG", "INFO"])
def test_httpx_and_httpcore_write_no_request_lines(level: str) -> None:
    """At DEBUG httpcore logs each request's headers and the bytes it sends and
    receives (an LLM provider's key, the transcript), and at INFO httpx logs each request
    line, its path the organization's choice (ADR-0036): both stay at WARNING, their
    children with them."""
    configure_logging(fmt="json", level=level)

    for name in ("httpx", "httpcore", "httpcore.http11", "httpcore.connection"):
        assert logging.getLogger(name).getEffectiveLevel() == logging.WARNING, name
        assert not logging.getLogger(name).isEnabledFor(logging.INFO), name


@pytest.mark.usefixtures("logging_as_configured")
def test_botocore_writes_no_debug_lines_under_debug() -> None:
    """At DEBUG "botocore.auth" logs each request it signs in canonical form and
    "botocore.endpoint" each prepared request, both with their headers, the session
    token of temporary credentials (X-Amz-Security-Token) among them. They inherit the
    level `configure_logging` gives "botocore"."""
    configure_logging(fmt="json", level="DEBUG")

    assert logging.getLogger("botocore").level == logging.INFO
    assert not logging.getLogger("botocore.auth").isEnabledFor(logging.DEBUG)
    assert not logging.getLogger("botocore.endpoint").isEnabledFor(logging.DEBUG)
