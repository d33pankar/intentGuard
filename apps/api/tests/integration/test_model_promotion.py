"""EC3: promotion from candidate to active is a recorded, reversible action (ADR-0030).

A promotion writes its row and its audit event; a demotion restores the status and
keeps both rows. No promotion without a recorded run that evaluated the version, none
of a built-in or of another organization's version, and no demotion while a campaign's
current policy names the model. Racing writers settle in the database: of two
promotions at once one wins, and a demotion and a policy version that names the model
each see the other's commit."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from django.db import connection, transaction

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.catalog.services import add_policy_version_for
from intentguard.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from intentguard.core.objects import get_object, put_object
from intentguard.experiments.models import ExperimentRun
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelPromotion, ModelVersion
from intentguard.modelregistry.services import (
    ArtifactMismatchError,
    ModelInUseError,
    ModelNameActiveError,
    ModelNotActiveError,
    ModelNotCandidateError,
    ModelNotEvaluatedError,
    ModelStatusError,
    demote,
    promote,
    set_status,
    sync_registry,
)
from intentguard.modelregistry.services import promotion as promotion_module
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import create_organization
from support.models import REASON, candidate, evaluation_run, promoted
from support.research import register_frozen, small_run
from support.thresholds import threshold_run

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db

DEMOTION = "Moved back while we measure a newer version."


@pytest.fixture
def model(owner: Membership, tmp_path: Path) -> ModelVersion:
    return candidate(owner, tmp_path)


@pytest.fixture
def run(owner: Membership, model: ModelVersion) -> ExperimentRun:
    return evaluation_run(model, owner=owner.org)


def _member(owner: Membership) -> Membership:
    """The member read on the calling thread's connection, as a request reads it."""
    return Membership.objects.select_related("org", "user").get(pk=owner.pk)


def _rows(model: ModelVersion) -> list[tuple[str, str, str]]:
    return list(
        ModelPromotion.objects.filter(model_version=model)
        .order_by("created_at", "id")
        .values_list("action", "from_status", "to_status")
    )


def test_a_promotion_writes_its_row_and_its_event(
    owner: Membership, model: ModelVersion, run: ExperimentRun
) -> None:
    result = promote(
        actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk]
    )

    assert result.status == "active"
    [row] = ModelPromotion.objects.filter(model_version=model)
    assert (row.action, row.from_status, row.to_status, row.actor_id, row.org_id) == (
        "promote",
        "candidate",
        "active",
        owner.user_id,
        owner.org_id,
    )
    assert (row.reason, row.evidence_run_ids) == (REASON, [str(run.pk)])
    [event] = AuditEvent.objects.filter(action="model.promoted")
    assert (event.subject_type, event.subject_id, event.actor_kind) == (
        "model_version",
        model.pk,
        "member",
    )
    assert event.changes == {"status": {"before": "candidate", "after": "active"}}
    assert event.context == {
        "promotion_id": str(row.pk),
        "evidence_run_ids": [str(run.pk)],
        "artifact_sha256": model.artifact_sha256,  # the bytes that now decide
    }
    assert REASON not in str(event.changes) + str(event.context)  # staff's free text stays out


def test_a_demotion_restores_the_status_and_keeps_both_rows(
    owner: Membership, model: ModelVersion
) -> None:
    promoted(owner, model)

    result = demote(actor=owner, model_version_id=model.pk, reason=DEMOTION)

    assert result.status == "candidate"
    assert _rows(model) == [("promote", "candidate", "active"), ("demote", "active", "candidate")]
    assert list(
        AuditEvent.objects.filter(subject_id=model.pk)
        .order_by("created_at", "id")
        .values_list("action", flat=True)
    ) == ["model.registered", "model.promoted", "model.demoted"]
    promoted(owner, result)  # reversible both ways: promoted again with its evidence
    assert ModelVersion.objects.get(pk=model.pk).status == "active"


def test_a_promotion_without_a_run_is_refused(owner: Membership, model: ModelVersion) -> None:
    with pytest.raises(ModelNotEvaluatedError) as refused:
        promote(actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[])

    assert refused.value.code == "model_not_evaluated" and refused.value.status == 409
    assert ModelVersion.objects.get(pk=model.pk).status == "candidate"
    assert _rows(model) == []
    assert not AuditEvent.objects.filter(action="model.promoted").exists()


def test_only_runs_that_evaluated_this_version_are_evidence(
    owner: Membership, model: ModelVersion, run: ExperimentRun, tmp_path: Path
) -> None:
    sync_registry()
    other = candidate(owner, tmp_path, name="acme-other")
    of_other = evaluation_run(other, owner=owner.org)
    on_train = evaluation_run(model, owner=owner.org, split="train")
    project = small_run(register_frozen())  # the project's run of the baseline
    for evidence in ([of_other.pk], [on_train.pk], [project.pk], [run.pk, of_other.pk], [model.pk]):
        with pytest.raises(ModelNotEvaluatedError):
            promote(
                actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=evidence
            )
    assert _rows(model) == []


def test_a_run_is_evidence_of_the_bytes_it_scored_and_only_as_an_evaluation(
    owner: Membership, model: ModelVersion
) -> None:
    """Evidence binds to the bundle's bytes: a run that names the version but scored
    other bytes, or records none, is not evidence; nor is a val run that is not an
    evaluation."""
    other_bytes = evaluation_run(model, owner=owner.org, bundle_sha256="f" * 64)
    no_bytes = evaluation_run(model, owner=owner.org, bundle_sha256="")
    # A threshold run (ADR-0033) holds the bundle's checksum and is still no evaluation.
    threshold = threshold_run(model, owner=owner.org)
    assert threshold.artifacts["bundle_sha256"] == model.artifact_sha256
    for evidence in ([other_bytes.pk], [no_bytes.pk], [threshold.pk]):
        with pytest.raises(ModelNotEvaluatedError):
            promote(
                actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=evidence
            )
    assert _rows(model) == []


def test_another_organizations_run_is_never_evidence(
    owner: Membership, model: ModelVersion, other_owner: Membership, tmp_path: Path
) -> None:
    theirs = candidate(other_owner, tmp_path, name="acme-tfidf")
    their_run = evaluation_run(theirs, owner=other_owner.org)
    with pytest.raises(ModelNotEvaluatedError):
        promote(
            actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[their_run.pk]
        )


def test_no_evidence_reader_refuses_every_promotion(
    owner: Membership, model: ModelVersion, run: ExperimentRun, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(promotion_module, "_evidence_reader", [])
    with pytest.raises(ModelNotEvaluatedError):
        promote(actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk])


def test_a_demotion_of_a_model_in_use_is_refused(
    owner: Membership, model: ModelVersion, product: Product
) -> None:
    promoted(owner, model)
    campaign = Campaign.objects.get(product=product, is_default=True)
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)

    with pytest.raises(ModelInUseError) as refused:
        demote(actor=owner, model_version_id=model.pk, reason=DEMOTION)

    assert refused.value.code == "model_in_use" and refused.value.status == 409
    assert ModelVersion.objects.get(pk=model.pk).status == "active"
    assert _rows(model) == [("promote", "candidate", "active")]
    assert not AuditEvent.objects.filter(action="model.demoted").exists()
    # The campaign moves to another model with a new policy version; then it demotes.
    add_policy_version_for(actor=owner, campaign=campaign)
    assert demote(actor=owner, model_version_id=model.pk, reason=DEMOTION).status == "candidate"
    with connection.cursor() as cursor:  # the refusal left the checks deferred again
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_only_the_newest_policy_version_counts(
    owner: Membership, model: ModelVersion, product: Product
) -> None:
    """An older version that named the model is history: it does not hold the model."""
    promoted(owner, model)
    campaign = Campaign.objects.get(product=product, is_default=True)
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    add_policy_version_for(actor=owner, campaign=campaign)

    assert demote(actor=owner, model_version_id=model.pk, reason=DEMOTION).status == "candidate"
    assert Policy.objects.filter(campaign=campaign, model_version=model).count() == 1


def test_only_a_candidate_is_promoted_and_only_an_active_version_demoted(
    owner: Membership, model: ModelVersion, run: ExperimentRun
) -> None:
    with pytest.raises(ModelNotActiveError):
        demote(actor=owner, model_version_id=model.pk, reason=DEMOTION)
    promote(actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk])
    with pytest.raises(ModelNotCandidateError):
        promote(actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk])
    assert _rows(model) == [("promote", "candidate", "active")]


def test_another_version_of_the_name_is_demoted_first(
    owner: Membership, model: ModelVersion, tmp_path: Path
) -> None:
    promoted(owner, model)
    second = candidate(owner, tmp_path, version="v2")
    second_run = evaluation_run(second, owner=owner.org)

    with pytest.raises(ModelNameActiveError):
        promote(
            actor=owner, model_version_id=second.pk, reason=REASON, evidence_run_ids=[second_run.pk]
        )

    demote(actor=owner, model_version_id=model.pk, reason=DEMOTION)
    promote(
        actor=owner, model_version_id=second.pk, reason=REASON, evidence_run_ids=[second_run.pk]
    )
    assert ModelVersion.objects.get(pk=second.pk).status == "active"


def test_a_built_in_or_another_organizations_version_is_not_found(
    owner: Membership, other_owner: Membership, tmp_path: Path
) -> None:
    sync_registry()
    baseline = ModelVersion.objects.get(name="baseline")
    theirs = candidate(other_owner, tmp_path, name="beta-tfidf")
    for target in (baseline, theirs):
        with pytest.raises(NotFoundError):
            promote(actor=owner, model_version_id=target.pk, reason=REASON, evidence_run_ids=[])
        with pytest.raises(NotFoundError):
            demote(actor=owner, model_version_id=target.pk, reason=DEMOTION)
    assert not ModelPromotion.objects.exists()


@pytest.mark.parametrize("role", [Role.ANALYST, Role.REVIEWER, Role.RESEARCHER])
def test_only_owners_and_admins_promote_and_demote(
    owner: Membership, model: ModelVersion, run: ExperimentRun, role: Role
) -> None:
    user = User.objects.create_user(email=f"{role}@example.com", password=None)
    member = Membership.objects.create(org=owner.org, user=user, role=role)
    with pytest.raises(ForbiddenError, match=r"models\.promote"):
        promote(actor=member, model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk])
    admin = Membership.objects.create(
        org=owner.org,
        user=User.objects.create_user(email="admin@example.com", password=None),
        role=Role.ADMIN,
    )
    promote(actor=admin, model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk])
    with pytest.raises(ForbiddenError, match=r"models\.promote"):
        demote(actor=member, model_version_id=model.pk, reason=DEMOTION)


def test_the_stored_bundle_is_verified_before_a_promotion(
    owner: Membership, model: ModelVersion, run: ExperimentRun
) -> None:
    put_object(model.artifact_uri, get_object(model.artifact_uri)[:-1])

    with pytest.raises(ArtifactMismatchError) as refused:
        promote(actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk])

    assert refused.value.code == "artifact_mismatch"
    assert ModelVersion.objects.get(pk=model.pk).status == "candidate"


def test_an_operator_disables_a_version_once_and_enables_only_a_disabled_one(
    model: ModelVersion,
) -> None:
    set_status(model=model, enable=False, reason="Operator: stop it now.")
    with pytest.raises(ModelStatusError, match="disabled already"):
        set_status(model=model, enable=False, reason="Operator: stop it again.")
    assert set_status(model=model, enable=True, reason="Operator: it is fine.").status == (
        "candidate"
    )
    with pytest.raises(ModelStatusError, match="Only a disabled"):
        set_status(model=model, enable=True, reason="Operator: once more.")
    assert _rows(model) == [
        ("disable", "candidate", "disabled"),
        ("enable", "disabled", "candidate"),
    ]


def test_a_promotions_time_is_its_statements(model: ModelVersion) -> None:
    """`created_at` defaults to the statement's time, not the transaction's: two rows a
    transaction writes are ordered as they were written."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_default FROM information_schema.columns"
            " WHERE table_name = 'modelregistry_modelpromotion' AND column_name = 'created_at'"
        )
        row = cursor.fetchone()
    assert row is not None and row[0] == "statement_timestamp()"


@pytest.mark.django_db(transaction=True)
def test_a_row_written_later_is_newer_whichever_transaction_began_first(
    owner: Membership, tmp_path: Path
) -> None:
    """A demotion whose transaction began before a promotion committed writes its row
    after it, and that row is the newest, as the status the deferred check compares it
    with says. With the transaction's time it would be the older row, and the demotion
    would be refused at commit."""
    model = candidate(owner, tmp_path)
    run = evaluation_run(model, owner=owner.org)
    began, promoted_now = threading.Event(), threading.Event()
    outcome: list[object] = []

    def late_demotion() -> None:
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1")  # the transaction, and its time, begin here
                began.set()
                assert promoted_now.wait(10)
                outcome.append(
                    demote(actor=_member(owner), model_version_id=model.pk, reason=DEMOTION)
                )
        except Exception as exc:
            outcome.append(exc)
        finally:
            connection.close()

    thread = threading.Thread(target=late_demotion, daemon=True)
    thread.start()
    assert began.wait(10)
    promote(
        actor=_member(owner), model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk]
    )
    promoted_now.set()
    thread.join(10)

    [demoted] = outcome
    assert isinstance(demoted, ModelVersion), demoted
    assert _rows(model) == [("promote", "candidate", "active"), ("demote", "active", "candidate")]
    assert ModelVersion.objects.get(pk=model.pk).status == "candidate"


@pytest.mark.parametrize("reason", ["too short", "x" * 501, " " * 20])
def test_a_reason_is_ten_to_five_hundred_characters(
    owner: Membership, model: ModelVersion, run: ExperimentRun, reason: str
) -> None:
    with pytest.raises(InvalidInputError, match="10 to 500 characters"):
        promote(actor=owner, model_version_id=model.pk, reason=reason, evidence_run_ids=[run.pk])


def test_a_reason_is_masked_while_the_organization_masks(
    owner: Membership, model: ModelVersion, run: ExperimentRun
) -> None:
    Organization.objects.filter(pk=owner.org_id).update(mask_pii=True)
    member = _member(owner)
    reason = "Agreed with priya@example.com on a call to +91 98765 43210 today."

    promote(actor=member, model_version_id=model.pk, reason=reason, evidence_run_ids=[run.pk])

    stored = ModelPromotion.objects.get(model_version=model).reason
    assert "priya@example.com" not in stored and "98765" not in stored
    assert "[email]" in stored and "[phone]" in stored


@pytest.fixture
def other_owner(db: None) -> Membership:
    user = User.objects.create_user(email="beta-owner@example.com", password=None)
    org = create_organization(name="Beta", slug="beta", owner=user)
    return Membership.objects.select_related("org", "user").get(org=org, user=user)


# ---- racing writers, each on its own connection -----------------------------------------


@pytest.mark.django_db(transaction=True)
def test_of_two_promotions_at_once_one_wins(
    owner: Membership, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = candidate(owner, tmp_path)
    run = evaluation_run(model, owner=owner.org)
    real_lock = promotion_module._lock

    def hold_then_lock(found: ModelVersion) -> ModelVersion:
        race.hold()
        return real_lock(found)

    monkeypatch.setattr(promotion_module, "_lock", hold_then_lock)

    def promote_it() -> ModelVersion:
        return promote(
            actor=_member(owner),
            model_version_id=model.pk,
            reason=REASON,
            evidence_run_ids=[run.pk],
        )

    outcomes = race.run(promote_it, promote_it)

    assert sorted(type(o).__name__ for o in outcomes) == ["ModelNotCandidateError", "ModelVersion"]
    assert _rows(model) == [("promote", "candidate", "active")]
    assert AuditEvent.objects.filter(action="model.promoted").count() == 1


@pytest.mark.django_db(transaction=True)
def test_a_policy_that_names_the_model_first_refuses_the_demotion(
    owner: Membership, product: Product, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The policy version holds the model's row until it commits; the demotion waits for
    it, then the database's check sees the policy and refuses."""
    model = promoted(owner, candidate(owner, tmp_path))
    campaign = Campaign.objects.get(product=product, is_default=True)
    real_policy_lock = model_services.lock_for_policy
    real_lock = promotion_module._lock

    def lock_then_hold(org: Organization, model_id: object) -> ModelVersion:
        locked = real_policy_lock(org, model_id)  # type: ignore[arg-type]
        race.hold()
        return locked

    def hold_then_lock(found: ModelVersion) -> ModelVersion:
        race.hold()
        return real_lock(found)

    monkeypatch.setattr(model_services, "lock_for_policy", lock_then_hold)
    monkeypatch.setattr(promotion_module, "_lock", hold_then_lock)

    outcomes = race.run(
        lambda: add_policy_version_for(
            actor=_member(owner), campaign=campaign, model_version_id=model.pk
        ),
        lambda: demote(actor=_member(owner), model_version_id=model.pk, reason=DEMOTION),
        in_turn=True,
    )

    assert isinstance(outcomes[0], Policy) and isinstance(outcomes[1], ModelInUseError)
    assert ModelVersion.objects.get(pk=model.pk).status == "active"


@pytest.mark.django_db(transaction=True)
def test_a_demotion_first_refuses_the_policy_that_names_the_model(
    owner: Membership, product: Product, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The demotion holds the row; the policy version waits for it, then reads a
    candidate and refuses (422), writing nothing."""
    model = promoted(owner, candidate(owner, tmp_path))
    campaign = Campaign.objects.get(product=product, is_default=True)
    real_lock = promotion_module._lock

    def lock_then_hold(found: ModelVersion) -> ModelVersion:
        locked = real_lock(found)
        race.hold()
        return locked

    monkeypatch.setattr(promotion_module, "_lock", lock_then_hold)
    versions = Policy.objects.filter(campaign=campaign).count()

    outcomes = race.run(
        lambda: demote(actor=_member(owner), model_version_id=model.pk, reason=DEMOTION),
        lambda: add_policy_version_for(
            actor=_member(owner), campaign=campaign, model_version_id=model.pk
        ),
        in_turn=True,
    )

    assert isinstance(outcomes[0], ModelVersion) and isinstance(outcomes[1], InvalidInputError)
    assert ModelVersion.objects.get(pk=model.pk).status == "candidate"
    assert Policy.objects.filter(campaign=campaign).count() == versions
    assert race.lock_waits == 1


@pytest.mark.django_db(transaction=True)
def test_a_policy_waiting_for_a_promotion_sees_the_model_active(
    owner: Membership, product: Product, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = candidate(owner, tmp_path)
    run = evaluation_run(model, owner=owner.org)
    campaign = Campaign.objects.get(product=product, is_default=True)
    real_lock = promotion_module._lock

    def lock_then_hold(found: ModelVersion) -> ModelVersion:
        locked = real_lock(found)
        race.hold()
        return locked

    monkeypatch.setattr(promotion_module, "_lock", lock_then_hold)

    outcomes = race.run(
        lambda: promote(
            actor=_member(owner),
            model_version_id=model.pk,
            reason=REASON,
            evidence_run_ids=[run.pk],
        ),
        lambda: add_policy_version_for(
            actor=_member(owner), campaign=campaign, model_version_id=model.pk
        ),
        in_turn=True,
    )

    assert isinstance(outcomes[0], ModelVersion) and isinstance(outcomes[1], Policy)
    assert Policy.objects.filter(campaign=campaign).order_by("-version")[0].model_version_id == (
        model.pk
    )


@pytest.mark.django_db(transaction=True)
def test_two_policies_share_the_model_while_a_demotion_waits_for_both(
    owner: Membership, product: Product, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two policy versions of two campaigns hold the model `FOR SHARE` at once (neither
    waits for the other: a built-in every organization names never serializes their
    policy writes); the demotion waits for both, then the database's check sees both
    policies and refuses. Every writer takes its campaign before the model, and the
    demotion the model alone, so no wait is a circle."""
    from intentguard.catalog.services import create_campaign

    model = promoted(owner, candidate(owner, tmp_path))
    first = Campaign.objects.get(product=product, is_default=True)
    second = create_campaign(actor=owner, product=product, name="Second")
    real_policy_lock = model_services.lock_for_policy

    def lock_then_hold(org: Organization, model_id: object) -> ModelVersion:
        locked = real_policy_lock(org, model_id)  # type: ignore[arg-type]
        race.hold()
        return locked

    monkeypatch.setattr(model_services, "lock_for_policy", lock_then_hold)

    outcomes = race.run(
        lambda: add_policy_version_for(
            actor=_member(owner), campaign=first, model_version_id=model.pk
        ),
        lambda: add_policy_version_for(
            actor=_member(owner), campaign=second, model_version_id=model.pk
        ),
        lambda: demote(actor=_member(owner), model_version_id=model.pk, reason=DEMOTION),
        in_turn=True,
    )

    assert (race.held, race.lock_waits) == (2, 1)  # both policies held the model at once
    assert isinstance(outcomes[0], Policy) and isinstance(outcomes[1], Policy)
    assert isinstance(outcomes[2], ModelInUseError)
    assert Policy.objects.filter(model_version=model).count() == 2
    assert ModelVersion.objects.get(pk=model.pk).status == "active"


@pytest.mark.django_db(transaction=True)
def test_a_policy_that_comes_after_a_waiting_demotion_waits_behind_it(
    owner: Membership, product: Product, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The version's queue is fair: policy A holds the model, the demotion waits for it,
    and policy B, arriving after the demotion, waits behind it instead of sharing the
    model with A (row locks alone would let B in, and a stream of policies would starve
    the demotion). A commits; the demotion sees A's policy and is refused; then B."""
    from intentguard.catalog.services import create_campaign

    model = promoted(owner, candidate(owner, tmp_path))
    first = Campaign.objects.get(product=product, is_default=True)
    second = create_campaign(actor=owner, product=product, name="Second")
    real_policy_lock = model_services.lock_for_policy
    holders: list[str] = []

    def first_one_holds(org: Organization, model_id: object) -> ModelVersion:
        locked = real_policy_lock(org, model_id)  # type: ignore[arg-type]
        if not holders:
            holders.append("first")
            race.hold()
        return locked

    monkeypatch.setattr(model_services, "lock_for_policy", first_one_holds)

    outcomes = race.run(
        lambda: add_policy_version_for(
            actor=_member(owner), campaign=first, model_version_id=model.pk
        ),
        lambda: demote(actor=_member(owner), model_version_id=model.pk, reason=DEMOTION),
        lambda: add_policy_version_for(
            actor=_member(owner), campaign=second, model_version_id=model.pk
        ),
        in_turn=True,
    )

    assert (race.held, race.lock_waits) == (1, 2)  # B queued behind the waiting demotion
    assert isinstance(outcomes[0], Policy) and isinstance(outcomes[1], ModelInUseError)
    assert isinstance(outcomes[2], Policy)
    assert ModelVersion.objects.get(pk=model.pk).status == "active"


@pytest.mark.django_db(transaction=True)
def test_a_demotion_holding_the_model_refuses_two_waiting_policies(
    owner: Membership, product: Product, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The demotion holds the model's row; two policy versions, each holding its own
    campaign, wait for it, then read a candidate and refuse. The demotion never needs a
    campaign, so it finishes."""
    from intentguard.catalog.services import create_campaign

    model = promoted(owner, candidate(owner, tmp_path))
    first = Campaign.objects.get(product=product, is_default=True)
    second = create_campaign(actor=owner, product=product, name="Second")
    real_lock = promotion_module._lock

    def lock_then_hold(found: ModelVersion) -> ModelVersion:
        locked = real_lock(found)
        race.hold()
        return locked

    monkeypatch.setattr(promotion_module, "_lock", lock_then_hold)

    outcomes = race.run(
        lambda: demote(actor=_member(owner), model_version_id=model.pk, reason=DEMOTION),
        lambda: add_policy_version_for(
            actor=_member(owner), campaign=first, model_version_id=model.pk
        ),
        lambda: add_policy_version_for(
            actor=_member(owner), campaign=second, model_version_id=model.pk
        ),
        in_turn=True,
    )

    assert (race.held, race.lock_waits) == (1, 2)
    assert isinstance(outcomes[0], ModelVersion) and outcomes[0].status == "candidate"
    assert all(isinstance(o, InvalidInputError) for o in outcomes[1:]), outcomes
    assert not Policy.objects.filter(model_version=model).exists()


@pytest.mark.django_db(transaction=True)
def test_two_versions_of_one_name_promoted_at_once_leave_one_active(
    owner: Membership, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each locks its own row, so neither waits: the partial unique index on the active
    name refuses the second insert's status, and the refusal is a 409, not a 500."""
    v1 = candidate(owner, tmp_path, version="v1")
    v2 = candidate(owner, tmp_path, version="v2")
    runs = {v1.pk: evaluation_run(v1, owner=owner.org), v2.pk: evaluation_run(v2, owner=owner.org)}
    real_lock = promotion_module._lock

    def hold_then_lock(found: ModelVersion) -> ModelVersion:
        race.hold()
        return real_lock(found)

    monkeypatch.setattr(promotion_module, "_lock", hold_then_lock)

    def promote_it(version: ModelVersion) -> ModelVersion:
        return promote(
            actor=_member(owner),
            model_version_id=version.pk,
            reason=REASON,
            evidence_run_ids=[runs[version.pk].pk],
        )

    outcomes = race.run(lambda: promote_it(v1), lambda: promote_it(v2))

    assert sorted(type(o).__name__ for o in outcomes) == ["ModelNameActiveError", "ModelVersion"]
    assert ModelVersion.objects.filter(org=owner.org, status="active").count() == 1
    assert ModelPromotion.objects.filter(model_version__in=[v1, v2]).count() == 1
    assert AuditEvent.objects.filter(action="model.promoted").count() == 1


@pytest.mark.django_db(transaction=True)
def test_a_promotion_and_an_operators_disable_at_once_leave_one_history(
    owner: Membership, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both lock the row; whichever commits first, the other reads its status under the
    lock: a promotion of a disabled version is refused, and a disable after the
    promotion takes the active version out. The status is always the newest row's."""
    model = candidate(owner, tmp_path)
    run = evaluation_run(model, owner=owner.org)
    real_lock = promotion_module._lock

    def hold_then_lock(found: ModelVersion) -> ModelVersion:
        race.hold()
        return real_lock(found)

    monkeypatch.setattr(promotion_module, "_lock", hold_then_lock)

    outcomes = race.run(
        lambda: promote(
            actor=_member(owner),
            model_version_id=model.pk,
            reason=REASON,
            evidence_run_ids=[run.pk],
        ),
        lambda: set_status(
            model=ModelVersion.objects.get(pk=model.pk),
            enable=False,
            reason="Operator: stop it now.",
        ),
    )

    assert isinstance(outcomes[1], ModelVersion)  # a disable takes either status
    history = _rows(model)
    if isinstance(outcomes[0], ModelNotCandidateError):
        assert history == [("disable", "candidate", "disabled")]
    else:
        assert isinstance(outcomes[0], ModelVersion)
        assert history == [("promote", "candidate", "active"), ("disable", "active", "disabled")]
    assert ModelVersion.objects.get(pk=model.pk).status == "disabled"
