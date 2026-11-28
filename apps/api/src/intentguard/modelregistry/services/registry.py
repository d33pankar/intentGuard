"""Keep the project's rows in step with the built-ins this build ships, and resolve
which model version a scoring request means (ADR-0030).

A name means the organization's active version of that name, else the project's
newest active one: an organization's model never takes a built-in's name, and has one
active version per name (`uniq_modelversion_active_name`). A candidate or a disabled
version is never a model a request may name (422).
"""

from __future__ import annotations

from django.db import transaction

from intentguard.core.errors import FieldError, InvalidInputError
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.orgs.models import Organization
from intentguard.scoring import registry


@transaction.atomic
def sync_registry() -> list[ModelVersion]:
    """One project row per built-in scorer (created active, as a built-in starts); the
    first active built-in becomes the default when none is."""
    rows: list[ModelVersion] = []
    for spec in registry.SPECS.values():
        row, _ = ModelVersion.objects.update_or_create(
            org=None,
            name=spec.name,
            version=spec.version,
            defaults={
                "kind": spec.kind,
                "family": spec.name,
                "label": spec.label,
                "description": spec.description,
                "prompt_styles": list(spec.prompt_styles),
                "default_prompt_style": spec.default_prompt_style or "",
            },
            create_defaults={
                "kind": spec.kind,
                "family": spec.name,
                "label": spec.label,
                "description": spec.description,
                "prompt_styles": list(spec.prompt_styles),
                "default_prompt_style": spec.default_prompt_style or "",
                "status": ModelStatus.ACTIVE,
            },
        )
        rows.append(row)
    if not ModelVersion.objects.filter(is_default=True, status=ModelStatus.ACTIVE).exists():
        ModelVersion.objects.filter(is_default=True).update(is_default=False)
        default = (
            ModelVersion.objects.owned_by(None)
            .filter(name=registry.DEFAULT_SCORER, status=ModelStatus.ACTIVE)
            .first()
        )
        if default is not None:
            default.is_default = True
            default.save(update_fields=["is_default", "updated_at"])
    return rows


def builtin_names() -> frozenset[str]:
    """The names an organization's model may not take: the built-ins this build ships
    and every project row's."""
    project = ModelVersion.objects.owned_by(None).values_list("name", flat=True)
    return frozenset(registry.SPECS) | frozenset(project)


def builtin_family_names() -> frozenset[str]:
    """The names a project's trained model may not take (ADR-0031): the built-ins this
    build ships and the project rows that are not trained bundles. Another version of a
    project's trained model takes its name."""
    project = (
        ModelVersion.objects.owned_by(None)
        .exclude(family__in=registry.BUNDLE_FAMILIES)
        .values_list("name", flat=True)
    )
    return frozenset(registry.SPECS) | frozenset(project)


def held_by_an_organization(name: str) -> bool:
    """Whether some organization has a version of this name: a project trained model
    may not take it, as an organization's may not take the project's (ADR-0031)."""
    return ModelVersion.objects.filter(org__isnull=False, name=name).exists()


def _project_named(name: str) -> bool:
    return ModelVersion.objects.owned_by(None).filter(name=name).exists()


def registered_version(owner: Organization | None, name: str, version: str) -> ModelVersion | None:
    """The registry row of one model version, whatever its status: what a research run
    names (ADR-0028). `owner`'s own version of that name, else the project's (`None`:
    the project's only, as a project run may name nothing else). A built-in the table
    does not know yet is synced first, as `resolve_model` heals an empty registry; an
    unknown version stays None."""
    rows = ModelVersion.objects.filter(name=name, version=version)
    row = (rows.owned_by(owner).first() if owner is not None else None) or rows.owned_by(
        None
    ).first()
    if row is None and name in registry.SPECS and not _project_named(name):
        sync_registry()
        row = rows.owned_by(None).first()
    return row


def _active_model(org: Organization | None, name: str) -> ModelVersion | None:
    active = ModelVersion.objects.filter(name=name, status=ModelStatus.ACTIVE)
    own = active.owned_by(org).first() if org is not None else None
    return own or active.owned_by(None).order_by("-created_at", "-id").first()


def _default_model() -> ModelVersion | None:
    return ModelVersion.objects.filter(is_default=True, status=ModelStatus.ACTIVE).first()


def resolve_model(
    org: Organization | None, name: str | None, prompt_style: str | None
) -> ModelVersion:
    """The active model version `org`'s request means, the default when it names none;
    validates the prompt style too."""
    if name:
        row = _active_model(org, name)
        if row is None and name in registry.SPECS and not _project_named(name):
            sync_registry()  # self-heals an empty registry; a disabled model stays an error
            row = _active_model(org, name)
        if row is None:
            # The name is not repeated: a misplaced field can carry a person's name.
            raise InvalidInputError(
                "Unknown or inactive model", fields=[FieldError("model", "is not an active model")]
            )
    else:
        row = _default_model()
        if row is None:
            sync_registry()  # self-heals an empty registry; a disabled default stays an error
            row = _default_model()
        if row is None:
            raise InvalidInputError("No default model is active; run `manage.py sync_models`")
    check_prompt_style(row, prompt_style)
    return row


def check_style_accepted(org: Organization, prompt_style: str) -> None:
    """Refuse a prompt style that no active model the organization may use takes: what a
    batch's defaults are checked against when they leave the model to each record's
    campaign (ADR-0030)."""
    if not ModelVersion.objects.owned_by(None).exists():
        sync_registry()  # self-heals an empty registry, as resolve_model does
    styles = (
        ModelVersion.objects.visible_to(org)
        .filter(status=ModelStatus.ACTIVE)
        .values_list("prompt_styles", flat=True)
    )
    if not any(prompt_style in (accepted or []) for accepted in styles):
        raise InvalidInputError(
            "No active model takes this prompt style",
            fields=[FieldError("prompt_style", "no active model takes it")],
        )


def check_prompt_style(row: ModelVersion, prompt_style: str | None) -> str | None:
    """The style `row` scores with for `prompt_style`, or a 422."""
    try:
        return registry.check_prompt_style(
            row.name,
            tuple(row.prompt_styles or ()),
            row.default_prompt_style or None,
            prompt_style,
        )
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from exc
