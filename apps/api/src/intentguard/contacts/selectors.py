"""Reads over contact attempts: lists, one attempt, and the per-campaign metrics of
a customer's merge group, rebuilt from history every time (no rollup table)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from django.db.models import QuerySet

from intentguard.catalog.models import Campaign
from intentguard.contacts.models import ContactAttempt
from intentguard.core.errors import NotFoundError
from intentguard.customers import selectors as customer_selectors
from intentguard.customers.models import Customer
from intentguard.domain.contacts import AttemptEvent, summarize
from intentguard.orgs.models import Organization

_PAYLOAD_RELATIONS = ("customer__merged_into", "campaign", "campaign__product")


def attempts_of(
    org: Organization,
    *,
    customer_mid: str | None = None,
    campaign_id: uuid.UUID | None = None,
    channel: str | None = None,
    outcome: str | None = None,
) -> QuerySet[ContactAttempt]:
    qs = ContactAttempt.objects.for_org(org).select_related(*_PAYLOAD_RELATIONS)
    if customer_mid:
        # The whole merge group: a merged customer's attempts stay on its own rows.
        qs = qs.filter(customer_id__in=customer_selectors.merge_group_ids_of(org, customer_mid))
    if campaign_id is not None:
        qs = qs.filter(campaign_id=campaign_id)
    if channel:
        qs = qs.filter(channel=channel)
    if outcome:
        qs = qs.filter(outcome=outcome)
    return qs


def attempt_or_404(org: Organization, attempt_id: uuid.UUID) -> ContactAttempt:
    attempt = (
        ContactAttempt.objects.for_org(org)
        .select_related(*_PAYLOAD_RELATIONS)
        .filter(pk=attempt_id)
        .first()
    )
    if attempt is None:
        raise NotFoundError("Contact attempt not found")
    return attempt


def stored_events(org: Organization, event_ids: list[str]) -> dict[str, ContactAttempt]:
    """The attempts recorded under these event ids, by event id, with their customers."""
    if not event_ids:
        return {}
    rows = (
        ContactAttempt.objects.for_org(org)
        .select_related("customer")
        .filter(event_id__in=event_ids)
    )
    return {row.event_id: row for row in rows}


@dataclass(frozen=True, slots=True)
class CampaignContactMetrics:
    """A customer's contact history with one campaign, summarized (`domain.contacts.
    summarize`): how many attempts, how many reached them, and when."""

    campaign: Campaign
    attempts_total: int
    attempts_successful: int
    attempts_failed: int
    first_contacted_at: datetime | None
    last_contacted_at: datetime | None
    last_attempt_at: datetime | None
    last_outcome: str | None


def metrics_of(
    org: Organization, *, customer: Customer, campaign_id: uuid.UUID | None = None
) -> list[CampaignContactMetrics]:
    """Per campaign, the metrics of the customer's merge group, campaigns with attempts
    only, by product and campaign name. Transcripts never count: only attempts do."""
    rows = ContactAttempt.objects.for_org(org).filter(
        customer_id__in=customer_selectors.merge_group_ids(customer)
    )
    if campaign_id is not None:
        rows = rows.filter(campaign_id=campaign_id)
    events: dict[uuid.UUID, list[AttemptEvent]] = {}
    for campaign_key, event_id, outcome, occurred_at in rows.values_list(
        "campaign_id", "event_id", "outcome", "occurred_at"
    ):
        events.setdefault(campaign_key, []).append(AttemptEvent(event_id, outcome, occurred_at))
    campaigns = (
        Campaign.objects.for_org(org)
        .select_related("product")
        .filter(pk__in=events)
        .order_by("product__name", "name")
    )
    metrics = []
    for campaign in campaigns:
        summary = summarize(events[campaign.pk])
        metrics.append(
            CampaignContactMetrics(
                campaign=campaign,
                attempts_total=summary.attempts_total,
                attempts_successful=summary.attempts_successful,
                attempts_failed=summary.attempts_failed,
                first_contacted_at=summary.first_contacted_at,
                last_contacted_at=summary.last_contacted_at,
                last_attempt_at=summary.last_attempt_at,
                last_outcome=summary.last_outcome,
            )
        )
    return metrics
