"""Case items' locks and purged texts (slice 4.9, ADR-0029's addendum).

A case item names a customer, a campaign and a window; its texts are the window's
communications of the customer's merge group, read when they are needed
(`datasets.selectors.case_texts`). The writes that touch a case keep ADR-0029's order:

- An annotation or an adjudication of a case locks the case's communications in the
  order of their ids (FOR NO KEY UPDATE), then the item, under which it counts the
  annotations; it never locks the task. The retention purge skips a locked
  communication (`SKIP LOCKED`) and takes it on its next run; a purge in flight is
  waited for, and the case is then unavailable.
- The purge locks communications (skipping locked ones) and then, through its receiver,
  the case items holding them in the order of their ids, as a close locks a task's
  items. It never waits for a communication, so an annotation waiting for one of its
  communications holds no item the purge needs.
- Two annotators of one case meet on its first communication, and the second counts
  what the first committed.
"""

from __future__ import annotations

import uuid

from django.db.models import QuerySet
from django.utils import timezone

from intentguard.communications.models import Communication
from intentguard.datasets import selectors
from intentguard.datasets.models import AnnotationItem
from intentguard.datasets.selectors import CaseTexts
from intentguard.domain.annotation import STATES_NEEDING_TEXT, ItemKind, ItemState
from intentguard.domain.cases import case_key
from intentguard.orgs.models import Organization


def lock_case_texts(org: Organization, item: AnnotationItem) -> frozenset[uuid.UUID]:
    """Lock the case's communications, FOR NO KEY UPDATE, in the order of their ids,
    and return the ids locked: every writer that locks several of them takes this one
    order. A communication that joins the case after this read (received just now, or a
    merged customer's) is not locked, and the write never waits for it: the texts read
    again under the item's lock show it, and the example names the newest communication
    held (`newest_held`), so its key-share lock is never taken on a row the purge may
    hold while the purge waits for the item."""
    ids = sorted(c.pk for c in selectors.case_texts(item, org=org).communications)
    return frozenset(
        Communication.objects.for_org(org)
        .filter(pk__in=ids)
        .order_by("pk")
        .select_for_update(no_key=True, of=("self",))
        .values_list("pk", flat=True)
    )


def newest_held(texts: CaseTexts, held: frozenset[uuid.UUID]) -> Communication | None:
    """The newest of the case's communications that the write holds locked."""
    return next((c for c in reversed(texts.communications) if c.pk in held), None)


def key_of(item: AnnotationItem, texts: CaseTexts) -> str:
    """The case's key now (`domain.cases.case_key`): its effective customer, campaign
    and window, as a review of a fused decision builds it (ADR-0035)."""
    if item.campaign_id is None:
        msg = "only a case item has a key"
        raise ValueError(msg)
    return case_key(texts.group.effective_id, item.campaign_id, item.window_id, item.window_end)


def mark_cases_unavailable(items: QuerySet[AnnotationItem]) -> int:
    """The open or disputed case items among `items` with a text purged, made
    unavailable: nobody can read the case whole any more. The caller holds their locks.
    One read of the case per item: a close of a case task."""
    waiting = items.filter(kind=ItemKind.CASE.value, state__in=list(STATES_NEEDING_TEXT))
    purged = [item.pk for item in waiting if not selectors.case_texts(item).has_text]
    if not purged:
        return 0
    return int(
        AnnotationItem.objects.filter(pk__in=purged).update(
            state=ItemState.UNAVAILABLE.value, updated_at=timezone.now()
        )
    )
