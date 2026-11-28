"""allauth's emails fail to send without a 500 and without an address in the logs.

Password reset, the mail to an address no account has and email verification are sent
through the account adapter's `send_mail` (accounts/adapter.py), and what a mail backend
raises while sending may name the recipient. An SMTP refusal names it twice over:
`SMTPRecipientsRefused`'s args are a dict keyed by the address, and the server's reply
quotes it too. Django's SMTP backend refuses an address it cannot put in an envelope
with a ValueError that repeats it, before it asks the server to take the mail: an ASCII
control character in a quoted local part, which Django's EmailValidator, and so
allauth's EmailField, accepts. An API backend's error may carry the provider's reply. So a send
that fails is logged as `account_email_failed` with the error's type and reply code,
and allauth answers as it does when the mail goes out, as it would if a relay accepted
the mail and bounced it later. A mail that fails to render still fails the request.

The mail goes through Django's SMTP backend (the test settings swap it for locmem) to
`SMTPServer`, a fake that stands in for `smtplib.SMTP`. The routes are driven as the
web app drives them: a browser whose writes Django checks for CSRF, primed with the
token from GET /api/v1/csrf. Every address here contains "canary"; no log line may.
"""

from __future__ import annotations

import email
import email.policy
import re
import smtplib
from collections.abc import Callable, Sequence
from email.message import EmailMessage as ReceivedMail
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

import pytest
from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.models import EmailAddress
from allauth.core.context import request_context
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.core.mail.backends.base import BaseEmailBackend
from django.test import Client, RequestFactory
from pytest_django import Settings

from intentguard.accounts.adapter import AccountAdapter
from intentguard.accounts.models import User

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse as Response

    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

JSON = "application/json"
BASE = "/api/auth/browser/v1"
PASSWORD_REQUEST = f"{BASE}/auth/password/request"
PASSWORD = "correct-horse-battery-staple"
CANARY = "canary"  # in every address below, and in no log line
KNOWN = "canary.known@example.org"
UNKNOWN = "canary.unknown@example.org"
ADDED = "canary.added@example.org"
# A quoted local part that starts with U+0001. Django's EmailValidator accepts it, and
# Django's SMTP backend refuses it (`prep_address`) with a ValueError naming it.
CRAFTED = '"\u0001canary.crafted"@example.org'
VARYING_HEADERS = frozenset({"Date", "Message-ID"})

Refusal = Callable[[list[str]], Exception]


class SMTPServer:
    """The SMTP server Django's SMTP backend reaches: `smtplib.SMTP` is replaced by
    `connect`. It accepts every mail (`delivered`) unless `refusal` says how it answers
    a send, given the recipients, or `unreachable` how connecting fails. `connections`
    counts the connections made, and `attempts` the recipients of each send asked for."""

    def __init__(self) -> None:
        self.connections = 0
        self.attempts: list[list[str]] = []
        self.delivered: list[ReceivedMail] = []
        self.refusal: Refusal | None = None
        self.unreachable: OSError | None = None

    def connect(self, host: str, port: int, **params: object) -> SMTPConnection:
        if self.unreachable is not None:
            raise self.unreachable
        self.connections += 1
        return SMTPConnection(self)

    def receive(self, recipients: list[str], message: bytes) -> dict[str, tuple[int, bytes]]:
        self.attempts.append(recipients)
        if self.refusal is not None:
            raise self.refusal(recipients)
        self.delivered.append(email.message_from_bytes(message, policy=email.policy.default))
        return {}  # no recipient refused


class SMTPConnection:
    """What the backend calls on an `smtplib.SMTP`: `sendmail`, then `quit`, or `close`
    when `quit` finds the connection dropped, as smtplib's does."""

    def __init__(self, server: SMTPServer) -> None:
        self.server = server
        self.connected = True

    def sendmail(
        self, from_addr: str, to_addrs: list[str], msg: bytes
    ) -> dict[str, tuple[int, bytes]]:
        try:
            return self.server.receive(list(to_addrs), msg)
        except smtplib.SMTPServerDisconnected:
            self.connected = False
            raise

    def quit(self) -> None:
        if not self.connected:
            raise smtplib.SMTPServerDisconnected("please run connect() first")
        self.connected = False

    def close(self) -> None:
        self.connected = False


def rejection(address: str) -> bytes:
    return f"5.1.1 <{address}>: Recipient address rejected".encode()


def recipients_refused(recipients: list[str]) -> Exception:
    """What smtplib raises when the server refuses every recipient."""
    return smtplib.SMTPRecipientsRefused({to: (550, rejection(to)) for to in recipients})


@pytest.fixture(autouse=True)
def smtp_server(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> SMTPServer:
    """Django's SMTP backend as the default mailer, connected to a fake server."""
    settings.MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {"host": "smtp.example.invalid", "port": 25, "timeout": 10},
        }
    }
    server = SMTPServer()
    monkeypatch.setattr(smtplib, "SMTP", server.connect)
    return server


@pytest.fixture(autouse=True)
def _no_rate_limit_used() -> None:
    """allauth counts password reset requests per address (5 a minute) and per IP (20)
    in the default cache, which outlives a test: each test starts with none counted."""
    cache.clear()


@pytest.fixture
def known_user(db: None) -> User:
    """An account as accepting an invitation leaves it: its address verified."""
    user = User.objects.create_user(email=KNOWN, password=PASSWORD)
    EmailAddress.objects.create(user=user, email=KNOWN, verified=True, primary=True)
    return user


def primed_browser(user: User | None = None) -> tuple[Client, dict[str, str]]:
    """A browser whose writes Django checks for CSRF, and the header the web app sends."""
    browser = Client(enforce_csrf_checks=True, raise_request_exception=False)
    if user is not None:
        browser.force_login(user)
    token = browser.get("/api/v1/csrf").json()["data"]["csrf_token"]
    return browser, {"X-CSRFToken": token}


def request_password_reset(address: str) -> Response:
    browser, csrf = primed_browser()
    return browser.post(PASSWORD_REQUEST, {"email": address}, content_type=JSON, headers=csrf)


def assert_logged_by_type_and_code(
    rendered_logs: RenderedLogs,
    *,
    request_line: str,
    template: str,
    error_type: str,
    smtp_code: int | None,
) -> None:
    """One `account_email_failed` line names the failure, and no line names an address:
    the request's own lines were captured, and none of the captured lines holds the
    canary that every address here contains."""
    [failure] = rendered_logs.named("account_email_failed")
    assert failure["template"] == template
    assert failure["error_type"] == error_type
    assert failure["smtp_code"] == smtp_code
    assert "exc_info" not in failure  # a traceback ends with the exception's message
    finished = [event["request"] for event in rendered_logs.named("request_finished")]
    assert request_line in finished, "the request's log lines were not captured"
    assert [line for line in rendered_logs.lines if CANARY in line] == []


@pytest.mark.parametrize(
    ("address", "template"),
    [(KNOWN, "account/email/password_reset_key"), (UNKNOWN, "account/email/unknown_account")],
    ids=["known-account", "unknown-account"],
)
@pytest.mark.usefixtures("known_user")
def test_a_refused_password_reset_email_answers_as_sent_and_logs_no_address(
    smtp_server: SMTPServer, rendered_logs: RenderedLogs, address: str, template: str
) -> None:
    smtp_server.refusal = recipients_refused

    res = request_password_reset(address)

    assert res.status_code == 200, res.content
    assert res.json() == {"status": 200}
    assert smtp_server.attempts == [[address]]
    assert_logged_by_type_and_code(
        rendered_logs,
        request_line=f"POST {PASSWORD_REQUEST}",
        template=template,
        error_type="SMTPRecipientsRefused",
        smtp_code=550,
    )


def test_a_reset_for_an_address_the_smtp_backend_refuses_answers_as_for_any_unknown_one(
    smtp_server: SMTPServer, rendered_logs: RenderedLogs
) -> None:
    """allauth's EmailField accepts CRAFTED, finds no account for it and sends the
    unknown-account mail. The SMTP backend connects, then refuses the address before it
    asks the server to take the mail, with a ValueError whose message repeats it."""
    res = request_password_reset(CRAFTED)

    assert res.status_code == 200, res.content
    assert res.json() == {"status": 200}  # allauth's answer for any unknown account
    assert (smtp_server.connections, smtp_server.attempts) == (1, [])
    assert_logged_by_type_and_code(
        rendered_logs,
        request_line=f"POST {PASSWORD_REQUEST}",
        template="account/email/unknown_account",
        error_type="ValueError",
        smtp_code=None,
    )


def test_adding_an_address_the_smtp_backend_refuses_answers_as_added(
    user: User, smtp_server: SMTPServer, rendered_logs: RenderedLogs
) -> None:
    """The address is added unverified, and its verification mail fails to send."""
    browser, csrf = primed_browser(user)

    res = browser.post(f"{BASE}/account/email", {"email": CRAFTED}, content_type=JSON, headers=csrf)

    assert res.status_code == 200, res.content
    assert {"email": CRAFTED, "verified": False, "primary": False} in res.json()["data"]
    assert (smtp_server.connections, smtp_server.attempts) == (1, [])
    assert_logged_by_type_and_code(
        rendered_logs,
        request_line=f"POST {BASE}/account/email",
        template="account/email/email_confirmation",
        error_type="ValueError",
        smtp_code=None,
    )


def test_a_refused_verification_email_answers_as_sent_and_logs_no_address(
    user: User, smtp_server: SMTPServer, rendered_logs: RenderedLogs
) -> None:
    smtp_server.refusal = recipients_refused
    browser, csrf = primed_browser(user)

    res = browser.post(f"{BASE}/account/email", {"email": ADDED}, content_type=JSON, headers=csrf)

    assert res.status_code == 200, res.content
    assert {"email": ADDED, "verified": False, "primary": False} in res.json()["data"]
    assert smtp_server.attempts == [[ADDED]]
    assert_logged_by_type_and_code(
        rendered_logs,
        request_line=f"POST {BASE}/account/email",
        template="account/email/email_confirmation",
        error_type="SMTPRecipientsRefused",
        smtp_code=550,
    )


@pytest.mark.parametrize(
    ("refusal", "smtp_code"),
    [
        (lambda to: smtplib.SMTPDataError(554, rejection(to[0])), 554),
        (lambda to: smtplib.SMTPServerDisconnected("Connection unexpectedly closed"), None),
    ],
    ids=["data-error", "dropped-connection"],
)
@pytest.mark.usefixtures("known_user")
def test_every_refusal_of_the_smtp_server_is_logged_by_type_and_code(
    smtp_server: SMTPServer, rendered_logs: RenderedLogs, refusal: Refusal, smtp_code: int | None
) -> None:
    smtp_server.refusal = refusal

    res = request_password_reset(KNOWN)

    assert res.status_code == 200, res.content
    assert res.json() == {"status": 200}
    assert smtp_server.attempts == [[KNOWN]]
    assert_logged_by_type_and_code(
        rendered_logs,
        request_line=f"POST {PASSWORD_REQUEST}",
        template="account/email/password_reset_key",
        error_type=type(refusal([KNOWN])).__name__,
        smtp_code=smtp_code,
    )


@pytest.mark.usefixtures("known_user")
def test_an_unreachable_smtp_server_is_logged_by_type(
    smtp_server: SMTPServer, rendered_logs: RenderedLogs
) -> None:
    smtp_server.unreachable = ConnectionRefusedError(61, "Connection refused")

    res = request_password_reset(KNOWN)

    assert res.status_code == 200, res.content
    assert res.json() == {"status": 200}
    assert smtp_server.connections == 0
    assert_logged_by_type_and_code(
        rendered_logs,
        request_line=f"POST {PASSWORD_REQUEST}",
        template="account/email/password_reset_key",
        error_type="ConnectionRefusedError",
        smtp_code=None,
    )


class ProviderError(Exception):
    """What a mail provider's API client raises: its message quotes the provider."""


class ProviderBackend(BaseEmailBackend):
    """A mail provider's API backend, failing every send with the provider's reply,
    which names the recipient."""

    def send_messages(self, email_messages: Sequence[EmailMessage]) -> int:
        recipients = ", ".join(to for message in email_messages for to in message.recipients())
        raise ProviderError(f"422 Unprocessable Entity: {recipients} is on the suppression list")


@pytest.mark.usefixtures("known_user")
def test_whatever_a_mail_backend_raises_while_sending_is_logged_by_type(
    settings: Settings, rendered_logs: RenderedLogs
) -> None:
    backend = f"{ProviderBackend.__module__}.{ProviderBackend.__qualname__}"
    settings.MAILERS = {"default": {"BACKEND": backend}}

    res = request_password_reset(KNOWN)

    assert res.status_code == 200, res.content
    assert res.json() == {"status": 200}
    assert_logged_by_type_and_code(
        rendered_logs,
        request_line=f"POST {PASSWORD_REQUEST}",
        template="account/email/password_reset_key",
        error_type="ProviderError",
        smtp_code=None,
    )


def without_app_templates(engine: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    """The template engine without the apps' templates: allauth's mails are missing."""
    return {**engine, "APP_DIRS": False}


def with_a_broken_subject(engine: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    """The template engine with an unknown-account subject that fails to render."""
    subject = tmp_path / "account" / "email" / "unknown_account_subject.txt"
    subject.parent.mkdir(parents=True)
    subject.write_text('{% url "no-such-route" %}')
    return {**engine, "DIRS": [tmp_path]}


@pytest.mark.parametrize(
    ("templates", "error_type"),
    [(without_app_templates, "TemplateDoesNotExist"), (with_a_broken_subject, "NoReverseMatch")],
    ids=["missing-template", "broken-template"],
)
def test_a_mail_that_fails_to_render_still_fails_the_request(
    settings: Settings,
    tmp_path: Path,
    smtp_server: SMTPServer,
    rendered_logs: RenderedLogs,
    *,
    templates: Callable[[dict[str, Any], Path], dict[str, Any]],
    error_type: str,
) -> None:
    """Only the send is caught: a mail that cannot be rendered is a bug, and a 500."""
    [engine] = settings.TEMPLATES
    settings.TEMPLATES = [templates(engine, tmp_path)]

    res = request_password_reset(UNKNOWN)

    assert res.status_code == 500
    assert smtp_server.connections == 0  # the mail never reached the backend
    assert f"{error_type}: " in rendered_logs.text  # the 500, logged with its traceback
    assert rendered_logs.named("account_email_failed") == []


@pytest.mark.usefixtures("known_user")
def test_a_password_reset_mail_carries_a_working_reset_link(
    settings: Settings, smtp_server: SMTPServer
) -> None:
    res = request_password_reset(KNOWN)

    assert res.status_code == 200, res.content
    assert smtp_server.attempts == [[KNOWN]]
    [mail] = smtp_server.delivered
    assert (mail["To"], mail["Subject"]) == (KNOWN, "[IntentGuard] Password Reset Email")
    body = mail.get_body(preferencelist=("plain",))
    assert body is not None
    text = body.get_content()
    assert "Hello from testserver!" in text  # current_site: a RequestSite, no sites app
    before, after = settings.HEADLESS_FRONTEND_URLS["account_reset_password_from_key"].split(
        "{key}"
    )
    found = re.search(rf"{re.escape(before)}(?P<key>\S+){re.escape(after)}", text)
    assert found is not None, text
    browser, _csrf = primed_browser()
    checked = browser.get(
        f"{BASE}/auth/password/reset", headers={"X-Password-Reset-Key": unquote(found["key"])}
    )
    assert checked.status_code == 200, checked.content
    assert checked.json()["data"]["user"]["email"] == KNOWN


def headers_of(mail: ReceivedMail) -> list[tuple[str, str]]:
    """A mail's headers, but its Date and Message-ID: they differ from mail to mail."""
    return [(name, str(value)) for name, value in mail.items() if name not in VARYING_HEADERS]


def parts_of(mail: ReceivedMail) -> list[tuple[str, str]]:
    """Each part of a mail: its content type and its content."""
    return [
        (part.get_content_type(), part.get_content())
        for part in mail.walk()
        if not part.is_multipart()
    ]


@pytest.mark.parametrize(
    ("template", "context"),
    [
        (
            "account/email/password_reset_key",
            {"password_reset_url": "https://app.example/reset/key/u-k", "uid": "u", "key": "k"},
        ),
        ("account/email/unknown_account", {"signup_url": "https://app.example/signup"}),
        (
            "account/email/email_confirmation",
            {"key": "k", "activate_url": "https://app.example/verify-email/k"},
        ),
        (  # the caller's context wins over the keys send_mail adds
            "account/email/unknown_account",
            {"signup_url": "https://app.example/signup", "email": "canary.caller@example.org"},
        ),
    ],
    ids=["password-reset", "unknown-account", "email-confirmation", "caller-context-wins"],
)
def test_each_mail_is_rendered_as_allauths_own_send_mail_renders_it(
    rf: RequestFactory, user: User, smtp_server: SMTPServer, template: str, context: dict[str, str]
) -> None:
    """The override renders with the context allauth's own `send_mail` builds (the
    request, the address, the current site, then the caller's), so the same call through
    both sends the same mail. An allauth upgrade whose `send_mail` builds the mail
    differently fails here, which is the cue to update the override."""
    request = rf.post(PASSWORD_REQUEST)
    adapter = AccountAdapter(request)
    with request_context(request):
        DefaultAccountAdapter.send_mail(adapter, template, KNOWN, {"user": user, **context})
        adapter.send_mail(template, KNOWN, {"user": user, **context})

    allauths, ours = smtp_server.delivered
    assert headers_of(ours) == headers_of(allauths)
    assert parts_of(ours) == parts_of(allauths)
    [(_type, text)] = parts_of(ours)
    assert "Hello from testserver!" in text  # not two equally empty mails
