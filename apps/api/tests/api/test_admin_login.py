import pytest
from django.test import Client

from intentguard.accounts.models import User

pytestmark = pytest.mark.django_db


def test_admin_login_lands_on_the_admin_index(client: Client) -> None:
    User.objects.create_superuser(email="root@example.com", password="correct-horse-battery-staple")
    page = client.get("/internal/admin/login/")
    assert page.status_code == 200
    res = client.post(
        "/internal/admin/login/",
        {"username": "root@example.com", "password": "correct-horse-battery-staple"},
    )
    assert res.status_code == 302
    assert res["Location"] == "/internal/admin/"
    assert client.get("/internal/admin/").status_code == 200


def test_admin_rejects_non_staff(client: Client) -> None:
    User.objects.create_user(email="user@example.com", password="correct-horse-battery-staple")
    res = client.post(
        "/internal/admin/login/",
        {"username": "user@example.com", "password": "correct-horse-battery-staple"},
    )
    assert res.status_code == 200  # re-rendered form, not logged in
    assert client.get("/internal/admin/").status_code == 302
