"""Contact attempts in (JSON or a file), attempts and per-campaign metrics out.
Session or API key: a dialer posts its events with the same ingest key as its
transcripts (ADR-0020)."""

from __future__ import annotations

import uuid

from django.http import HttpRequest
from ninja import File, Query, Router, UploadedFile
from ninja.throttling import BaseThrottle

from intentguard.contacts import selectors, services
from intentguard.contacts.models import AttemptSource
from intentguard.contacts.schemas import (
    ContactAttemptIn,
    ContactAttemptOut,
    ContactAttemptPage,
    ContactAttemptsIn,
    ContactImportOut,
    ContactSummaryOut,
)
from intentguard.contacts.services import SubmittedRecord
from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.pagination import paginate
from intentguard.core.throttling import ActorRateThrottle
from intentguard.customers import selectors as customer_selectors
from intentguard.domain.auth import Permission
from intentguard.domain.contacts import ContactRecord
from intentguard.orgs.auth import api_key_auth
from intentguard.orgs.context import current_actor, current_org
from intentguard.orgs.services import require

router = Router(tags=["contacts"], auth=[session_auth, api_key_auth])
READ: list[BaseThrottle] = [ActorRateThrottle("read")]
WRITE: list[BaseThrottle] = [ActorRateThrottle("write")]
REPORT_DESCRIPTION = (
    "Every record gets a result: `created`; `duplicate` (a known event id repeating the "
    "stored event, nothing written); `event_conflict` (a known event id contradicting it, "
    "nothing written); `identity_conflict` (its phone and email belong to different "
    "customers, recorded for review as `conflict_id`); or `rejected`, with the fields at "
    "fault. Only a `connected` outcome counts as contact."
)


def _record(attempt: ContactAttemptIn) -> ContactRecord:
    return ContactRecord(
        event_id=attempt.event_id,
        occurred_at=attempt.occurred_at,
        channel=attempt.channel,
        outcome=attempt.outcome,
        mid=attempt.customer.mid,
        phone=attempt.customer.phone,
        email=attempt.customer.email,
        full_name=attempt.customer.full_name,
        product_code=attempt.product_code,
        campaign_id=attempt.campaign_id,
        duration_seconds=attempt.duration_seconds,
        agent_ref=attempt.agent_ref,
    )


@router.post(
    "",
    response=Envelope[ContactImportOut],
    throttle=WRITE,
    operation_id="contact_attempts_create",
    summary="Record contact attempts (1 to 1,000) as JSON",
    description=REPORT_DESCRIPTION + " The report lists every record.",
)
def create_attempts(request: HttpRequest, payload: ContactAttemptsIn) -> Envelope[ContactImportOut]:
    actor = current_actor(request)
    require(actor, Permission.COMMUNICATIONS_INGEST)
    submissions = [
        SubmittedRecord(row=position, record=_record(attempt))
        for position, attempt in enumerate(payload.attempts, start=1)
    ]
    report = services.record_attempts(
        actor=actor, submissions=submissions, source=AttemptSource.API, list_every_row=True
    )
    return ok(ContactImportOut.from_orm(report))


@router.post(
    "/import",
    response=Envelope[ContactImportOut],
    throttle=WRITE,
    operation_id="contact_attempts_import",
    summary="Record contact attempts from a .csv or .jsonl file (import format v1)",
    description=REPORT_DESCRIPTION
    + " The report lists the rows that were neither created nor duplicates, at most 1,000.",
)
def import_attempts(request: HttpRequest, file: File[UploadedFile]) -> Envelope[ContactImportOut]:
    actor = current_actor(request)
    require(actor, Permission.COMMUNICATIONS_INGEST)  # before the file is read or parsed
    submissions = services.read_submissions(filename=file.name or "", data=file.read())
    report = services.record_attempts(
        actor=actor, submissions=submissions, source=AttemptSource.IMPORT
    )
    return ok(ContactImportOut.from_orm(report))


@router.get(
    "",
    response=Envelope[ContactAttemptPage],
    throttle=READ,
    operation_id="contact_attempts_list",
    summary="Contact attempts, newest first",
)
def list_attempts(
    request: HttpRequest,
    customer: str | None = Query(default=None, max_length=32),
    campaign_id: uuid.UUID | None = Query(default=None),
    channel: str | None = Query(default=None, max_length=16),
    outcome: str | None = Query(default=None, max_length=16),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[ContactAttemptPage]:
    queryset = selectors.attempts_of(
        current_org(request),
        customer_mid=customer,
        campaign_id=campaign_id,
        channel=channel,
        outcome=outcome,
    )
    page = paginate(queryset, cursor=cursor, limit=limit, key="occurred_at")
    return ok(ContactAttemptPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@router.get(
    "/summary",
    response=Envelope[ContactSummaryOut],
    throttle=READ,
    operation_id="contact_attempts_summary",
    summary="A customer's contact metrics per campaign, over its merge group",
)
def summary(
    request: HttpRequest,
    customer: str = Query(..., max_length=32, description="The customer's MID"),
    campaign_id: uuid.UUID | None = Query(default=None),
) -> Envelope[ContactSummaryOut]:
    org = current_org(request)
    effective = customer_selectors.effective_customer(org, customer)
    metrics = selectors.metrics_of(org, customer=effective, campaign_id=campaign_id)
    return ok(ContactSummaryOut(customer_mid=effective.mid, campaigns=metrics))  # type: ignore[arg-type]


@router.get(
    "/{attempt_id}",
    response=Envelope[ContactAttemptOut],
    throttle=READ,
    operation_id="contact_attempts_get",
)
def get_attempt(request: HttpRequest, attempt_id: uuid.UUID) -> Envelope[ContactAttemptOut]:
    return ok(
        ContactAttemptOut.from_orm(selectors.attempt_or_404(current_org(request), attempt_id))
    )
