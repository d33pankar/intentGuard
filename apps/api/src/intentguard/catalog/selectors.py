from __future__ import annotations

import uuid
from collections.abc import Iterable

from django.db.models import Exists, OuterRef, QuerySet, Subquery

from intentguard.catalog.models import Campaign, CampaignStatus, Policy, Product, ShadowRule
from intentguard.core.errors import FieldError, InvalidInputError, NotFoundError
from intentguard.modelregistry.models import ModelStatus
from intentguard.orgs.models import Organization


def products_of(org: Organization, *, include_archived: bool = False) -> QuerySet[Product]:
    qs = Product.objects.for_org(org)
    if not include_archived:
        qs = qs.filter(is_archived=False)
    return qs.order_by("name")


def product_or_404(org: Organization, product_id: uuid.UUID) -> Product:
    product = Product.objects.for_org(org).filter(pk=product_id).first()
    if product is None:
        raise NotFoundError("Product not found")
    return product


def campaigns_of(
    org: Organization,
    *,
    product_id: uuid.UUID | None = None,
    model_version_id: uuid.UUID | None = None,
) -> QuerySet[Campaign]:
    """The organization's campaigns; with `model_version_id`, those whose current policy
    version names that model."""
    qs = Campaign.objects.for_org(org).select_related("product")
    if product_id is not None:
        qs = qs.filter(product_id=product_id)
    if model_version_id is not None:
        # The campaign's newest version (`OuterRef("campaign")`: the version's own
        # campaign), when it names the model.
        newest = Policy.objects.filter(campaign=OuterRef("campaign")).order_by("-version")
        names = Policy.objects.filter(
            campaign=OuterRef("pk"),
            model_version_id=model_version_id,
            pk=Subquery(newest.values("pk")[:1]),
        )
        qs = qs.filter(Exists(names))
    return qs.order_by("product__name", "-is_default", "name")


def with_current_models(campaigns: Iterable[Campaign]) -> list[Campaign]:
    """The campaigns, each holding the model its current policy version names (None:
    the default model) for `Campaign.model_version`, read in one query."""
    rows = list(campaigns)
    newest = (
        Policy.objects.filter(campaign_id__in=[c.pk for c in rows])
        .order_by("campaign_id", "-version")
        .distinct("campaign_id")
        .select_related("model_version")
    )
    models = {policy.campaign_id: policy.model_version for policy in newest}
    for campaign in rows:
        campaign.current_model = models.get(campaign.pk)
    return rows


def campaign_or_404(org: Organization, campaign_id: uuid.UUID) -> Campaign:
    campaign = (
        Campaign.objects.for_org(org).select_related("product").filter(pk=campaign_id).first()
    )
    if campaign is None:
        raise NotFoundError("Campaign not found")
    return campaign


def campaigns_by_id(
    org: Organization | uuid.UUID, campaign_ids: list[uuid.UUID]
) -> dict[uuid.UUID, Campaign]:
    """The organization's campaigns with these ids, by id."""
    return Campaign.objects.for_org(org).in_bulk(campaign_ids)


def policies_of(campaign: Campaign) -> QuerySet[Policy]:
    return (
        Policy.objects.filter(campaign=campaign)
        .select_related("created_by", "model_version")
        .order_by("-version")
    )


def current_policy(campaign: Campaign) -> Policy:
    policy = policies_of(campaign).first()
    if policy is None:  # pragma: no cover - every campaign is created with a v1
        raise NotFoundError("Campaign has no policy")
    return policy


def product_by_code(org: Organization, code: str) -> Product:
    product = Product.objects.for_org(org).filter(code=code.strip()).first()
    if product is None:
        raise NotFoundError(f"Product {code!r} not found")
    return product


def campaign_for(
    org: Organization,
    *,
    campaign_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    product_code: str | None = None,
) -> Campaign:
    """The campaign a request names: by id, or the default campaign of the product it
    names by id or code. A request that names a campaign is served by it, whatever
    product it also names (as ingest always did; attempts require the two to agree,
    which is their rule). The product is loaded with the campaign; the campaign's
    status is `require_open`'s business, checked when the caller is ready (replays are
    looked up first)."""
    if campaign_id is not None:
        return campaign_or_404(org, campaign_id)
    product = None
    if product_id is not None:
        product = product_or_404(org, product_id)
    elif product_code:
        product = product_by_code(org, product_code)
    if product is None:
        raise InvalidInputError(
            "Provide a product (id or code) or a campaign",
            fields=[FieldError("product_code", "required")],
        )
    default = (
        Campaign.objects.for_org(org)
        .select_related("product")
        .filter(product=product, is_default=True)
        .first()
    )
    if default is None:
        raise InvalidInputError(f"Product {product.code!r} has no default campaign")
    return default


def require_open(campaign: Campaign, *, allow_paused: bool = False) -> None:
    """New records go to an active campaign of a product not archived; contact
    attempts also accept a paused campaign (question 4 of 09), never an archived one."""
    closed = campaign.status == CampaignStatus.ARCHIVED or (
        campaign.status == CampaignStatus.PAUSED and not allow_paused
    )
    if closed:
        raise InvalidInputError(f"Campaign {campaign.name!r} is {campaign.status}")
    if campaign.product.is_archived:
        raise InvalidInputError(f"Product {campaign.product.code!r} is archived")


# ---- shadow rules (ADR-0032) --------------------------------------------------------


def shadow_rules_of(campaign: Campaign) -> QuerySet[ShadowRule]:
    """The campaign's rules, enabled ones first, then the newest."""
    return (
        ShadowRule.objects.for_org(campaign.org_id)
        .filter(campaign=campaign)
        .select_related("model_version", "created_by")
        .order_by("-enabled", "-created_at", "-id")
    )


def enabled_shadow_rules(campaign_id: uuid.UUID, org_id: uuid.UUID) -> list[ShadowRule]:
    """The campaign's enabled rules whose model is not disabled, oldest first: what the
    scoring transaction samples (a plain read: it takes no lock). A rule of a model an
    operator disabled queues nothing until the model is enabled again."""
    return list(
        ShadowRule.objects.for_org(org_id)
        .filter(campaign_id=campaign_id, enabled=True)
        .exclude(model_version__status=ModelStatus.DISABLED)
        .order_by("created_at", "id")
    )


def shadow_rule_or_404(campaign: Campaign, rule_id: uuid.UUID) -> ShadowRule:
    rule = shadow_rules_of(campaign).filter(pk=rule_id).first()
    if rule is None:
        raise NotFoundError("Shadow rule not found")
    return rule
