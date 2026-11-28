"""`core/0001_tenancy` and `communications/0018_rls_pilot` both ways (ADR-0039).

`manage.py migrate core zero` takes the pilot's policy off first, because it reads the two
functions, then drops them; applied again, the table is forced and closed as before. The
rows stay throughout, and what stood between a session with no scope and every
organization's communications is shown to be the policy: without it they are all there."""

from __future__ import annotations

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from intentguard.core import tenancy
from support import tenancy as scopes

pytestmark = pytest.mark.django_db(transaction=True)

TABLE = "communications_communication"


def _functions() -> set[str]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT proname FROM pg_proc WHERE proname IN ('intentguard_org', 'intentguard_scope')"
        )
        return {name for (name,) in cursor.fetchall()}


def _row_security() -> tuple[bool, bool, list[str]]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass",
            [TABLE],
        )
        enabled, forced = cursor.fetchone()
        cursor.execute("SELECT policyname FROM pg_policies WHERE tablename = %s", [TABLE])
        return bool(enabled), bool(forced), [name for (name,) in cursor.fetchall()]


@pytest.mark.usefixtures("clean_queue")
def test_the_pilot_and_its_functions_reverse_and_apply_again() -> None:
    alpha, bravo = scopes.two_tenants()
    both = {alpha.communication.pk, bravo.communication.pk}
    leaves = MigrationExecutor(connection).loader.graph.leaf_nodes()
    assert _functions() == {"intentguard_org", "intentguard_scope"}
    assert _row_security() == (True, True, ["tenant"])
    try:
        MigrationExecutor(connection).migrate([("core", None)])  # `migrate core zero`
        assert _functions() == set()
        assert _row_security() == (False, False, [])
        with tenancy.no_scope():
            assert scopes.seen() == both  # nothing but the policy held them apart
    finally:
        MigrationExecutor(connection).migrate(leaves)
    assert _functions() == {"intentguard_org", "intentguard_scope"}
    assert _row_security() == (True, True, ["tenant"])
    with tenancy.no_scope():
        assert scopes.seen() == set()
    with tenancy.org_scope(alpha.org.pk):
        assert scopes.seen() == {alpha.communication.pk}
