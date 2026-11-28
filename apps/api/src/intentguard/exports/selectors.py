"""What an export contains (ADR-0023): the rows of each kind as plain values, in a
deterministic order, built from the slices' own selectors. Timestamps are RFC 3339
in UTC; a merged customer shows under its survivor's MID; no row holds a phone, an
email, transcript text or a review note.

Each export is built in memory under a row cap: a queryset with more than `MAX_ROWS`
rows is refused before any row is loaded, and the rows of one within it are read in
chunks, so that at most a chunk of ORM instances is alive at once beside the plain
rows. Larger exports are Phase 3 jobs.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from django.db.models import Model, QuerySet

from intentguard.contacts import selectors as contact_selectors
from intentguard.contacts.models import ContactAttempt
from intentguard.contacts.services import COLUMNS as ATTEMPT_COLUMNS
from intentguard.core.errors import DomainError
from intentguard.dashboard import selectors as dashboard_selectors
from intentguard.dashboard.models import CustomerCampaignStatus
from intentguard.decisions import selectors as decision_selectors
from intentguard.decisions.models import CurrentDecision, Decision
from intentguard.orgs.models import Organization

MAX_ROWS: Final = 50_000
CHUNK_ROWS: Final = 2_000
type Row = dict[str, object]


class ExportTooLargeError(DomainError):
    code = "export_too_large"
    title = "Export too large"
    status = 422


@dataclass(frozen=True, slots=True)
class Export:
    """One export: its kind (the file's name), its columns in order and its rows."""

    kind: str
    columns: Sequence[str]
    rows: list[Row]


DECISION_COLUMNS: Final = (
    "decision_id",
    "mid",
    "decided_mid",
    "product_code",
    "campaign_id",
    "campaign_name",
    "window_id",
    "version",
    "status",
    "resolution",
    "to_stop",
    "aggregate_score",
    "policy_version",
    "source",
    "author",
    "reason",
    "communication_id",
    "decided_at",
    # A windowed version's bounds (ADR-0035), last so earlier readers keep their columns.
    "window_start",
    "window_end",
)
STATUS_COLUMNS: Final = (
    "mid",
    "full_name",
    "product_code",
    "campaign_id",
    "campaign_name",
    "status",
    "resolution",
    "attempts_total",
    "attempts_successful",
    "attempts_failed",
    "first_contacted_at",
    "last_contacted_at",
    "last_attempt_at",
    "communications_total",
    "decision_version",
    "decided_at",
)


def rfc3339(value: datetime | None) -> str | None:
    """An instant as RFC 3339 in UTC (`2026-10-30T09:00:00Z`), or None."""
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _capped[M: Model](queryset: QuerySet[M], kind: str) -> Iterator[M]:
    """The rows of `queryset`, at most `MAX_ROWS`, streamed from the database in
    chunks. A queryset with more rows is refused before any row is loaded: the probe
    reads one primary key past the cap and nothing else."""
    beyond = queryset.prefetch_related(None).values_list("pk", flat=True)
    if beyond[MAX_ROWS : MAX_ROWS + 1]:
        raise ExportTooLargeError(
            f"The {kind} export has more than {MAX_ROWS:,} rows; narrow the filters"
        )
    return queryset[:MAX_ROWS].iterator(chunk_size=CHUNK_ROWS)


def _within[M: Model](
    queryset: QuerySet[M], field: str, since: datetime | None, until: datetime | None
) -> QuerySet[M]:
    """The rows whose `field` falls in the half-open window [since, until)."""
    if since is not None:
        queryset = queryset.filter(**{f"{field}__gte": since})
    if until is not None:
        queryset = queryset.filter(**{f"{field}__lt": until})
    return queryset


def decisions(
    org: Organization,
    *,
    campaign_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    current_only: bool = False,
) -> Export:
    """Decision versions oldest first: every version, or with `current_only` the
    current one of each customer and campaign, its newest window's (the newest across a
    merge group, as `decisions_current` holds it). `mid` is the effective customer and
    `decided_mid` the one the version was recorded for; `communication_id` names the
    communication whose assessment produced the version, a fused version's newest input
    (a human version copies the inputs of the one it judged, so it names the same);
    `window_start` and `window_end` bound a windowed version (ADR-0035)."""
    if current_only:
        current = (
            dashboard_selectors.results(org, campaign_id)
            .select_related("decided_customer")
            .order_by("created_at", "id")
        )
        rows = [
            _current_row(d)
            for d in _capped(_within(current, "created_at", since, until), "decisions")
        ]
    else:
        versions = decision_selectors.versions_with_communication(org, campaign_id=campaign_id)
        rows = [
            _version_row(d)
            for d in _capped(_within(versions, "created_at", since, until), "decisions")
        ]
    return Export("decisions", DECISION_COLUMNS, rows)


def _version_row(decision: Decision) -> Row:
    own = decision.customer
    effective = own.merged_into or own
    return _decision_row(decision, effective_mid=effective.mid, decided_mid=own.mid)


def _current_row(decision: CurrentDecision) -> Row:
    return _decision_row(
        decision, effective_mid=decision.customer.mid, decided_mid=decision.decided_customer.mid
    )


def _decision_row(
    decision: Decision | CurrentDecision, *, effective_mid: str, decided_mid: str
) -> Row:
    communication_id = getattr(decision, "communication_id", None)  # the annotation
    return {
        "decision_id": str(decision.pk),
        "mid": effective_mid,
        "decided_mid": decided_mid,
        "product_code": decision.campaign.product.code,
        "campaign_id": str(decision.campaign_id),
        "campaign_name": decision.campaign.name,
        "window_id": decision.window_id,
        "version": decision.version,
        "status": decision.status,
        "resolution": decision.engine_resolution,
        "to_stop": decision.to_stop,
        "aggregate_score": decision.aggregate_score,
        "policy_version": decision.policy_version,
        "source": decision.source,
        "author": decision.author_display,
        "reason": decision.reason,
        "communication_id": str(communication_id) if communication_id else None,
        "decided_at": rfc3339(decision.created_at),
        "window_start": rfc3339(decision.window_start),
        "window_end": rfc3339(decision.window_end),
    }


def customer_status(
    org: Organization,
    *,
    campaign_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    status: str | None = None,
) -> Export:
    """The customer-campaign status rows, newest activity first (the list's order),
    each under the survivor the view keys on."""
    rows = dashboard_selectors.customer_status_of(
        org, campaign_id=campaign_id, product_id=product_id, status=status
    ).order_by("-updated_at", "-id")
    named = not org.mask_pii  # while masking is on, the export carries no names (ADR-0024)
    return Export(
        "customer-status",
        STATUS_COLUMNS,
        [_status_row(r, named=named) for r in _capped(rows, "status")],
    )


def _status_row(row: CustomerCampaignStatus, *, named: bool) -> Row:
    return {
        "mid": row.customer.mid,
        "full_name": row.customer.full_name if named else "",
        "product_code": row.campaign.product.code,
        "campaign_id": str(row.campaign_id),
        "campaign_name": row.campaign.name,
        "status": row.status,
        "resolution": row.resolution,
        "attempts_total": row.attempts_total,
        "attempts_successful": row.attempts_successful,
        "attempts_failed": row.attempts_failed,
        "first_contacted_at": rfc3339(row.first_contacted_at),
        "last_contacted_at": rfc3339(row.last_contacted_at),
        "last_attempt_at": rfc3339(row.last_attempt_at),
        "communications_total": row.communications_total,
        "decision_version": row.decision_version,
        "decided_at": rfc3339(row.decided_at),
    }


def contact_attempts(
    org: Organization,
    *,
    campaign_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> Export:
    """The attempts in import format v1, oldest first: the same file re-imports as
    duplicates, every event under its effective customer's MID and its campaign id,
    with the phone, email and name columns empty."""
    attempts = contact_selectors.attempts_of(org, campaign_id=campaign_id).order_by(
        "occurred_at", "id"
    )
    attempts = _within(attempts, "occurred_at", since, until)
    rows = [_attempt_row(a) for a in _capped(attempts, "contact attempts")]
    return Export("contact-attempts", ATTEMPT_COLUMNS, rows)


def _attempt_row(attempt: ContactAttempt) -> Row:
    effective = attempt.customer.merged_into or attempt.customer
    return {
        "event_id": attempt.event_id,
        "occurred_at": rfc3339(attempt.occurred_at),
        "channel": attempt.channel,
        "outcome": attempt.outcome,
        "mid": effective.mid,
        "phone": "",
        "email": "",
        "full_name": "",
        "product_code": attempt.campaign.product.code,
        "campaign_id": str(attempt.campaign_id),
        "duration_seconds": attempt.duration_seconds,
        "agent_ref": attempt.agent_ref,
    }
