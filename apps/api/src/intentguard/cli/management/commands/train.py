"""Train a model from a `train` config under `experiments/` (ADR-0031).

    just train experiments/h1/setfit-minilm.toml --probe --register
    (cd apps/api && uv run --group train manage.py train <config.toml> [--probe]
        [--register [--org <slug>]] [--download] [--allow-dirty])

It reads the config's dataset version (registered on demand, checksum verified),
train and val only, prepares each text as the worker does and leaves out the train
items a guard decides; trains with the config's seed and scores val through the
worker's pipeline, recorded as a `train` run with purpose `selection`.

- `--probe` times 20 optimizer steps first (always, for the `finetune` rung) and
  refuses a configuration predicted over 30 minutes: its run says "not run" and
  holds the probe's figure.
- `--register` exports the bundle (parity with the model as trained checked on train
  and val), keeps it in `var/artifacts/<sha256>.zip` and registers it as a candidate.
  A model belongs to whoever owns the data that trained it: the repository's datasets
  are the project's, so it is the project's candidate and its run the project's,
  exported beside the config (a project candidate is never promoted). With `--org` it
  is that organization's candidate and its run the organization's, not exported; an
  owner or an admin promotes it with an `eval` run of its bytes (ADR-0030).
- `--download` lets an encoder rung fetch its pinned base model into the model cache
  (check `df -h /` first; the command stops below 5 GiB free).

The `setfit` and `finetune` rungs need the `train` dependency group (`uv run --group
train`, which `just train` uses); `just install`, CI and the image never install it.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.cli.paths import repo_path, repo_root
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.experiments.configs import ConfigError
from intentguard.experiments.provenance import NotACheckoutError
from intentguard.experiments.services.training import TrainOutcome, train_config
from intentguard.experiments.train_config import load_train_config
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs.models import Organization
from intentguard.scoring.bundles import BundleError
from intentguard.scoring.dataset_files import DatasetFileError
from intentguard.scoring.protocol import ScorerError
from intentguard.scoring.training import TrainingError
from intentguard.scoring.training.base_models import BaseModelError


class Command(ScopedCommand):
    help = "Train a model from a train config, and register it as a candidate with --register"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("config", help="a train config: a TOML file under experiments/")
        parser.add_argument(
            "--probe",
            action="store_true",
            help="time 20 steps first and refuse a configuration predicted over 30 minutes",
        )
        parser.add_argument(
            "--register",
            action="store_true",
            help="export the bundle and register it as a candidate (the project's, or --org's)",
        )
        parser.add_argument(
            "--org", default=None, help="register for this organization instead of the project"
        )
        parser.add_argument(
            "--download",
            action="store_true",
            help="fetch a pinned base model the model cache lacks",
        )
        parser.add_argument(
            "--allow-dirty",
            action="store_true",
            help="go on with uncommitted changes, recorded as dirty",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        org = _organization(options["register"], options["org"])
        register = bool(options["register"])
        root = repo_root()
        try:
            loaded = load_train_config(repo_path(options["config"]), repo_root=root)
            outcome = train_config(
                loaded,
                repo_root=root,
                register=register,
                org=org,
                probe=options["probe"],
                allow_dirty=options["allow_dirty"],
                download=options["download"],
                say=self.stdout.write,
            )
        except (
            ConfigError,
            DatasetFileError,
            NotACheckoutError,
            DomainError,
            TrainingError,
            BaseModelError,
            BundleError,
            ScorerError,
        ) as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(_summary(outcome))
        if outcome.not_run:
            raise CommandError(
                f"not run: the probe predicts more than 30 minutes (run {outcome.run.pk})"
            )


def _organization(register: bool, slug: str | None) -> Organization | None:
    if not slug:
        return None
    if not register:
        raise CommandError("--org names the organization --register registers for")
    org = org_selectors.organization_by_slug(slug)
    if org is None:
        raise CommandError(f"No organization with slug {slug!r}")
    return org


def _summary(outcome: TrainOutcome) -> str:
    run = outcome.run
    figures = run.metrics
    line = (
        f"train run {run.pk} ({run.purpose}, {run.model_name} {run.model_version}): "
        f"val acc={figures.get('accuracy')} macroF1={figures.get('macro_f1')} "
        f"false_stop={figures.get('false_stop')} review={figures.get('review_rate')}"
    )
    if outcome.model is not None:
        model = outcome.model
        owner = "the project" if model.org_id is None else str(model.org_id)
        line += (
            f"; registered {model.name} {model.version} for {owner} as a candidate "
            f"({model.family}, {model.artifact_size} bytes, sha256 {model.artifact_sha256}); "
            f"id {model.pk}; kept {outcome.bundle}"
        )
    if outcome.export is not None:
        line += f"; export {outcome.export}"
    return line
