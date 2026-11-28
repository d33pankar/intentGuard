"""A runtime process refuses a database role that skips the rules (ADR-0038): a superuser, or
BYPASSRLS. `manage.py check_database_role` runs before each runtime service serves, the
scoring worker runs it itself, and `/ready` reports it, so a process that slipped past is never
ready. The schema owner (the suite's own role) and the runtime role pass; a role reported as a
superuser or as BYPASSRLS does not. (A real superuser's refusal is asserted by CI's `docker`
job, which starts the api's check with the bootstrap role's URL.)"""

from __future__ import annotations

from collections.abc import Callable
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from ninja.testing import TestClient

from intentguard.core import api as system_api
from intentguard.core import db_role, health
from intentguard.core.db_role import DatabaseRole, require_runtime_role
from support.roles import runtime_wrapper

SUPERUSER = DatabaseRole(name="intentguard", superuser=True, bypassrls=True)
BYPASSING = DatabaseRole(name="reporting", superuser=False, bypassrls=True)
REPORTED = {
    "a superuser": (SUPERUSER, "superuser"),
    "a role with BYPASSRLS": (BYPASSING, "bypassrls"),
}


def reporting(role: DatabaseRole) -> Callable[..., DatabaseRole]:
    return lambda using="default": role


@pytest.mark.parametrize(
    ("role", "refused"),
    [
        (DatabaseRole("intentguard_app", False, False), None),
        (DatabaseRole("intentguard_owner", False, False), None),
        (SUPERUSER, "superuser"),
        (DatabaseRole("x", True, False), "superuser"),
        (BYPASSING, "bypassrls"),
    ],
)
def test_only_a_superuser_or_bypassrls_is_refused(role: DatabaseRole, refused: str | None) -> None:
    assert db_role.refusal(role) == refused


@pytest.mark.parametrize("name", REPORTED)
def test_the_refusal_names_the_role_and_the_lines_to_change_and_no_url(name: str) -> None:
    role, reason = REPORTED[name]
    message = db_role.refusal_message(role, reason)  # type: ignore[arg-type]
    assert f"'{role.name}'" in message
    assert "DATABASE_URL" in message
    assert "OWNER_DATABASE_URL" in message
    assert "just db-roles" in message
    assert "postgresql://" not in message


@pytest.mark.django_db
def test_the_command_accepts_the_owner_role_the_suite_runs_as() -> None:
    out = StringIO()
    call_command("check_database_role", stdout=out)
    assert out.getvalue().strip() == "database role: intentguard_owner"


@pytest.mark.django_db
@pytest.mark.usefixtures("runtime_grants")
def test_the_command_and_readiness_accept_the_runtime_role(
    monkeypatch: pytest.MonkeyPatch, api_client: TestClient
) -> None:
    with runtime_wrapper() as runtime:
        assert require_runtime_role(runtime) == "intentguard_app"
        # /ready reads the default connection: point it at the runtime role's.
        monkeypatch.setattr(health, "current_role", lambda: db_role.current_role(runtime))
        response = api_client.get("/ready")
        assert response.status_code == 200, response.json()
        assert response.json()["data"]["checks"]["role"] == "ok"


@pytest.mark.parametrize("name", REPORTED)
def test_the_command_refuses_a_role_reported_as(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    role, _ = REPORTED[name]
    monkeypatch.setattr(db_role, "current_role", reporting(role))
    with pytest.raises(CommandError, match=f"runs as '{role.name}'"):
        call_command("check_database_role")


@pytest.mark.parametrize("name", REPORTED)
def test_readiness_refuses_a_role_reported_as(
    monkeypatch: pytest.MonkeyPatch, api_client: TestClient, name: str
) -> None:
    role, reason = REPORTED[name]
    monkeypatch.setattr(health, "current_role", lambda: role)
    monkeypatch.setattr(health, "CHECKS", (("role", health.check_role),))
    ready, checks = health.readiness()
    assert (ready, checks) == (False, {"role": reason})
    monkeypatch.setattr(system_api, "readiness", health.readiness)
    response = api_client.get("/ready")
    assert response.status_code == 503
    assert f"role={reason}" in response.json()["error"]["detail"]


@pytest.mark.parametrize("name", REPORTED)
def test_the_scoring_worker_refuses_a_role_reported_as_before_it_warms_a_scorer(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    from intentguard.scoring import registry

    def warm(*_: object) -> dict[str, str | None]:
        raise AssertionError("a scorer warmed before the database role was checked")

    role, _ = REPORTED[name]
    monkeypatch.setattr(registry, "warm", warm)
    monkeypatch.setattr(db_role, "current_role", reporting(role))
    with pytest.raises(CommandError, match=f"runs as '{role.name}'"):
        call_command("scoring_worker")
