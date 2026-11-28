"""Reads of backfills (ADR-0036, slice 4.11): the communications a backfill covers, a
model's backfills, and what a job or the poller reads of one."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime

from django.db.models import Exists, OuterRef, QuerySet, Subquery
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.communications.models import (
    Assessment,
    Backfill,
    BackfillMode,
    BackfillStatus,
    Communication,
    CommunicationStatus,
    ShadowAssessment,
)
from intentguard.core.errors import NotFoundError
from intentguard.domain.shadow import job_key
from intentguard.orgs.models import Organization


def candidates(
    org: Organization,
    *,
    campaign_id: uuid.UUID,
    start: datetime,
    end: datetime,
    model_version_id: uuid.UUID,
    prompt_style: str,
) -> QuerySet[Communication]:
    """The campaign's scored communications with an event time in [start, end) and text still
    present (a purged one has nothing to score), oldest first, that the version has not decided
    itself (the newest assessment is not its own in this style: `self_scored`) and has no
    shadow row for in this style. What a backfill would score, before its `limit`."""
    newest = Assessment.objects.filter(communication=OuterRef("pk")).order_by("-created_at", "-id")
    shadowed = ShadowAssessment.objects.filter(
        communication=OuterRef("pk"), model_version_id=model_version_id, prompt_style=prompt_style
    )
    return (
        Communication.objects.for_org(org)
        .filter(
            campaign_id=campaign_id,
            status=CommunicationStatus.SCORED,
            text__isnull=False,
            event_time__gte=start,
            event_time__lt=end,
        )
        .annotate(
            newest_model_id=Subquery(newest.values("model_version_id")[:1]),
            newest_style=Subquery(newest.values("prompt_style")[:1]),
            has_assessment=Exists(Assessment.objects.filter(communication=OuterRef("pk"))),
            has_shadow=Exists(shadowed),
        )
        .filter(has_assessment=True, has_shadow=False)
        .exclude(newest_model_id=model_version_id, newest_style=prompt_style)
        .order_by("event_time", "id")
    )


def backfills_of_model(org: Organization, model_version_id: uuid.UUID) -> QuerySet[Backfill]:
    """The model's backfills in the organization, newest first."""
    return (
        Backfill.objects.for_org(org)
        .filter(model_version_id=model_version_id)
        .select_related("created_by")
    )


def backfill_or_404(org: Organization, backfill_id: uuid.UUID) -> Backfill:
    backfill = (
        Backfill.objects.for_org(org).select_related("created_by").filter(pk=backfill_id).first()
    )
    if backfill is None:
        raise NotFoundError("Backfill not found")
    return backfill


def running_backfill(backfill_id: uuid.UUID) -> Backfill | None:
    """The backfill a job belongs to, while it is running: a job of one that was cancelled
    (or never was) makes no call. A committed read, no lock."""
    return Backfill.objects.filter(pk=backfill_id, status=BackfillStatus.RUNNING).first()


def backfill_by_id(backfill_id: uuid.UUID) -> Backfill | None:
    return Backfill.objects.filter(pk=backfill_id).first()


def organization_of_backfill(backfill_id: uuid.UUID) -> uuid.UUID | None:
    """Whose a backfill is: the one read its job makes in system scope (ADR-0039)."""
    return Backfill.objects.filter(pk=backfill_id).values_list("org_id", flat=True).first()


def unsettled_batches() -> QuerySet[Backfill]:
    """The provider-batch backfills with something left to settle (running, or cancelled with
    a batch still to read), oldest first: the poller's scan (`ix_backfill_unsettled_batch`)."""
    return Backfill.objects.filter(
        mode=BackfillMode.PROVIDER_BATCH, completed_at__isnull=True
    ).order_by("created_at", "id")


def communications_for_estimate(
    org: Organization, ids: Sequence[uuid.UUID]
) -> QuerySet[Communication]:
    """The communications an estimate masks a sample of: their text and customer only."""
    return (
        Communication.objects.for_org(org).filter(pk__in=list(ids)).only("id", "text", "customer")
    )


def communications_by_id(backfill: Backfill, ids: Sequence[uuid.UUID]) -> QuerySet[Communication]:
    """The backfill's own communications among `ids`: the organization's and the campaign's,
    with an event time in its range. What a batch's result may name; a key outside it is not
    one this backfill submitted."""
    return Communication.objects.filter(
        org_id=backfill.org_id,
        campaign_id=backfill.campaign_id,
        event_time__gte=backfill.range_from,
        event_time__lt=backfill.range_to,
        pk__in=list(ids),
    ).select_related("org", "campaign")


def shadowed_among(
    ids: Sequence[uuid.UUID], model_version_id: uuid.UUID, prompt_style: str
) -> set[uuid.UUID]:
    """The communications among `ids` the version already has a shadow row for in this style."""
    return set(
        ShadowAssessment.objects.filter(
            communication_id__in=list(ids),
            model_version_id=model_version_id,
            prompt_style=prompt_style,
        ).values_list("communication_id", flat=True)
    )


def waiting_shadow_jobs_among(
    ids: Sequence[uuid.UUID], model_version_id: uuid.UUID, prompt_style: str
) -> set[uuid.UUID]:
    """The communications among `ids` a shadow job for this version and style waits or runs
    for (a live rule's, or a backfill's): its row is that job's to write. A job holds its key as
    its lock from the time it is queued until it ends."""
    keyed = {job_key(pk, model_version_id, prompt_style): pk for pk in ids}
    locks = ProcrastinateJob.objects.filter(
        status__in=("todo", "doing"), lock__in=list(keyed)
    ).values_list("lock", flat=True)
    return {keyed[lock] for lock in locks if lock in keyed}
