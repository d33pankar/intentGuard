"""The public invitation flow: look an invitation up by its token, then accept it.

An invitation token is a credential: whoever holds it joins the organization. So it
travels in the request body (`POST /invitations/lookup`, `POST /invitations/accept`),
never in a URL (ADR-0015). Accepting signs the browser in, so it checks CSRF as
session auth does; looking an invitation up writes nothing and does not.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest
from django.http.response import HttpResponseBase
from django.test import Client
from django.urls import Resolver404, resolve
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.api.v1 import api
from intentguard.orgs.models import Invitation, Membership
from intentguard.orgs.services import accept_invitation, invite_member, revoke_invitation

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse as Response

    from conftest import Race, RenderedLogs

pytestmark = pytest.mark.django_db(transaction=True)

JSON = "application/json"
PASSWORD = "a-long-enough-password"
LOOKUP = "/api/v1/invitations/lookup"
ACCEPT = "/api/v1/invitations/accept"

Answer = tuple[int, dict[str, Any]]


def lookup(client: Client, token: str) -> Response:
    return client.post(LOOKUP, {"token": token}, content_type=JSON)


def accept(
    client: Client,
    token: str,
    *,
    password: str = PASSWORD,
    headers: dict[str, str] | None = None,
) -> Response:
    body = {"token": token, "password": password, "display_name": "Invitee"}
    return client.post(ACCEPT, body, content_type=JSON, headers=headers)


def answer(res: Response) -> Answer:
    """The status and the body, without the request id (random per request)."""
    body: dict[str, Any] = res.json()
    body["meta"].pop("request_id", None)
    return res.status_code, body


def refusal(
    status: int,
    code: str,
    title: str,
    detail: str | None = None,
    fields: list[dict[str, str]] | None = None,
) -> Answer:
    """A refusal as `answer` shows it: the envelope with its problem details."""
    error = {
        "code": code,
        "title": title,
        "detail": detail,
        "fields": fields or [],
        "instance": None,
    }
    return status, {"success": False, "data": None, "error": error, "meta": {"next_cursor": None}}


def quotes(token: str, *responses: Response) -> list[int]:
    """The indexes of the responses whose headers or body contain the token."""
    return [
        index
        for index, res in enumerate(responses)
        if token in res.content.decode() or token in str(res.headers)
    ]


def test_the_body_routes_look_up_then_accept_and_sign_the_user_in(
    client: Client, owner: Membership
) -> None:
    issued = invite_member(actor=owner, email="invitee@example.com", role="analyst")

    looked_up = lookup(client, issued.token)

    assert looked_up.status_code == 200, looked_up.json()
    assert looked_up.json()["data"] == {
        "org_name": "Acme",
        "email": "invitee@example.com",
        "role": "analyst",
        "expires_at": looked_up.json()["data"]["expires_at"],
    }

    accepted = accept(client, issued.token)

    assert accepted.status_code == 200, accepted.json()
    me = accepted.json()["data"]
    assert me["user"]["email"] == "invitee@example.com"
    assert [(m["org"]["slug"], m["role"]) for m in me["memberships"]] == [("acme", "analyst")]
    assert me["active_membership_id"] == me["memberships"][0]["id"]
    # Accepting signed the user in with the organization active.
    assert client.get("/api/v1/me").json()["data"] == me
    assert client.get("/api/v1/orgs/current").json()["data"]["slug"] == "acme"
    assert quotes(issued.token, looked_up, accepted) == []


def test_the_path_token_urls_are_gone(client: Client, owner: Membership) -> None:
    """`GET /invitations/{token}` and `POST /invitations/{token}/accept` were removed:
    no route takes the credential in its URL, not even a live one."""
    issued = invite_member(actor=owner, email="invitee@example.com", role="analyst")
    looked_up_by_path = f"/api/v1/invitations/{issued.token}"
    accepted_by_path = f"/api/v1/invitations/{issued.token}/accept"

    for url in (looked_up_by_path, accepted_by_path):
        with pytest.raises(Resolver404):
            resolve(url)
    responses = [
        client.get(looked_up_by_path),
        client.post(
            accepted_by_path, {"password": PASSWORD, "display_name": "Invitee"}, content_type=JSON
        ),
    ]

    assert [res.status_code for res in responses] == [404, 404]
    assert Invitation.objects.get(pk=issued.invitation.pk).is_pending
    assert client.get("/api/v1/me").status_code == 401  # nobody was signed in


def _unknown(owner: Membership) -> str:
    return "not-a-token-anyone-was-sent"


def _expired(owner: Membership) -> str:
    issued = invite_member(actor=owner, email="late@example.com", role="analyst")
    Invitation.objects.filter(pk=issued.invitation.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    return issued.token


def _revoked(owner: Membership) -> str:
    issued = invite_member(actor=owner, email="gone@example.com", role="analyst")
    revoke_invitation(actor=owner, invitation_id=issued.invitation.pk)
    return issued.token


def _used(owner: Membership) -> str:
    issued = invite_member(actor=owner, email="used@example.com", role="analyst")
    accept_invitation(token=issued.token, password=PASSWORD)
    return issued.token


def _superseded(owner: Membership) -> str:
    issued = invite_member(actor=owner, email="twice@example.com", role="analyst")
    invite_member(actor=owner, email="twice@example.com", role="admin")
    return issued.token


NO_LONGER_VALID = "This invitation is no longer valid"
REFUSED_TOKENS: dict[str, tuple[Callable[[Membership], str], str]] = {
    "unknown": (_unknown, NO_LONGER_VALID),
    "expired": (_expired, "This invitation has expired"),
    "revoked": (_revoked, NO_LONGER_VALID),
    "used": (_used, NO_LONGER_VALID),
    "superseded": (_superseded, NO_LONGER_VALID),
}


@pytest.mark.parametrize(
    ("make_token", "detail"), list(REFUSED_TOKENS.values()), ids=list(REFUSED_TOKENS)
)
def test_lookup_and_accept_refuse_a_token_alike(
    client: Client, owner: Membership, make_token: Callable[[Membership], str], detail: str
) -> None:
    token = make_token(owner)

    refused = [lookup(client, token), accept(client, token)]

    assert [answer(res) for res in refused] == [refusal(404, "not_found", "Not found", detail)] * 2
    assert quotes(token, *refused) == []
    assert client.get("/api/v1/me").status_code == 401  # nobody was signed in


def test_accept_refuses_the_wrong_password_of_an_existing_account(
    client: Client, owner: Membership
) -> None:
    User.objects.create_user(email="old@example.com", password="existing-password-1")
    token = invite_member(actor=owner, email="old@example.com", role="analyst").token

    refused = accept(client, token, password="wrong-password-123")

    assert answer(refused) == refusal(
        422,
        "invalid_input",
        "Invalid input",
        "This email already has an account; use its password to accept",
    )
    joined = accept(client, token, password="existing-password-1")
    assert joined.status_code == 200, joined.json()
    assert joined.json()["data"]["user"]["email"] == "old@example.com"
    assert quotes(token, refused, joined) == []


def test_accept_refuses_a_weak_password(client: Client, owner: Membership) -> None:
    token = invite_member(actor=owner, email="w@example.com", role="analyst").token

    refused = accept(client, token, password="short")

    assert answer(refused) == refusal(
        422,
        "validation_error",
        "Validation failed",
        fields=[
            {
                "field": "body.payload.password",
                "message": "String should have at least 12 characters",
            }
        ],
    )
    assert quotes(token, refused) == []


@pytest.mark.parametrize("path", [LOOKUP, ACCEPT])
def test_the_body_routes_require_a_token(client: Client, path: str) -> None:
    res = client.post(path, {"password": PASSWORD}, content_type=JSON)
    assert res.status_code == 422
    assert "body.payload.token" in [f["field"] for f in res.json()["error"]["fields"]]


def test_the_openapi_document_takes_the_token_in_the_body_only() -> None:
    schema = api.get_openapi_schema(path_prefix="/api/v1")
    operations = {
        (method, path): operation
        for path, item in schema["paths"].items()
        for method, operation in item.items()
    }
    invitations = {
        key: operation["operationId"]
        for key, operation in operations.items()
        if key[1].startswith("/api/v1/invitations")
    }

    assert invitations == {
        ("post", LOOKUP): "invitations_lookup",
        ("post", ACCEPT): "invitations_accept",
    }
    assert [path for _, path in invitations if "{token}" in path] == []
    assert [key for key, operation in operations.items() if operation.get("deprecated")] == []
    # Both stay public: the token is the credential.
    assert [key for key in invitations if "security" in operations[key]] == []
    components = schema["components"]["schemas"]
    assert "InvitationAcceptByPathIn" not in components
    for path in (LOOKUP, ACCEPT):
        body = operations[("post", path)]["requestBody"]["content"][JSON]["schema"]
        assert "token" in components[body["$ref"].rsplit("/", 1)[-1]]["required"]


def test_the_body_routes_keep_the_token_out_of_the_logs(
    client: Client, owner: Membership, rendered_logs: RenderedLogs
) -> None:
    issued = invite_member(actor=owner, email="invitee@example.com", role="analyst")

    responses = [
        lookup(client, issued.token),
        accept(client, issued.token),
        accept(client, issued.token),  # refused: used
    ]

    assert [res.status_code for res in responses] == [200, 200, 404]
    lines = [
        (e["event"], e.get("request"), e.get("code"))
        for e in rendered_logs.events
        if "request" in e
    ]
    assert lines == [
        ("request_started", f"POST {LOOKUP}", None),
        ("request_finished", f"POST {LOOKUP}", 200),
        ("request_started", f"POST {ACCEPT}", None),
        ("request_finished", f"POST {ACCEPT}", 200),
        ("request_started", f"POST {ACCEPT}", None),
        ("request_finished", f"POST {ACCEPT}", 404),
    ]
    assert issued.token not in rendered_logs.text


def session_auth_csrf_refusal(owner: Membership) -> Answer:
    """How session auth refuses a signed-in browser's write without the CSRF token."""
    browser = Client(enforce_csrf_checks=True)
    browser.force_login(owner.user)
    body = {"org_id": str(owner.org_id)}
    return answer(browser.post("/api/v1/me/active-org", body, content_type=JSON))


def test_accept_checks_csrf_since_it_signs_the_browser_in(owner: Membership) -> None:
    """A cross-site form could otherwise sign a visitor's browser into an account the
    attacker invited (login CSRF). The router has no auth class, and Ninja checks CSRF
    only inside session auth, so the view checks it and refuses as session auth does."""
    issued = invite_member(actor=owner, email="invitee@example.com", role="analyst")
    browser = Client(enforce_csrf_checks=True)
    accounts = (User.objects.count(), Membership.objects.count())

    refused = accept(browser, issued.token)

    assert answer(refused) == refusal(403, "http_error", "CSRF check Failed")
    assert answer(refused) == session_auth_csrf_refusal(owner)
    assert Invitation.objects.get(pk=issued.invitation.pk).is_pending
    assert (User.objects.count(), Membership.objects.count()) == accounts
    assert browser.get("/api/v1/me").status_code == 401  # nobody was signed in

    csrf_token = browser.get("/api/v1/csrf").json()["data"]["csrf_token"]
    primed_cookie = browser.cookies["ig_csrf"].value
    accepted = accept(browser, issued.token, headers={"X-CSRFToken": csrf_token})

    assert accepted.status_code == 200, accepted.json()
    assert browser.get("/api/v1/me").json()["data"]["user"]["email"] == "invitee@example.com"
    # Signing in rotated the token: the browser's next write sends the new cookie's.
    assert accepted.cookies["ig_csrf"].value != primed_cookie


def test_lookup_needs_no_csrf_token(owner: Membership) -> None:
    """The signup page's Server Component looks the invitation up, forwarding the
    visitor's cookies (a session among them) and no CSRF token. A lookup writes
    nothing."""
    issued = invite_member(actor=owner, email="invitee@example.com", role="analyst")
    server = Client(enforce_csrf_checks=True)
    server.force_login(owner.user)

    res = lookup(server, issued.token)

    assert res.status_code == 200, res.json()


# ---- one token posted twice at once -----------------------------------------------------


def test_one_token_posted_twice_at_once_joins_and_signs_in_once(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    """Two browsers post one token at once, each with its own CSRF token. The first
    holds the invitation's row while it hashes the new account's password, and the race
    keeps it there until the second waits for that row lock; the second then reads the
    invitation accepted. One browser joins and is signed in. The other gets the 404 a
    used token gets, not a 500 from the email's unique constraint, and is not signed
    in; neither answer quotes the token."""
    issued = invite_member(actor=owner, email="racer@example.com", role="analyst")
    browsers = [Client(enforce_csrf_checks=True) for _ in range(2)]
    csrf_tokens = [browser.get("/api/v1/csrf").json()["data"]["csrf_token"] for browser in browsers]
    set_password = User.set_password

    def hold_then_hash(self: User, raw_password: str | None) -> None:
        race.hold()
        set_password(self, raw_password)

    monkeypatch.setattr(User, "set_password", hold_then_hash)

    def post(browser: Client, csrf_token: str) -> Callable[[], Response]:
        return lambda: accept(browser, issued.token, headers={"X-CSRFToken": csrf_token})

    outcomes = race.run(*map(post, browsers, csrf_tokens, strict=True))

    responses = [cast("Response", res) for res in outcomes if isinstance(res, HttpResponseBase)]
    assert len(responses) == 2, outcomes
    assert [res.status_code for res in responses] in ([200, 404], [404, 200]), [
        answer(res) for res in responses
    ]
    refused = next(res for res in responses if res.status_code == 404)
    assert answer(refused) == refusal(404, "not_found", "Not found", NO_LONGER_VALID)
    assert answer(refused) == answer(accept(Client(), issued.token))  # as a used token is
    assert User.objects.filter(email="racer@example.com").count() == 1
    assert Membership.objects.filter(user__email="racer@example.com").count() == 1
    signed_in = [browser.get("/api/v1/me").status_code for browser in browsers]
    assert signed_in == [200 if res.status_code == 200 else 401 for res in responses]
    assert quotes(issued.token, *responses) == []
    assert race.lock_waits == 1  # the second accept waited for the first one's row lock
