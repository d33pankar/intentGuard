"""The tenancy scope a management command runs in (ADR-0039): none, unless its class says
`tenancy_scope = "system"`.

A command starts with no scope because `scoring_worker` is one: it runs the worker in its
own process, and Procrastinate copies the caller's context into each job's thread, so a scope
the command entered would be every job's, and a job that forgot its own would read every
tenant. So does `shell`, `llm_stub`, and any command that says nothing: what it reads of a
tenant table is no row.

A command that works across organizations (an operator's, a research or registry command,
`migrate`, whose data migrations read tenant rows) says so in a class attribute, and
`tests/integration/test_scope_reach.py` holds the list with each one's reason.
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.core.management.base import BaseCommand, CommandError

from intentguard.core.tenancy import NONE, SYSTEM, no_scope, system_scope


class TenancyScoped:
    """`execute` in the scope the class names. Mixed in before the command class, so it
    wraps the checks, `handle` and the output alike. A command that declares nothing runs in
    no scope however it was called: `call_command` from code that holds a scope (a test, a
    system command) gives it none of it, as `manage.py` gives it none."""

    tenancy_scope: ClassVar[str] = NONE

    def execute(self, *args: Any, **options: Any) -> Any:
        if self.tenancy_scope == NONE:
            with no_scope():
                return super().execute(*args, **options)  # type: ignore[misc]
        if self.tenancy_scope != SYSTEM:
            msg = f"a command's tenancy_scope is '' or 'system', not {self.tenancy_scope!r}"
            raise CommandError(msg)
        name = type(self).__module__.rsplit(".", 1)[-1]
        with system_scope(f"manage.py {name}: a command that declares tenancy_scope = 'system'"):
            return super().execute(*args, **options)  # type: ignore[misc]


class ScopedCommand(TenancyScoped, BaseCommand):
    """The base of every command of ours: no scope unless it declares one."""
