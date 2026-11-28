"""Request log lines carry the method and the path: never the query string, nor a
secret the path holds.

django-structlog logs `request_started`, `request_finished` and `request_failed` with
the request's full path, and Django logs a 4xx or 5xx response as "<reason>: <path>".
A customer search puts a phone, email or name in its query (`GET /api/v1/customers?q=
...`). A path may hold a secret too: no API route takes one (a credential travels in
a body or a header, ADR-0015), so the routes here do (`/ninja/links/{token}`, on a
small Ninja API wired as the real one is). The lines are read as the configured
formatter writes them.
"""

from typing import TYPE_CHECKING

import pytest
from django.http import HttpRequest, HttpResponse
from django.test import Client
from django.urls import include, path, register_converter
from ninja import NinjaAPI, Schema

from intentguard.api.handlers import register_exception_handlers
from intentguard.core.errors import NotFoundError

if TYPE_CHECKING:
    from conftest import RenderedLogs

CANARY_PHONE = "+14155550161"
CANARY_DIGITS = CANARY_PHONE.removeprefix("+")
CANARY_EMAIL = "canary.search@example.org"
# The token the links API knows, and one it does not: both are logged by name.
LIVE_TOKEN = "live-token-0b9f27c4e1d3"
CANARY_TOKEN = "canary-token-5d81c3e0f2a9"

links = NinjaAPI(urls_namespace="test-request-logging")
register_exception_handlers(links)


class AcceptIn(Schema):
    password: str


@links.get("/links/{token}", auth=None)
def look_up_link(request: HttpRequest, token: str) -> dict[str, bool]:
    if token != LIVE_TOKEN:
        raise NotFoundError("No such link")
    return {"live": True}


@links.post("/links/{token}/accept", auth=None)
def accept_link(request: HttpRequest, token: str, payload: AcceptIn) -> dict[str, bool]:
    return {"accepted": True}


def search_backend_down(request: HttpRequest) -> HttpResponse:
    """A plain Django view: its error reaches Django's handler, so django-structlog
    logs `request_failed` instead of `request_finished`."""
    raise RuntimeError("the search backend is down")


def plain_ok(request: HttpRequest, **parameters: str) -> HttpResponse:
    return HttpResponse()


class FailingLookup:
    """A path converter whose lookup fails other than by not matching (a ValueError),
    so Django's own resolution of the path fails the same way."""

    regex = "[^/]+"

    def to_python(self, value: str) -> str:
        raise LookupError("the token store is unavailable")

    def to_url(self, value: str) -> str:
        return value


register_converter(FailingLookup, "logging_failing_lookup")

urlpatterns = [
    path("plain/search", search_backend_down),
    path("plain/orgs/<slug:org>/keys/<api_key_id>/rotate/<rotation_secret>", plain_ok),
    path("plain/shares/<share_token>/", include([path("files/<name>", plain_ok)])),
    path("plain/invitations/<logging_failing_lookup:token>", plain_ok),
    path("ninja/", links.urls),
]


def request_lines(logs: RenderedLogs) -> list[tuple[str, object]]:
    return [(str(e["event"]), e.get("request")) for e in logs.events if "request" in e]


@pytest.mark.django_db
@pytest.mark.parametrize("term", [CANARY_PHONE, CANARY_EMAIL], ids=["phone", "email"])
def test_a_customer_search_logs_its_path_without_the_query(
    owner_client: Client, rendered_logs: RenderedLogs, term: str
) -> None:
    res = owner_client.get("/api/v1/customers", {"q": term, "limit": "5"})

    assert res.status_code == 200
    assert request_lines(rendered_logs) == [
        ("request_started", "GET /api/v1/customers"),
        ("request_finished", "GET /api/v1/customers"),
    ]
    assert rendered_logs.named("request_finished")[0]["code"] == 200
    assert CANARY_DIGITS not in rendered_logs.text
    assert "canary.search" not in rendered_logs.text


@pytest.mark.django_db
@pytest.mark.urls(__name__)
def test_a_failed_request_logs_its_path_without_the_query(rendered_logs: RenderedLogs) -> None:
    res = Client(raise_request_exception=False).get("/plain/search", {"q": CANARY_EMAIL})

    assert res.status_code == 500
    assert request_lines(rendered_logs) == [
        ("request_started", "GET /plain/search"),
        ("request_failed", "GET /plain/search"),
    ]
    assert rendered_logs.named("request_failed")[0]["code"] == 500
    assert "canary.search" not in rendered_logs.text
    # The traceback stays: only the query is dropped.
    assert "RuntimeError: the search backend is down" in rendered_logs.text


# ---- secrets in the path ---------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.urls(__name__)
@pytest.mark.parametrize(
    ("method", "route", "token", "status", "django_line"),
    [
        pytest.param("GET", "/ninja/links/{token}", LIVE_TOKEN, 200, None, id="lookup"),
        # A live token on a request Django logs too, as a 4xx: the body lacks a password.
        pytest.param(
            "POST",
            "/ninja/links/{token}/accept",
            LIVE_TOKEN,
            422,
            "Unprocessable Content: /ninja/links/{token}/accept",
            id="accept-refused",
        ),
        pytest.param(
            "GET",
            "/ninja/links/{token}",
            CANARY_TOKEN,
            404,
            "Not Found: /ninja/links/{token}",
            id="unknown-token",
        ),
    ],
)
def test_a_token_in_the_path_is_logged_by_its_name(
    rendered_logs: RenderedLogs,
    *,
    method: str,
    route: str,
    token: str,
    status: int,
    django_line: str | None,
) -> None:
    res = Client().generic(method, route.format(token=token), "{}", content_type="application/json")

    assert res.status_code == status
    assert request_lines(rendered_logs) == [
        ("request_started", f"{method} {route}"),
        ("request_finished", f"{method} {route}"),
    ]
    if django_line is not None:
        assert django_line in rendered_logs.text
    assert token not in rendered_logs.text


@pytest.mark.django_db
@pytest.mark.urls(__name__)
@pytest.mark.parametrize(
    ("route", "shown"),
    [
        pytest.param(
            "/plain/orgs/acme/keys/7f3c/rotate/{secret}",
            "GET /plain/orgs/acme/keys/7f3c/rotate/{rotation_secret}",
            id="by-name",
        ),
        pytest.param(
            "/plain/shares/{secret}/files/report",
            "GET /plain/shares/{share_token}/files/report",
            id="captured-by-an-include",
        ),
    ],
)
def test_only_the_secret_parameters_are_hidden(
    rendered_logs: RenderedLogs, route: str, shown: str
) -> None:
    """A parameter named token, key, secret or password, or ending in one of them after
    an underscore, is shown by its name; the others (`api_key_id` too) as they are."""
    res = Client().get(route.format(secret=CANARY_TOKEN))

    assert res.status_code == 200
    assert request_lines(rendered_logs) == [
        ("request_started", shown),
        ("request_finished", shown),
    ]
    assert CANARY_TOKEN not in rendered_logs.text


@pytest.mark.django_db
@pytest.mark.urls(__name__)
def test_a_path_that_fails_to_resolve_is_withheld(rendered_logs: RenderedLogs) -> None:
    """Resolving the path fails as Django's own resolution does, so the request fails as
    it would anyway; the lines about it are still logged, without the path."""
    res = Client(raise_request_exception=False).get(f"/plain/invitations/{CANARY_TOKEN}")

    assert res.status_code == 500
    assert request_lines(rendered_logs) == [
        ("request_started", "GET (path withheld)"),
        ("request_failed", "GET (path withheld)"),
    ]
    assert "Internal Server Error: (path withheld)" in rendered_logs.text
    assert "LookupError: the token store is unavailable" in rendered_logs.text
    assert CANARY_TOKEN not in rendered_logs.text
