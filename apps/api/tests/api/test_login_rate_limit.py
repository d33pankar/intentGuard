"""Failed logins are limited twice: for an address and for an account (slice 5.4).

`ACCOUNT_RATE_LIMITS["login_failed"]` is `10/m/ip,5/5m/key`. Counted for the address alone,
as they were, many addresses could go on guessing at one account. Counted for the account
alone, one address could go through every account. Each attempt is counted for both, the
address first, and a sign-in that succeeds gives its own count back.

The address is the one the reverse proxy names (ADR-0040; `test_client_address.py` proves
which header counts and that nothing else moves a client): these tests send it as Caddy
does, with the peer always the same proxy.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import count
from urllib.parse import unquote

import pytest
from allauth.account import app_settings as allauth_settings
from allauth.core.internal.ratelimit import parse_rates
from django.conf import settings as django_settings
from django.core import mail
from django.core.cache import cache
from django.test import Client, override_settings
from pytest_django import Settings

from intentguard.orgs.services import bootstrap

pytestmark = pytest.mark.django_db

JSON = "application/json"
AUTH = "/api/auth/browser/v1/auth"
LOGIN = f"{AUTH}/login"
HEADER = "X-Real-IP"
PROXY = "172.18.0.5"  # the reverse proxy's own address: every request's peer
ALICE, BOB = "203.0.113.10", "203.0.113.20"
MEMBER, OTHER_MEMBER = "member@example.com", "other-member@example.com"
PASSWORD = "right-password-123"
PER_ADDRESS = 10  # in a minute
PER_ACCOUNT = 5  # in five minutes

WRONG = (400, ["email_password_mismatch"])
LOCKED = (400, ["too_many_login_attempts"])

_serial = count(1)


@pytest.fixture(autouse=True)
def _counts_start_empty() -> Iterator[None]:
    """allauth keeps its counts in the default cache, which outlives a test."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def _behind_proxy(settings: Settings) -> None:
    """As the Compose stack runs: the header named, and two members who can sign in."""
    settings.ALLAUTH_TRUSTED_CLIENT_IP_HEADER = HEADER
    bootstrap(email=MEMBER, password=PASSWORD, org_name="Lab", org_slug="lab")
    bootstrap(email=OTHER_MEMBER, password=PASSWORD, org_name="Other", org_slug="other")


def address() -> str:
    """An address nobody has used in this test."""
    serial = next(_serial)
    return f"198.51.{100 + serial // 250 % 100}.{serial % 250 + 1}"


def nobody() -> str:
    """A login that no account has, new on every call: a guess at somebody else's."""
    return f"nobody-{next(_serial)}@example.com"


def sign_in(
    email: str, password: str, client_address: str, host: str | None = None
) -> tuple[int, list[str]]:
    """One login attempt through the proxy, with a browser of its own (no cookies kept).
    `host` is the name the stack was asked for by, when not the test client's own. Returns
    the status and the error codes."""
    response = Client(REMOTE_ADDR=PROXY).post(
        LOGIN,
        {"email": email, "password": password},
        content_type=JSON,
        headers={HEADER: client_address} | ({"Host": host} if host else {}),
    )
    errors = response.json().get("errors", []) if response.status_code == 400 else []
    return response.status_code, [error["code"] for error in errors]


def guess(email: str, client_address: str) -> tuple[int, list[str]]:
    return sign_in(email, "wrong-password-123", client_address)


def test_five_failures_from_one_address_leave_another_address_able_to_sign_in() -> None:
    target = nobody()
    for _ in range(PER_ACCOUNT):
        assert guess(target, ALICE) == WRONG
    # The login that was guessed at is closed, to Alice and to everyone else...
    assert guess(target, ALICE) == LOCKED
    assert guess(target, BOB) == LOCKED
    # ...and nobody's own sign-in is: Bob's from his address, nor a member's from Alice's,
    # whose address has spent half of what a minute allows it.
    assert sign_in(MEMBER, PASSWORD, BOB)[0] == 200
    assert sign_in(OTHER_MEMBER, PASSWORD, ALICE)[0] == 200


def test_an_addresss_failures_lock_that_address_and_no_other() -> None:
    """Going through accounts from one address: the address is refused, the right password
    included, and an address that did nothing is not."""
    for _ in range(PER_ADDRESS):
        assert guess(nobody(), ALICE) == WRONG
    assert guess(nobody(), ALICE) == LOCKED
    assert sign_in(MEMBER, PASSWORD, ALICE) == LOCKED
    assert sign_in(MEMBER, PASSWORD, BOB)[0] == 200


def test_an_accounts_limit_holds_across_addresses() -> None:
    """Many addresses guessing at one account: no address comes near its own limit, and the
    account is closed all the same, to an address that never tried and to the right
    password. Another account is not."""
    addresses = [address() for _ in range(PER_ACCOUNT)]
    for client_address in addresses:
        assert guess(MEMBER, client_address) == WRONG
    assert guess(MEMBER, address()) == LOCKED
    assert sign_in(MEMBER, PASSWORD, address()) == LOCKED
    assert sign_in(OTHER_MEMBER, PASSWORD, addresses[0])[0] == 200


@pytest.mark.parametrize(
    "host",
    ["testserver:8443", "TESTSERVER", "testserver.", "TestServer:80", "localhost", "127.0.0.1"],
)
def test_an_accounts_count_does_not_depend_on_the_name_the_stack_was_asked_for_by(
    host: str,
) -> None:
    """allauth keeps an account's count under the site's domain and the login. Without the
    sites framework the domain is the request's Host header as the client wrote it, and
    Django accepts an allowed name with any port, in any case and with a dot at its end: each
    spelling was a count of its own, and five more guesses at the account. The login alone
    is the key here (`AccountAdapter`)."""
    for _ in range(PER_ACCOUNT):
        assert guess(MEMBER, address()) == WRONG
    assert sign_in(MEMBER, "wrong-password-123", address(), host) == LOCKED
    assert sign_in(MEMBER, PASSWORD, address(), host) == LOCKED
    # However the login itself is spelled, it is the same account's.
    assert sign_in(MEMBER.upper(), PASSWORD, address(), host) == LOCKED


def test_a_password_reset_opens_a_locked_account_at_once(settings: Settings) -> None:
    """What a member who was locked out, by their own mistakes or by somebody else's guesses,
    can do without waiting: the mail's link sets a new password and wipes the count."""
    for _ in range(PER_ACCOUNT):
        assert guess(MEMBER, address()) == WRONG
    assert sign_in(MEMBER, PASSWORD, ALICE) == LOCKED

    browser = Client(REMOTE_ADDR=PROXY, headers={HEADER: ALICE})
    asked = browser.post(f"{AUTH}/password/request", {"email": MEMBER}, content_type=JSON)
    assert asked.status_code == 200, asked.content
    [message] = mail.outbox
    link = settings.HEADLESS_FRONTEND_URLS["account_reset_password_from_key"]
    before, after = link.split("{key}")
    found = re.search(rf"{re.escape(before)}(?P<key>\S+){re.escape(after)}", str(message.body))
    assert found is not None
    new_password = "another-right-password-456"
    reset = browser.post(
        f"{AUTH}/password/reset",
        {"key": unquote(found["key"]), "password": new_password},
        content_type=JSON,
    )
    assert reset.status_code in (200, 401), reset.content  # 401: now sign in

    assert sign_in(MEMBER, new_password, BOB)[0] == 200


def test_an_address_over_its_limit_spends_nothing_of_an_accounts_count() -> None:
    """The address is counted first: once it is refused, its further attempts are not held
    against the account they name, so one address cannot close an account to its owner by
    hammering it past its own limit."""
    for _ in range(PER_ADDRESS):
        assert guess(nobody(), ALICE) == WRONG
    for _ in range(PER_ACCOUNT + 1):
        assert guess(MEMBER, ALICE) == LOCKED
    assert sign_in(MEMBER, PASSWORD, BOB)[0] == 200


def test_a_sign_in_that_succeeds_is_not_counted() -> None:
    """More sign-ins from one address than it may fail in a minute, and more to one account
    than it may fail in five (the journeys do both, from the runner's one address)."""
    for _ in range(PER_ADDRESS + 2):
        assert sign_in(MEMBER, PASSWORD, ALICE)[0] == 200
    # Nor does it wipe what was counted: failures before and after a success add up.
    for _ in range(PER_ACCOUNT - 1):
        assert guess(OTHER_MEMBER, BOB) == WRONG
    assert sign_in(OTHER_MEMBER, PASSWORD, BOB)[0] == 200
    assert guess(OTHER_MEMBER, BOB) == WRONG
    assert sign_in(OTHER_MEMBER, PASSWORD, BOB) == LOCKED


def test_other_traffic_does_not_reset_an_accounts_count() -> None:
    """The counts live in the default cache, which drops its least recently used entries
    when it is full. At Django's default of 300 entries, some two hundred failed logins from
    other addresses pushed an account's count out, and whoever has many addresses got five
    more guesses for them, again and again."""
    for _ in range(PER_ACCOUNT):
        assert guess(MEMBER, address()) == WRONG
    for _ in range(200):
        assert guess(nobody(), address()) == WRONG
    assert sign_in(MEMBER, PASSWORD, address()) == LOCKED
    options = django_settings.CACHES["default"].get("OPTIONS")
    assert isinstance(options, dict)
    assert options["MAX_ENTRIES"] >= 100_000


def test_every_limit_is_spelled_out_and_is_allauths_own() -> None:
    """`ACCOUNT_RATE_LIMITS` names every action allauth limits, with allauth's own rate, so
    an upgrade that changes a default, or limits something new, fails here instead of
    changing a limit unseen."""
    ours = django_settings.ACCOUNT_RATE_LIMITS
    with override_settings(ACCOUNT_RATE_LIMITS={}):
        defaults = dict(allauth_settings.RATE_LIMITS)
    assert set(ours) == set(defaults)
    for action, rate in ours.items():
        assert parse_rates(rate) == parse_rates(defaults[action]), action
    assert dict(allauth_settings.RATE_LIMITS) == ours
    # Failed logins: the address first, then the account.
    assert [(r.amount, r.duration, r.per) for r in parse_rates(ours["login_failed"])] == [
        (PER_ADDRESS, 60, "ip"),
        (PER_ACCOUNT, 300, "key"),
    ]
