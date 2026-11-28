"""Reads of shadow scoring (ADR-0032): a communication's shadow assessments, what a shadow
job reads, and the pairs a comparison aggregates over."""

from __future__ import annotations

import uuid
from datetime import datetime

from django.db.models import Case, F, FloatField, Q, QuerySet, When

from intentguard.communications.models import Assessment, Communication, ShadowAssessment
from intentguard.orgs.models import Organization


def shadow_assessments_of(communication: Communication) -> QuerySet[ShadowAssessment]:
    """The communication's shadow assessments, newest first, with what their payload
    reads (the evidence text lives on the communication)."""
    return (
        ShadowAssessment.objects.for_org(communication.org_id)
        .filter(communication=communication)
        .select_related("communication", "model_version")
        .order_by("-created_at", "-id")
    )


def communication_for_shadow(communication_id: uuid.UUID) -> Communication:
    """The communication a shadow job scores, with its organization and campaign."""
    return Communication.objects.select_related("org", "campaign").get(pk=communication_id)


def primary_assessment(communication: Communication) -> Assessment | None:
    """The assessment the decision read, with its policy: what a shadow row shadows."""
    return (
        Assessment.objects.for_org(communication.org_id)
        .filter(communication=communication)
        .select_related("policy")
        .order_by("-created_at", "-id")
        .first()
    )


def scored_assessments(
    org: Organization, *, campaign_id: uuid.UUID, start: datetime, end: datetime
) -> QuerySet[Assessment]:
    """The campaign's assessments written in [start, end): what decided its calls then."""
    return Assessment.objects.for_org(org).filter(
        communication__campaign_id=campaign_id, created_at__gte=start, created_at__lt=end
    )


def shadow_pairs(
    org: Organization,
    *,
    model_version_id: uuid.UUID,
    prompt_style: str,
    campaign_id: uuid.UUID,
    start: datetime,
    end: datetime,
    active_model_id: uuid.UUID | None = None,
) -> QuerySet[ShadowAssessment]:
    """The version's shadow assessments in `prompt_style` of the campaign's calls whose
    deciding assessment (`primary`) was written in [start, end), one per call; never a
    pair of the version with itself (the call decided by that version in that style),
    and with `active_model_id` only the calls that version decided."""
    pairs = (
        ShadowAssessment.objects.for_org(org)
        .filter(
            model_version_id=model_version_id,
            prompt_style=prompt_style,
            communication__campaign_id=campaign_id,
            primary__created_at__gte=start,
            primary__created_at__lt=end,
        )
        .exclude(primary__model_version_id=model_version_id, primary__prompt_style=prompt_style)
    )
    if active_model_id is not None:
        pairs = pairs.filter(primary__model_version_id=active_model_id)
    return pairs


# A pair both models judged: no guard decided either side (ADR-0012). A guard is a rule of
# the text, the same for every model, so a guard-decided pair always agrees.
MODEL_JUDGED = Q(guard="") & Q(primary__guard="")


def shadow_score_used() -> Case:
    """The score a shadow assessment's label was read from."""
    return Case(
        When(score_kind="calibrated", calibrated_score__isnull=False, then=F("calibrated_score")),
        default=F("score"),
        output_field=FloatField(),
    )


def shadowed_styles(communication: Communication, model_version_id: uuid.UUID) -> frozenset[str]:
    """The prompt styles the version already shadowed the communication in."""
    return frozenset(
        ShadowAssessment.objects.for_org(communication.org_id)
        .filter(communication=communication, model_version_id=model_version_id)
        .values_list("prompt_style", flat=True)
    )
