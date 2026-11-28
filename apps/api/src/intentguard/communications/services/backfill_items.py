"""A backfill's items and its progress (ADR-0036, slice 4.11, fix round 1).

A backfill writes one `BackfillItem` per communication it covers, when it starts. An item leaves
`pending` (or `sent`, in a provider batch) **once**, by a conditional UPDATE, and the backfill's
`done` and `failed` follow the moves in the same transaction:

- a job that runs twice (a crash between its move and its finish, a stalled-job retry) moves
  its item the first time and finds it moved the second: counted once, never twice, so a
  backfill is never complete while an item waits;
- the backfill is **over when no item is open** (`complete_if_closed`), the run that moves the
  last one completing it: the move locks the backfill's row through its counter UPDATE and holds
  it to the commit, so the last committer sees every other move;
- `done` counts items `done` or `skipped` (a live job, an existing row or a purge covers it:
  nothing is owed), `failed` those `failed`; `done + failed <= total` holds by construction,
  `total` being the items written at the start;
- a provider batch's result is stored only for an item it was sent for (`sent`).

Bulk moves (a batch that failed as a whole, requests nobody answered) close their items in one
UPDATE and recompute the counts from the items (`refresh_counts`), which is idempotent.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from typing import Final

from django.db import transaction
from django.db.models import Case, Count, Exists, F, OuterRef, Q, Value, When
from django.utils import timezone

from intentguard.communications.models import (
    OPEN_ITEM_STATUSES,
    Backfill,
    BackfillItem,
    BackfillItemStatus,
    BackfillStatus,
)

ITEM_BATCH: Final = 1_000  # rows per INSERT


def create_items(backfill: Backfill, communication_ids: Sequence[uuid.UUID]) -> None:
    """One `pending` item per communication, in the caller's transaction."""
    BackfillItem.objects.bulk_create(
        [
            BackfillItem(org_id=backfill.org_id, backfill=backfill, communication_id=pk)
            for pk in communication_ids
        ],
        batch_size=ITEM_BATCH,
    )


def settle_item(
    backfill_id: uuid.UUID, communication_id: uuid.UUID, status: str, code: str = ""
) -> bool:
    """Move the item out of `pending` or `sent` into `status` (`done`, `failed` or `skipped`),
    once: whether this call moved it. The counts follow in the same transaction (the first
    failure's `code` is kept on the backfill), and the backfill completes when none is open.
    A second call for the same item moves nothing and counts nothing."""
    with transaction.atomic():
        moved = BackfillItem.objects.filter(
            backfill_id=backfill_id,
            communication_id=communication_id,
            status__in=OPEN_ITEM_STATUSES,
        ).update(
            status=status,
            error_code=code[:40] if status == BackfillItemStatus.FAILED else "",
            updated_at=timezone.now(),
        )
        if moved:
            _count(backfill_id, status, code)
        complete_if_closed(backfill_id)
    return bool(moved)


def _count(backfill_id: uuid.UUID, status: str, code: str) -> None:
    now = timezone.now()
    if status == BackfillItemStatus.FAILED:
        Backfill.objects.filter(pk=backfill_id).update(
            failed=F("failed") + 1,
            error_code=Case(When(error_code="", then=Value(code[:40])), default=F("error_code")),
            updated_at=now,
        )
    else:
        Backfill.objects.filter(pk=backfill_id).update(done=F("done") + 1, updated_at=now)


def complete_if_closed(backfill_id: uuid.UUID) -> None:
    """A running backfill with no open item is completed (a cancelled or settled one is left
    as it is)."""
    open_items = BackfillItem.objects.filter(backfill=OuterRef("pk"), status__in=OPEN_ITEM_STATUSES)
    now = timezone.now()
    Backfill.objects.filter(pk=backfill_id, status=BackfillStatus.RUNNING).exclude(
        Exists(open_items)
    ).update(status=BackfillStatus.COMPLETED, completed_at=now, updated_at=now)


def refresh_counts(backfill_id: uuid.UUID) -> None:
    """`done` and `failed` recomputed from the items, in one statement (idempotent): after a
    bulk move, which counts nothing by itself."""
    counts = BackfillItem.objects.filter(backfill_id=backfill_id).aggregate(
        done=Count(
            "pk", filter=Q(status__in=(BackfillItemStatus.DONE, BackfillItemStatus.SKIPPED))
        ),
        failed=Count("pk", filter=Q(status=BackfillItemStatus.FAILED)),
    )
    Backfill.objects.filter(pk=backfill_id).update(
        done=counts["done"], failed=counts["failed"], updated_at=timezone.now()
    )


def close_open_items(
    backfill_id: uuid.UUID,
    code: str,
    *,
    statuses: Iterable[str] = OPEN_ITEM_STATUSES,
) -> int:
    """Every item still in `statuses` failed with `code`, in one UPDATE, the counts then
    recomputed: how many. A batch the provider failed as a whole, requests nobody answered, a
    revocation."""
    with transaction.atomic():
        closed = BackfillItem.objects.filter(
            backfill_id=backfill_id, status__in=list(statuses)
        ).update(status=BackfillItemStatus.FAILED, error_code=code[:40], updated_at=timezone.now())
        refresh_counts(backfill_id)
        if closed:
            Backfill.objects.filter(pk=backfill_id, error_code="").update(error_code=code[:40])
    return closed


def mark_sent(backfill_id: uuid.UUID, communication_ids: Sequence[uuid.UUID]) -> int:
    """The items of the requests a provider batch was sent for, `pending` to `sent`."""
    moved = 0
    for start in range(0, len(communication_ids), ITEM_BATCH):
        chunk = list(communication_ids[start : start + ITEM_BATCH])
        moved += BackfillItem.objects.filter(
            backfill_id=backfill_id,
            communication_id__in=chunk,
            status=BackfillItemStatus.PENDING,
        ).update(status=BackfillItemStatus.SENT, updated_at=timezone.now())
    return moved


def skip_items(backfill_id: uuid.UUID, communication_ids: Sequence[uuid.UUID]) -> int:
    """Items left out (a row, a live job or a purge covers them), `pending` to `skipped`, in
    one UPDATE; the counts follow."""
    if not communication_ids:
        return 0
    with transaction.atomic():
        moved = BackfillItem.objects.filter(
            backfill_id=backfill_id,
            communication_id__in=list(communication_ids),
            status=BackfillItemStatus.PENDING,
        ).update(status=BackfillItemStatus.SKIPPED, updated_at=timezone.now())
        if moved:
            Backfill.objects.filter(pk=backfill_id).update(
                done=F("done") + moved, updated_at=timezone.now()
            )
        complete_if_closed(backfill_id)
    return moved


def status_of_items(
    backfill_id: uuid.UUID, communication_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The status of each of these communications' items of the backfill."""
    return dict(
        BackfillItem.objects.filter(
            backfill_id=backfill_id, communication_id__in=list(communication_ids)
        ).values_list("communication_id", "status")
    )


def open_item_chunk(
    backfill_id: uuid.UUID, *, status: str, after: uuid.UUID | None, size: int
) -> list[uuid.UUID]:
    """The next `size` communications whose item has `status`, by communication id, after
    `after`: how a submission walks a backfill's items without holding them all."""
    items = BackfillItem.objects.filter(backfill_id=backfill_id, status=status)
    if after is not None:
        items = items.filter(communication_id__gt=after)
    return list(
        items.order_by("communication_id").values_list("communication_id", flat=True)[:size]
    )
