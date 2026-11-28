"""The review queue and the review history (ADR-0019). Session only: reviews are a
person's work, never an integration's."""

from __future__ import annotations

import uuid

from django.http import HttpRequest
from ninja import Query, Router, Status
from ninja.throttling import BaseThrottle

from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.errors import FieldError, InvalidInputError
from intentguard.core.pagination import paginate
from intentguard.core.throttling import ActorRateThrottle
from intentguard.orgs.context import current_membership
from intentguard.reviews import selectors, services
from intentguard.reviews.schemas import (
    AssignIn,
    AssignmentOut,
    ConflictQueuePage,
    QueuePage,
    QueueSummaryOut,
    ReviewIn,
    ReviewOut,
    ReviewPage,
)

router = Router(tags=["reviews"], auth=session_auth)
READ: list[BaseThrottle] = [ActorRateThrottle("read")]
WRITE: list[BaseThrottle] = [ActorRateThrottle("write")]


@router.get(
    "/queue/decisions",
    response=Envelope[QueuePage],
    throttle=READ,
    operation_id="reviews_queue_decisions",
    summary="Decisions waiting for review, oldest first",
)
def queue_decisions(
    request: HttpRequest,
    assignee: str = Query(default="any", pattern=r"^(any|me|unassigned)$"),
    campaign_id: uuid.UUID | None = Query(default=None),
    overdue: bool | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[QueuePage]:
    membership = current_membership(request)
    queryset = selectors.queue_decisions(
        membership.org,
        me=membership,
        assignee=assignee,
        campaign_id=campaign_id,
        overdue=overdue,
        q=q,
    )
    page = paginate(queryset, cursor=cursor, limit=limit, key="created_at", descending=False)
    items = selectors.queue_items(membership.org, page.items)
    return ok(QueuePage(items=items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@router.get(
    "/summary",
    response=Envelope[QueueSummaryOut],
    throttle=READ,
    operation_id="reviews_summary",
    summary="How many decisions wait: open, unassigned, mine, overdue",
)
def queue_summary(request: HttpRequest) -> Envelope[QueueSummaryOut]:
    membership = current_membership(request)
    return ok(QueueSummaryOut.from_orm(selectors.summary(membership.org, me=membership)))


@router.put(
    "/assignments",
    response=Envelope[AssignmentOut],
    throttle=WRITE,
    operation_id="reviews_assign",
    summary="Assign a decision's pair to a reviewer (yourself by default)",
)
def assign(request: HttpRequest, payload: AssignIn) -> Envelope[AssignmentOut]:
    membership = current_membership(request)
    if payload.subject_kind == "conflict":
        assignment = services.assign_conflict(
            actor=membership,
            conflict_id=_required(payload.conflict_id, "conflict_id"),
            assignee_membership_id=payload.assignee_membership_id,
        )
    else:
        assignment = services.assign(
            actor=membership,
            decision_id=_required(payload.decision_id, "decision_id"),
            assignee_membership_id=payload.assignee_membership_id,
        )
    return ok(AssignmentOut.from_orm(assignment))


def _required(value: uuid.UUID | None, field: str) -> uuid.UUID:
    if value is None:
        raise InvalidInputError(f"{field} is required", fields=[FieldError(field, "required")])
    return value


@router.delete(
    "/assignments/{assignment_id}",
    response={204: None},
    throttle=WRITE,
    operation_id="reviews_unassign",
)
def unassign(request: HttpRequest, assignment_id: uuid.UUID) -> Status[None]:
    services.unassign(actor=current_membership(request), assignment_id=assignment_id)
    return Status(204, None)


@router.post(
    "",
    response={201: Envelope[ReviewOut]},
    throttle=WRITE,
    operation_id="reviews_create",
    summary="Record a verdict: decide a decision in review, or override a current one",
    description=(
        "A decide needs a label and may carry a note; an override needs a reason of 10 to "
        "1,000 characters and may carry a label. Each writes a new decision version. A "
        "conflict verdict (`same_customer` with `survivor_mid`, `different_customers` or "
        "`not_actionable`) resolves an identity conflict instead; 409 "
        "`conflict_already_resolved` when it was resolved meanwhile. 409 "
        "`decision_superseded` when the version is no longer current, `not_in_review` when "
        "deciding a decided version, `no_change` when the verdict changes nothing, "
        '`opt_out_locked` when it would turn an explicit opt-out back into "continue", and '
        "`merge_in_progress` when the customer is being merged at that moment (try again)."
    ),
)
def create_review(request: HttpRequest, payload: ReviewIn) -> Status[Envelope[ReviewOut]]:
    membership = current_membership(request)
    if payload.kind == "conflict":
        review = services.record_conflict_review(
            actor=membership,
            conflict_id=_required(payload.conflict_id, "conflict_id"),
            verdict=payload.verdict,
            survivor_mid=payload.survivor_mid,
            note=payload.note,
        )
    else:
        review = services.record_review(
            actor=membership,
            kind=payload.kind,
            decision_id=_required(payload.decision_id, "decision_id"),
            verdict=payload.verdict,
            label=payload.label,
            note=payload.note,
        )
    return Status(201, ok(ReviewOut.from_orm(selectors.review_or_404(membership.org, review.pk))))


@router.get(
    "/queue/conflicts",
    response=Envelope[ConflictQueuePage],
    throttle=READ,
    operation_id="reviews_queue_conflicts",
    summary="Identity conflicts waiting for a verdict, oldest first",
)
def queue_conflicts(
    request: HttpRequest,
    assignee: str = Query(default="any", pattern=r"^(any|me|unassigned)$"),
    overdue: bool | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[ConflictQueuePage]:
    membership = current_membership(request)
    queryset = selectors.queue_conflicts(
        membership.org, me=membership, assignee=assignee, overdue=overdue, q=q
    )
    page = paginate(queryset, cursor=cursor, limit=limit, key="created_at", descending=False)
    items = selectors.queue_conflict_items(membership.org, page.items)
    return ok(ConflictQueuePage(items=items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@router.get("", response=Envelope[ReviewPage], throttle=READ, operation_id="reviews_list")
def list_reviews(
    request: HttpRequest,
    decision_id: uuid.UUID | None = Query(default=None),
    communication_id: uuid.UUID | None = Query(default=None),
    customer: str | None = Query(default=None, max_length=32),
    reviewer: str | None = Query(default=None, pattern=r"^me$"),
    kind: str | None = Query(default=None, pattern=r"^(decide|override|conflict)$"),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[ReviewPage]:
    membership = current_membership(request)
    queryset = selectors.reviews_of(
        membership.org,
        decision_id=decision_id,
        communication_id=communication_id,
        customer_mid=customer,
        reviewer_user_id=membership.user_id if reviewer == "me" else None,
        kind=kind,
    )
    page = paginate(queryset, cursor=cursor, limit=limit)
    return ok(ReviewPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@router.get("/{review_id}", response=Envelope[ReviewOut], throttle=READ, operation_id="reviews_get")
def get_review(request: HttpRequest, review_id: uuid.UUID) -> Envelope[ReviewOut]:
    return ok(
        ReviewOut.from_orm(selectors.review_or_404(current_membership(request).org, review_id))
    )
