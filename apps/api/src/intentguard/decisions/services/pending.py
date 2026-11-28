"""The windows that wait (ADR-0035, slice 4.8): `decisions_pendingwindow` rows, written
and deleted only under the effective customer's lock, which the caller holds.

A windowed campaign's window with no version waits while it is not ready
(`domain.windows.is_ready`); its row says until when (`cutoff_at`). The pending state
lives on this row, keyed by the effective customer, never on the window's communication
rows: a writer that holds the customer's lock never updates another communication, so
two jobs of one pair, a job and the sweep, a merge and the sweep take turns on the
customer row and no lock order is inverted (`tests/integration/test_window_cutoff.py`).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from django.utils import timezone

from intentguard.catalog.models import Policy
from intentguard.communications import selectors as communication_selectors
from intentguard.decisions.models import PendingWindow
from intentguard.domain.windows import Window, cutoff_of


def wait(
    org_id: uuid.UUID,
    group: Sequence[uuid.UUID],
    campaign_id: uuid.UUID,
    window: Window,
    policy: Policy,
) -> PendingWindow:
    """The window waits: its row on the effective customer (`group`'s first id, as
    `customers.selectors.merge_group_ids` gives it), with the window's bounds and its
    cutoff, `policy.cutoff_hours` after the first of the merge group's communications in
    the window was received (whatever its status: a failed one was received too). A row
    already there keeps the earlier cutoff: a cutoff never moves later."""
    effective_id = group[0]
    first = communication_selectors.first_received(
        org_id,
        group,
        campaign_id,
        start=window.start,
        end=window.end,
        end_inclusive=window.end_inclusive,
    )
    cutoff = cutoff_of(first or timezone.now(), policy.cutoff_hours)
    row = PendingWindow.objects.filter(
        customer_id=effective_id, campaign_id=campaign_id, window_id=window.id
    ).first()
    if row is None:
        return PendingWindow.objects.create(
            org_id=org_id,
            customer_id=effective_id,
            campaign_id=campaign_id,
            window_id=window.id,
            window_start=window.start,
            window_end=window.end,
            cutoff_at=cutoff,
        )
    row.window_start, row.window_end = window.start, window.end
    row.cutoff_at = min(row.cutoff_at, cutoff)
    row.save(update_fields=["window_start", "window_end", "cutoff_at", "updated_at"])
    return row


def stop_waiting(effective_id: uuid.UUID, campaign_id: uuid.UUID, window_id: str) -> None:
    """The window no longer waits: it was decided, or it is decided already."""
    PendingWindow.objects.filter(
        customer_id=effective_id, campaign_id=campaign_id, window_id=window_id
    ).delete()


def move_after_merge(
    org_id: uuid.UUID, survivor_id: uuid.UUID, merged_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, set[str]]:
    """The merged customers' waiting windows, moved to the survivor in the merge's
    transaction, under both customers' locks: a window both waited in keeps the earlier
    cutoff (and the later bounds), the other row goes. Returns the windows moved, by
    campaign, for the merge to evaluate again."""
    moved: dict[uuid.UUID, set[str]] = {}
    rows = PendingWindow.objects.for_org(org_id).filter(customer_id__in=list(merged_ids))
    for row in rows.order_by("pk"):
        moved.setdefault(row.campaign_id, set()).add(row.window_id)
        kept = PendingWindow.objects.filter(
            customer_id=survivor_id, campaign_id=row.campaign_id, window_id=row.window_id
        ).first()
        if kept is None:
            row.customer_id = survivor_id
            row.save(update_fields=["customer", "updated_at"])
            continue
        kept.cutoff_at = min(kept.cutoff_at, row.cutoff_at)
        if row.window_end > kept.window_end:
            kept.window_start, kept.window_end = row.window_start, row.window_end
        kept.save(update_fields=["window_start", "window_end", "cutoff_at", "updated_at"])
        row.delete()
    return moved
