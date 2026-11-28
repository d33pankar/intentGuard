"""Write the JSON exports of the project's runs (ADR-0028).

    manage.py export_runs [RUN_ID ...] [--out FOLDER]

Without ids, every run a config recorded is exported to `results/` beside its config;
`run_experiment` already does this as it records, so this rewrites what a crash or a
deleted file lost. A run `manage.py eval` saved has no config and needs `--out`. The
bytes are stable: exporting again changes nothing.
"""

from __future__ import annotations

import uuid
from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.cli.paths import repo_path, repo_root
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.experiments import selectors
from intentguard.experiments.services import write_export


class Command(ScopedCommand):
    help = "Write the JSON exports of the project's experiment runs"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("runs", nargs="*", type=uuid.UUID, help="run ids (default: all)")
        parser.add_argument("--out", default="", help="a folder instead of results/")

    def handle(self, *args: Any, **options: Any) -> None:
        ids: list[uuid.UUID] = options["runs"]
        runs = list(selectors.project_runs(ids))
        if ids and len(runs) != len(set(ids)):
            raise CommandError("Not every run named is a project run in this database")
        out = repo_path(options["out"]) if options["out"] else None
        root = repo_root()
        for run in runs:
            try:
                target = write_export(run, repo_root=root, out_dir=out)
            except DomainError as exc:
                raise CommandError(str(exc)) from None
            self.stdout.write(f"{run.pk} -> {target}")
        self.stdout.write(f"{len(runs)} run(s) exported")
