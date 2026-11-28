import pytest
from django.test import Client

from intentguard.accounts.models import User
from intentguard.orgs.services import bootstrap

pytestmark = pytest.mark.django_db

JSON = "application/json"
BASE = "/api/auth/browser/v1"


def test_bootstrap_user_can_log_in_through_allauth(client: Client) -> None:
    user, org = bootstrap(
        email="root@example.com", password="root-password-123", org_name="Root", org_slug="root"
    )
    assert user.is_superuser and org.slug == "root"
    assert client.get(f"{BASE}/auth/session").status_code == 401
    res = client.post(
        f"{BASE}/auth/login",
        {"email": "root@example.com", "password": "root-password-123"},
        content_type=JSON,
    )
    assert res.status_code == 200, res.json()
    assert res.json()["meta"]["is_authenticated"] is True
    assert client.get("/api/v1/me").json()["data"]["user"]["email"] == "root@example.com"
    assert (
        client.delete(f"{BASE}/auth/session").status_code == 401
    )  # allauth answers 401 once logged out
    assert client.get("/api/v1/me").status_code == 401


def test_open_signup_is_closed(client: Client) -> None:
    assert client.get(f"{BASE}/config").json()["data"]["account"]["is_open_for_signup"] is False
    res = client.post(
        f"{BASE}/auth/signup",
        {"email": "x@example.com", "password": "a-long-enough-password"},
        content_type=JSON,
    )
    assert res.status_code == 403


def test_wrong_password_is_rejected(client: Client) -> None:
    User.objects.create_user(email="u@example.com", password="right-password-123")
    res = client.post(
        f"{BASE}/auth/login",
        {"email": "u@example.com", "password": "wrong-password-123"},
        content_type=JSON,
    )
    assert res.status_code == 400


def test_auth_spec_is_served(client: Client) -> None:
    res = client.get("/api/auth/openapi.json")
    assert res.status_code == 200
    assert (
        "/_allauth/browser/v1/auth/login" in res.json()["paths"]
        or "/api/auth/browser/v1/auth/login" in res.json()["paths"]
    )
