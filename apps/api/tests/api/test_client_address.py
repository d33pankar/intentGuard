"""Whose failed logins are counted together: each client's own (ADR-0040).

Behind the reverse proxy every request reaches the API from the proxy's address. Counted by
that, ten mistakes in a minute by anyone refuse every login. The proxy therefore names the
client in one header, which it writes over whatever the request carried, and the API reads
that header and nothing else: these tests send it as Caddy does, with the client
(`REMOTE_ADDR`) always the same proxy.

They are about the address alone. A failure here guesses at a login nobody has, a new one
each time, so the limit an account has of its own (`test_login_rate_limit.py`) plays no part.

What Caddy puts into the header for a given chain of proxies, and that a browser's own copy
of it is replaced, is proven against the proxy itself (the `docker` and `e2e` jobs, and
docs/runbooks/test-server.md).
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import count
from typing import TYPE_CHECKING

import pytest
from django.core.cache import cache
from django.test import Client, RequestFactory
from pytest_django import Settings

from intentguard.core.client import client_address
from intentguard.orgs.services import bootstrap

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

JSON = "application/json"
LOGIN = "/api/auth/browser/v1/auth/login"
HEADER = "X-Real-IP"
PROXY = "172.18.0.5"  # the reverse proxy's own address: every request's peer
ALICE, BOB, MALLORY = "203.0.113.10", "203.0.113.20", "198.51.100.77"
EMAIL, PASSWORD = "member@example.com", "right-password-123"
LIMIT = 10  # ACCOUNT_RATE_LIMITS["login_failed"]: 10 a minute for one address

_serial = count(1)


@pytest.fixture(autouse=True)
def _counts_start_empty() -> Iterator[None]:
    """allauth keeps its counts in the default cache, which outlives a test."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def behind_proxy(settings: Settings) -> None:
    """As the Compose stack runs: the header named, and a member to sign in as."""
    settings.ALLAUTH_TRUSTED_CLIENT_IP_HEADER = HEADER
    member()


def member() -> None:
    """Somebody who can sign in: an account whose email is verified."""
    bootstrap(email=EMAIL, password=PASSWORD, org_name="Lab", org_slug="lab")


def attempt(email: str, password: str, headers: dict[str, str]) -> tuple[int, list[str]]:
    """One login attempt through the proxy, with a browser of its own (no cookies kept).
    Returns the status and the error codes."""
    response = Client(REMOTE_ADDR=PROXY).post(
        LOGIN, {"email": email, "password": password}, content_type=JSON, headers=headers
    )
    errors = response.json().get("errors", []) if response.status_code == 400 else []
    return response.status_code, [error["code"] for error in errors]


def sign_in(password: str, **headers: str) -> tuple[int, list[str]]:
    """The member's own sign-in."""
    return attempt(EMAIL, password, headers)


def guess(**headers: str) -> tuple[int, list[str]]:
    """A wrong password for a login no account has, new on every call."""
    return attempt(f"nobody-{next(_serial)}@example.com", "wrong-password-123", headers)


def fail(times: int, **headers: str) -> None:
    for _ in range(times):
        assert guess(**headers) == (400, ["email_password_mismatch"])


LOCKED = (400, ["too_many_login_attempts"])


@pytest.mark.usefixtures("behind_proxy")
def test_one_clients_failures_do_not_lock_another_client_out() -> None:
    fail(LIMIT, **{HEADER: ALICE})
    # Alice is refused now, the right password included...
    assert sign_in(PASSWORD, **{HEADER: ALICE}) == LOCKED
    # ...and Bob, behind the same proxy, signs in.
    assert sign_in(PASSWORD, **{HEADER: BOB})[0] == 200


def test_counted_by_the_proxys_address_everyone_is_locked_out_together() -> None:
    """What the header is for: without it (as the stack ran before), the count is the
    proxy's, and one client's mistakes refuse every other client."""
    member()
    fail(LIMIT, **{HEADER: ALICE})
    assert sign_in(PASSWORD, **{HEADER: BOB}) == LOCKED


@pytest.mark.usefixtures("behind_proxy")
def test_a_forged_forwarding_header_cannot_leave_the_clients_own_count() -> None:
    """Mallory varies everything a browser can send. The proxy still names her, so every
    attempt is hers."""
    forgeries = [
        {"X-Forwarded-For": BOB},
        {"X-Forwarded-For": f"{BOB}, 10.0.0.1"},
        {"Forwarded": f"for={BOB}"},
        {"CF-Connecting-IP": BOB},
        {"True-Client-IP": BOB, "X-Client-IP": BOB},
    ]
    assert 2 * len(forgeries) == LIMIT
    for forged in forgeries * 2:
        fail(1, **{HEADER: MALLORY}, **forged)
    assert sign_in(PASSWORD, **{HEADER: MALLORY}, **{"X-Forwarded-For": "192.0.2.1"}) == LOCKED


@pytest.mark.usefixtures("behind_proxy")
def test_a_forged_forwarding_header_cannot_spend_another_clients_count() -> None:
    """Nor can she lock Bob out by claiming to be him."""
    for _ in range(LIMIT + 2):
        guess(**{HEADER: MALLORY, "X-Forwarded-For": BOB})
        guess(**{HEADER: MALLORY, "CF-Connecting-IP": BOB})
    assert sign_in(PASSWORD, **{HEADER: BOB})[0] == 200


@pytest.mark.usefixtures("behind_proxy")
@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="no header: the request did not come through the proxy"),
        pytest.param({HEADER: ""}, id="an empty header"),
        pytest.param({HEADER: "not-an-address"}, id="a value that is no address"),
        pytest.param({"X-Forwarded-For": ALICE}, id="only a forwarding header of the client's"),
    ],
)
def test_a_request_the_proxy_did_not_name_is_refused_not_counted_with_the_rest(
    headers: dict[str, str],
) -> None:
    for _ in range(LIMIT + 1):
        assert sign_in("wrong-password-123", **headers)[0] == 403
    # Nothing was counted anywhere, for no address and not for the account those wrong
    # passwords named (more of them than it allows): its owner, whom the proxy names, signs in.
    assert sign_in(PASSWORD, **{HEADER: ALICE})[0] == 200


def test_the_address_is_the_one_the_login_limit_counts(settings: Settings) -> None:
    request = RequestFactory(REMOTE_ADDR=PROXY).get(
        "/api/v1/health", headers={HEADER: ALICE, "X-Forwarded-For": MALLORY}
    )
    # The host dev loop and the tests: no proxy, so the peer, and never a header's word.
    assert client_address(request) == PROXY
    settings.ALLAUTH_TRUSTED_CLIENT_IP_HEADER = HEADER
    assert client_address(request) == ALICE
    unnamed = RequestFactory(REMOTE_ADDR=PROXY).get(
        "/api/v1/health", headers={"X-Forwarded-For": MALLORY}
    )
    assert client_address(unnamed) is None
    garbled = RequestFactory(REMOTE_ADDR=PROXY).get("/api/v1/health", headers={HEADER: "::g"})
    assert client_address(garbled) is None


def test_request_lines_carry_the_proxys_word_and_never_a_forged_address(
    settings: Settings, rendered_logs: RenderedLogs
) -> None:
    settings.ALLAUTH_TRUSTED_CLIENT_IP_HEADER = HEADER
    forged = {
        "X-Forwarded-For": f"{MALLORY}, 10.0.0.1",
        "X-Client-IP": MALLORY,
        "True-Client-IP": MALLORY,
        "CF-Connecting-IP": MALLORY,
        "Forwarded": f"for={MALLORY}",
    }
    assert (
        Client(REMOTE_ADDR=PROXY)
        .get("/api/v1/health", headers={HEADER: ALICE, **forged})
        .status_code
        == 200
    )
    lines = [line for line in rendered_logs.lines if "request_started" in line]
    assert lines, "the request line was not captured"
    assert all(ALICE in line for line in lines)
    assert MALLORY not in rendered_logs.text


def test_without_a_proxy_a_forwarding_header_is_not_logged_as_the_address(
    rendered_logs: RenderedLogs,
) -> None:
    """The host dev loop: the peer's address, where django-structlog's own `ip` took the
    leftmost entry of `X-Forwarded-For`."""
    Client(REMOTE_ADDR="127.0.0.1").get("/api/v1/health", headers={"X-Forwarded-For": MALLORY})
    lines = [line for line in rendered_logs.lines if "request_started" in line]
    assert lines, "the request line was not captured"
    assert all("127.0.0.1" in line for line in lines)
    assert MALLORY not in rendered_logs.text


def test_why_a_proxy_count_was_not_used(settings: Settings) -> None:
    """ADR-0040. allauth can also take the client from `X-Forwarded-For`, a fixed number of
    entries from the right. The stack has two ways in with different numbers of proxies in
    front of the API (through Traefik two, through an SSH tunnel to Caddy one), and a count
    fits one of them. If allauth ever reads the header differently, this fails, and the
    decision is worth reading again."""
    member()
    settings.ALLAUTH_TRUSTED_PROXY_COUNT = 2  # right behind Traefik and Caddy
    tunnel = Client(REMOTE_ADDR=PROXY, raise_request_exception=False)
    # One entry, as Caddy writes it for a request that reached its own port: a server error.
    response = tunnel.post(
        LOGIN,
        {"email": EMAIL, "password": PASSWORD},
        content_type=JSON,
        headers={"X-Forwarded-For": "172.18.0.1"},
    )
    assert response.status_code == 500
    # And where one more entry arrives than proxies wrote, the visitor's own is the one read.
    forged = RequestFactory(REMOTE_ADDR=PROXY).get(
        "/api/v1/health", headers={"X-Forwarded-For": f"{MALLORY}, 172.18.0.1"}
    )
    assert client_address(forged) == MALLORY
