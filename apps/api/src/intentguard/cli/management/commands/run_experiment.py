"""Run a config under `experiments/` and record each of its runs (ADR-0028).

    manage.py run_experiment experiments/benchmark/phase1-parity.toml --final

A config's train and val entries are selection runs. Its test entries need
`--final`: the first time a configuration reads the test split of a dataset version
it is the final run, which follows the configuration's val run; after that it is a
reproduction, which records whether it matched. The tree must be committed: only a
selection run may go on with `--allow-dirty`, and it records that it did.

Each run is a row of `experiments_experimentrun` and an export in `results/` beside
the config, to commit with it. A model whose files are not cached is skipped with a
notice. The command fails when a run cannot score, or when a run differs from the
figures its config expects or from the final run it repeats.

A `calibrate` config (ADR-0031) fits one calibration per entry: a built-in on train,
as the project; an organization's model on val with `--org <slug>`, as that
organization (its run stays in the database: only the project's runs are exported).

An `eval` entry names a registered trained model by its name and `version` (ADR-0031):
the project's, or with `--org <slug>` the organization's, whose runs are its own (its
final runs counted for it, its runs promotion evidence, never exported). The bundle
loads through the registry's verified path, and the run records the checksum of the
bytes it scored.

A `threshold` config (ADR-0033) chooses thresholds: a val entry names the recorded `eval`
val run whose rows it reads (`source_run`, never a test run) and records each threshold
and band chosen by cost ratio and objective; a test entry, with `--final`, scores test
with the values its selection froze.

A `fusion` config (slice 4.9) reads a `multichannel` version: its val entry scores the
train and val texts once and chooses `weighted`'s weights and `learned`'s numbers over the
seven patterns of each case; its test entry, with `--final`, scores test once and applies
them, with the paired comparisons to `average`.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.cli.paths import repo_path, repo_root
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.experiments.configs import ConfigError, load_config
from intentguard.experiments.provenance import NotACheckoutError
from intentguard.experiments.services import run_calibration, run_config
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs.models import Organization
from intentguard.scoring.dataset_files import DatasetFileError


class Command(ScopedCommand):
    help = "Run an experiment config and record its runs"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("config", help="a TOML file under experiments/")
        parser.add_argument(
            "--final",
            action="store_true",
            help="let the test entries read the test split (a final run, then reproductions)",
        )
        parser.add_argument(
            "--allow-dirty",
            action="store_true",
            help="let selection runs go on with uncommitted changes, recorded as dirty",
        )
        parser.add_argument(
            "--org",
            default=None,
            help="the organization (its slug) whose runs these are: an eval config evaluates "
            "its trained models, a calibrate config calibrates them",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        root = repo_root()
        try:
            loaded = load_config(repo_path(options["config"]), repo_root=root)
            if loaded.config.kind == "calibrate":
                if options["final"]:
                    raise CommandError("A calibrate config never reads the test split")
                outcomes = run_calibration(
                    loaded,
                    repo_root=root,
                    owner=self._owner(options["org"]),
                    allow_dirty=options["allow_dirty"],
                    say=self.stdout.write,
                )
            else:
                outcomes = run_config(
                    loaded,
                    repo_root=root,
                    final=options["final"],
                    allow_dirty=options["allow_dirty"],
                    owner=self._owner(options["org"]),
                    say=self.stdout.write,
                )
        except (ConfigError, DatasetFileError, NotACheckoutError, DomainError) as exc:
            raise CommandError(str(exc)) from None
        recorded = sum(1 for outcome in outcomes if outcome.run is not None)
        skipped = sum(1 for outcome in outcomes if outcome.skipped)
        where = f"exports in {loaded.results_folder}/" if options["org"] is None else "no export"
        self.stdout.write(f"{recorded} run(s) recorded, {skipped} skipped; {where}")
        failed = [outcome.tag for outcome in outcomes if not outcome.ok]
        if failed:
            raise CommandError(
                f"{len(failed)} run(s) failed or differ from what they reproduce: "
                + ", ".join(failed)
            )

    @staticmethod
    def _owner(slug: str | None) -> Organization | None:
        if slug is None:
            return None
        org = org_selectors.organization_by_slug(slug)
        if org is None:
            raise CommandError(f"No organization with slug {slug!r}")
        return org
