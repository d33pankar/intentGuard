"""Catalogue writes. A product always has a default campaign; a campaign always
has a policy version; policies are never updated, only appended (ADR-0008). A
campaign's shadow rules (ADR-0032) start and stop. Each write records its audit event
in its transaction (ADR-0016).

A policy version's numbers come from a named run or are stated by hand (ADR-0033): with
`source_run_id`, the run must be one the organization may read and hold the version's
numbers (`policy_rules`, with the checks of a version's fusion, its learned numbers and
its readiness). The experiments slice sits above, so it connects its reader of runs at
start-up (`connect_source_run_reader`); with no reader connected, no version names a
run. Runs are append-only, so the check takes no lock.

The products, campaigns, policy versions and shadow rules are here; the policy checks,
which read no row, are `catalog.services.policy_rules`, whose public names this package
re-exports."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.audit.services import record
from intentguard.catalog.models import (
    Campaign,
    CampaignStatus,
    Fusion,
    Policy,
    Product,
    ScoreKind,
    ShadowRule,
    WindowPolicy,
    WithinChannel,
)
from intentguard.catalog.services.policy_rules import (
    LEARNED_FIELD,
    FusionNumbers,
    LearnedConfigInvalidError,
    PolicyRunMismatchError,
    SourceRun,
    check_fusion,
    check_learned,
    check_readiness,
    check_source_run,
)
from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError, FieldError, InvalidInputError, NotFoundError
from intentguard.domain.audit import AuditAction, changes_between
from intentguard.domain.auth import Permission
from intentguard.domain.costs import Costs
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.shadow import SAMPLE_MAX, SAMPLE_MIN, SHADOW_LIMIT
from intentguard.domain.windows import CUTOFF_HOURS_DEFAULT, MIN_CHANNELS_DEFAULT
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import require

DEFAULT_CAMPAIGN_NAME = "Default"
# Two writes of one product code, or of one campaign name for a product (a create or a
# rename), that both passed the existence check race; the later write violates one of
# these (catalog/models.py).
PRODUCT_CODE_TAKEN = "uniq_product_org_code"
CAMPAIGN_NAME_TAKEN = "uniq_campaign_org_product_name"
SHADOW_RULE_TAKEN = "uniq_shadowrule_enabled"


# ---- products -----------------------------------------------------------------


def _product_code_taken(org: Organization, code: str) -> bool:
    return Product.objects.for_org(org).filter(code=code).exists()


def _code_taken(code: str) -> ConflictError:
    return ConflictError(f"A product with code {code!r} already exists")


def create_product(
    *,
    actor: Membership,
    code: str,
    name: str,
    description: str = "",
    metadata: dict[str, object] | None = None,
) -> Product:
    """The product, its Default campaign and that campaign's first policy version,
    written in one transaction.

    A code that another request took after the check is refused exactly like a code
    taken before it.
    """
    require(actor, Permission.CATALOG_MANAGE)
    if _product_code_taken(actor.org, code):
        raise _code_taken(code)
    try:
        return _insert_product(
            actor=actor, code=code, name=name, description=description, metadata=metadata or {}
        )
    except IntegrityError as exc:
        if violated_constraint(exc) != PRODUCT_CODE_TAKEN:
            raise
    # Another request created this code after the check above; this attempt rolled back.
    raise _code_taken(code)


@transaction.atomic
def _insert_product(
    *, actor: Membership, code: str, name: str, description: str, metadata: dict[str, object]
) -> Product:
    product = Product.objects.create(
        org=actor.org, code=code, name=name, description=description, metadata=metadata
    )
    campaign = Campaign.objects.create(
        org=actor.org, product=product, name=DEFAULT_CAMPAIGN_NAME, is_default=True
    )
    add_policy_version(campaign=campaign, created_by=actor.user, note="initial defaults")
    _record_product(
        actor,
        product,
        AuditAction.PRODUCT_CREATED,
        context={"default_campaign_id": str(campaign.pk)},
    )
    return product


def _product_fields(product: Product) -> dict[str, object]:
    return {
        "name": product.name,
        "description": product.description,
        "is_archived": product.is_archived,
    }


def _record_product(
    actor: Membership,
    product: Product,
    action: AuditAction,
    *,
    changes: dict[str, dict[str, object]] | None = None,
    context: dict[str, object] | None = None,
) -> None:
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=action,
        subject_type="product",
        subject_id=product.pk,
        subject_label=product.code,
        changes=changes,
        context=context,
    )


@transaction.atomic
def update_product(
    *,
    actor: Membership,
    product: Product,
    name: str | None = None,
    description: str | None = None,
    is_archived: bool | None = None,
) -> Product:
    """The product's new fields and their `product.updated` event, computed against the
    row read again under its lock; a request that changes nothing writes nothing."""
    require(actor, Permission.CATALOG_MANAGE)
    requested = {
        field: value
        for field, value in (
            ("name", name),
            ("description", description),
            ("is_archived", is_archived),
        )
        if value is not None
    }
    locked = Product.objects.select_for_update(no_key=True).get(pk=product.pk)
    before = _product_fields(locked)
    changes = changes_between(before, {**before, **requested})
    if not changes:
        return locked
    for field in changes:
        setattr(locked, field, requested[field])
    locked.save(update_fields=[*changes, "updated_at"])
    _record_product(actor, locked, AuditAction.PRODUCT_UPDATED, changes=changes)
    return locked


# ---- campaigns ----------------------------------------------------------------


def _campaign_name_taken(
    org: Organization, product: Product, name: str, *, excluding: Campaign | None = None
) -> bool:
    """Whether a campaign of the product, other than `excluding`, has the name."""
    campaigns = Campaign.objects.for_org(org).filter(product=product, name=name)
    if excluding is not None:
        campaigns = campaigns.exclude(pk=excluding.pk)
    return campaigns.exists()


def _name_taken(name: str) -> ConflictError:
    return ConflictError(f"Campaign {name!r} already exists for this product")


def create_campaign(
    *,
    actor: Membership,
    product: Product,
    name: str,
    window_policy: str = WindowPolicy.PER_COMMUNICATION,
) -> Campaign:
    """The campaign and its first policy version, written in one transaction.

    A name that another request took for the product after the check is refused
    exactly like a name taken before it.
    """
    require(actor, Permission.CATALOG_MANAGE)
    if window_policy not in WindowPolicy.values:
        raise InvalidInputError(f"Unknown window policy {window_policy!r}")
    if _campaign_name_taken(actor.org, product, name):
        raise _name_taken(name)
    try:
        return _insert_campaign(
            actor=actor, product=product, name=name, window_policy=window_policy
        )
    except IntegrityError as exc:
        if violated_constraint(exc) != CAMPAIGN_NAME_TAKEN:
            raise
    # Another request gave this name to a campaign of the product (creating or renaming
    # it) after the check above; this attempt rolled back.
    raise _name_taken(name)


@transaction.atomic
def _insert_campaign(
    *, actor: Membership, product: Product, name: str, window_policy: str
) -> Campaign:
    campaign = Campaign.objects.create(
        org=actor.org, product=product, name=name, window_policy=window_policy
    )
    add_policy_version(campaign=campaign, created_by=actor.user, note="initial defaults")
    _record_campaign(
        actor,
        campaign,
        AuditAction.CAMPAIGN_CREATED,
        context={"product_id": str(product.pk), "window_policy": window_policy},
    )
    return campaign


def _record_campaign(
    actor: Membership,
    campaign: Campaign,
    action: AuditAction,
    *,
    changes: dict[str, dict[str, object]] | None = None,
    context: dict[str, object] | None = None,
) -> None:
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=action,
        subject_type="campaign",
        subject_id=campaign.pk,
        subject_label=campaign.name,
        changes=changes,
        context=context,
    )


def update_campaign(
    *, actor: Membership, campaign: Campaign, name: str | None = None, status: str | None = None
) -> Campaign:
    """The campaign's new name, status or both, and their event, written in one
    transaction against the row read again under its lock; a request that changes
    nothing writes nothing.

    A name that another campaign of the product has is refused as creating a campaign of
    that name is. A name that another request took for the product after the check is
    refused exactly like a name taken before it.
    """
    require(actor, Permission.CATALOG_MANAGE)
    if status is not None and status not in CampaignStatus.values:
        raise InvalidInputError(f"Unknown status {status!r}")
    if (
        name is not None
        and name != campaign.name
        and _campaign_name_taken(actor.org, campaign.product, name, excluding=campaign)
    ):
        raise _name_taken(name)
    requested = {
        field: value for field, value in (("name", name), ("status", status)) if value is not None
    }
    try:
        return _save_campaign(actor, campaign, requested)
    except IntegrityError as exc:
        if name is None or violated_constraint(exc) != CAMPAIGN_NAME_TAKEN:
            raise
    # Another request gave this name to another campaign of the product (creating or
    # renaming it) after the check above; this update rolled back.
    raise _name_taken(name)


@transaction.atomic
def _save_campaign(actor: Membership, campaign: Campaign, requested: dict[str, str]) -> Campaign:
    locked = Campaign.objects.select_for_update(no_key=True).get(pk=campaign.pk)
    before = {"name": locked.name, "status": locked.status}
    changes = changes_between(before, {**before, **requested})
    if not changes:
        return locked
    for field in changes:
        setattr(locked, field, requested[field])
    locked.save(update_fields=[*changes, "updated_at"])
    _record_campaign(actor, locked, AuditAction.CAMPAIGN_UPDATED, changes=changes)
    return locked


# ---- policies -----------------------------------------------------------------


# The reader answers None for a run the organization may not read (another
# organization's, or none).
type SourceRunReader = Callable[[Organization, uuid.UUID], SourceRun | None]
_source_reader: list[SourceRunReader] = []


def connect_source_run_reader(reader: SourceRunReader) -> None:
    """The experiments slice's reader of runs, connected at start-up
    (`experiments.apps`), as the registry's run readers are."""
    _source_reader[:] = [reader]


def _check_source_run(
    org: Organization,
    run_id: uuid.UUID,
    *,
    model: ModelVersion | None,
    params: PolicyParams,
    costs: Costs,
    score_kind: str,
    fused: FusionNumbers,
) -> None:
    """The run the version names, read through the connected reader (none connected:
    no run), held to the version (`policy_rules.check_source_run`)."""
    run = _source_reader[0](org, run_id) if _source_reader else None
    check_source_run(
        run, model=model, params=params, costs=costs, score_kind=score_kind, fused=fused
    )


def add_policy_version(
    *,
    campaign: Campaign,
    created_by: User | None,
    threshold: float = 0.5,
    review_low: float = 0.4,
    review_high: float = 0.6,
    cost_false_stop: float = 1.0,
    cost_false_continue: float = 1.0,
    fusion: str = Fusion.AVERAGE,
    config: dict[str, object] | None = None,
    note: str = "",
    model_version_id: uuid.UUID | None = None,
    score_kind: str = ScoreKind.RAW,
    cost_review: float = 0.0,
    source_run_id: uuid.UUID | None = None,
    channel_weights: dict[str, float] | None = None,
    expected_channels: list[str] | None = None,
    within_channel: str = WithinChannel.LATEST,
    review_on_conflict: bool = True,
    min_channels: int = MIN_CHANNELS_DEFAULT,
    cutoff_hours: int = CUTOFF_HOURS_DEFAULT,
) -> Policy:
    """The campaign's next version. A model it names (ADR-0030) must be active and
    visible to the campaign's organization; the database checks that again at commit.
    The model is held before the campaign is locked: a decision holds the version's
    turn when it reaches the campaign (its row's foreign key), so every writer takes the
    version first and the campaign after, and a demotion queued between them closes
    no circle. A version that reads calibrated scores (ADR-0031) names its model, never
    leaning on whichever model is the default, and needs that model's calibration for
    its prompt style: calibrations are never replaced, so the check takes no lock. A run
    it names (`source_run_id`, ADR-0033) must hold its numbers; runs are append-only, so
    that check takes no lock either. The fusion fields (ADR-0035) are part of the version
    but not of a threshold run's match: a threshold run chose a threshold, band, costs and
    score kind, not how a window's channels are fused, nor when a window is ready
    (`min_channels`, `cutoff_hours`, slice 4.8: 1 to 4 channels, 1 to 720 hours, 422
    otherwise); a fusion run's match is its fusion's numbers and score kind. `learned`
    needs its numbers in `config["learned"]` (`domain.fusion.learned_problem`; 422
    `learned_config_invalid` otherwise), which are checked whenever they are given."""
    try:
        params = PolicyParams(threshold=threshold, review_low=review_low, review_high=review_high)
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from exc
    weights = dict(channel_weights or {})
    expected = list(expected_channels or [])
    check_fusion(fusion, weights, expected, within_channel)
    check_learned(fusion, config or {})
    check_readiness(min_channels, cutoff_hours)
    try:
        costs = Costs(cost_false_stop, cost_false_continue, cost_review)
    except ValueError:
        raise InvalidInputError("costs must be non-negative") from None
    if score_kind not in ScoreKind.values:
        raise InvalidInputError(
            "Unknown score kind", fields=[FieldError("score_kind", "raw or calibrated")]
        )
    if score_kind == ScoreKind.CALIBRATED and model_version_id is None:
        raise InvalidInputError(
            "A policy on calibrated scores names its model",
            fields=[FieldError("score_kind", "calibrated needs model_version_id")],
        )
    with transaction.atomic():
        model = (
            None
            if model_version_id is None
            else model_services.lock_for_policy(campaign.org, model_version_id)
        )
        # An LLM scorer sends the campaign's text out: an owner's consent for its host
        # first (ADR-0036, 409 `consent_missing`).
        model_services.check_llm_consent(model)
        if model is not None and score_kind == ScoreKind.CALIBRATED:
            _check_calibrated(model)
        if source_run_id is not None:
            _check_source_run(
                campaign.org,
                source_run_id,
                model=model,
                params=params,
                costs=costs,
                score_kind=score_kind,
                fused=FusionNumbers(
                    fusion=fusion,
                    weights=weights,
                    learned=(config or {}).get("learned"),
                    within_channel=within_channel,
                    review_on_conflict=review_on_conflict,
                ),
            )
        Campaign.objects.select_for_update().get(pk=campaign.pk)  # serialize version allocation
        last = Policy.objects.filter(campaign=campaign).aggregate(m=Max("version"))["m"] or 0
        return Policy.objects.create(
            org=campaign.org,
            campaign=campaign,
            version=last + 1,
            threshold=threshold,
            review_low=review_low,
            review_high=review_high,
            cost_false_stop=cost_false_stop,
            cost_false_continue=cost_false_continue,
            fusion=fusion,
            config=config or {},
            note=note,
            created_by=created_by,
            model_version=model,
            score_kind=score_kind,
            cost_review=cost_review,
            source_run_id=source_run_id,
            channel_weights=weights,
            expected_channels=expected,
            within_channel=within_channel,
            review_on_conflict=review_on_conflict,
            min_channels=min_channels,
            cutoff_hours=cutoff_hours,
        )


def _check_calibrated(model: ModelVersion) -> None:
    """A version on calibrated scores needs its model's calibration for the model's own
    prompt style, the one it scores with when a request names none; refused 422
    otherwise."""
    style = model.default_prompt_style or None
    if model_selectors.calibration_for(model, style) is None:
        raise InvalidInputError(
            "The policy's model has no calibration for its prompt style",
            fields=[FieldError("score_kind", "the policy's model has no calibration")],
        )


@transaction.atomic
def add_policy_version_for(*, actor: Membership, campaign: Campaign, **fields: object) -> Policy:
    """A new policy version from the API, with an event that shows what it changed
    against the version before it."""
    require(actor, Permission.CATALOG_MANAGE)
    policy = add_policy_version(campaign=campaign, created_by=actor.user, **fields)  # type: ignore[arg-type]
    # Numbered under the campaign's lock, which this transaction still holds: the
    # version numbered just before it is the one it follows, whatever is added meanwhile.
    # (Locking the campaign here first would take it before the model.)
    previous = Policy.objects.filter(campaign=campaign, version=policy.version - 1).first()
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=AuditAction.POLICY_VERSION_CREATED,
        subject_type="policy",
        subject_id=policy.pk,
        subject_label=f"{campaign.name} v{policy.version}",
        changes=changes_between(_policy_params(previous), _policy_params(policy)),
        context={
            "campaign_id": str(campaign.pk),
            "version": policy.version,
            # The run its numbers came from (ADR-0033); null: stated by hand.
            "source_run_id": str(policy.source_run_id) if policy.source_run_id else None,
        },
    )
    return policy


def _policy_params(policy: Policy | None) -> dict[str, object]:
    if policy is None:
        return {}
    return {
        "threshold": policy.threshold,
        "review_low": policy.review_low,
        "review_high": policy.review_high,
        "cost_false_stop": policy.cost_false_stop,
        "cost_false_continue": policy.cost_false_continue,
        "fusion": policy.fusion,
        "model_version_id": str(policy.model_version_id) if policy.model_version_id else None,
        "score_kind": policy.score_kind,
        "cost_review": policy.cost_review,
        "source_run_id": str(policy.source_run_id) if policy.source_run_id else None,
        "channel_weights": policy.channel_weights,
        "expected_channels": policy.expected_channels,
        "within_channel": policy.within_channel,
        "review_on_conflict": policy.review_on_conflict,
        "min_channels": policy.min_channels,
        "cutoff_hours": policy.cutoff_hours,
        "learned": policy.learned,
    }


# ---- shadow rules (ADR-0032) ----------------------------------------------------------


class ShadowLimitError(ConflictError):
    """The campaign already has its most enabled shadow rules."""

    code = "shadow_limit"
    title = "Shadow limit reached"


class ShadowRuleExistsError(ConflictError):
    """An enabled rule already shadows this model and prompt style on the campaign."""

    code = "shadow_rule_exists"
    title = "Already shadowed"


def _not_shadowable() -> InvalidInputError:
    # One answer for a disabled model, another organization's and none: it says nothing
    # of whether a version exists.
    return InvalidInputError(
        "Not a model this organization may shadow",
        fields=[FieldError("model_version_id", "is not a candidate or active model")],
    )


def create_shadow_rule(
    *,
    actor: Membership,
    campaign: Campaign,
    model_version_id: uuid.UUID,
    prompt_style: str | None = None,
    sample_percent: int = SAMPLE_MAX,
) -> ShadowRule:
    """A rule that scores `sample_percent` in 100 of the campaign's communications with
    the version (a candidate or an active one the organization may read), in the prompt
    style given (its own default when none), beside the model that decides.

    The campaign is locked (`FOR NO KEY UPDATE`) while its enabled rules are counted, so
    two requests never make a fourth; the lock is all it takes, and nothing that holds it
    waits for a model, a customer or a communication (ADR-0030's order holds). A model
    disabled after the check gets a rule whose jobs skip it."""
    require(actor, Permission.RESEARCH_MANAGE)
    if campaign.org_id != actor.org_id:
        raise NotFoundError("Campaign not found")
    if not SAMPLE_MIN <= sample_percent <= SAMPLE_MAX:
        raise InvalidInputError(
            "The sample is a percentage",
            fields=[FieldError("sample_percent", f"{SAMPLE_MIN} to {SAMPLE_MAX}")],
        )
    model = model_selectors.shadowable_model(actor.org, model_version_id)
    if model is None:
        raise _not_shadowable()
    model_services.check_llm_consent(model)  # ADR-0036: 409 `consent_missing`
    try:
        style = model_services.check_prompt_style(model, prompt_style or None) or ""
    except InvalidInputError as exc:
        raise InvalidInputError(
            "The model takes no such prompt style",
            fields=[FieldError("prompt_style", str(exc))],
        ) from None
    try:
        return _insert_shadow_rule(actor, campaign, model, style, sample_percent)
    except IntegrityError as exc:
        if violated_constraint(exc) != SHADOW_RULE_TAKEN:
            raise
    raise ShadowRuleExistsError("This model already shadows the campaign in that style")


@transaction.atomic
def _insert_shadow_rule(
    actor: Membership, campaign: Campaign, model: ModelVersion, style: str, sample_percent: int
) -> ShadowRule:
    Campaign.objects.select_for_update(no_key=True).get(pk=campaign.pk)
    enabled = ShadowRule.objects.filter(campaign=campaign, enabled=True)
    if enabled.filter(model_version=model, prompt_style=style).exists():
        raise ShadowRuleExistsError("This model already shadows the campaign in that style")
    if enabled.count() >= SHADOW_LIMIT:
        raise ShadowLimitError(
            f"A campaign has at most {SHADOW_LIMIT} shadow models: stop one first"
        )
    rule = ShadowRule.objects.create(
        org=actor.org,
        campaign=campaign,
        model_version=model,
        prompt_style=style,
        sample_percent=sample_percent,
        created_by=actor.user,
    )
    _record_shadow(
        actor,
        rule,
        model,
        AuditAction.SHADOW_STARTED,
        context={
            "campaign_id": str(campaign.pk),
            "model_version_id": str(model.pk),
            "prompt_style": style,
            "sample_percent": sample_percent,
        },
    )
    return rule


def stop_shadow_rule(*, actor: Membership, campaign: Campaign, rule_id: uuid.UUID) -> ShadowRule:
    """Stop the rule, keeping its row and its shadow assessments; the jobs already
    queued for it find it stopped and score nothing. Stopping a stopped rule writes
    nothing."""
    require(actor, Permission.RESEARCH_MANAGE)
    with transaction.atomic():
        rule = (
            ShadowRule.objects.for_org(actor.org)
            .select_for_update(no_key=True)
            .filter(campaign=campaign, pk=rule_id)
            .first()
        )
        if rule is None:
            raise NotFoundError("Shadow rule not found")
        if not rule.enabled:
            return rule
        rule.enabled = False
        rule.stopped_at = timezone.now()
        rule.save(update_fields=["enabled", "stopped_at", "updated_at"])
        model = model_selectors.version_by_id(rule.model_version_id)
        assert model is not None  # noqa: S101 - a rule's version is PROTECT
        _record_shadow(
            actor,
            rule,
            model,
            AuditAction.SHADOW_STOPPED,
            changes=changes_between({"enabled": True}, {"enabled": False}),
            context={
                "campaign_id": str(campaign.pk),
                "model_version_id": str(model.pk),
                "prompt_style": rule.prompt_style,
            },
        )
    return rule


def _record_shadow(
    actor: Membership,
    rule: ShadowRule,
    model: ModelVersion,
    action: AuditAction,
    *,
    changes: dict[str, dict[str, object]] | None = None,
    context: dict[str, object],
) -> None:
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=action,
        subject_type="shadow_rule",
        subject_id=rule.pk,
        subject_label=f"{model.name} {model.version}",
        changes=changes,
        context=context,
    )


__all__ = [
    "CAMPAIGN_NAME_TAKEN",
    "DEFAULT_CAMPAIGN_NAME",
    "LEARNED_FIELD",
    "PRODUCT_CODE_TAKEN",
    "SHADOW_RULE_TAKEN",
    "LearnedConfigInvalidError",
    "PolicyRunMismatchError",
    "ShadowLimitError",
    "ShadowRuleExistsError",
    "SourceRun",
    "SourceRunReader",
    "add_policy_version",
    "add_policy_version_for",
    "connect_source_run_reader",
    "create_campaign",
    "create_product",
    "create_shadow_rule",
    "stop_shadow_rule",
    "update_campaign",
    "update_product",
]
