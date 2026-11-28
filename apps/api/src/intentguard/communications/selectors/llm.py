"""Reads of the LLM call path (ADR-0036): the calls a credential made today (the cap and
the usage the settings page shows), the customer a scored communication belongs to (its
stored identifiers are masked too), and which communications are pinned to a remote
version (their queued-again jobs go to the `llm` queue)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

from django.db.models import Count, Sum

from intentguard.communications.models import Backfill, Communication, LlmCall
from intentguard.modelregistry.models import ModelFamily
from intentguard.orgs.models import Organization


def utc_day_start(now: datetime) -> datetime:
    """Midnight UTC of `now`'s day: where a credential's daily cap starts counting."""
    moment = now.astimezone(UTC)
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def calls_today(credential_id: uuid.UUID, now: datetime) -> int:
    """The credential's calls since midnight UTC, whatever their outcome or purpose: the
    count the cap reads before each call. Its index is (credential, created_at)."""
    return LlmCall.objects.filter(
        credential_id=credential_id, created_at__gte=utc_day_start(now)
    ).count()


def reserved_today(credential_id: uuid.UUID, now: datetime) -> int:
    """The requests held against the credential's day by provider batches not yet accepted
    (or whose upload's outcome is unknown): a backfill's `reserved_requests`, from the UTC day
    it was reserved. Partial index `ix_backfill_reserved`."""
    held = Backfill.objects.filter(
        model_version__credential_id=credential_id,
        reserved_requests__gt=0,
        reserved_at__gte=utc_day_start(now),
    ).aggregate(held=Sum("reserved_requests"))["held"]
    return int(held or 0)


def cap_used_today(credential_id: uuid.UUID, now: datetime) -> int:
    """What the credential's daily cap reads: the calls it made today and the requests held
    for a batch. The held ones are read first: a batch accepted between the two reads moves its
    requests from held to calls, and read in this order that can only count it twice (safe),
    never not at all."""
    held = reserved_today(credential_id, now)
    return held + calls_today(credential_id, now)


def calls_today_by_credential(org: Organization, now: datetime) -> dict[uuid.UUID, int]:
    """Today's calls of each of the organization's credentials that made any."""
    rows = (
        LlmCall.objects.for_org(org)
        .filter(created_at__gte=utc_day_start(now))
        .values("credential_id")
        .annotate(n=Count("id"))
        .order_by()
    )
    return {row["credential_id"]: int(row["n"]) for row in rows}


def customer_id_of(org: Organization, communication_id: uuid.UUID) -> uuid.UUID | None:
    """The customer a communication of the organization belongs to."""
    return (
        Communication.objects.for_org(org)
        .filter(pk=communication_id)
        .values_list("customer_id", flat=True)
        .first()
    )


def remote_scored_ids(communication_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """The communications among these whose version, settled at ingest, is remote (an
    LLM's): their jobs, queued again by the sweep or a retry, are the `llm` queue's. By SQL
    alone, no text read and no guard asked. That is safe: at ingest a text a guard decides
    was routed to `scoring` (`ingestion.routed_remote`), so it never failed for an LLM's
    reason, and one that lands on `llm` all the same is decided by the guards there with no
    call. Asking the guards here would run them on every failed text inside the request and
    the transaction that hold the row locks (measured: 11.7 s for 200 texts of 20,000
    characters)."""
    return set(
        Communication.objects.filter(
            pk__in=list(communication_ids), requested_model_version__family=ModelFamily.LLM
        ).values_list("pk", flat=True)
    )
