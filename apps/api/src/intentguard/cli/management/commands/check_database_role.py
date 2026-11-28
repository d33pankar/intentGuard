"""Refuse to go on when the database connection runs as a role that skips the database's own
rules (ADR-0038): a superuser, or a role with BYPASSRLS; or when its session has
`row_security` off, which makes a policy refuse a query instead of filtering it (ADR-0039).

Each runtime service runs it before it serves: the API's start command, `scoring_worker`
itself and the `just dev-*` recipes. The schema owner passes (it is neither, and forced
policies bind it), so `migrate` and the test suite need not run it. Exit status 0 when the
role may serve, 1 with one line on stderr when it may not.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandParser

from intentguard.core.command_scope import ScopedCommand
from intentguard.core.db_role import require_runtime_role


class Command(ScopedCommand):
    help = "Exit non-zero for a superuser, a role with BYPASSRLS, or row_security off"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--database", default="default", help="The database alias to check")

    def handle(self, *args: Any, **options: Any) -> None:
        name = require_runtime_role(options["database"])
        self.stdout.write(f"database role: {name}")
