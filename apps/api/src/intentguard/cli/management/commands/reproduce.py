"""Run every committed test config again as a reproduction (slice 4.12, EC1).

    manage.py reproduce          # `just reproduce`: one line per run, non-zero on a difference
    manage.py reproduce --list   # the configs it would repeat, in order, running nothing
    manage.py reproduce --export # also write each run's export beside its config

The configs are those of the committed run exports that read the test split
(`experiments/*/results/`), repeated in the order of their paths as `run_experiment
<config> --final` does, so the test split is read through the same guard. Each test entry
prints one line: `matched`, or what differs (`DIFFERS`, `FAILED`, `SKIPPED`, `FIRST LOOK`).
Before scoring anything it refuses (and records nothing) a tree with changes, exports that
are not committed, a database without the committed final runs, a config changed since its
runs, and a test entry whose keys in this build are not its final run's (it would be a first
look); it exits non-zero unless every run matched. The runs are recorded in the database
but exported only with `--export`, so the tree stays as it was
(`intentguard.experiments.services.reproduction`).
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.cli.paths import repo_root
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.experiments.provenance import NotACheckoutError
from intentguard.experiments.services import Reproduction, configs_to_repeat, reproduce


class Command(ScopedCommand):
    help = "Run every committed test config again as a reproduction and report each run"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--list",
            action="store_true",
            help="print the configs it would repeat, in order, and run nothing",
        )
        parser.add_argument(
            "--export",
            action="store_true",
            help="write each run's export beside its config (new files in the tree: commit "
            "them before the next reproduce)",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        root = repo_root()
        try:
            if options["list"]:
                for path, runs in configs_to_repeat(root).items():
                    self.stdout.write(f"{path}: {len(runs)} committed test run(s)")
                return
            lines = reproduce(root, report=self._report, export=options["export"])
        except (DomainError, NotACheckoutError) as exc:
            raise CommandError(str(exc)) from None
        differing = [line for line in lines if not line.matched]
        self.stdout.write(f"{len(lines) - len(differing)} of {len(lines)} run(s) matched")
        if differing:
            raise CommandError(f"{len(differing)} of {len(lines)} run(s) did not match")

    def _report(self, line: Reproduction) -> None:
        self.stdout.write(line.text)
