"""Model versions (ADR-0030): the built-ins and the organization's own, their promotion
history, and promotion and demotion. Session only and throttled: any member reads,
`models.promote` (owners and admins) promotes and demotes. A bundle version is
registered from the command line (`manage.py model_import`), never uploaded: a bundle
may be hundreds of megabytes. An LLM scorer (ADR-0036) is registered here, from one of
the organization's credentials (`research.manage`)."""

from __future__ import annotations

import uuid

from django.http import HttpRequest
from ninja import Query, Router, Status
from ninja.throttling import BaseThrottle

from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.pagination import paginate
from intentguard.core.throttling import ActorRateThrottle
from intentguard.modelregistry import selectors, services
from intentguard.modelregistry.schemas import (
    DemoteIn,
    LlmScorerIn,
    ModelPromotionPage,
    ModelVersionDetailOut,
    ModelVersionOut,
    PromoteIn,
)
from intentguard.orgs.context import current_membership

router = Router(tags=["models"], auth=session_auth)
READ: list[BaseThrottle] = [ActorRateThrottle("read")]
WRITE: list[BaseThrottle] = [ActorRateThrottle("write")]


@router.get(
    "",
    response=Envelope[list[ModelVersionOut]],
    throttle=READ,
    operation_id="models_list",
    summary="Model versions: the built-ins and the organization's own",
)
def list_models(request: HttpRequest) -> Envelope[list[ModelVersionOut]]:
    org = current_membership(request).org
    return ok([ModelVersionOut.from_orm(m) for m in selectors.models_visible_to(org)])


@router.post(
    "/llm",
    response={201: Envelope[ModelVersionDetailOut]},
    throttle=WRITE,
    operation_id="llm_scorers_create",
    summary="Register an LLM scorer candidate from a credential (research.manage)",
    description=(
        "A model version of family `llm`, born `candidate`: it never decides until it is "
        "shadowed, measured and promoted. Needs an owner's consent for the credential's "
        "host (409 `consent_missing`) and an active credential of the organization (422 "
        "otherwise; 409 `credential_revoked`). 409 `model_version_taken` for a name and "
        "version the organization has."
    ),
)
def create_llm_scorer(
    request: HttpRequest, payload: LlmScorerIn
) -> Status[Envelope[ModelVersionDetailOut]]:
    membership = current_membership(request)
    model = services.register_llm_scorer(
        actor=membership,
        credential_id=payload.credential_id,
        name=payload.name,
        version=payload.version,
        label=payload.label,
        description=payload.description,
    )
    return Status(
        201, ok(ModelVersionDetailOut.from_orm(selectors.model_or_404(membership.org, model.pk)))
    )


@router.get(
    "/{model_id}",
    response=Envelope[ModelVersionDetailOut],
    throttle=READ,
    operation_id="models_get",
    summary="One model version with its configuration and headline metrics",
)
def get_model(request: HttpRequest, model_id: uuid.UUID) -> Envelope[ModelVersionDetailOut]:
    org = current_membership(request).org
    return ok(ModelVersionDetailOut.from_orm(selectors.model_or_404(org, model_id)))


@router.get(
    "/{model_id}/promotions",
    response=Envelope[ModelPromotionPage],
    throttle=READ,
    operation_id="model_promotions_list",
    summary="A model version's promotions and demotions, newest first",
)
def list_promotions(
    request: HttpRequest,
    model_id: uuid.UUID,
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[ModelPromotionPage]:
    model = selectors.model_or_404(current_membership(request).org, model_id)
    page = paginate(selectors.promotions_of(model), cursor=cursor, limit=limit)
    return ok(ModelPromotionPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@router.post(
    "/{model_id}/promote",
    response=Envelope[ModelVersionDetailOut],
    throttle=WRITE,
    operation_id="models_promote",
    summary="Promote a candidate of the organization to active (models.promote)",
    description=(
        "Needs a reason (10 to 500 characters) and at least one recorded val or test run "
        "that evaluated this model version (409 `model_not_evaluated`). The stored bundle's "
        "checksum is verified first (409 `artifact_mismatch`). 409 `model_not_candidate` "
        "when it is not a candidate, `model_name_active` while another version of its name "
        "is active. A built-in or another organization's version is not found (404)."
    ),
)
def promote_model(
    request: HttpRequest, model_id: uuid.UUID, payload: PromoteIn
) -> Envelope[ModelVersionDetailOut]:
    membership = current_membership(request)
    services.promote(
        actor=membership,
        model_version_id=model_id,
        reason=payload.reason,
        evidence_run_ids=payload.evidence_run_ids,
    )
    return ok(ModelVersionDetailOut.from_orm(selectors.model_or_404(membership.org, model_id)))


@router.post(
    "/{model_id}/demote",
    response=Envelope[ModelVersionDetailOut],
    throttle=WRITE,
    operation_id="models_demote",
    summary="Take an active version of the organization back to candidate (models.promote)",
    description=(
        "Needs a reason (10 to 500 characters). 409 `model_in_use` while a campaign's "
        "current policy version names it: give the campaign another model first. 409 "
        "`model_not_active` when it is not active. A built-in or another organization's "
        "version is not found (404)."
    ),
)
def demote_model(
    request: HttpRequest, model_id: uuid.UUID, payload: DemoteIn
) -> Envelope[ModelVersionDetailOut]:
    membership = current_membership(request)
    services.demote(actor=membership, model_version_id=model_id, reason=payload.reason)
    return ok(ModelVersionDetailOut.from_orm(selectors.model_or_404(membership.org, model_id)))
