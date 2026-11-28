"""The registry's facts are the database's (ADR-0030, `modelregistry/0005`,
`catalog/0004`), whatever writes the rows: a model version's status is where its
promotions leave it, and a campaign's newest policy version names no model, or an
active one its organization may use.

The two are deferred constraint triggers, checked at commit or at `SET CONSTRAINTS ALL
IMMEDIATE`, which each test runs inside a savepoint to see the refusal without losing
its transaction. Every write here goes around the services, as a raw statement would."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from django.db import IntegrityError, connection, transaction

from intentguard.accounts.models import User
from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.core.db import violated_constraint
from intentguard.modelregistry.models import (
    MAX_EVIDENCE,
    REASON_MAX,
    REASON_MIN,
    ModelPromotion,
    ModelVersion,
)
from intentguard.modelregistry.services import set_status, sync_registry
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization
from support.models import REASON, candidate, promoted

pytestmark = pytest.mark.django_db


def _check_now() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def _settled() -> None:
    """The checks of what the test wrote so far run now, as its commit would run them,
    and later writes are deferred again."""
    _check_now()
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")


def _refused(write: object, constraint: str) -> None:
    """`write` (a callable) is refused by `constraint` once the checks run."""
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        write()  # type: ignore[operator]
        _check_now()
    assert violated_constraint(refused.value) == constraint, str(refused.value)


def _promotion(model: ModelVersion, **fields: object) -> ModelPromotion:
    values: dict[str, object] = {
        "org_id": model.org_id,
        "model_version": model,
        "action": "promote",
        "from_status": "candidate",
        "to_status": "active",
        "actor": User.objects.first(),
        "reason": REASON,
        "evidence_run_ids": ["00000000-0000-0000-0000-000000000001"],
        **fields,
    }
    return ModelPromotion.objects.create(**values)


def _policy(campaign: Campaign, model: ModelVersion | None) -> Policy:
    last = Policy.objects.filter(campaign=campaign).order_by("-version")[0]
    return Policy.objects.create(
        org=campaign.org, campaign=campaign, version=last.version + 1, model_version=model
    )


@pytest.fixture
def model(owner: Membership, tmp_path: Path) -> ModelVersion:
    return candidate(owner, tmp_path)


@pytest.fixture
def campaign(product: Product) -> Campaign:
    return Campaign.objects.get(product=product, is_default=True)


def test_a_status_written_without_its_promotion_row_fails(model: ModelVersion) -> None:
    _refused(
        lambda: ModelVersion.objects.filter(pk=model.pk).update(status="active"),
        "model_status_promoted",
    )
    assert ModelVersion.objects.get(pk=model.pk).status == "candidate"


def test_a_promotion_row_without_its_status_fails(model: ModelVersion) -> None:
    _refused(lambda: _promotion(model), "model_status_promoted")
    assert not ModelPromotion.objects.exists()


def test_the_row_and_the_status_together_pass(model: ModelVersion) -> None:
    with transaction.atomic():
        ModelVersion.objects.filter(pk=model.pk).update(status="active")  # either order
        _promotion(model)
        _check_now()
    assert ModelVersion.objects.get(pk=model.pk).status == "active"


def test_a_promotion_that_starts_where_the_history_did_not_leave_it_fails(
    model: ModelVersion,
) -> None:
    def twice() -> None:
        _promotion(model)
        _promotion(model)  # candidate -> active again, from active
        ModelVersion.objects.filter(pk=model.pk).update(status="active")

    _refused(twice, "model_promotion_history")


def test_a_promotion_of_another_owner_fails(model: ModelVersion) -> None:
    other = Organization.objects.create(name="Other", slug="other")

    def foreign() -> None:
        _promotion(model, org_id=other.pk)
        ModelVersion.objects.filter(pk=model.pk).update(status="active")

    _refused(foreign, "model_promotion_owner")


def test_an_organizations_version_starts_as_a_candidate(model: ModelVersion) -> None:
    def active_at_birth() -> None:
        row = ModelVersion.objects.get(pk=model.pk)
        row.pk = None
        row.id = None
        row.version = "v2"
        row.status = "active"
        row.save(force_insert=True)

    _refused(active_at_birth, "model_status_promoted")


def test_a_built_ins_status_needs_its_row_too() -> None:
    sync_registry()
    zeroshot = ModelVersion.objects.get(name="zeroshot")
    _refused(
        lambda: ModelVersion.objects.filter(pk=zeroshot.pk).update(status="disabled"),
        "model_status_promoted",
    )


def test_a_policy_naming_a_candidate_fails(model: ModelVersion, campaign: Campaign) -> None:
    _refused(lambda: _policy(campaign, model), "policy_model_active")
    assert not Policy.objects.filter(model_version=model).exists()


def test_a_policy_naming_another_organizations_model_fails(
    campaign: Campaign, tmp_path: Path
) -> None:
    user = User.objects.create_user(email="beta@example.com", password=None)
    org = create_organization(name="Beta", slug="beta", owner=user)
    beta_owner = Membership.objects.select_related("org", "user").get(org=org, user=user)
    theirs = promoted(beta_owner, candidate(beta_owner, tmp_path, name="beta-tfidf"))
    _refused(lambda: _policy(campaign, theirs), "policy_model_active")


def test_a_policy_naming_a_disabled_built_in_fails(campaign: Campaign) -> None:
    sync_registry()
    zeroshot = ModelVersion.objects.get(name="zeroshot")
    set_status(model=zeroshot, enable=False, reason=REASON)
    _refused(lambda: _policy(campaign, zeroshot), "policy_model_active")


def test_a_policy_naming_an_active_model_passes(
    owner: Membership, model: ModelVersion, campaign: Campaign
) -> None:
    promoted(owner, model)
    sync_registry()
    with transaction.atomic():
        _policy(campaign, model)
        _policy(campaign, ModelVersion.objects.get(name="zeroshot"))
        _check_now()


def test_only_the_newest_version_is_held(
    owner: Membership, model: ModelVersion, campaign: Campaign
) -> None:
    """A version that named the model and was followed by another is history."""
    promoted(owner, model)
    with transaction.atomic():
        _policy(campaign, model)
        _policy(campaign, None)
        ModelVersion.objects.filter(pk=model.pk).update(status="candidate")
        _promotion(
            model, action="demote", from_status="active", to_status="candidate", evidence_run_ids=[]
        )
        _check_now()


def test_a_status_change_of_a_model_in_use_fails(
    owner: Membership, model: ModelVersion, campaign: Campaign
) -> None:
    promoted(owner, model)
    _policy(campaign, model)
    _settled()  # committed, as far as the checks go

    def demoted_around_the_service() -> None:
        _promotion(
            model, action="demote", from_status="active", to_status="candidate", evidence_run_ids=[]
        )
        ModelVersion.objects.filter(pk=model.pk).update(status="candidate")

    _refused(demoted_around_the_service, "model_in_use")


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("id", "a new id"),
        ("org", "another organization"),
        ("name", "renamed"),
        ("version", "v9"),
        ("family", "onnx_classifier"),
        ("artifact_uri", "models/elsewhere/bundle.zip"),
        ("artifact_sha256", "0" * 64),
        ("artifact_size", 1),
        ("base_model", "someone/else@abc"),
    ],
)
def test_a_versions_owner_name_and_bundle_never_change(
    owner: Membership, model: ModelVersion, campaign: Campaign, column: str, value: object
) -> None:
    """`trg_modelversion_pinned`: the bytes a version was registered, measured and
    promoted with are the bytes it scores with, in use or not, refused at once."""
    promoted(owner, model)
    _policy(campaign, model)
    _settled()
    if column == "org":
        value = Organization.objects.create(name="Other", slug="other")
    elif column == "id":
        value = uuid.uuid7()  # the bundle's key is computed from it
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        ModelVersion.objects.filter(pk=model.pk).update(**{column: value})
    assert violated_constraint(refused.value) == "model_version_pinned"


def test_what_describes_a_version_may_change(model: ModelVersion) -> None:
    ModelVersion.objects.filter(pk=model.pk).update(
        label="Acme, retrained", description="Notes", metrics={"accuracy": 0.9}
    )
    sync_registry()  # the built-ins' sync writes their rows again, unchanged where pinned
    sync_registry()
    _check_now()
    assert ModelVersion.objects.get(pk=model.pk).label == "Acme, retrained"


def test_the_evidence_and_reason_checks_hold_the_models_limits(model: ModelVersion) -> None:
    """`ck_modelpromotion_evidence` is raw SQL: its bound is `MAX_EVIDENCE`, the one the
    schemas and the service read, and the reason's are `REASON_MIN` and `REASON_MAX`."""
    ids = [f"00000000-0000-0000-0000-{n:012d}" for n in range(MAX_EVIDENCE + 1)]
    with transaction.atomic():
        _promotion(model, evidence_run_ids=ids[:MAX_EVIDENCE])
        transaction.set_rollback(True)
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        _promotion(model, evidence_run_ids=ids)
    assert violated_constraint(refused.value) == "ck_modelpromotion_evidence"
    for length in (REASON_MIN, REASON_MAX):
        with transaction.atomic():
            _promotion(model, reason="x" * length)
            transaction.set_rollback(True)
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        _promotion(model, reason="x" * (REASON_MIN - 1))
    assert violated_constraint(refused.value) == "ck_modelpromotion_reason"


@pytest.mark.parametrize(
    ("fields", "constraint"),
    [
        ({"from_status": "active", "to_status": "candidate"}, "ck_modelpromotion_transition"),
        ({"action": "enable", "from_status": "active"}, "ck_modelpromotion_transition"),
        ({"reason": "short"}, "ck_modelpromotion_reason"),
        ({"actor": None}, "ck_modelpromotion_actor"),
        ({"evidence_run_ids": []}, "ck_modelpromotion_evidence"),
        ({"evidence_run_ids": {"run": "x"}}, "ck_modelpromotion_evidence"),
        (
            {"evidence_run_ids": [str(n) for n in range(MAX_EVIDENCE + 1)]},
            "ck_modelpromotion_evidence",
        ),
    ],
)
def test_a_promotion_row_holds_its_shape(
    model: ModelVersion, fields: dict[str, object], constraint: str
) -> None:
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        _promotion(model, **fields)
    assert violated_constraint(refused.value) == constraint
