"""A runtime process also refuses a session whose `row_security` is off (ADR-0038, "Left
for 5.1a"; ADR-0039).

With `row_security = off` a statement a policy would filter is an error instead, so a role
whose stored settings turn it off (`ALTER ROLE ... SET row_security = off`, which the role
may do for itself) would fail every tenant query. It is a refusal to serve, not a leak:
`manage.py check_database_role` and `/ready` say so before the first request does."""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from ninja.testing import TestClient

from intentguard.core import db_role, health
from intentguard.core.db_role import DatabaseRole

OFF = DatabaseRole(name="intentguard_app", superuser=False, bypassrls=False, row_security=False)


def test_row_security_off_is_a_refusal_of_its_own_after_the_two_attributes() -> None:
    assert db_role.refusal(OFF) == "row_security_off"
    assert db_role.refusal(DatabaseRole("intentguard_app", False, False)) is None  # on
    assert db_role.refusal(DatabaseRole("x", True, False, row_security=False)) == "superuser"
    assert db_role.refusal(DatabaseRole("x", False, True, row_security=False)) == "bypassrls"
    message = db_role.refusal_message(OFF, "row_security_off")
    assert "'intentguard_app'" in message and "row_security" in message
    assert "just db-roles" in message and "postgresql://" not in message


@pytest.mark.django_db
def test_the_session_is_read_and_the_command_and_readiness_refuse_it(
    api_client: TestClient,
) -> None:
    assert db_role.current_role().row_security is True
    out = StringIO()
    call_command("check_database_role", stdout=out)
    assert out.getvalue().strip() == "database role: intentguard_owner"
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL row_security = off")  # this test's transaction only
    assert db_role.current_role().row_security is False
    with pytest.raises(CommandError, match="row_security off"):
        call_command("check_database_role")
    assert health.check_role() == "row_security_off"
    response = api_client.get("/ready")
    assert response.status_code == 503
    assert "role=row_security_off" in response.json()["error"]["detail"]
