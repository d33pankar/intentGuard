"""Register an organization's candidate model version from a bundle (ADR-0030).

    manage.py model_import <bundle.zip> --org <slug> --name <slug> --version <text>
        [--run <run id>] [--label <text>] [--description <text>]
    manage.py model_import var/artifacts/<sha256>.zip --project --name <slug> --version <text>

The bundle meets every rule of model bundles (`scoring.bundles`: the family's members
only, bounded, checksummed) and its family's own parser before anything is written.
The version starts as a `candidate`, which never decides; an owner or an admin
promotes it with its evidence. The command acts as the system (`model_import`) with
`research.manage` only, and the organization's audit trail says so.

`--run` names a val run the organization may read (its own, or the project's) that
scored this name and version from these bytes (its `artifacts.bundle_sha256` is the
bundle's checksum): its headline figures become the version's metrics.
There is no upload endpoint: a bundle may be hundreds of megabytes.
`just model-import-stack` runs this inside the Compose stack.

`--project` registers the project's candidate instead (ADR-0031), as the system: a
model trained on a project dataset, restored from its kept bundle
(`var/artifacts/<sha256>.zip`) into a database that lacks it, such as one `just reset`
emptied, so that the committed runs that scored it link to it again on import. Only a
trained bundle registers (a `tfidf` or `onnx_classifier` bundle under a name no built-in
or organization's model takes), and only with `--run`, a project val run that scored
these bytes (its `artifacts.bundle_sha256`): the project publishes only a model a
recorded run measured.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.domain.auth import Permission
from intentguard.domain.research import headline_metrics
from intentguard.experiments import selectors as run_selectors
from intentguard.experiments.models import ExperimentRun
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import register_candidate, register_project_candidate
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs.context import SystemActor
from intentguard.orgs.models import Organization

ACTOR = "model_import"
METRICS_SPLIT = "val"


class Command(ScopedCommand):
    help = (
        "Register a candidate model version from a bundle zip: an organization's, or the project's"
    )
    tenancy_scope = "system"

    def create_parser(self, prog_name: str, subcommand: str, **kwargs: Any) -> CommandParser:
        # `--version` names the model's version here, in place of Django's own flag.
        return super().create_parser(prog_name, subcommand, conflict_handler="resolve", **kwargs)

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("bundle", help="the bundle: a zip of manifest.json and its members")
        owner = parser.add_mutually_exclusive_group(required=True)
        owner.add_argument("--org", help="the organization's slug")
        owner.add_argument(
            "--project", action="store_true", help="register the project's candidate"
        )
        parser.add_argument("--name", required=True, help="the model's name (a slug)")
        parser.add_argument("--version", required=True, dest="model_version")
        parser.add_argument("--run", default=None, help="a val run whose figures it records")
        parser.add_argument("--label", default="")
        parser.add_argument("--description", default="")

    def handle(self, *args: Any, **options: Any) -> None:
        bundle = Path(options["bundle"])
        if not bundle.is_file():
            raise CommandError(f"{bundle}: no such file")
        name, version = options["name"], options["model_version"]
        if options["project"]:
            self._project(bundle, name, version, options)
            return
        org = org_selectors.organization_by_slug(options["org"])
        if org is None:
            raise CommandError(f"No organization with slug {options['org']!r}")
        measured = _measured(org, options["run"], name, version) if options["run"] else None
        actor = SystemActor(
            org=org, name=ACTOR, permissions=frozenset({Permission.RESEARCH_MANAGE})
        )
        try:
            model = register_candidate(
                actor=actor,
                bundle_path=bundle,
                name=name,
                version=version,
                label=options["label"],
                description=options["description"],
                metrics=None if measured is None else measured[0],
                measured_sha256=None if measured is None else measured[1],
            )
        except DomainError as exc:
            raise CommandError(_said(exc)) from None
        self._registered(model, org.slug)

    def _project(self, bundle: Path, name: str, version: str, options: dict[str, Any]) -> None:
        # The project publishes only a model a recorded project run measured: the run's
        # `artifacts.bundle_sha256` must be these bytes (ADR-0031).
        if not options["run"]:
            raise CommandError("--project needs --run: a project val run that scored this bundle")
        measured = _measured(None, options["run"], name, version)
        try:
            model = register_project_candidate(
                bundle_path=bundle,
                name=name,
                version=version,
                label=options["label"],
                description=options["description"],
                metrics=measured[0],
                measured_sha256=measured[1],
            )
        except DomainError as exc:
            raise CommandError(_said(exc)) from None
        self._registered(model, "the project")

    def _registered(self, model: ModelVersion, owner: str) -> None:
        self.stdout.write(
            f"{model.name} {model.version} registered for {owner} as a candidate "
            f"({model.family}, {model.artifact_size} bytes, sha256 {model.artifact_sha256}); "
            f"id {model.pk}"
        )


def _measured(
    org: Organization | None, value: str, name: str, version: str
) -> tuple[dict[str, object], str]:
    """The headline figures of the `--run` that scored this name and version on val, and
    the checksum of the bundle it scored, which the registration holds to the bundle's.
    For the project (`org` None) the run is a project run."""
    try:
        found = (
            run_selectors.run_or_404(org, uuid.UUID(value))
            if org is not None
            else run_selectors.run_by_id(uuid.UUID(value))
        )
    except ValueError, DomainError:
        found = None
    if found is None or (org is None and found.org_id is not None):
        whose = "the project's" if org is None else "the organization may read"
        raise CommandError(f"--run {value}: no run {whose}")
    run: ExperimentRun = found
    if run.split != METRICS_SPLIT or (run.model_name, run.model_version) != (name, version):
        raise CommandError(
            f"--run {value}: a val run that scored {name} {version}, not {run.model_name} "
            f"{run.model_version} on {run.split}"
        )
    measured = run.artifacts.get("bundle_sha256") if isinstance(run.artifacts, dict) else None
    if not isinstance(measured, str) or not measured:
        raise CommandError(f"--run {value}: the run records no bundle checksum it scored")
    metrics = {
        "run_id": str(run.pk),
        "dataset": run.dataset,
        "dataset_version": run.dataset_version,
        "split": run.split,
        **headline_metrics(run.metrics),
    }
    return metrics, measured


def _said(exc: DomainError) -> str:
    details = "; ".join(f"{f.field}: {f.message}" for f in exc.fields)
    return f"{exc} ({details})" if details else str(exc)
