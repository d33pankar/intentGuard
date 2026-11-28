"""An operator disables or enables a model version (ADR-0030), written as the system.

    manage.py model_status disable --name zeroshot --reason "<10 to 500 characters>"
    manage.py model_status enable --name acme-tfidf --version v2 --org acme --reason "..."
    manage.py model_status disable --id <model version id> --reason "..."

Without `--org` the name is the project's (a built-in). A disabled version takes no
request and no new policy version. Enabling returns an organization's version to
`candidate`, to be promoted again with its evidence, and a built-in to `active`. The
promotion row names no actor: the system wrote it. An organization's audit trail
records `model.disabled` or `model.enabled` by the system (`model_status`); a
built-in's history is its promotion rows. The default model is never disabled, and a
version a campaign's current policy version names is refused until the campaign
moves to another model.
"""

from __future__ import annotations

import uuid
from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.modelregistry import selectors
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import set_status
from intentguard.orgs import selectors as org_selectors


class Command(ScopedCommand):
    help = "Disable or enable a model version, as the system"
    tenancy_scope = "system"

    def create_parser(self, prog_name: str, subcommand: str, **kwargs: Any) -> CommandParser:
        # `--version` names the model's version here, in place of Django's own flag.
        return super().create_parser(prog_name, subcommand, conflict_handler="resolve", **kwargs)

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("action", choices=("disable", "enable"))
        parser.add_argument("--id", default=None, dest="model_id")
        parser.add_argument("--name", default=None)
        parser.add_argument("--version", default=None, dest="model_version")
        parser.add_argument("--org", default=None, help="the owner's slug; none: the project")
        parser.add_argument("--reason", required=True)

    def handle(self, *args: Any, **options: Any) -> None:
        model = _model(options)
        try:
            changed = set_status(
                model=model, enable=options["action"] == "enable", reason=options["reason"]
            )
        except DomainError as exc:
            details = "; ".join(f"{f.field}: {f.message}" for f in exc.fields)
            raise CommandError(f"{exc} ({details})" if details else str(exc)) from None
        owner = changed.org.slug if changed.org is not None else "the project"
        self.stdout.write(f"{changed.name} {changed.version} of {owner} is {changed.status}")


def _model(options: dict[str, Any]) -> ModelVersion:
    if options["model_id"]:
        try:
            found = selectors.version_by_id(uuid.UUID(options["model_id"]))
        except ValueError:
            found = None
        if found is None:
            raise CommandError(f"No model version with id {options['model_id']}")
        return found
    if not options["name"]:
        raise CommandError("Name the model version: --id, or --name with --version")
    owner = None
    if options["org"]:
        owner = org_selectors.organization_by_slug(options["org"])
        if owner is None:
            raise CommandError(f"No organization with slug {options['org']!r}")
    versions = list(selectors.versions_named(owner, options["name"]))
    if options["model_version"]:
        versions = [v for v in versions if v.version == options["model_version"]]
    if len(versions) != 1:
        listed = ", ".join(v.version for v in versions) or "none"
        raise CommandError(f"{len(versions)} versions match (of {options['name']}: {listed})")
    return versions[0]
