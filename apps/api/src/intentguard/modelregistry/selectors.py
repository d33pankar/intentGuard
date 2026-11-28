"""Reads of the model registry (ADR-0030). A caller reads the project's versions (the
built-ins) and its organization's own (`visible_to`); a write looks its version up among
its organization's own (`owned_by`), so a built-in is never promoted, demoted or
otherwise written through the API, and another organization's version is never found.

A calibration (ADR-0031) is its version's owner's, so it is visible exactly when its
version is; reads still filter it with `visible_to`. Calibrations are append-only and
never replaced, so one read once stays what it was: the worker and a new policy version
read it without a lock."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from django.db.models import Case, Exists, F, OuterRef, Prefetch, QuerySet, Value, When

from intentguard.core.errors import NotFoundError
from intentguard.modelregistry.models import (
    Calibration,
    ModelFamily,
    ModelPromotion,
    ModelStatus,
    ModelVersion,
)
from intentguard.orgs.models import Organization


def models_visible_to(org: Organization) -> QuerySet[ModelVersion]:
    """The built-ins first, the default leading, then the organization's own by name,
    newest version first; each row says whether the organization owns it (`owned`) and
    whether it has a calibration for its default prompt style (`has_calibration`)."""
    return (
        ModelVersion.objects.visible_to(org)
        .select_related("credential")  # an `llm` version's provider and host (ADR-0036)
        # CASE, not `org_id = <org>`: that is NULL, not false, for a project row.
        .annotate(
            owned=Case(When(org_id=org.pk, then=Value(True)), default=Value(False)),
            # Calibrated for the style it scores with when a request names none.
            has_calibration=Exists(
                Calibration.objects.visible_to(org).filter(
                    model_version=OuterRef("pk"), prompt_style=OuterRef("default_prompt_style")
                )
            ),
        )
        .order_by("-is_default", F("org_id").asc(nulls_first=True), "name", "-created_at", "-id")
    )


def model_or_404(org: Organization, model_id: uuid.UUID) -> ModelVersion:
    """A version the organization may read, with its calibrations, one per prompt style."""
    model = (
        models_visible_to(org)
        .select_related("created_by")
        .prefetch_related(
            Prefetch(
                "calibrations",
                queryset=Calibration.objects.visible_to(org).order_by("prompt_style"),
            )
        )
        .filter(pk=model_id)
        .first()
    )
    if model is None:
        raise NotFoundError("Model not found")
    return model


def calibration_for(model: ModelVersion, prompt_style: str | None) -> Calibration | None:
    """The version's calibration for `prompt_style` ('' for none), owned as the version
    is. Never replaced once written, so it needs no lock."""
    return (
        Calibration.objects.owned_by(model.org_id)
        .filter(model_version=model, prompt_style=prompt_style or "")
        .first()
    )


def shadowable_model(org: Organization, model_id: uuid.UUID) -> ModelVersion | None:
    """A version the organization may shadow (ADR-0032): one it may read, a candidate or
    an active one; None for a disabled version, another organization's or none."""
    return (
        ModelVersion.objects.visible_to(org)
        .exclude(status=ModelStatus.DISABLED)
        .filter(pk=model_id)
        .first()
    )


def visible_versions(org: Organization, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, ModelVersion]:
    """The versions among `ids` the organization may read, by id."""
    return {m.pk: m for m in ModelVersion.objects.visible_to(org).filter(pk__in=list(ids))}


def owned_model_or_404(org: Organization, model_id: uuid.UUID) -> ModelVersion:
    """A version the organization owns: the project's take no API write."""
    model = ModelVersion.objects.owned_by(org).filter(pk=model_id).first()
    if model is None:
        raise NotFoundError("Model not found")
    return model


def promotions_of(model: ModelVersion) -> QuerySet[ModelPromotion]:
    """The version's promotions, newest first. A built-in's reasons are an operator's:
    the API shows them empty (`ModelPromotion.shown_reason`)."""
    return ModelPromotion.objects.filter(model_version=model).select_related("actor")


def version_named(org: Organization, name: str, version: str) -> ModelVersion | None:
    """The organization's own version of `name`, `version`."""
    return ModelVersion.objects.owned_by(org).filter(name=name, version=version).first()


def version_by_id(model_id: uuid.UUID) -> ModelVersion | None:
    """Any version, for the command line: an operator's `model_status`."""
    return ModelVersion.objects.select_related("org").filter(pk=model_id).first()


def versions_named(owner: Organization | None, name: str) -> QuerySet[ModelVersion]:
    """The owner's versions of `name` (`None`: the project's), newest first."""
    return (
        ModelVersion.objects.owned_by(owner)
        .select_related("org")
        .filter(name=name)
        .order_by("-created_at", "-id")
    )


def remote_version_ids(ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """The versions among `ids` that are remote (family `llm`, ADR-0036): their jobs are
    the `llm` queue's."""
    return set(
        ModelVersion.objects.filter(pk__in=list(ids), family=ModelFamily.LLM).values_list(
            "pk", flat=True
        )
    )
