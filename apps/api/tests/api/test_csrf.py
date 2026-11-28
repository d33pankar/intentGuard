from unittest.mock import ANY

from django.test import Client

from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.orgs.models import Membership

JSON = "application/json"
BODY = {
    "text": "Customer Name: Asha\n---\nCustomer: Yes, send me the details please.",
    "product_code": "gold-card",
    "customer": {"phone": "+91 98765 43210", "full_name": "Asha"},
    "date_of_call": "2026-10-17",
}


def test_csrf_endpoint_sets_cookie_and_returns_token(client: Client) -> None:
    res = client.get("/api/v1/csrf")
    assert res.status_code == 200
    token = res.json()["data"]["csrf_token"]
    assert len(token) >= 32
    assert "ig_csrf" in res.cookies


def test_cookie_authenticated_mutation_needs_the_header(db: None) -> None:
    """allauth's login view must reject a browser without the CSRF header (login CSRF).
    Django's CSRF middleware guards it, cookies or not: only Ninja's session auth steps
    aside for a request without the session cookie (test_api_key_csrf.py)."""
    strict = Client(enforce_csrf_checks=True)
    res = strict.post(
        "/api/auth/browser/v1/auth/login",
        {"email": "x@example.com", "password": "whatever-password-1"},
        content_type="application/json",
    )
    assert res.status_code == 403
    token = strict.get("/api/v1/csrf").json()["data"]["csrf_token"]
    res = strict.post(
        "/api/auth/browser/v1/auth/login",
        {"email": "x@example.com", "password": "whatever-password-1"},
        content_type="application/json",
        headers={"X-CSRFToken": token},
    )
    assert res.status_code == 400  # past CSRF; the credentials are simply wrong


def test_a_signed_in_write_needs_the_csrf_header(owner: Membership, product: Product) -> None:
    """Session auth refuses a signed-in browser's write without X-CSRFToken, in the
    envelope, and accepts it with the token GET /api/v1/csrf returns."""
    browser = Client(enforce_csrf_checks=True)
    browser.force_login(owner.user)

    refused = browser.post("/api/v1/communications", BODY, content_type=JSON)
    assert refused.status_code == 403
    assert refused.json() == {
        "success": False,
        "data": None,
        "error": {
            "code": "http_error",
            "title": "CSRF check Failed",
            "detail": None,
            "fields": [],
            "instance": None,
        },
        "meta": {"request_id": ANY, "next_cursor": None},
    }
    assert not Communication.objects.exists()

    token = browser.get("/api/v1/csrf").json()["data"]["csrf_token"]
    accepted = browser.post(
        "/api/v1/communications", BODY, content_type=JSON, headers={"X-CSRFToken": token}
    )
    assert accepted.status_code == 202, accepted.json()
    assert accepted.json()["data"]["communication"]["source"] == "ui"
