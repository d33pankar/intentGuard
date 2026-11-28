"""Exports (ADR-0023): decisions, customer status and contact attempts as a CSV or
JSONL download. Session or API key with `data.export`; each download is an audited
read; the export throttle rate applies."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.utils.cache import patch_cache_control
from ninja import Query, Router
from ninja.throttling import BaseThrottle

from intentguard.core.auth import session_auth
from intentguard.core.errors import InvalidInputError
from intentguard.core.throttling import ActorRateThrottle
from intentguard.domain.status import PairStatus
from intentguard.exports import selectors, services
from intentguard.exports.services import ExportFile, Format
from intentguard.orgs.auth import api_key_auth
from intentguard.orgs.context import current_actor

router = Router(tags=["exports"], auth=[session_auth, api_key_auth])
EXPORT: list[BaseThrottle] = [ActorRateThrottle("export")]
FORMAT_PATTERN = r"^(csv|jsonl)$"
STATUS_PATTERN = "^(" + "|".join(status.value for status in PairStatus) + ")$"
WINDOW = (
    "`from` (inclusive) and `to` (exclusive) are RFC 3339 times; a time without an "
    "offset is read as UTC."
)
# The 200 response, for the OpenAPI document: a file in either format.
FILE_RESPONSES: dict[str, Any] = {
    "responses": {
        200: {  # Ninja keys status codes as integers; a string beside them breaks the sort
            "description": "The export as a file (`Content-Disposition: attachment`)",
            "content": {
                "text/csv": {"schema": {"type": "string", "format": "binary"}},
                "application/jsonl": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    }
}


def _attachment(file: ExportFile) -> HttpResponse:
    """The file, marked private and never stored by a cache: it may hold names."""
    response = HttpResponse(file.payload, content_type=file.content_type)
    response["Content-Disposition"] = f'attachment; filename="{file.filename}"'
    patch_cache_control(response, private=True, no_store=True)
    return response


def _utc(value: datetime | None, name: str) -> datetime | None:
    """`value` in UTC: a time without an offset is read as UTC; one that has no UTC
    equivalent in the calendar (year 1 or 9999 with an offset) is refused."""
    if value is None:
        return None
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    try:
        return aware.astimezone(UTC)
    except OverflowError as exc:
        raise InvalidInputError(f"`{name}` must be a time between the years 1 and 9999") from exc


@router.get(
    "/decisions",
    throttle=EXPORT,
    operation_id="exports_decisions",
    summary="Decision versions as CSV or JSONL",
    description=(
        "Every decision version oldest first, or with `current_only` the current one per "
        "customer, campaign and window; `mid` is the effective customer (the survivor "
        "after a merge) and `decided_mid` the one the version was recorded for. " + WINDOW
    ),
    openapi_extra=FILE_RESPONSES,
)
def export_decisions(
    request: HttpRequest,
    fmt: Format = Query("csv", alias="format", pattern=FORMAT_PATTERN),
    campaign_id: uuid.UUID | None = Query(None),
    since: datetime | None = Query(None, alias="from"),
    until: datetime | None = Query(None, alias="to"),
    current_only: bool = Query(False),
) -> HttpResponse:
    actor = current_actor(request)
    since, until = _utc(since, "from"), _utc(until, "to")
    return _attachment(
        services.download(
            actor=actor,
            fmt=fmt,
            build=lambda: selectors.decisions(
                actor.org,
                campaign_id=campaign_id,
                since=since,
                until=until,
                current_only=current_only,
            ),
            filters={
                "campaign_id": campaign_id,
                "from": since,
                "to": until,
                "current_only": current_only,
            },
        )
    )


@router.get(
    "/customer-status",
    throttle=EXPORT,
    operation_id="exports_customer_status",
    summary="Customer-campaign status rows as CSV or JSONL",
    description=(
        "The rows of `customer_status_list` (newest activity first), with the customer's "
        "name; filters as the list takes them."
    ),
    openapi_extra=FILE_RESPONSES,
)
def export_customer_status(
    request: HttpRequest,
    fmt: Format = Query("csv", alias="format", pattern=FORMAT_PATTERN),
    campaign_id: uuid.UUID | None = Query(None),
    product_id: uuid.UUID | None = Query(None),
    status: str | None = Query(None, pattern=STATUS_PATTERN),
) -> HttpResponse:
    actor = current_actor(request)
    return _attachment(
        services.download(
            actor=actor,
            fmt=fmt,
            build=lambda: selectors.customer_status(
                actor.org, campaign_id=campaign_id, product_id=product_id, status=status
            ),
            filters={"campaign_id": campaign_id, "product_id": product_id, "status": status},
        )
    )


@router.get(
    "/contact-attempts",
    throttle=EXPORT,
    operation_id="exports_contact_attempts",
    summary="Contact attempts in import format v1 as CSV or JSONL",
    description=(
        "Oldest first. The same file re-imports through `contact_attempts_import` as "
        "duplicates: every event under its effective customer's MID and its campaign id, "
        "with the phone, email and name columns empty. " + WINDOW
    ),
    openapi_extra=FILE_RESPONSES,
)
def export_contact_attempts(
    request: HttpRequest,
    fmt: Format = Query("csv", alias="format", pattern=FORMAT_PATTERN),
    campaign_id: uuid.UUID | None = Query(None),
    since: datetime | None = Query(None, alias="from"),
    until: datetime | None = Query(None, alias="to"),
) -> HttpResponse:
    actor = current_actor(request)
    since, until = _utc(since, "from"), _utc(until, "to")
    return _attachment(
        services.download(
            actor=actor,
            fmt=fmt,
            build=lambda: selectors.contact_attempts(
                actor.org, campaign_id=campaign_id, since=since, until=until
            ),
            filters={"campaign_id": campaign_id, "from": since, "to": until},
        )
    )
