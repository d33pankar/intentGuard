"""A management command starts with no tenancy scope (ADR-0039).

`scoring_worker` is a management command that runs the worker in its own process, and
Procrastinate copies the caller's context into each job's thread: a scope the command
entered would be every job's, and a job that forgot its own would read every tenant. So a
command that declares nothing reads no communication, in this process and in one of its
own, and the commands that work across organizations say `tenancy_scope = "system"`."""

from __future__ import annotations

import os
import subprocess
import sys
from io import StringIO
from typing import Any, ClassVar

import pytest
from django.core.management import call_command, load_command_class
from django.core.management.base import BaseCommand, CommandError
from django.db.models.signals import pre_migrate

from intentguard.communications.models import Communication
from intentguard.core import tenancy
from intentguard.core.command_scope import ScopedCommand, TenancyScoped
from support import tenancy as scopes
from support.subprocess_worker import API_DIR, database_url

SEEN = "communications seen: "


class Undeclared(ScopedCommand):
    """A command of ours that says nothing."""

    def handle(self, *args: Any, **options: Any) -> None:
        self.stdout.write(f"{SEEN}{Communication.objects.count()} in {_kind()}")


class Declared(Undeclared):
    tenancy_scope: ClassVar[str] = "system"


class Plain(BaseCommand):
    """A command that is not ours (Django's, an installed app's): nothing gives it a scope."""

    def handle(self, *args: Any, **options: Any) -> None:
        self.stdout.write(f"{SEEN}{Communication.objects.count()} in {_kind()}")


class Misdeclared(Undeclared):
    tenancy_scope: ClassVar[str] = "org"


def _kind() -> str:
    return tenancy.current_scope().kind or "no scope"


def _run(command: BaseCommand) -> str:
    out = StringIO()
    with tenancy.no_scope():  # as a process starts
        call_command(command, stdout=out)
        assert tenancy.current_scope() == tenancy.NO_SCOPE  # and nothing is left entered
    return out.getvalue().strip()


@pytest.mark.django_db
def test_a_command_that_declares_nothing_reads_no_communication() -> None:
    scopes.two_tenants()
    assert _run(Undeclared()) == f"{SEEN}0 in no scope"
    assert _run(Plain()) == f"{SEEN}0 in no scope"
    assert _run(Declared()) == f"{SEEN}2 in system"
    with pytest.raises(CommandError, match="tenancy_scope"):
        _run(Misdeclared())


@pytest.mark.django_db
def test_a_command_that_declares_nothing_takes_no_scope_from_its_caller() -> None:
    """`call_command` from code that holds a scope: this test's is system, as a system
    command's is. A command of ours that says nothing runs in none, as `manage.py` runs it,
    so one that forgot its declaration fails here as it would deployed, and a worker started
    this way hands no scope to its jobs' threads. The caller's scope is its own again after."""
    alpha, _ = scopes.two_tenants()
    assert tenancy.current_scope().kind == tenancy.SYSTEM
    out = StringIO()
    call_command(Undeclared(), stdout=out)
    assert out.getvalue().strip() == f"{SEEN}0 in no scope"
    assert tenancy.current_scope().kind == tenancy.SYSTEM
    with tenancy.org_scope(alpha.org.pk):
        out = StringIO()
        call_command(Undeclared(), stdout=out)
        assert out.getvalue().strip() == f"{SEEN}0 in no scope"
        assert scopes.in_org(tenancy.current_scope(), alpha.org.pk)
        assert scopes.seen() == {alpha.communication.pk}  # and its session is in step again


@pytest.mark.parametrize("name", ["scoring_worker", "llm_stub"])
def test_the_long_running_commands_declare_nothing(name: str) -> None:
    command = load_command_class("intentguard.cli", name)
    assert isinstance(command, TenancyScoped) and command.tenancy_scope == tenancy.NONE


@pytest.mark.django_db
def test_migrate_runs_in_system_scope() -> None:
    """Django's `migrate`, subclassed: a data migration reads tenant rows of every
    organization, under policies that bind the schema owner too."""
    during: list[str] = []

    def note(sender: object, **kwargs: object) -> None:
        during.append(_kind())

    pre_migrate.connect(note)
    try:
        with tenancy.no_scope():
            call_command("migrate", verbosity=0, interactive=False)
            assert tenancy.current_scope() == tenancy.NO_SCOPE
    finally:
        pre_migrate.disconnect(note)
    assert during and set(during) == {"system"}


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
def test_a_process_of_its_own_starts_with_no_scope_and_reads_no_communication() -> None:
    """`manage.py shell`, in a process of its own with the test settings, on the test
    database: no setting and no environment variable gave it a scope, and it sees none of
    the two communications that are there. A command that declares system scope sees both."""
    scopes.two_tenants()
    Communication.objects.update(status="failed")  # what `retry_failed_scoring` counts
    environment = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "intentguard.config.settings.test",
        "OWNER_DATABASE_URL": database_url(),
        "DATABASE_URL": database_url(),
        "LOG_LEVEL": "WARNING",
    }
    probe = (
        "from intentguard.communications.models import Communication;"
        "from intentguard.core import tenancy;"
        "print('scope:', repr(tenancy.current_scope().kind),"
        " 'seen:', Communication.objects.count())"
    )
    shell = subprocess.run(  # noqa: S603 - our own interpreter and manage.py
        [sys.executable, "manage.py", "shell", "--no-imports", "-c", probe],
        cwd=API_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    assert "scope: '' seen: 0" in shell.stdout, shell.stdout + shell.stderr
    retry = subprocess.run(
        [sys.executable, "manage.py", "retry_failed_scoring", "--dry-run"],
        cwd=API_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    assert "would queue scoring for 2 communications in 2 organizations" in retry.stdout, (
        retry.stdout + retry.stderr
    )
