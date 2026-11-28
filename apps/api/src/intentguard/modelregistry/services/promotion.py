"""Promotion and demotion (ADR-0030, EC3): a model version's status changes only with a
row of `modelregistry_modelpromotion`, which the database requires at commit.

- `promote` (owners and admins, `models.promote`) moves an organization's candidate to
  `active`. It needs a reason, the stored bundle's checksum verified, and at least one
  recorded run that evaluated this model version, and these bytes, on val or test (409
  `model_not_evaluated`): no promotion without a measurement. The runs are read by the
  experiments slice, which sits above this one and connects its reader at start-up
  (`connect_evidence_reader`); with none connected every promotion is refused.
- `demote` takes an active version back to `candidate`. A campaign's current policy
  version may not name it: the database's deferred trigger refuses that
  (`model_in_use`), and the refusal is turned into a 409 here, by its name.
- `disable` and `enable` are an operator's (`manage.py model_status`), written as the
  system. Enabling returns an organization's version to `candidate` (it is promoted
  again, with its evidence) and a built-in to `active`.

Every write takes the version's turn in its queue exclusive (`serving.queue_for_version`,
a transaction-level advisory lock), then its row `FOR NO KEY UPDATE`, writes the
promotion, the status and its event, and asks the database to check its deferred
triggers before the transaction ends, so their refusals are this service's to answer.
A policy version that names a model (`lock_for_policy`) and a scoring job while it
writes a model's decision (`serving.hold_active`) take the same turn shared, then the
row `FOR SHARE`: they never wait for each other, and wait for a status change only in
their order of arrival, so a stream of decisions never starves a demotion. The row
locks hold against writers that go around the services.

Lock order, which no writer breaks, so none waits for another in a circle:
- a status change (`promote`, `demote`, `set_status`): the version's turn (exclusive),
  then its row; nothing else (its deferred checks read campaigns and policies without
  locking them);
- a policy version: the version's turn (shared) and its row, then its campaign
  (`catalog.services.add_policy_version`);
- a scoring job's decision: its communication, then the version's turn (shared) and
  its row, then its effective customer (`decisions.services.lock_effective_customer`),
  then its campaign, which its decision row's foreign key share-locks.
Every reader thus takes the version before the campaign, and nothing that holds a
customer or a campaign waits for a version: a demotion queued between a decision and
a policy version closes no circle.

Reasons are free text written by staff: masked while the organization masks
(ADR-0024), never in a log line, an audit payload or a problem detail.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from typing import NoReturn

from django.db import IntegrityError, connection, transaction

from intentguard.accounts.models import User
from intentguard.audit.services import record
from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError, FieldError, InvalidInputError
from intentguard.domain.audit import AuditAction, AuditActor, changes_between
from intentguard.domain.auth import Permission
from intentguard.domain.masking import mask_text
from intentguard.modelregistry import selectors
from intentguard.modelregistry.models import (
    MAX_EVIDENCE,
    REASON_MAX,
    REASON_MIN,
    ModelPromotion,
    ModelStatus,
    ModelVersion,
    PromotionAction,
)
from intentguard.modelregistry.services.artifacts import verify_artifact
from intentguard.modelregistry.services.serving import queue_for_version, share_lock_status
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import require
from intentguard.scoring import registry

OPERATOR = "model_status"
# The constraint triggers whose refusals the writes here answer (`modelregistry/0005`,
# `catalog/0004`): checked before each write's transaction ends, then deferred again.
CHECK_NOW = (
    "SET CONSTRAINTS ctrg_modelversion_status_promoted, ctrg_modelpromotion_status_promoted,"
    " ctrg_modelversion_in_use IMMEDIATE"
)
DEFER_AGAIN = (
    "SET CONSTRAINTS ctrg_modelversion_status_promoted, ctrg_modelpromotion_status_promoted,"
    " ctrg_modelversion_in_use DEFERRED"
)
IN_USE = "model_in_use"
ACTIVE_NAME = "uniq_modelversion_active_name"

type EvidenceReader = Callable[
    [Organization, ModelVersion, frozenset[uuid.UUID]], frozenset[uuid.UUID]
]
_evidence_reader: list[EvidenceReader] = []


class ModelNotCandidateError(ConflictError):
    code = "model_not_candidate"
    title = "Only a candidate model version can be promoted"


class ModelNotActiveError(ConflictError):
    code = "model_not_active"
    title = "Only an active model version can be demoted"


class ModelNotEvaluatedError(ConflictError):
    code = "model_not_evaluated"
    title = "A promotion needs a recorded run that evaluated this model version"


class ModelInUseError(ConflictError):
    code = "model_in_use"
    title = "A campaign's current policy version uses this model version"


class ModelNameActiveError(ConflictError):
    code = "model_name_active"
    title = "Another version of this model is active; demote it first"


class ModelStatusError(ConflictError):
    code = "model_status_unchanged"
    title = "The model version is not in a status this action moves it from"


def connect_evidence_reader(reader: EvidenceReader) -> None:
    """The experiments slice's reader of evaluation runs, connected at start-up
    (`experiments.apps`): given an organization, a model version and run ids, the ids
    among them of runs the organization may read that evaluated the version."""
    _evidence_reader[:] = [reader]


def _stored_reason(org: Organization | None, reason: str) -> str:
    """The reason as it is stored: stripped, 10 to 500 characters, and with phones and
    emails masked while the organization masks."""
    stripped = reason.strip()
    stored = mask_text(stripped, region=org.default_region) if org and org.mask_pii else stripped
    if not REASON_MIN <= len(stripped) <= REASON_MAX or not REASON_MIN <= len(stored) <= REASON_MAX:
        raise InvalidInputError(
            f"A reason is {REASON_MIN} to {REASON_MAX} characters",
            fields=[FieldError("reason", f"{REASON_MIN} to {REASON_MAX} characters")],
        )
    if "\x00" in stored:
        raise InvalidInputError(
            "A reason holds no NUL character", fields=[FieldError("reason", "holds a NUL")]
        )
    return stored


def _checked_evidence(
    org: Organization, model: ModelVersion, run_ids: Sequence[uuid.UUID]
) -> list[str]:
    ids = frozenset(run_ids)
    if len(ids) > MAX_EVIDENCE:
        raise InvalidInputError(
            f"At most {MAX_EVIDENCE} evidence runs",
            fields=[FieldError("evidence_run_ids", f"at most {MAX_EVIDENCE}")],
        )
    evaluated = _evidence_reader[0](org, model, ids) if ids and _evidence_reader else frozenset()
    if not ids or evaluated != ids:
        raise ModelNotEvaluatedError(
            "Name at least one recorded val or test evaluation run of this model version "
            "that your organization may read; every run named must be one",
            fields=[FieldError("evidence_run_ids", "runs that evaluated this model version")],
        )
    return sorted(str(run_id) for run_id in ids)


def _lock(model: ModelVersion) -> ModelVersion:
    """The version's turn in its queue, exclusive, then its row: the decisions and
    policy versions holding it finish first, and those that come later wait."""
    queue_for_version(model.pk, exclusive=True)
    return ModelVersion.objects.select_for_update(no_key=True).get(pk=model.pk)


def _check_deferred() -> None:
    """Run the deferred triggers' checks now, inside the transaction, then defer them
    again for whatever the caller's transaction writes next."""
    with connection.cursor() as cursor:
        cursor.execute(CHECK_NOW)
        cursor.execute(DEFER_AGAIN)


def _refuse(exc: IntegrityError) -> NoReturn:
    constraint = violated_constraint(exc)
    if constraint == IN_USE:
        raise ModelInUseError(
            "A campaign's current policy version uses this model version: give the campaign "
            "another model with a new policy version first"
        ) from None
    if constraint == ACTIVE_NAME:
        raise ModelNameActiveError from None
    raise exc


def _move(
    locked: ModelVersion,
    *,
    action: PromotionAction,
    to_status: ModelStatus,
    actor: AuditActor,
    user: User | None,
    reason: str,
    evidence: list[str],
    event: AuditAction | None,
) -> ModelPromotion:
    """The promotion row, the new status and the organization's event, under the lock."""
    before = locked.status
    promotion = ModelPromotion.objects.create(
        org_id=locked.org_id,
        model_version=locked,
        action=action,
        from_status=before,
        to_status=to_status,
        actor=user,
        reason=reason,
        evidence_run_ids=evidence,
    )
    locked.status = to_status
    locked.save(update_fields=["status", "updated_at"])
    if event is not None and locked.org is not None:
        context: dict[str, object] = {"promotion_id": str(promotion.pk)}
        if evidence:
            context["evidence_run_ids"] = evidence
        if action == PromotionAction.PROMOTE and locked.artifact_sha256:
            context["artifact_sha256"] = locked.artifact_sha256  # the bytes that now decide
        record(
            org=locked.org,
            actor=actor,
            action=event,
            subject_type="model_version",
            subject_id=locked.pk,
            subject_label=f"{locked.name} {locked.version}"[:120],
            changes=changes_between({"status": str(before)}, {"status": str(to_status)}),
            context=context,
        )
    _check_deferred()
    return promotion


def promote(
    *,
    actor: Membership,
    model_version_id: uuid.UUID,
    reason: str,
    evidence_run_ids: Sequence[uuid.UUID],
) -> ModelVersion:
    """The organization's candidate, made active (see the module docstring)."""
    require(actor, Permission.MODELS_PROMOTE)
    org = actor.org
    model = selectors.owned_model_or_404(org, model_version_id)
    stored = _stored_reason(org, reason)
    if model.status != ModelStatus.CANDIDATE:
        raise ModelNotCandidateError
    evidence = _checked_evidence(org, model, evidence_run_ids)
    if model.family in registry.BUNDLE_FAMILIES:
        verify_artifact(model)  # streamed and hashed before the lock: a bundle may be large
    try:
        with transaction.atomic():
            locked = _lock(model)
            if locked.status != ModelStatus.CANDIDATE:
                raise ModelNotCandidateError
            _move(
                locked,
                action=PromotionAction.PROMOTE,
                to_status=ModelStatus.ACTIVE,
                actor=audit_actor(actor),
                user=actor.user,
                reason=stored,
                evidence=evidence,
                event=AuditAction.MODEL_PROMOTED,
            )
    except IntegrityError as exc:
        _refuse(exc)
    return locked


def demote(*, actor: Membership, model_version_id: uuid.UUID, reason: str) -> ModelVersion:
    """The organization's active version, back to `candidate`; refused while a
    campaign's current policy version names it (409 `model_in_use`)."""
    require(actor, Permission.MODELS_PROMOTE)
    org = actor.org
    model = selectors.owned_model_or_404(org, model_version_id)
    stored = _stored_reason(org, reason)
    try:
        with transaction.atomic():
            locked = _lock(model)
            if locked.status != ModelStatus.ACTIVE:
                raise ModelNotActiveError
            _move(
                locked,
                action=PromotionAction.DEMOTE,
                to_status=ModelStatus.CANDIDATE,
                actor=audit_actor(actor),
                user=actor.user,
                reason=stored,
                evidence=[],
                event=AuditAction.MODEL_DEMOTED,
            )
    except IntegrityError as exc:
        _refuse(exc)
    return locked


def set_status(*, model: ModelVersion, enable: bool, reason: str) -> ModelVersion:
    """An operator's disabling or enabling of any version, the project's included,
    written as the system: a disabled version takes no request, and an enabled one
    returns to `candidate` (a built-in to `active`). The default model is never
    disabled, and a version a campaign's current policy names is refused
    (`model_in_use`)."""
    stored = _stored_reason(model.org, reason)
    system = AuditActor.system(OPERATOR)
    try:
        with transaction.atomic():
            locked = _lock(model)
            if enable:
                if locked.status != ModelStatus.DISABLED:
                    raise ModelStatusError("Only a disabled model version is enabled")
                # A built-in returns to active; a trained version (an organization's,
                # or the project's, ADR-0031) to candidate, to be promoted again.
                builtin = locked.family in registry.BUILTIN_FAMILIES
                action, to_status = (
                    PromotionAction.ENABLE,
                    (ModelStatus.ACTIVE if builtin else ModelStatus.CANDIDATE),
                )
                event = AuditAction.MODEL_ENABLED
            else:
                if locked.status == ModelStatus.DISABLED:
                    raise ModelStatusError("The model version is disabled already")
                if locked.is_default:
                    raise ModelStatusError(
                        "The default model is never disabled: every request without a model "
                        "and every policy version without one scores with it"
                    )
                action, to_status, event = (
                    PromotionAction.DISABLE,
                    ModelStatus.DISABLED,
                    AuditAction.MODEL_DISABLED,
                )
            _move(
                locked,
                action=action,
                to_status=to_status,
                actor=system,
                user=None,
                reason=stored,
                evidence=[],
                event=event,
            )
    except IntegrityError as exc:
        _refuse(exc)
    return locked


def lock_for_policy(org: Organization, model_version_id: uuid.UUID) -> ModelVersion:
    """The model version a new policy version names, its turn shared and its row `FOR
    SHARE` until the policy's transaction ends: a demotion waits for it and then sees
    it, while other policy versions naming the same model (a built-in every
    organization uses) never wait for each other. Active and visible to the
    organization, or a 422 that says nothing of whether it exists."""
    model = ModelVersion.objects.visible_to(org).filter(pk=model_version_id).first()
    if model is None or share_lock_status(model.pk) != ModelStatus.ACTIVE:
        raise InvalidInputError(
            "A policy version names an active model",
            fields=[FieldError("model_version_id", "is not an active model")],
        )
    return model
