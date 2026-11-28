"""The project's rows of the model registry: the built-ins this build ships, mirrored
by `sync_registry`, and how a request's model resolves (ADR-0030). A status changes
only through the service, which writes its promotion row."""

import pytest
from django.db import IntegrityError, connection, transaction

from intentguard.core.errors import InvalidInputError
from intentguard.modelregistry.models import ModelPromotion, ModelVersion
from intentguard.modelregistry.selectors import models_visible_to
from intentguard.modelregistry.services import (
    ModelStatusError,
    resolve_model,
    set_status,
    sync_registry,
)
from intentguard.orgs.models import Organization

pytestmark = pytest.mark.django_db

REASON = "Operator maintenance for the test suite"


def test_registry_has_the_baseline_as_default(org: Organization) -> None:
    sync_registry()  # idempotent over the migration-seeded row
    row = models_visible_to(org).get(name="baseline")  # annotates `calibrated`
    assert row.version == "baseline-tfidf-lr-v1" and row.is_default and row.status == "active"
    assert (row.org_id, row.family, row.artifact_sha256, row.calibrated) == (
        None,
        "baseline",
        "",
        False,
    )
    assert resolve_model(org, None, None).pk == row.pk
    assert resolve_model(org, "baseline", None).pk == row.pk
    assert resolve_model(None, "baseline", None).pk == row.pk


def test_sync_is_idempotent_and_restores_a_default() -> None:
    ModelVersion.objects.update(is_default=False)
    rows = sync_registry()
    assert [r.name for r in rows] == ["baseline", "zeroshot"]
    assert ModelVersion.objects.filter(is_default=True).count() == 1
    assert sync_registry() == rows


def test_resolve_rejects_unknown_disabled_and_bad_styles(org: Organization) -> None:
    sync_registry()
    with pytest.raises(InvalidInputError, match="Unknown or inactive"):
        resolve_model(org, "nope", None)
    with pytest.raises(InvalidInputError, match="takes no prompt style"):
        resolve_model(org, "baseline", "direct")
    zeroshot = ModelVersion.objects.get(name="zeroshot")
    set_status(model=zeroshot, enable=False, reason=REASON)
    with pytest.raises(InvalidInputError, match="Unknown or inactive"):
        resolve_model(org, "zeroshot", None)  # lazy sync never re-enables a disabled model


def test_a_status_changes_through_the_service_with_its_promotion_row() -> None:
    sync_registry()
    zeroshot = ModelVersion.objects.get(name="zeroshot")

    set_status(model=zeroshot, enable=False, reason=REASON)
    set_status(model=zeroshot, enable=True, reason=REASON)

    zeroshot.refresh_from_db()
    assert zeroshot.status == "active"  # a built-in returns to active
    rows: list[tuple[object, ...]] = list(
        ModelPromotion.objects.filter(model_version=zeroshot)
        .order_by("created_at", "id")
        .values_list("action", "from_status", "to_status", "actor", "org")
    )
    assert rows == [
        ("disable", "active", "disabled", None, None),
        ("enable", "disabled", "active", None, None),
    ]


def test_the_default_is_never_disabled_and_a_status_never_moves_without_its_row() -> None:
    sync_registry()
    baseline = ModelVersion.objects.get(name="baseline")
    with pytest.raises(ModelStatusError, match="default model is never disabled"):
        set_status(model=baseline, enable=False, reason=REASON)

    # Written around the service, a status fails the database's check at commit.
    with (
        pytest.raises(IntegrityError, match="its promotions leave it active"),
        transaction.atomic(),
    ):
        ModelVersion.objects.filter(name="zeroshot").update(status="disabled")
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert ModelVersion.objects.get(name="zeroshot").status == "active"


def test_an_empty_registry_heals_itself(org: Organization) -> None:
    ModelVersion.objects.all().delete()
    assert resolve_model(org, None, None).name == "baseline"


def test_zeroshot_is_registered_with_its_prompt_styles(org: Organization) -> None:
    sync_registry()
    row = ModelVersion.objects.get(name="zeroshot")
    assert row.prompt_styles == ["direct", "literal", "role"] and not row.is_default
    assert resolve_model(org, "zeroshot", "role").pk == row.pk
    with pytest.raises(InvalidInputError, match="Unknown prompt style"):
        resolve_model(org, "zeroshot", "mystic")
