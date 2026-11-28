"""Annotation writes (ADR-0029): creating and closing a task, recording an annotation,
adjudicating a dispute, and making items whose text was purged unavailable.

Each write is one transaction with its audit event. No two writes wait for each other
in a circle:

- An annotation or an adjudication locks its item's communication (the retention purge
  skips a locked communication and purges it on its next run; a purge in flight is
  waited for, and the item is then unavailable), then the item's row, under which it
  counts the item's annotations (a third is refused even when two people submit at
  once). It takes no lock on the task: it reads the task's status after the item's
  lock.
- A close locks the task's row, then every item's in the order of their ids, so it
  waits for the annotations in flight and sees what they did, and an annotation that
  waited for a close reads the task closed. The purge's receiver locks the items it
  makes unavailable in the same order.
- A task's creation holds the organization's task-creation advisory lock, so two
  creations that both ask for communications "in no other task" take turns.
- A case task (4.9) is created empty and takes its cases one by one (`services.cases`:
  the task's row, then the case read without a lock). A case's annotation, adjudication
  and purge follow `services.case_locks`' order: the case's communications in id order,
  then the item. A case's reading carries the `texts_digest` of what was shown, checked
  again under the item's lock (409 `case_changed`).

Notes are free text, like review notes: masked while the organization masks, kept for
the life of the organization, and never in a log line, an audit payload or a problem.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from intentguard.audit.services import record
from intentguard.catalog import selectors as catalog_selectors
from intentguard.communications import selectors as communication_selectors
from intentguard.communications.models import Channel, Communication
from intentguard.core.db import transaction_lock
from intentguard.core.errors import ConflictError, FieldError, InvalidInputError, NotFoundError
from intentguard.datasets import selectors
from intentguard.datasets.models import (
    Adjudication,
    Annotation,
    AnnotationItem,
    AnnotationTask,
    ExampleSource,
    LabeledExample,
)
from intentguard.datasets.services import case_locks
from intentguard.datasets.services.examples import record_example
from intentguard.datasets.services.refusals import (
    AdderNotBlindError,
    CaseChangedError,
    CaseTooLargeError,
    ItemUnavailableError,
    TaskClosedError,
    TaskEmptyError,
    refuse,
    refused,
)
from intentguard.domain.annotation import (
    INSTRUCTIONS_MAX_CHARS,
    STATES_NEEDING_TEXT,
    TASK_MAX_ITEMS,
    TASK_NAME_MAX_CHARS,
    ExampleScope,
    FinalReading,
    ItemKind,
    ItemState,
    Reading,
    Refusal,
    TaskStatus,
    adjudicated_reading,
    adjudication_refusal,
    agreed_reading,
    annotation_refusal,
    close_refusal,
    reading_problems,
    state_after,
)
from intentguard.domain.audit import AuditAction, changes_between
from intentguard.domain.auth import Permission
from intentguard.domain.cases import CASE_LABEL_RULE
from intentguard.domain.masking import mask_text
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import require
from intentguard.scoring.dataset_files import FROZEN_LABEL_RULE

LABEL_RULE_MAX_CHARS = 64


@dataclass(frozen=True, slots=True)
class TaskSelection:
    """What chooses a task's items: the filter, then a seeded sample of what matches."""

    sample_size: int
    seed: int = 0
    campaign_id: uuid.UUID | None = None
    event_from: datetime | None = None
    event_to: datetime | None = None
    channel: str | None = None
    not_in_other_task: bool = False

    def as_json(self) -> dict[str, Any]:
        return {
            "campaign_id": str(self.campaign_id) if self.campaign_id else None,
            "event_from": self.event_from.isoformat() if self.event_from else None,
            "event_to": self.event_to.isoformat() if self.event_to else None,
            "channel": self.channel or None,
            "not_in_other_task": self.not_in_other_task,
            "sample_size": self.sample_size,
            "seed": self.seed,
        }


def as_utc(value: datetime | None, name: str) -> datetime | None:
    """`value` in UTC: a time without an offset is read as UTC, as the exports read
    theirs, so that the two ends of a period always compare; one with no UTC equivalent
    in the calendar is refused (422 naming `name`)."""
    if value is None:
        return None
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    try:
        return aware.astimezone(UTC)
    except OverflowError:
        problem = "a time between the years 1 and 9999"
        raise InvalidInputError(
            f"`{name}` must be {problem}", fields=[FieldError(name, problem)]
        ) from None


def stored_text(org: Organization, text: str) -> str:
    """A note as it is stored: stripped, and with phones and emails masked while the
    organization masks (ADR-0024), before any rule reads it."""
    stripped = text.strip()
    if not org.mask_pii:
        return stripped
    return mask_text(stripped, region=org.default_region)


def _selection_problems(
    name: str, instructions: str, label_rule: str, selection: TaskSelection
) -> list[FieldError]:
    problems: list[FieldError] = []
    if not name.strip() or len(name) > TASK_NAME_MAX_CHARS:
        problems.append(FieldError("name", f"1 to {TASK_NAME_MAX_CHARS} characters"))
    if len(instructions) > INSTRUCTIONS_MAX_CHARS:
        problems.append(FieldError("instructions", f"At most {INSTRUCTIONS_MAX_CHARS} characters"))
    if not label_rule.strip() or len(label_rule) > LABEL_RULE_MAX_CHARS:
        problems.append(FieldError("label_rule", f"1 to {LABEL_RULE_MAX_CHARS} characters"))
    if not 1 <= selection.sample_size <= TASK_MAX_ITEMS:
        problems.append(FieldError("selection.sample_size", f"1 to {TASK_MAX_ITEMS} items"))
    if selection.channel and selection.channel not in Channel.values:
        problems.append(FieldError("selection.channel", "One of call, email, chat or form"))
    if (
        selection.event_from is not None
        and selection.event_to is not None
        and selection.event_from >= selection.event_to
    ):
        problems.append(FieldError("selection.event_to", "The period must end after it starts"))
    return problems


def create_task(
    *,
    actor: Membership,
    name: str,
    instructions: str,
    selection: TaskSelection | None,
    label_rule: str = "",
    kind: str = ItemKind.COMMUNICATION,
) -> AnnotationTask:
    """A task over a seeded sample of the communications the selection matches, at most
    5,000; the items take the sample's order. 422 `task_empty` when nothing matches. A
    case task (`kind` `case`) takes no selection: it is created empty, its cases are
    added one by one (`services.cases.add_case`) and served in a secret order of its own
    (`services.cases.order_key`).
    The label rule defaults to the kind's (`wts-label-rule-1` for texts,
    `wts-case-rule-1` for cases); the other kind's is refused (422)."""
    require(actor, Permission.RESEARCH_MANAGE)
    instructions = stored_text(actor.org, instructions)
    label_rule = _label_rule(kind, label_rule)
    if kind == ItemKind.CASE:
        return _create_case_task(
            actor,
            name=name,
            instructions=instructions,
            label_rule=label_rule,
            selection=selection,
        )
    if kind != ItemKind.COMMUNICATION or selection is None:
        problem = "A communication task draws its items from a selection"
        raise InvalidInputError(problem, fields=[FieldError("selection", problem)])
    return _draw_task(actor, name, instructions, label_rule, selection)


def _draw_task(
    actor: Membership, name: str, instructions: str, label_rule: str, selection: TaskSelection
) -> AnnotationTask:
    """A communication task: the seeded sample the selection draws, in one transaction
    under the organization's task-creation lock."""
    selection = replace(
        selection,
        event_from=as_utc(selection.event_from, "selection.event_from"),
        event_to=as_utc(selection.event_to, "selection.event_to"),
    )
    if problems := _selection_problems(name, instructions, label_rule, selection):
        raise InvalidInputError("The task is incomplete", fields=problems)
    if selection.campaign_id is not None:
        catalog_selectors.campaign_or_404(actor.org, selection.campaign_id)
    with transaction.atomic():
        transaction_lock(f"annotation-tasks:{actor.org_id}")
        matching = selectors.selectable_communications(
            actor.org,
            campaign_id=selection.campaign_id,
            event_from=selection.event_from,
            event_to=selection.event_to,
            channel=selection.channel,
            not_in_other_task=selection.not_in_other_task,
        )
        matched = matching.count()
        chosen = selectors.drawn(matching, seed=selection.seed, limit=selection.sample_size)
        if not chosen:
            raise TaskEmptyError()
        task = AnnotationTask.objects.create(
            org=actor.org,
            name=name.strip(),
            label_rule=label_rule.strip(),
            instructions=instructions,
            selection={**selection.as_json(), "matched": matched, "chosen": len(chosen)},
            created_by=actor.user,
        )
        AnnotationItem.objects.bulk_create(
            AnnotationItem(org=actor.org, task=task, communication_id=pk, position=position)
            for position, pk in enumerate(chosen, start=1)
        )
        # A purge that committed after the draw read the text: its items start unavailable.
        _mark_unavailable(selectors.items_of_task(task))
        record(
            org=actor.org,
            actor=audit_actor(actor),
            action=AuditAction.ANNOTATION_TASK_CREATED,
            subject_type="annotation_task",
            subject_id=task.pk,
            subject_label=task.name,
            context={**task.selection, "label_rule": task.label_rule},
        )
    return selectors.task_or_404(actor.org, task.pk)


def _label_rule(kind: str, label_rule: str) -> str:
    """The task's label rule: the kind's own when none is named. A case task never
    labels by the text rule, nor a communication task by the case rule."""
    rule = label_rule.strip()
    case = kind == ItemKind.CASE
    if not rule:
        return CASE_LABEL_RULE if case else FROZEN_LABEL_RULE
    if rule == (FROZEN_LABEL_RULE if case else CASE_LABEL_RULE):
        problem = (
            f"A case task labels cases (by {CASE_LABEL_RULE} or a case rule of your own)"
            if case
            else f"A communication task labels texts, never by the case rule {CASE_LABEL_RULE}"
        )
        raise InvalidInputError(problem, fields=[FieldError("label_rule", problem)])
    return rule


def _create_case_task(
    actor: Membership,
    *,
    name: str,
    instructions: str,
    label_rule: str,
    selection: TaskSelection | None,
) -> AnnotationTask:
    problems = _selection_problems(name, instructions, label_rule, TaskSelection(sample_size=1))
    if selection is not None:
        problems.append(FieldError("selection", "A case task takes its cases one by one"))
    if problems:
        raise InvalidInputError("The task is incomplete", fields=problems)
    with transaction.atomic():
        task = AnnotationTask.objects.create(
            org=actor.org,
            name=name.strip(),
            kind=ItemKind.CASE.value,
            label_rule=label_rule,
            instructions=instructions,
            selection={},
            created_by=actor.user,
        )
        record(
            org=actor.org,
            actor=audit_actor(actor),
            action=AuditAction.ANNOTATION_TASK_CREATED,
            subject_type="annotation_task",
            subject_id=task.pk,
            subject_label=task.name,
            context={"kind": task.kind, "label_rule": task.label_rule},
        )
    return selectors.task_or_404(actor.org, task.pk)


def locked_task(org: Organization, task_id: uuid.UUID) -> AnnotationTask:
    """The task's row, FOR NO KEY UPDATE, for a close or a case added; 404 when it is
    not the organization's."""
    task = (
        AnnotationTask.objects.for_org(org)
        .select_for_update(no_key=True, of=("self",))
        .filter(pk=task_id)
        .first()
    )
    if task is None:
        raise NotFoundError("Annotation task not found")
    return task


@dataclass(frozen=True, slots=True)
class LockedItem:
    task: AnnotationTask
    item: AnnotationItem
    task_status: str  # read after the item's lock
    has_text: bool  # the communication's text, or every text of the case, is stored
    too_large: bool  # a case grown past `CASE_MAX_TEXTS` since it was added
    case: selectors.CaseTexts | None  # a case's texts, read again under the item's lock
    held: frozenset[uuid.UUID] = frozenset()  # a case's communications locked


def _locked_item(org: Organization, task_id: uuid.UUID, item_id: uuid.UUID) -> LockedItem:
    """The item to write and its task, locked in the module's order: its communication,
    or its case's communications in id order, then the item (FOR NO KEY UPDATE:
    annotations that reference it may still be inserted), then the task's status read
    afresh. 404 when the task is not the organization's or the item not the task's."""
    task = AnnotationTask.objects.for_org(org).filter(pk=task_id).first()
    if task is None:
        raise NotFoundError("Annotation task not found")
    unlocked = selectors.item_or_404(task, item_id)
    held: frozenset[uuid.UUID] = frozenset()
    if unlocked.is_case:
        held = case_locks.lock_case_texts(org, unlocked)
    else:
        list(
            Communication.objects.for_org(org)
            .select_for_update(no_key=True, of=("self",))
            .filter(pk__in=[unlocked.communication_id])
            .values_list("pk", flat=True)
        )
    item = (
        selectors.items_of_task(task)
        .select_for_update(no_key=True, of=("self",))
        .select_related("communication")
        .get(pk=item_id)
    )
    status = AnnotationTask.objects.filter(pk=task.pk).values_list("status", flat=True).get()
    if not item.is_case:
        communication = item.communication  # the kind's check holds it
        readable = communication is not None and communication.has_text
        return LockedItem(task, item, status, readable, False, None)
    texts = selectors.case_texts(item, org=org)
    has_text = bool(texts.communications) and texts.has_text and bool(held)
    return LockedItem(task, item, status, has_text, texts.too_large, texts, held)


def _readings(item: AnnotationItem) -> list[Reading]:
    return [
        Reading(str(a.annotator_id), a.label, a.scenario, a.style)
        for a in Annotation.objects.filter(item=item).order_by("created_at", "id")
    ]


def _problems(label: str, scenario: str, style: str, note: str, kind: str) -> None:
    problems = reading_problems(label=label, scenario=scenario, style=style, note=note, kind=kind)
    if problems:
        raise InvalidInputError(
            "The reading is incomplete", fields=[FieldError(p.field, p.message) for p in problems]
        )


def record_annotation(
    *,
    actor: Membership,
    task_id: uuid.UUID,
    item_id: uuid.UUID,
    label: str,
    scenario: str = "",
    style: str = "",
    note: str = "",
    texts_digest: str = "",
) -> Annotation:
    """The actor's reading of an item, as one transaction: the annotation, the item's
    new state, the labelled example when a second equal label agrees, and the event.
    Refused with 409 when the task is closed, the item unavailable or complete, or
    already annotated by the actor. A case's reading sends the `texts_digest` it was
    shown (422 without it; 409 `case_changed` when the case's texts are no longer those),
    and its adder never reads it (409 `adder_not_blind`). A case found unreadable (a
    text purged, or grown past `CASE_MAX_TEXTS`) is made unavailable in this same
    transaction, which commits before the refusal is raised."""
    require(actor, Permission.DATASETS_ANNOTATE)
    note = stored_text(actor.org, note)
    reading = _Reading(label, scenario, style, note, texts_digest)
    with transaction.atomic():
        outcome = _annotate(actor, _locked_item(actor.org, task_id, item_id), reading)
    if isinstance(outcome, ConflictError):
        raise outcome
    return Annotation.objects.select_related("annotator").get(pk=outcome.pk)


@dataclass(frozen=True, slots=True)
class _Reading:
    """What a person says of an item, and the digest of the case they were shown."""

    label: str
    scenario: str
    style: str
    note: str
    texts_digest: str

    def of(self, actor: Membership) -> Reading:
        return Reading(str(actor.user_id), self.label, self.scenario, self.style)


def _annotate(
    actor: Membership, locked: LockedItem, reading: _Reading
) -> Annotation | ConflictError:
    """The annotation under the item's lock, or the refusal it meets (returned, so the
    transaction commits what a refusal settles before it is raised)."""
    item = locked.item
    _problems(reading.label, reading.scenario, reading.style, reading.note, item.kind)
    readings = _readings(item)
    refusal = annotation_refusal(
        task_status=locked.task_status,
        state=item.state,
        has_text=locked.has_text,
        readings=readings,
        annotator=str(actor.user_id),
    )
    if refusal is not None or locked.too_large:
        return _settle_unreadable(locked, refusal)
    if item.added_by_id is not None and item.added_by_id == actor.user_id:
        return AdderNotBlindError()
    _check_digest(locked, reading.texts_digest)
    # Counted under the item's lock: `uniq_annotation_item_annotator` is a backstop.
    annotation = Annotation.objects.create(
        org=actor.org,
        item=item,
        annotator=actor.user,
        annotator_role=actor.role,
        label=reading.label,
        scenario=reading.scenario,
        style=reading.style,
        note=reading.note,
        texts_digest=reading.texts_digest if locked.case is not None else "",
    )
    readings.append(reading.of(actor))
    state = state_after(readings)
    agreed = state == ItemState.AGREED
    example = _write_example(actor, locked, agreed_reading(readings)) if agreed else None
    _set_state(item, state)
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=AuditAction.ANNOTATION_RECORDED,
        subject_type="annotation",
        subject_id=annotation.pk,
        subject_label=locked.task.name,
        # Never the label before the item has two: the trail is read by owners and
        # admins, who may be annotating the same item (the blind rule).
        context={
            **_item_context(locked),
            "item_state": state.value,
            "labeled_example_id": str(example.pk) if example is not None else None,
        },
    )
    return annotation


def record_adjudication(
    *,
    actor: Membership,
    task_id: uuid.UUID,
    item_id: uuid.UUID,
    label: str,
    scenario: str = "",
    style: str = "",
    note: str = "",
    texts_digest: str = "",
) -> Adjudication:
    """The reading that settles a disputed item, as one transaction: the adjudication,
    the labelled example (`adjudicated`), the item's new state and the event. Any
    `research.manage` holder adjudicates, the two annotators included (question 5).
    409 `not_disputed` for any other item; a case's sends its digest, as an annotation
    of it does. A case's adder may adjudicate it: the adjudicator reads both readings
    anyway, and settles between two blind ones."""
    require(actor, Permission.RESEARCH_MANAGE)
    note = stored_text(actor.org, note)
    reading = _Reading(label, scenario, style, note, texts_digest)
    with transaction.atomic():
        outcome = _adjudicate(actor, _locked_item(actor.org, task_id, item_id), reading)
    if isinstance(outcome, ConflictError):
        raise outcome
    return Adjudication.objects.select_related("adjudicator").get(pk=outcome.pk)


def _adjudicate(
    actor: Membership, locked: LockedItem, reading: _Reading
) -> Adjudication | ConflictError:
    """The adjudication under the item's lock, or the refusal it meets (returned, as an
    annotation's)."""
    item = locked.item
    _problems(reading.label, reading.scenario, reading.style, reading.note, item.kind)
    refusal = adjudication_refusal(state=item.state, has_text=locked.has_text)
    if refusal is not None or locked.too_large:
        return _settle_unreadable(locked, refusal)
    _check_digest(locked, reading.texts_digest)
    # Checked under the item's lock: the one-to-one key is a backstop.
    adjudication = Adjudication.objects.create(
        org=actor.org,
        item=item,
        adjudicator=actor.user,
        adjudicator_role=actor.role,
        label=reading.label,
        scenario=reading.scenario,
        style=reading.style,
        note=reading.note,
        texts_digest=reading.texts_digest if locked.case is not None else "",
    )
    final = adjudicated_reading(_readings(item), reading.of(actor))
    example = _write_example(actor, locked, final)
    _set_state(item, ItemState.ADJUDICATED)
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=AuditAction.ANNOTATION_ADJUDICATED,
        subject_type="adjudication",
        subject_id=adjudication.pk,
        subject_label=locked.task.name,
        context={
            **_item_context(locked),
            "label": final.label,
            "labeled_example_id": str(example.pk),
        },
    )
    return adjudication


def _item_context(locked: LockedItem) -> dict[str, object]:
    item = locked.item
    return {
        "task_id": str(locked.task.pk),
        "item_id": str(item.pk),
        "kind": item.kind,
        "communication_id": _id_or_none(item.communication_id),
    }


def _check_digest(locked: LockedItem, texts_digest: str) -> None:
    """A case's reading names the texts it was shown: the same texts as now, under the
    item's lock, or the reader reads the case again (409 `case_changed`)."""
    if locked.case is None:
        return
    if not texts_digest:
        problem = "A case's reading sends the texts_digest of the texts it was shown"
        raise InvalidInputError(problem, fields=[FieldError("texts_digest", problem)])
    if texts_digest != locked.case.digest:
        raise CaseChangedError()


def _settle_unreadable(locked: LockedItem, refusal: Refusal | None) -> ConflictError:
    """The error a refused reading raises. An item refused because nobody can read it
    whole (its text or a case's text gone, or a case grown past `CASE_MAX_TEXTS`) becomes
    unavailable first, so `next` never serves it again: a merge can bring a purged text
    into a case, or a window can grow, which no purge's receiver marks. The caller
    commits it before raising. Like the purge's receiver, it records no audit event: the
    state follows from the texts, and no person decided it."""
    unreadable = refusal == Refusal.ITEM_UNAVAILABLE or (refusal is None and locked.too_large)
    if unreadable and locked.item.state in STATES_NEEDING_TEXT:
        _set_state(locked.item, ItemState.UNAVAILABLE)
    if refusal is not None:
        return refused(refusal)
    return CaseTooLargeError()


def _id_or_none(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


def _write_example(actor: Membership, locked: LockedItem, final: FinalReading) -> LabeledExample:
    """The item's labelled example, with what the model said about the communication
    for agreement studies (never shown to an annotator). A case's is case-scoped
    (ADR-0035's key, `services.case_locks.key_of`), names the case's newest communication the
    write holds, as a review of a fused decision names its newest input, and is written
    when it was read whole."""
    item = locked.item
    if locked.case is not None:
        communication = case_locks.newest_held(locked.case, locked.held)
        scope, key = ExampleScope.CASE.value, case_locks.key_of(item, locked.case)
    else:
        communication, scope, key = item.communication, ExampleScope.COMMUNICATION.value, ""
    if communication is None:  # a case with no text is refused before this
        raise ItemUnavailableError()
    return record_example(
        org=actor.org,
        communication=communication,
        assessment=communication_selectors.latest_assessment(communication),
        label=final.label,
        source=ExampleSource.ANNOTATION.value,
        annotator=actor,
        policy=None,
        annotation_item=item,
        scenario=final.scenario,
        style=final.style,
        agreement=final.agreement.value,
        scope=scope,
        case_key=key,
    )


def _set_state(item: AnnotationItem, state: ItemState) -> None:
    if item.state != state:
        item.state = state.value
        item.save(update_fields=["state", "updated_at"])


def close_task(*, actor: Membership, task_id: uuid.UUID) -> AnnotationTask:
    """Close a task once no item waits for an adjudication: 409 `task_has_disputes`
    otherwise, and `task_closed` when it is closed already. Items whose text was
    purged meanwhile are made unavailable first."""
    require(actor, Permission.RESEARCH_MANAGE)
    with transaction.atomic():
        task = locked_task(actor.org, task_id)
        if task.status != TaskStatus.OPEN:
            raise TaskClosedError()
        items = selectors.items_of_task(task)
        # Every item's row: the annotations in flight finish first, and later ones wait
        # for this close and then read the task closed.
        _lock_in_order(items)
        _mark_unavailable(items)
        case_locks.mark_cases_unavailable(items)
        refuse(close_refusal(items.values_list("state", flat=True)))
        task.status = TaskStatus.CLOSED.value
        task.closed_at = timezone.now()
        task.save(update_fields=["status", "closed_at", "updated_at"])
        closed = selectors.task_or_404(actor.org, task.pk)
        record(
            org=actor.org,
            actor=audit_actor(actor),
            action=AuditAction.ANNOTATION_TASK_CLOSED,
            subject_type="annotation_task",
            subject_id=task.pk,
            subject_label=task.name,
            changes=changes_between(
                {"status": TaskStatus.OPEN.value}, {"status": TaskStatus.CLOSED.value}
            ),
            context={"progress": closed.progress},
        )
    return closed


def _lock_in_order(items: QuerySet[AnnotationItem]) -> list[uuid.UUID]:
    """Lock `items` FOR NO KEY UPDATE in the order of their ids. A close and the purge
    each lock many items, so both take them in this one order and never wait for each
    other in a circle; an annotation locks a single item."""
    return list(
        items.order_by("pk")
        .select_for_update(no_key=True, of=("self",))
        .values_list("pk", flat=True)
    )


def _mark_unavailable(items: QuerySet[AnnotationItem]) -> int:
    """The open or disputed items among `items` whose communication's text is gone,
    made unavailable: nobody can read them any more. The caller holds their locks, or
    the items are its own uncommitted rows."""
    return int(
        items.filter(
            kind=ItemKind.COMMUNICATION.value,
            state__in=list(STATES_NEEDING_TEXT),
            communication__text__isnull=True,
        ).update(state=ItemState.UNAVAILABLE.value, updated_at=timezone.now())
    )


def mark_purged_unavailable(org: Organization, communication_ids: Sequence[uuid.UUID]) -> int:
    """Every open or disputed item of these communications, and every open or disputed
    case holding one of them (4.9), whose text the retention purge just emptied, made
    unavailable in the purge's transaction: all locked first in the order of their ids,
    as a close locks them."""
    holding = selectors.case_items_holding(org, communication_ids, states=STATES_NEEDING_TEXT)
    waiting = AnnotationItem.objects.for_org(org).filter(
        Q(communication_id__in=list(communication_ids)) | Q(pk__in=holding),
        state__in=list(STATES_NEEDING_TEXT),
    )
    locked = _lock_in_order(waiting)
    if not locked:
        return 0
    marked = _mark_unavailable(AnnotationItem.objects.filter(pk__in=locked))
    # A case found holding a purged text is unavailable: it can no longer be read whole.
    return marked + int(
        AnnotationItem.objects.filter(
            pk__in=locked, kind=ItemKind.CASE.value, state__in=list(STATES_NEEDING_TEXT)
        ).update(state=ItemState.UNAVAILABLE.value, updated_at=timezone.now())
    )


def on_text_purged(
    sender: object, *, org: Organization, communication_ids: Sequence[uuid.UUID], **_: object
) -> None:
    """`communications.services.text_purged`'s receiver, connected in `apps.py` by
    `connect_purge_receiver`, which runs it in a savepoint of its own: if it fails, the
    purge goes on without it, and a close or an annotation finds the text gone all the
    same."""
    mark_purged_unavailable(org, communication_ids)
