"""Reads of case items (slice 4.9, ADR-0029's addendum): a case's texts as they stand,
the view an annotator reads, the digests its readings recorded, and what a cut and the
purge's receiver look up. `datasets.selectors` re-exports every public name."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from django.db.models import Q

from intentguard.communications import selectors as communication_selectors
from intentguard.communications.models import Communication
from intentguard.customers import selectors as customer_selectors
from intentguard.datasets.models import (
    Adjudication,
    Annotation,
    AnnotationItem,
    ExampleSource,
    LabeledExample,
)
from intentguard.domain.annotation import ExampleScope, ItemKind
from intentguard.domain.cases import CASE_MAX_TEXTS, stored_window, texts_digest
from intentguard.domain.windows import ROLLING_30D, Window, holds_receipt
from intentguard.orgs.models import Organization


@dataclass(frozen=True, slots=True)
class CaseTexts:
    """A case as it stands: its merge group now, its window, and its communications in
    time order, at most `CASE_MAX_TEXTS` (`too_large` when the window holds more)."""

    group: customer_selectors.MergeGroup
    window: Window
    communications: tuple[Communication, ...]
    too_large: bool

    @property
    def has_text(self) -> bool:
        """Every text of the case is still stored: none was purged."""
        return all(c.text is not None for c in self.communications)

    @property
    def digest(self) -> str:
        """The case's texts as a person is shown them (`domain.cases.texts_digest`)."""
        return texts_digest((c.channel, c.event_time, c.text) for c in self.communications)


def case_texts(item: AnnotationItem, *, org: Organization | uuid.UUID | None = None) -> CaseTexts:
    """The case item's communications now: what the engine holds of its window for its
    customer's merge group (as it is now) and its campaign: the texts whose event time is
    in it, and the opt-outs received in it (`communications.selectors.case_communications`)."""
    customer, campaign = item.customer_id, item.campaign_id
    start, end = item.window_start, item.window_end
    if customer is None or campaign is None or start is None or end is None:
        msg = "only a case item has a case"
        raise ValueError(msg)
    return case_texts_of(
        org if org is not None else item.org_id,
        customer,
        campaign,
        stored_window(item.window_id, start, end),
    )


def case_texts_of(
    org: Organization | uuid.UUID,
    customer_id: uuid.UUID,
    campaign_id: uuid.UUID,
    window: Window,
) -> CaseTexts:
    group = customer_selectors.merge_group_of(org, customer_id)
    found = list(
        communication_selectors.case_communications(
            org,
            group.ids,
            campaign_id,
            start=window.start,
            end=window.end,
            end_inclusive=window.end_inclusive,
            # A month holds the receipts before its end; a rolling window every later one.
            receipt_until=None if window.id == ROLLING_30D else window.end,
        )[: CASE_MAX_TEXTS + 1]
    )
    return CaseTexts(
        group=group,
        window=window,
        communications=tuple(found[:CASE_MAX_TEXTS]),
        too_large=len(found) > CASE_MAX_TEXTS,
    )


def labellable(item: AnnotationItem) -> bool:
    """Whether a person can read the item whole: a communication's text, or every text
    of a case, at most `CASE_MAX_TEXTS` of them (a merge can bring in a text purged
    before it, and a case can grow past its cap after it was added)."""
    if not item.is_case:
        return item.communication is not None and item.communication.text is not None
    texts = case_texts(item)
    return texts.has_text and not texts.too_large


@dataclass(frozen=True, slots=True)
class CaseView:
    """A case as an annotator reads it: its window, its texts in time order (each with
    its channel, event time and text alone, null once purged), and the digest of what
    is shown, which their annotation must send back."""

    window_id: str
    window_start: datetime
    window_end: datetime
    texts: tuple[Communication, ...]
    texts_digest: str


def case_view(item: AnnotationItem) -> CaseView:
    texts = case_texts(item)
    return CaseView(
        window_id=texts.window.id,
        window_start=texts.window.start,
        window_end=texts.window.end,
        texts=texts.communications,
        texts_digest=texts.digest,
    )


def case_ranks(task_id: uuid.UUID) -> dict[uuid.UUID, int]:
    """Each case item's rank in its task's served order (1 and up): the order of its
    secret order key, then its id. One query; a task holds at most 2,000 cases."""
    ids = (
        AnnotationItem.objects.filter(task_id=task_id, kind=ItemKind.CASE.value)
        .order_by("order_key", "id")
        .values_list("pk", flat=True)
    )
    return {pk: rank for rank, pk in enumerate(ids, start=1)}


def case_rank(item: AnnotationItem) -> int:
    """The case item's rank in its task's served order, counted in one query."""
    before = AnnotationItem.objects.filter(task_id=item.task_id, kind=ItemKind.CASE.value).filter(
        Q(order_key__lt=item.order_key) | Q(order_key=item.order_key, pk__lt=item.pk)
    )
    return before.count() + 1


def reading_digests(item_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, frozenset[str]]:
    """The `texts_digest`s each case item's annotations and adjudication recorded: what
    each reading saw (two queries)."""
    found: dict[uuid.UUID, set[str]] = defaultdict(set)
    for model in (Annotation, Adjudication):
        rows = model.objects.filter(item_id__in=list(item_ids)).values_list(
            "item_id", "texts_digest"
        )
        for item_id, digest in rows:
            found[item_id].add(digest)
    return {item_id: frozenset(digests) for item_id, digests in found.items()}


def case_candidate_count(org: Organization, task_ids: Collection[uuid.UUID]) -> int:
    """How many cases a multichannel version of these tasks could hold: the distinct case
    keys of their case-scoped examples, counted without loading any."""
    return (
        LabeledExample.objects.for_org(org)
        .filter(
            source=ExampleSource.ANNOTATION,
            annotation_item__task_id__in=list(task_ids),
            scope=ExampleScope.CASE,
        )
        .values("case_key")
        .distinct()
        .count()
    )


def text_examples(
    org: Organization, communication_ids: Collection[uuid.UUID], *, label_rule: str
) -> dict[uuid.UUID, list[LabeledExample]]:
    """The communication-scoped examples of these communications a multichannel cut
    reads a text's own label from, newest first: an annotation's under `label_rule`,
    and a review's or an override's (4.9). One query."""
    rows = (
        LabeledExample.objects.for_org(org)
        .filter(communication_id__in=list(communication_ids), scope=ExampleScope.COMMUNICATION)
        .filter(
            Q(source=ExampleSource.ANNOTATION, annotation_item__task__label_rule=label_rule)
            | Q(source__in=[ExampleSource.REVIEW, ExampleSource.OVERRIDE])
        )
        .select_related("communication")
        .order_by("-created_at", "-id")
    )
    found: dict[uuid.UUID, list[LabeledExample]] = defaultdict(list)
    for example in rows:
        found[example.communication_id].append(example)
    return found


def case_items_holding(
    org: Organization, communication_ids: Collection[uuid.UUID], *, states: Collection[str]
) -> list[uuid.UUID]:
    """The ids of the case items in `states` whose case holds one of these
    communications: of the communication's merge group (the item names the effective
    customer when it was added, which a later merge may have merged too), its campaign,
    and its event time in the item's window, or, for an opt-out, its receipt
    (`domain.windows.holds_receipt`, as the engine reads it). Read without a lock."""
    placed = communication_selectors.placements(org, communication_ids)
    if not placed:
        return []
    groups = customer_selectors.merge_groups_holding(org, {p.customer_id for p in placed})
    times = [t for p in placed for t in (p.event_time, p.received_at)]
    candidates = (
        AnnotationItem.objects.for_org(org)
        .filter(
            kind=ItemKind.CASE.value,
            state__in=list(states),
            campaign_id__in={p.campaign_id for p in placed},
            customer_id__in=list(groups),
            window_start__lte=max(times),
        )
        .filter(
            # A rolling window holds an opt-out received at any time after its start.
            Q(window_end__gte=min(times)) | Q(window_id=ROLLING_30D)
        )
    )
    held = []
    for item in candidates:
        if item.window_start is None or item.window_end is None:
            continue  # the kind's check holds a case's bounds
        window = stored_window(item.window_id, item.window_start, item.window_end)
        effective = groups.get(item.customer_id)  # type: ignore[arg-type]
        if any(
            p.campaign_id == item.campaign_id
            and groups.get(p.customer_id) == effective
            and (
                window.contains(p.event_time)
                or (p.opted_out and holds_receipt(window, p.received_at))
            )
            for p in placed
        ):
            held.append(item.pk)
    return sorted(held)
