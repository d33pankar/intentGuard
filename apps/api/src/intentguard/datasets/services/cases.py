"""Adding a case to a case task (slice 4.9, ADR-0029's addendum).

A case task is created empty (`annotation.create_task` with `kind` `case`) and takes its
cases one by one: one customer (the effective one is kept), one windowed campaign and
one window. Adding a case locks the task's row, for its status and its size, and reads
the case without a lock. The member who adds a case has read its decision, so the item
records them (`added_by`) and they never annotate it. A case is served in the order of
its `order_key`, an HMAC keyed by a key derived from `SECRET_KEY` with a fixed purpose
label (`ORDER_KEY_SALT`) over the task's id and the case: random to anyone outside the
server, the same for the same task and cases, and blind to the order they were added in
and to the ids a member may read. Its stored `position` is that add order, never shown:
the API shows a case's rank in the served order.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils.crypto import salted_hmac

from intentguard.audit.services import record
from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog.models import Campaign
from intentguard.core.db import violated_constraint
from intentguard.core.errors import FieldError
from intentguard.customers import selectors as customer_selectors
from intentguard.datasets import selectors
from intentguard.datasets.models import AnnotationItem, AnnotationTask
from intentguard.datasets.services.annotation import as_utc, locked_task
from intentguard.datasets.services.refusals import (
    CaseEmptyError,
    CaseInTaskError,
    CaseNotWindowedError,
    CaseTooLargeError,
    ItemUnavailableError,
    TaskClosedError,
    TaskFullError,
    TaskKindMismatchError,
)
from intentguard.domain.annotation import ItemKind, TaskStatus
from intentguard.domain.audit import AuditAction
from intentguard.domain.auth import Permission
from intentguard.domain.cases import CASE_TASK_MAX_ITEMS, CaseKeyError, case_window
from intentguard.domain.windows import EARLIEST_EVENT, Window, is_windowed
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import Membership
from intentguard.orgs.services import require

CASE_IN_TASK = "uniq_annotationitem_task_case"
# The purpose label of the order key's derivation from `SECRET_KEY` (`datasets/0009`
# backfills with the same).
ORDER_KEY_SALT = "intentguard.datasets.case_order"


@dataclass(frozen=True, slots=True)
class CaseRequest:
    """The case to add: a customer (the effective one is kept), a windowed campaign of
    the organization, and its window: a month's id, or `rolling_30d` with its end."""

    customer_id: uuid.UUID
    campaign_id: uuid.UUID
    window_id: str
    window_end: datetime | None = None


def add_case(*, actor: Membership, task_id: uuid.UUID, case: CaseRequest) -> AnnotationItem:
    """A case item of an open case task, in one transaction with its event. The
    customer and the campaign must be the organization's (404), the campaign must decide
    by windows and the window be one of its (422 `case_not_windowed`), the window must
    hold a communication (422 `case_empty`), at most `CASE_MAX_TEXTS` (409
    `case_too_large`), each with its text (409 `item_unavailable`); 409 `case_in_task`
    when the task holds it already, `task_full` at `CASE_TASK_MAX_ITEMS`, `task_closed`
    when it is closed, and 422 `task_kind_mismatch` for a communication task."""
    require(actor, Permission.RESEARCH_MANAGE)
    campaign = catalog_selectors.campaign_or_404(actor.org, case.campaign_id)
    window = _window_of(campaign.window_policy, case)
    effective = customer_selectors.merge_group_of(actor.org, case.customer_id).effective_id
    try:
        with transaction.atomic():
            task = _open_case_task(actor, task_id)
            texts = selectors.case_texts_of(actor.org, effective, campaign.pk, window)
            if not texts.communications:
                raise CaseEmptyError()
            if texts.too_large:
                raise CaseTooLargeError()
            if not texts.has_text:
                raise ItemUnavailableError()
            item = _insert(actor, task, effective, campaign, window)
            record(
                org=actor.org,
                actor=audit_actor(actor),
                action=AuditAction.ANNOTATION_ITEM_CREATED,
                subject_type="annotation_item",
                subject_id=item.pk,
                subject_label=task.name,
                # The task, the item, the window and how many texts: nothing that names
                # the customer or the campaign, and no text.
                context={
                    "task_id": str(task.pk),
                    "item_id": str(item.pk),
                    "window_id": window.id,
                    "texts": len(texts.communications),
                },
            )
    except IntegrityError as exc:
        if violated_constraint(exc) != CASE_IN_TASK:
            raise
        raise CaseInTaskError() from None
    return selectors.item_or_404(task, item.pk)


def _open_case_task(actor: Membership, task_id: uuid.UUID) -> AnnotationTask:
    """The task's row, locked: a case task, open, with room for one more case."""
    task = locked_task(actor.org, task_id)
    if task.kind != ItemKind.CASE:
        raise TaskKindMismatchError("A communication task draws its items; cases go in a case task")
    if task.status != TaskStatus.OPEN:
        raise TaskClosedError()
    if selectors.items_of_task(task).count() >= CASE_TASK_MAX_ITEMS:
        raise TaskFullError()
    return task


def _insert(
    actor: Membership,
    task: AnnotationTask,
    customer_id: uuid.UUID,
    campaign: Campaign,
    window: Window,
) -> AnnotationItem:
    """The item, under the task's lock: its adder, its order key, and its add order as
    its stored `position` (unique per task; never shown)."""
    last = selectors.items_of_task(task).aggregate(top=Max("position"))["top"]
    return AnnotationItem.objects.create(
        org=actor.org,
        task=task,
        kind=ItemKind.CASE.value,
        customer_id=customer_id,
        campaign=campaign,
        window_id=window.id,
        window_start=window.start,
        window_end=window.end,
        added_by=actor.user,
        order_key=order_key(task.pk, case_of(customer_id, campaign.pk, window)),
        position=(last or 0) + 1,
    )


def case_of(customer_id: uuid.UUID, campaign_id: uuid.UUID, window: Window) -> str:
    """A case as the order key reads it: its customer, campaign, window and end."""
    return f"{customer_id}/{campaign_id}/{window.id}/{window.end.isoformat()}"


def order_key(task_id: uuid.UUID, case: str) -> str:
    """A case's place in its task's served order: HMAC-SHA-256 with a key derived from
    `SECRET_KEY` and `ORDER_KEY_SALT`, over `"<task id>:<case>"`."""
    return salted_hmac(ORDER_KEY_SALT, f"{task_id}:{case}", algorithm="sha256").hexdigest()


def _window_of(policy: str, case: CaseRequest) -> Window:
    """The window the request names in a campaign of `policy`, or 422."""
    if not is_windowed(policy):
        msg = "The campaign decides per communication: each text is labelled on its own"
        raise CaseNotWindowedError(msg, fields=[FieldError("campaign_id", "a windowed campaign")])
    end = as_utc(case.window_end, "window_end")
    try:
        window = case_window(policy, case.window_id, end)
    except CaseKeyError as exc:
        raise CaseNotWindowedError(str(exc), fields=[FieldError("window_id", str(exc))]) from None
    if window.end < EARLIEST_EVENT:
        problem = "a window that ends after 1990"
        raise CaseNotWindowedError(problem, fields=[FieldError("window_id", problem)])
    return window
