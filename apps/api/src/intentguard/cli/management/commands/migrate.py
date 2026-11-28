"""Django's `migrate`, in system scope (ADR-0039).

A data migration reads and writes tenant rows of every organization (a backfill of a
column, a refusal that counts what a reverse would lose), and from slice 5.1a the tables it
touches are under forced row security, which binds the schema owner too: with no scope it
would see no row and take an empty table for a full one. Nothing else changes: the
arguments, the output and the signals are Django's.
"""

from __future__ import annotations

from typing import ClassVar

from django.core.management.commands.migrate import Command as MigrateCommand

from intentguard.core.command_scope import TenancyScoped
from intentguard.core.tenancy import SYSTEM


class Command(TenancyScoped, MigrateCommand):
    tenancy_scope: ClassVar[str] = SYSTEM
