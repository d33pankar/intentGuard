from __future__ import annotations

import uuid

from django.http import HttpRequest
from ninja import Query, Router, Status
from ninja.throttling import BaseThrottle

from intentguard.catalog import selectors, services
from intentguard.catalog.schemas import (
    CampaignIn,
    CampaignOut,
    CampaignUpdateIn,
    PolicyIn,
    PolicyOut,
    ProductIn,
    ProductOut,
    ProductUpdateIn,
    ShadowRuleIn,
    ShadowRuleOut,
)
from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.throttling import ActorRateThrottle
from intentguard.domain.auth import Permission
from intentguard.orgs.auth import api_key_auth
from intentguard.orgs.context import current_membership, current_org
from intentguard.orgs.services import require

products_router = Router(tags=["products"], auth=[session_auth, api_key_auth])
campaigns_router = Router(tags=["campaigns"], auth=[session_auth, api_key_auth])
READ: list[BaseThrottle] = [ActorRateThrottle("read")]
WRITE: list[BaseThrottle] = [ActorRateThrottle("write")]


@products_router.get("", response=Envelope[list[ProductOut]], operation_id="products_list")
def list_products(
    request: HttpRequest, include_archived: bool = Query(default=False)
) -> Envelope[list[ProductOut]]:
    org = current_org(request)
    products = selectors.products_of(org, include_archived=include_archived)
    return ok([ProductOut.from_orm(p) for p in products])


@products_router.post(
    "", response={201: Envelope[ProductOut]}, auth=session_auth, operation_id="products_create"
)
def create_product(request: HttpRequest, payload: ProductIn) -> Status[Envelope[ProductOut]]:
    product = services.create_product(actor=current_membership(request), **payload.model_dump())
    return Status(201, ok(ProductOut.from_orm(product)))


@products_router.get("/{product_id}", response=Envelope[ProductOut], operation_id="products_get")
def get_product(request: HttpRequest, product_id: uuid.UUID) -> Envelope[ProductOut]:
    return ok(ProductOut.from_orm(selectors.product_or_404(current_org(request), product_id)))


@products_router.patch(
    "/{product_id}",
    response=Envelope[ProductOut],
    auth=session_auth,
    operation_id="products_update",
)
def update_product(
    request: HttpRequest, product_id: uuid.UUID, payload: ProductUpdateIn
) -> Envelope[ProductOut]:
    membership = current_membership(request)
    product = selectors.product_or_404(membership.org, product_id)
    product = services.update_product(actor=membership, product=product, **payload.model_dump())
    return ok(ProductOut.from_orm(product))


@campaigns_router.get("", response=Envelope[list[CampaignOut]], operation_id="campaigns_list")
def list_campaigns(
    request: HttpRequest,
    product_id: uuid.UUID | None = Query(default=None),
    model_version_id: uuid.UUID | None = Query(
        default=None, description="Only the campaigns whose current policy names this model"
    ),
) -> Envelope[list[CampaignOut]]:
    org = current_org(request)
    campaigns = selectors.campaigns_of(
        org, product_id=product_id, model_version_id=model_version_id
    )
    return ok([CampaignOut.from_orm(c) for c in selectors.with_current_models(campaigns)])


@campaigns_router.post(
    "", response={201: Envelope[CampaignOut]}, auth=session_auth, operation_id="campaigns_create"
)
def create_campaign(request: HttpRequest, payload: CampaignIn) -> Status[Envelope[CampaignOut]]:
    membership = current_membership(request)
    product = selectors.product_or_404(membership.org, payload.product_id)
    campaign = services.create_campaign(
        actor=membership, product=product, name=payload.name, window_policy=payload.window_policy
    )
    [campaign] = selectors.with_current_models([campaign])
    return Status(201, ok(CampaignOut.from_orm(campaign)))


@campaigns_router.get(
    "/{campaign_id}", response=Envelope[CampaignOut], operation_id="campaigns_get"
)
def get_campaign(request: HttpRequest, campaign_id: uuid.UUID) -> Envelope[CampaignOut]:
    campaign = selectors.campaign_or_404(current_org(request), campaign_id)
    [campaign] = selectors.with_current_models([campaign])
    return ok(CampaignOut.from_orm(campaign))


@campaigns_router.patch(
    "/{campaign_id}",
    response=Envelope[CampaignOut],
    auth=session_auth,
    operation_id="campaigns_update",
)
def update_campaign(
    request: HttpRequest, campaign_id: uuid.UUID, payload: CampaignUpdateIn
) -> Envelope[CampaignOut]:
    membership = current_membership(request)
    campaign = selectors.campaign_or_404(membership.org, campaign_id)
    campaign = services.update_campaign(actor=membership, campaign=campaign, **payload.model_dump())
    [campaign] = selectors.with_current_models([campaign])
    return ok(CampaignOut.from_orm(campaign))


@campaigns_router.get(
    "/{campaign_id}/policies", response=Envelope[list[PolicyOut]], operation_id="policies_list"
)
def list_policies(request: HttpRequest, campaign_id: uuid.UUID) -> Envelope[list[PolicyOut]]:
    campaign = selectors.campaign_or_404(current_org(request), campaign_id)
    return ok([PolicyOut.from_orm(p) for p in selectors.policies_of(campaign)])


@campaigns_router.get(
    "/{campaign_id}/policies/current", response=Envelope[PolicyOut], operation_id="policies_current"
)
def current_policy(request: HttpRequest, campaign_id: uuid.UUID) -> Envelope[PolicyOut]:
    campaign = selectors.campaign_or_404(current_org(request), campaign_id)
    return ok(PolicyOut.from_orm(selectors.current_policy(campaign)))


@campaigns_router.post(
    "/{campaign_id}/policies",
    response={201: Envelope[PolicyOut]},
    auth=session_auth,
    operation_id="policies_create",
    summary="Add a policy version to a campaign",
    description=(
        "`catalog.manage`. `model_version_id` names the model that scores the campaign's "
        "communications ingested after it (ADR-0030): an active model the organization may "
        "use, a built-in or its own; null for the default model. A candidate, a disabled "
        "model or another organization's is 422 (`model_version_id`: is not an active model). "
        "`score_kind` `calibrated` makes the band and the threshold read calibrated scores "
        "(ADR-0031); it needs `model_version_id` and that model's calibration for its prompt "
        "style, 422 (`score_kind`) otherwise. `cost_review` (0 or more) is what a review "
        "costs; `source_run_id` names the `threshold` run the numbers came from (ADR-0033): "
        "one the organization may read, holding a choice of this threshold, band, costs and "
        "score kind for `model_version_id` in the model's own prompt style, 422 "
        "`policy_run_mismatch` otherwise; the fusion fields are not part of a threshold run's "
        "match. A `fusion` run (4.9) instead needs the version's model, score kind and the "
        "numbers of its fusion: `weighted`'s `channel_weights` or `learned`'s "
        "`config.learned`, as the run chose them (422 `policy_run_mismatch`). "
        "The engine does not read the costs. A windowed campaign (ADR-0035) fuses each "
        "window's channels with `fusion` (`average`, `weighted` or `learned`; 422 `fusion` "
        "otherwise; `learned` needs its numbers in `config.learned`, 422 "
        "`learned_config_invalid` otherwise), "
        "`channel_weights` (per channel, 0 or more, not all 0; a channel not named weighs 1; "
        "422 `channel_weights`), `expected_channels` (reported missing when absent; each "
        "once; 422 `expected_channels`), `within_channel` (`latest` or `mean`) and "
        "`review_on_conflict`; a per-communication campaign never reads them. A windowed "
        "campaign's window with no version waits until `min_channels` channels (1 to 4; "
        "422 `min_channels`) have an input that counts (a usable score with a weight above "
        "0, never a bare reply) or it holds an opt-out, which never waits, and is decided "
        "with what it has `cutoff_hours` after its first "
        "communication was received (1 to 720; 422 `cutoff_hours`); neither is part of a "
        "run's match."
    ),
)
def create_policy(
    request: HttpRequest, campaign_id: uuid.UUID, payload: PolicyIn
) -> Status[Envelope[PolicyOut]]:
    membership = current_membership(request)
    campaign = selectors.campaign_or_404(membership.org, campaign_id)
    policy = services.add_policy_version_for(
        actor=membership, campaign=campaign, **payload.model_dump()
    )
    return Status(201, ok(PolicyOut.from_orm(policy)))


# ---- shadow rules (ADR-0032): research.manage, session only ----------------------------


@campaigns_router.get(
    "/{campaign_id}/shadow-rules",
    response=Envelope[list[ShadowRuleOut]],
    auth=session_auth,
    throttle=READ,
    operation_id="shadow_rules_list",
    summary="The campaign's shadow models, enabled first (research.manage)",
)
def list_shadow_rules(
    request: HttpRequest, campaign_id: uuid.UUID
) -> Envelope[list[ShadowRuleOut]]:
    membership = require(current_membership(request), Permission.RESEARCH_MANAGE)
    campaign = selectors.campaign_or_404(membership.org, campaign_id)
    return ok([ShadowRuleOut.from_orm(rule) for rule in selectors.shadow_rules_of(campaign)])


@campaigns_router.post(
    "/{campaign_id}/shadow-rules",
    response={201: Envelope[ShadowRuleOut]},
    auth=session_auth,
    throttle=WRITE,
    operation_id="shadow_rules_create",
    summary="Shadow a model on the campaign (research.manage)",
    description=(
        "The model (a candidate or an active version the organization may read) scores "
        "`sample_percent` in 100 of the campaign's communications from now on, beside the "
        "model that decides, in `prompt_style` (blank: its own default). Its scores never "
        "decide (ADR-0032). 409 `shadow_limit` when the campaign already shadows three "
        "models, `shadow_rule_exists` when this model already shadows it in that style; "
        "422 (`model_version_id`) for a disabled model, another organization's or none."
    ),
)
def create_shadow_rule(
    request: HttpRequest, campaign_id: uuid.UUID, payload: ShadowRuleIn
) -> Status[Envelope[ShadowRuleOut]]:
    membership = current_membership(request)
    campaign = selectors.campaign_or_404(membership.org, campaign_id)
    rule = services.create_shadow_rule(
        actor=membership,
        campaign=campaign,
        model_version_id=payload.model_version_id,
        prompt_style=payload.prompt_style,
        sample_percent=payload.sample_percent,
    )
    return Status(201, ok(ShadowRuleOut.from_orm(selectors.shadow_rule_or_404(campaign, rule.pk))))


@campaigns_router.delete(
    "/{campaign_id}/shadow-rules/{rule_id}",
    response=Envelope[ShadowRuleOut],
    auth=session_auth,
    throttle=WRITE,
    operation_id="shadow_rules_stop",
    summary="Stop shadowing; the rule and its shadow assessments are kept (research.manage)",
)
def stop_shadow_rule(
    request: HttpRequest, campaign_id: uuid.UUID, rule_id: uuid.UUID
) -> Envelope[ShadowRuleOut]:
    membership = current_membership(request)
    campaign = selectors.campaign_or_404(membership.org, campaign_id)
    services.stop_shadow_rule(actor=membership, campaign=campaign, rule_id=rule_id)
    return ok(ShadowRuleOut.from_orm(selectors.shadow_rule_or_404(campaign, rule_id)))
