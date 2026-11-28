"""The lock order of case items (slice 4.9), proved on two connections each.

An annotation or an adjudication of a case locks the case's communications in id order,
then the item, and never the task. The purge locks communications with `SKIP LOCKED`
and then, through its receiver, the case items holding them in id order. A close locks
the task, then its items in id order. So:

- an annotation waits for a purge in flight on the case's communications, and then
  finds the case unavailable; the purge, meanwhile, locks the item, which the waiting
  annotation does not hold;
- a purge skips the communications an annotation holds, and takes them next time;
- an annotation waiting for a close's item lock reads the task closed;
- two annotators of one case meet on its first communication: the second counts the
  first's annotation.
"""

from __future__ import annotations

import dataclasses
import itertools
import uuid
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import purge_expired
from intentguard.datasets import selectors
from intentguard.datasets.models import Annotation, AnnotationItem, AnnotationTask, LabeledExample
from intentguard.datasets.selectors import CaseTexts
from intentguard.datasets.services import (
    ItemCompleteError,
    ItemUnavailableError,
    TaskClosedError,
    close_task,
    record_annotation,
)
from intentguard.datasets.services import annotation as annotation_services
from intentguard.orgs.models import Membership, Organization
from support.annotation import researcher, reviewer
from support.cases import Month, add, annotate, at, case_task, month, monthly, read, write

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db(transaction=True)

INT, D = "INTERESTED", "DISENGAGED"


def _annotate_as(
    membership_id: uuid.UUID, task: AnnotationTask, item: AnnotationItem, label: str, shown: str
) -> Annotation:
    """An annotation by the member of the case as `shown` (its digest when they read it),
    on the racing thread's connection."""
    actor = Membership.objects.select_related("org", "user").get(pk=membership_id)
    return record_annotation(
        actor=actor, task_id=task.pk, item_id=item.pk, label=label, texts_digest=shown
    )


def _close_as(membership_id: uuid.UUID, task: AnnotationTask) -> AnnotationTask:
    actor = Membership.objects.select_related("org", "user").get(pk=membership_id)
    return close_task(actor=actor, task_id=task.pk)


def _expire(*communications: Communication) -> None:
    Communication.objects.filter(pk__in=[c.pk for c in communications]).update(
        created_at=timezone.now() - timedelta(days=31)
    )


@pytest.fixture
def case(owner: Membership, product: Product) -> tuple[AnnotationTask, AnnotationItem, Month]:
    """A case task holding one customer's October of three texts, past a 30-day window
    if a test moves them back."""
    october = month(owner, monthly(owner, product), 0)
    task = case_task(owner)
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    return task, add(owner, task, october), october


def _hold_readings(race: Race, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hold an annotation under its locks: the case's communications and the item."""
    readings = annotation_services._readings

    def held(locked: AnnotationItem) -> object:
        race.hold()
        return readings(locked)

    monkeypatch.setattr(annotation_services, "_readings", held)


def test_an_annotation_waits_for_a_purge_of_its_case_and_finds_it_unavailable(
    owner: Membership,
    case: tuple[AnnotationTask, AnnotationItem, Month],
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The purge holds the case's communications and is held in its receiver, before it
    locks the item; the annotation waits for a communication, holding no item, so the
    receiver locks the item, the purge commits, and the annotation finds the case gone."""
    task, item, october = case
    _expire(october.communications[1])
    mark = annotation_services.mark_purged_unavailable

    def held(org: Organization, ids: list[uuid.UUID]) -> int:
        race.hold()
        return mark(org, ids)

    monkeypatch.setattr(annotation_services, "mark_purged_unavailable", held)

    shown = read(item)  # what the annotator was shown
    report, refused = race.run(
        purge_expired, lambda: _annotate_as(owner.pk, task, item, INT, shown), in_turn=True
    )

    assert race.lock_waits == 1  # the annotation waited for the purge's communication lock
    assert report.communications == 1  # type: ignore[attr-defined]
    assert isinstance(refused, ItemUnavailableError)
    assert AnnotationItem.objects.get(pk=item.pk).state == "unavailable"
    assert not Annotation.objects.exists()


def test_the_purge_skips_a_case_an_annotation_holds_and_takes_it_next(
    owner: Membership,
    product: Product,
    case: tuple[AnnotationTask, AnnotationItem, Month],
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task, item, october = case
    other = write(
        owner,
        october.campaign,
        channel="call",
        text="Customer: Another customer, another story.",
        when=at(5),
        phone="+91 98765 58888",
    )
    _expire(*october.communications, other)
    _hold_readings(race, monkeypatch)

    shown = read(item)  # what the annotator was shown
    annotated, report = race.run(
        lambda: _annotate_as(owner.pk, task, item, INT, shown), purge_expired, in_turn=True
    )

    assert isinstance(annotated, Annotation)
    assert report.communications == 1  # type: ignore[attr-defined]  # the other customer's
    assert (
        Communication.objects.filter(pk__in=[c.pk for c in october.communications])
        .filter(text__isnull=False)
        .count()
        == 3
    )
    assert purge_expired().communications == 3  # its turn comes on the next run
    assert AnnotationItem.objects.get(pk=item.pk).state == "unavailable"


def test_an_annotation_of_a_case_waiting_for_a_close_reads_the_task_closed(
    owner: Membership,
    case: tuple[AnnotationTask, AnnotationItem, Month],
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The close holds the task and every item; the annotation locks the case's
    communications, which the close never takes, waits for the item, then reads the
    task's status afresh."""
    task, item, _ = case
    mark = annotation_services._mark_unavailable

    def held(queryset: object) -> int:
        race.hold()
        return mark(queryset)  # type: ignore[arg-type]

    monkeypatch.setattr(annotation_services, "_mark_unavailable", held)

    shown = read(item)  # what the annotator was shown
    closed, refused = race.run(
        lambda: _close_as(owner.pk, task),
        lambda: _annotate_as(owner.pk, task, item, INT, shown),
        in_turn=True,
    )

    assert race.lock_waits == 1
    assert isinstance(closed, AnnotationTask) and closed.status == "closed"
    assert isinstance(refused, TaskClosedError)
    assert not Annotation.objects.exists()


def test_two_annotators_of_one_case_take_turns_and_both_count(
    owner: Membership,
    case: tuple[AnnotationTask, AnnotationItem, Month],
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task, item, _ = case
    second = reviewer(owner.org)
    _hold_readings(race, monkeypatch)

    shown = read(item)  # what the annotator was shown
    outcomes = race.run(
        lambda: _annotate_as(owner.pk, task, item, D, shown),
        lambda: _annotate_as(second.pk, task, item, D, shown),
        in_turn=True,
    )

    assert race.lock_waits == 1  # the second waited on the case's first communication
    assert [type(outcome).__name__ for outcome in outcomes] == ["Annotation", "Annotation"]
    assert AnnotationItem.objects.get(pk=item.pk).state == "agreed"
    assert LabeledExample.objects.filter(annotation_item=item, scope="case").count() == 1


def test_a_third_annotator_of_a_case_is_counted_out_under_the_locks(
    owner: Membership,
    case: tuple[AnnotationTask, AnnotationItem, Month],
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task, item, _ = case
    annotate(owner, task, item, INT)
    second, third = reviewer(owner.org), researcher(owner.org)
    _hold_readings(race, monkeypatch)

    shown = read(item)  # what the annotator was shown
    outcomes = race.run(
        lambda: _annotate_as(second.pk, task, item, INT, shown),
        lambda: _annotate_as(third.pk, task, item, D, shown),
        in_turn=True,
    )

    assert race.lock_waits == 1
    assert sorted(type(outcome).__name__ for outcome in outcomes) == [
        "Annotation",
        ItemCompleteError.__name__,
    ]
    assert Annotation.objects.filter(item=item).count() == 2


def test_a_text_that_joined_after_the_read_never_makes_the_annotation_wait(
    owner: Membership,
    case: tuple[AnnotationTask, AnnotationItem, Month],
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A communication that joins the case after the annotation read it (a merged
    customer's old call, here the case's newest text kept out of the first read) is not
    locked by the annotation. The purge locks it and then waits for the item, which the
    annotation holds; the annotation never waits for that communication, since its
    example names the newest communication it holds, so it commits and the purge goes
    on: no circle."""
    task, item, october = case
    *earlier, joined = october.communications
    annotate(owner, task, item, D)
    second = reviewer(owner.org)
    real = selectors.case_texts
    reads = itertools.count()

    def first_read_without_the_newest(*args: object, **kwargs: object) -> CaseTexts:
        texts = real(*args, **kwargs)  # type: ignore[arg-type]
        if next(reads):
            return texts
        kept = tuple(c for c in texts.communications if c.pk != joined.pk)
        return dataclasses.replace(texts, communications=kept)

    monkeypatch.setattr(selectors, "case_texts", first_read_without_the_newest)
    _expire(joined)
    _hold_readings(race, monkeypatch)

    shown = read(item)  # what the annotator was shown
    annotated, report = race.run(
        lambda: _annotate_as(second.pk, task, item, D, shown), purge_expired, in_turn=True
    )

    assert race.lock_waits == 1  # the purge waited for the item, held by the annotation
    assert isinstance(annotated, Annotation)
    assert report.communications == 1  # type: ignore[attr-defined]
    example = LabeledExample.objects.get(annotation_item=item)
    assert example.communication_id == earlier[-1].pk  # the newest one it held
    assert AnnotationItem.objects.get(pk=item.pk).state == "agreed"
