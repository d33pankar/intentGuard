"""Read-only dashboard endpoints: KPIs, activity, score histogram, results, and the
customer-campaign status rows (ADR-0021)."""

from __future__ import annotations

import uuid

from django.http import HttpRequest
from ninja import Query, Router
from ninja.throttling import BaseThrottle

from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.pagination import paginate
from intentguard.core.throttling import ActorRateThrottle
from intentguard.dashboard import selectors
from intentguard.dashboard.schemas import (
    ActivityDayOut,
    CustomerStatusPage,
    CustomerStatusSummaryOut,
    ResultPage,
    ScoreBucketOut,
    SummaryOut,
)
from intentguard.domain.status import PairStatus
from intentguard.orgs.auth import api_key_auth
from intentguard.orgs.context import current_org

router = Router(tags=["dashboard"], auth=[session_auth, api_key_auth])
status_router = Router(tags=["customer-status"], auth=[session_auth, api_key_auth])
READ: list[BaseThrottle] = [ActorRateThrottle("read")]
STATUS_PATTERN = "^(" + "|".join(status.value for status in PairStatus) + ")$"


@router.get("/summary", response=Envelope[SummaryOut], operation_id="dashboard_summary")
def summary(
    request: HttpRequest, campaign_id: uuid.UUID | None = Query(default=None)
) -> Envelope[SummaryOut]:
    return ok(SummaryOut.from_orm(selectors.summary(current_org(request), campaign_id)))


@router.get("/activity", response=Envelope[list[ActivityDayOut]], operation_id="dashboard_activity")
def activity(
    request: HttpRequest,
    campaign_id: uuid.UUID | None = Query(default=None),
    days: int = Query(
        default=selectors.DEFAULT_ACTIVITY_DAYS, ge=1, le=selectors.MAX_ACTIVITY_DAYS
    ),
) -> Envelope[list[ActivityDayOut]]:
    rows = selectors.activity(current_org(request), campaign_id, days=days)
    return ok([ActivityDayOut.from_orm(r) for r in rows])


@router.get(
    "/score-distribution",
    response=Envelope[list[ScoreBucketOut]],
    operation_id="dashboard_score_distribution",
)
def score_distribution(
    request: HttpRequest, campaign_id: uuid.UUID | None = Query(default=None)
) -> Envelope[list[ScoreBucketOut]]:
    rows = selectors.score_distribution(current_org(request), campaign_id)
    return ok([ScoreBucketOut.from_orm(r) for r in rows])


@router.get("/results", response=Envelope[ResultPage], operation_id="dashboard_results")
def results(
    request: HttpRequest,
    campaign_id: uuid.UUID | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[ResultPage]:
    page = paginate(
        selectors.results(current_org(request), campaign_id), cursor=cursor, limit=limit
    )
    return ok(ResultPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


# ---- customer-campaign status ------------------------------------------------------------


@status_router.get(
    "",
    response=Envelope[CustomerStatusPage],
    throttle=READ,
    operation_id="customer_status_list",
    summary="Every customer-campaign pair with history, newest activity first",
    description=(
        "One row per pair seen in contact attempts or communications, with its status: "
        "`needs_review`, `interested` or `not_interested` from the current decision, else "
        "`awaiting_decision` (a communication exists, or a window waits for more channels "
        "above the current decision: `waiting` lists the pair's waiting windows and their "
        "cutoffs), `contacted` (a connected attempt) or `not_contacted` (tries only). "
        "`customer` covers the merge group."
    ),
)
def customer_status_list(
    request: HttpRequest,
    campaign_id: uuid.UUID | None = Query(default=None),
    product_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None, pattern=STATUS_PATTERN),
    customer: str | None = Query(default=None, max_length=32),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[CustomerStatusPage]:
    queryset = selectors.customer_status_of(
        current_org(request),
        campaign_id=campaign_id,
        product_id=product_id,
        status=status,
        customer_mid=customer,
        waiting=True,
    )
    page = paginate(queryset, cursor=cursor, limit=limit, key="updated_at")
    return ok(CustomerStatusPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@status_router.get(
    "/summary",
    response=Envelope[CustomerStatusSummaryOut],
    throttle=READ,
    operation_id="customer_status_summary",
    summary="Customer-campaign pairs per status",
)
def customer_status_summary(
    request: HttpRequest, campaign_id: uuid.UUID | None = Query(default=None)
) -> Envelope[CustomerStatusSummaryOut]:
    return ok(
        CustomerStatusSummaryOut.from_orm(
            selectors.status_summary(current_org(request), campaign_id)
        )
    )
