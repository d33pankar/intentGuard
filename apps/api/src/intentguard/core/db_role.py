"""Which database role a process connects as (ADR-0038).

The API and the workers connect as `intentguard_app`: a role that reads and writes rows and
can change nothing else. A runtime process refuses to serve as a role that skips the
database's own rules: a superuser (it disables a trigger, truncates and sets
`session_replication_role`) or one with BYPASSRLS (row security does not bind it). Only those
two attributes are read. The schema owner, which migrations and the test suite use, is
neither, and forced policies bind it like anyone.

It also refuses a session whose `row_security` is off (ADR-0039): with it off, a statement a
policy would filter is an error instead, so a stored `ALTER ROLE ... SET row_security = off`
would turn every tenant query into a failure. It is a refusal to serve, not a leak.

`manage.py check_database_role` runs `require_runtime_role` before each runtime service serves
(the API's start command, `scoring_worker` itself), and `/ready` reports `refusal`, so a process
that slipped past is never ready.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from django.core.management.base import CommandError
from django.db import connections
from django.db.backends.base.base import BaseDatabaseWrapper

Refusal = Literal["superuser", "bypassrls", "row_security_off"]
SUPERUSER: Final = "superuser"
BYPASSRLS: Final = "bypassrls"
ROW_SECURITY_OFF: Final = "row_security_off"

RUNTIME_ROLE = "intentguard_app"
OWNER_ROLE = "intentguard_owner"


@dataclass(frozen=True)
class DatabaseRole:
    """The role a connection runs as, with the two attributes that matter, and whether its
    session applies row security (`row_security`, on unless someone turned it off)."""

    name: str
    superuser: bool
    bypassrls: bool
    row_security: bool = True


def current_role(using: str | BaseDatabaseWrapper = "default") -> DatabaseRole:
    """The role the connection `using` (an alias, or a connection itself) is running as
    (`current_user`)."""
    wrapper = connections[using] if isinstance(using, str) else using
    with wrapper.cursor() as cursor:
        cursor.execute(
            "SELECT rolname, rolsuper, rolbypassrls, current_setting('row_security') = 'on'"
            " FROM pg_roles WHERE rolname = current_user"
        )
        row = cursor.fetchone()
    if row is None:  # current_user is always a row of pg_roles; a proxy that hides it is not ours
        msg = "pg_roles has no row for current_user"
        raise RuntimeError(msg)
    return DatabaseRole(
        name=str(row[0]), superuser=bool(row[1]), bypassrls=bool(row[2]), row_security=bool(row[3])
    )


def refusal(role: DatabaseRole) -> Refusal | None:
    """Why a runtime process must not run as `role`, or None when it may."""
    if role.superuser:
        return SUPERUSER
    if role.bypassrls:
        return BYPASSRLS
    if not role.row_security:
        return ROW_SECURITY_OFF
    return None


def refusal_message(role: DatabaseRole, reason: Refusal) -> str:
    """One message that says what is wrong and which lines to change. It names the role and
    never a URL: a password is not repeated."""
    if reason == ROW_SECURITY_OFF:
        return (
            f"the database connection runs as '{role.name}' with row_security off: a query a "
            "policy would filter fails instead of returning the caller's own rows. A setting "
            "stored for the role (ALTER ROLE ... SET row_security) is reset by `just db-roles`; "
            "one stored for the database (ALTER DATABASE ... SET) is the operator's to reset. "
            "docs/runbooks/database-roles.md says how."
        )
    why = "a superuser" if reason == SUPERUSER else "a role with BYPASSRLS"
    return (
        f"the database connection runs as '{role.name}', {why}. The API and the workers connect "
        f"as {RUNTIME_ROLE}, which cannot change the schema, disable a trigger or bypass row "
        f"security. Set DATABASE_URL to {RUNTIME_ROLE}'s URL and OWNER_DATABASE_URL to "
        f"{OWNER_ROLE}'s (for migrations and the tests); `just db-roles` makes the roles and "
        "prints both lines, and docs/runbooks/database-roles.md says how."
    )


def require_runtime_role(using: str | BaseDatabaseWrapper = "default") -> str:
    """The name of the role the connection runs as, when a runtime process may serve as it;
    else a CommandError whose message says what to change."""
    role = current_role(using)
    reason = refusal(role)
    if reason is not None:
        raise CommandError(refusal_message(role, reason))
    return role.name
