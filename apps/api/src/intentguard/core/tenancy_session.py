"""The two session settings that carry the tenancy scope (ADR-0039), and the pool's `reset`.

Apart from `core/tenancy.py` because the settings modules import it: `OPTIONS["pool"]` names
`clear_session`, and a settings module may import nothing that reads the settings.
"""

from __future__ import annotations

from typing import Any, Final

import psycopg

type SessionSettings = tuple[str, str]  # (app.org_id, app.scope)

# One statement sets both, so a session never holds one scope's id with another's kind.
SET_SCOPE: Final = "SELECT set_config('app.org_id', %s, false), set_config('app.scope', %s, false)"
CLEARED: Final[SessionSettings] = ("", "")  # no scope: no tenant row is seen or written


class ScopeNotClearedError(psycopg.OperationalError):
    """The pool could not clear a returned connection's scope; the pool discards it. The
    message is fixed: the pool logs it, and the driver's own may not be logged. A driver
    error itself, so a pool that discards only on those still discards."""


def clear_session(connection: psycopg.Connection[Any]) -> None:
    """Layer 3, psycopg-pool's `reset`: a connection that comes back holds no scope before
    anyone else takes it. The pool calls it in a worker of its own with the connection idle,
    and discards a connection it raises for or leaves in a transaction. A connection handed
    back inside `atomic()` is not in autocommit, so the statement is committed: a rollback
    would undo it."""
    try:
        connection.execute(SET_SCOPE, CLEARED)
        if not connection.autocommit:
            connection.commit()
    except psycopg.Error as exc:
        raise ScopeNotClearedError("the session's scope could not be cleared") from exc
