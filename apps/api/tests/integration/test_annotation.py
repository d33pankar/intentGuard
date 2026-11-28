"""Annotation through the services (ADR-0029): two annotators per item, a third refused,
blind reads, the example each settled item writes with its provenance, adjudication,
closing, items whose text was purged, the task's selection, and a failure that leaves
nothing behind."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import TYPE_CHECKING
from unittest import mock

import pytest
from django.utils import timezone

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest, purge_expired
from intentguard.core.errors import InvalidInputError, NotFoundError
from intentguard.datasets import selectors
from intentguard.datasets.models import (
    Adjudication,
    Annotation,
    AnnotationItem,
    AnnotationTask,
    LabeledExample,
)
from intentguard.datasets.services import (
    AlreadyAnnotatedError,
    ItemCompleteError,
    ItemUnavailableError,
    NotDisputedError,
    TaskClosedError,
    TaskEmptyError,
    TaskHasDisputesError,
    TaskSelection,
    close_task,
    create_task,
    record_adjudication,
    record_annotation,
)
from intentguard.datasets.services import annotation as annotation_services
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership, Organization
from support.annotation import CALLS, calls, items_of, label_all, researcher, reviewer, task_over

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db

INT, U, D = "INTERESTED", "UNCERTAIN", "DISENGAGED"


@pytest.fixture
def two(owner: Membership, product: Product) -> tuple[Membership, Membership, AnnotationTask]:
    """The owner and a reviewer, and a task over three calls."""
    calls(owner, CALLS[:3])
    return owner, reviewer(owner.org), task_over(owner, 3)


def test_two_equal_labels_agree_and_write_one_example(
    two: tuple[Membership, Membership, AnnotationTask],
) -> None:
    owner, second, task = two
    item = items_of(task)[0]
    Organization.objects.filter(pk=owner.org_id).update(training_consent=True)

    first = record_annotation(
        actor=owner, task_id=task.pk, item_id=item.pk, label=INT, scenario="clear_interest"
    )
    item.refresh_from_db()
    assert (item.state, LabeledExample.objects.count()) == ("open", 0)
    record_annotation(
        actor=second,
        task_id=task.pk,
        item_id=item.pk,
        label=INT,
        scenario="clear_interest",
        style="terse",
        note="sounded keen",
    )

    item.refresh_from_db()
    assert item.state == "agreed"
    example = LabeledExample.objects.get()
    assert (example.source, example.agreement, example.annotation_item_id, example.scope) == (
        "annotation",
        "unanimous",
        item.pk,
        "communication",
    )
    assert (example.label, example.scenario, example.style) == (INT, "clear_interest", "")
    # Who wrote it, and the organization's provenance at that moment.
    assert (example.annotator_id, example.annotator_role) == (second.user_id, "reviewer")
    assert (example.origin, example.consent) == ("real", "granted")
    assert item.communication is not None  # a communication's item (4.9: or a case's)
    assert example.text_sha256 == item.communication.text_sha256
    assert (example.model_label, example.model_score) == ("", None)  # not scored yet
    assert first.annotator_display == owner.user.email


def test_the_example_records_what_the_model_said_without_showing_it(
    two: tuple[Membership, Membership, AnnotationTask],
) -> None:
    owner, second, task = two
    item = items_of(task)[0]
    assert item.communication_id is not None
    assessment = process_communication(item.communication_id).assessment
    assert assessment is not None

    for annotator in (owner, second):
        record_annotation(actor=annotator, task_id=task.pk, item_id=item.pk, label=D)

    example = LabeledExample.objects.get()
    assert (example.model_label, example.model_score) == (assessment.label, assessment.score)
    assert example.model_version_id == assessment.model_version_id


def test_a_third_annotation_and_a_second_from_one_person_are_refused(
    two: tuple[Membership, Membership, AnnotationTask],
) -> None:
    owner, second, task = two
    item = items_of(task)[0]
    record_annotation(actor=owner, task_id=task.pk, item_id=item.pk, label=INT)

    with pytest.raises(AlreadyAnnotatedError):
        record_annotation(actor=owner, task_id=task.pk, item_id=item.pk, label=D)
    record_annotation(actor=second, task_id=task.pk, item_id=item.pk, label=D)
    with pytest.raises(ItemCompleteError) as refused:
        record_annotation(actor=researcher(owner.org), task_id=task.pk, item_id=item.pk, label=U)

    assert refused.value.code == "item_complete" and refused.value.status == 409
    assert Annotation.objects.filter(item=item).count() == 2


def test_two_different_labels_wait_for_an_adjudication(
    two: tuple[Membership, Membership, AnnotationTask],
) -> None:
    owner, second, task = two
    item = items_of(task)[0]
    record_annotation(
        actor=owner, task_id=task.pk, item_id=item.pk, label=INT, scenario="not_now", style="terse"
    )
    with pytest.raises(NotDisputedError):  # one annotation: not disputed yet
        record_adjudication(actor=owner, task_id=task.pk, item_id=item.pk, label=INT)
    record_annotation(
        actor=second, task_id=task.pk, item_id=item.pk, label=U, scenario="not_now", style="plain"
    )
    item.refresh_from_db()
    assert item.state == "disputed" and not LabeledExample.objects.exists()
    with pytest.raises(TaskHasDisputesError):
        close_task(actor=owner, task_id=task.pk)

    adjudication = record_adjudication(
        actor=owner, task_id=task.pk, item_id=item.pk, label=U, note="deferral, not a yes"
    )

    item.refresh_from_db()
    assert item.state == "adjudicated"
    assert (adjudication.adjudicator_id, adjudication.adjudicator_role) == (owner.user_id, "owner")
    example = LabeledExample.objects.get()
    # The adjudicator's label; the scenario both gave; the style they disagreed on, blank.
    assert (example.label, example.scenario, example.style, example.agreement) == (
        U,
        "not_now",
        "",
        "adjudicated",
    )
    assert example.annotator_id == owner.user_id
    with pytest.raises(NotDisputedError):
        record_adjudication(actor=owner, task_id=task.pk, item_id=item.pk, label=INT)
    assert Adjudication.objects.count() == 1


def test_a_task_closes_and_then_takes_nothing(
    two: tuple[Membership, Membership, AnnotationTask],
) -> None:
    owner, second, task = two
    label_all(task, owner, [INT, D, U])
    label_all(task, second, [INT, D, U])

    closed = close_task(actor=owner, task_id=task.pk)

    assert (closed.status, closed.closed_at is not None) == ("closed", True)
    assert closed.progress == {
        "total": 3,
        "open": 0,
        "agreed": 3,
        "disputed": 0,
        "adjudicated": 0,
        "unavailable": 0,
    }
    assert closed.raw_agreement == {"value": 1.0, "n": 3}
    with pytest.raises(TaskClosedError):
        close_task(actor=owner, task_id=task.pk)
    with pytest.raises(TaskClosedError):
        record_annotation(
            actor=researcher(owner.org), task_id=task.pk, item_id=items_of(task)[0].pk, label=INT
        )
    assert [e.action for e in AuditEvent.objects.filter(subject_id=task.pk)] == [
        "annotation_task.created",
        "annotation_task.closed",
    ]


def test_blind_reads(two: tuple[Membership, Membership, AnnotationTask]) -> None:
    owner, second, task = two
    item = items_of(task)[0]
    record_annotation(actor=owner, task_id=task.pk, item_id=item.pk, label=INT)

    # Before two: the annotator sees their own, the other nothing, the list nothing.
    mine = selectors.item_detail(item, viewer=owner, sees_complete=True)
    theirs = selectors.item_detail(item, viewer=second, sees_complete=False)
    assert mine.mine is not None and mine.annotations == () and mine.annotation_count == 1
    assert theirs.mine is None and theirs.annotations == ()
    assert selectors.item_rows([item])[0].annotations == ()
    assert selectors.next_item(task, viewer=owner) != item
    assert selectors.next_item(task, viewer=second) == item

    record_annotation(actor=second, task_id=task.pk, item_id=item.pk, label=D)

    # From two: a researcher sees both; an annotator without research.manage, their own.
    assert len(selectors.item_detail(item, viewer=owner, sees_complete=True).annotations) == 2
    blind = selectors.item_detail(item, viewer=second, sees_complete=False)
    assert blind.annotations == () and blind.mine is not None and blind.mine.label == D
    assert len(selectors.item_rows([item])[0].annotations) == 2
    assert selectors.next_item(task, viewer=researcher(owner.org)) != item


def test_a_failure_rolls_back_whole(two: tuple[Membership, Membership, AnnotationTask]) -> None:
    owner, second, task = two
    item = items_of(task)[0]
    record_annotation(actor=owner, task_id=task.pk, item_id=item.pk, label=INT)
    events = AuditEvent.objects.count()

    with (
        mock.patch.object(annotation_services, "record", side_effect=RuntimeError("audit down")),
        pytest.raises(RuntimeError, match="audit down"),
    ):
        record_annotation(actor=second, task_id=task.pk, item_id=item.pk, label=INT)

    item.refresh_from_db()
    assert item.state == "open"
    assert Annotation.objects.filter(item=item).count() == 1
    assert not LabeledExample.objects.exists() and AuditEvent.objects.count() == events


def test_an_item_whose_text_was_purged_is_unavailable(
    two: tuple[Membership, Membership, AnnotationTask],
) -> None:
    owner, second, task = two
    first, second_item, third = items_of(task)
    record_annotation(actor=owner, task_id=task.pk, item_id=first.pk, label=INT)
    for annotator in (owner, second):
        record_annotation(actor=annotator, task_id=task.pk, item_id=third.pk, label=D)
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    Communication.objects.filter(pk__in=[first.communication_id, third.communication_id]).update(
        created_at=timezone.now() - timedelta(days=31)
    )

    purge_expired()

    states = {item.pk: item.state for item in items_of(task)}
    # The open item can no longer be read; the agreed one keeps its state and example.
    assert states == {first.pk: "unavailable", second_item.pk: "open", third.pk: "agreed"}
    with pytest.raises(ItemUnavailableError):
        record_annotation(actor=second, task_id=task.pk, item_id=first.pk, label=INT)
    assert selectors.next_item(task, viewer=second) == second_item
    reread = selectors.item_or_404(task, first.pk)
    detail = selectors.item_detail(reread, viewer=owner, sees_complete=True)
    assert detail.communication is not None and detail.communication.text is None
    assert detail.state == "unavailable"
    assert close_task(actor=owner, task_id=task.pk).progress["unavailable"] == 1


def test_a_purge_that_lands_after_the_draw_makes_the_item_unavailable_at_close(
    two: tuple[Membership, Membership, AnnotationTask],
) -> None:
    """Text emptied by any path other than the purge's signal is caught at close."""
    owner, _, task = two
    item = items_of(task)[1]
    Communication.objects.filter(pk__in=[item.communication_id]).update(text=None)

    with pytest.raises(ItemUnavailableError):
        record_annotation(actor=owner, task_id=task.pk, item_id=item.pk, label=INT)
    close_task(actor=owner, task_id=task.pk)

    item.refresh_from_db()
    assert item.state == "unavailable"


def test_the_selection_is_seeded_filtered_and_capped(owner: Membership, product: Product) -> None:
    made = calls(owner)
    other_campaign = create_campaign(actor=owner, product=product, name="Spring")
    chat = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Only on chat, please, never phone me.",
            product_code=product.code,
            campaign_id=other_campaign.pk,
            channel="chat",
            phone="+91 9876549999",
        ),
    ).communication

    first = task_over(owner, 4, seed=3, name="first")
    again = create_task(
        actor=owner,
        name="again",
        instructions="",
        label_rule="wts-label-rule-1",
        selection=TaskSelection(sample_size=4, seed=3),
    )
    order = [item.communication_id for item in items_of(first)]
    assert [item.communication_id for item in items_of(again)] == order  # same seed, same draw
    assert first.selection["matched"] == len(made) + 1 and first.selection["chosen"] == 4
    assert [item.position for item in items_of(first)] == [1, 2, 3, 4]

    rest = task_over(owner, 50, seed=3, name="rest", not_in_other_task=True)
    assert len(items_of(rest)) == len(made) + 1 - 4
    assert not {i.communication_id for i in items_of(rest)} & set(order)
    only_chat = create_task(
        actor=owner,
        name="chat",
        instructions="",
        label_rule="wts-label-rule-1",
        selection=TaskSelection(sample_size=10, campaign_id=other_campaign.pk, channel="chat"),
    )
    assert [i.communication_id for i in items_of(only_chat)] == [chat.pk]
    with pytest.raises(TaskEmptyError):
        task_over(owner, 5, name="none left", not_in_other_task=True)
    with pytest.raises(InvalidInputError) as refused:
        create_task(
            actor=owner,
            name="",
            instructions="",
            label_rule="wts-label-rule-1",
            selection=TaskSelection(sample_size=5001, channel="fax"),
        )
    assert {f.field for f in refused.value.fields} == {
        "name",
        "selection.sample_size",
        "selection.channel",
    }


def test_notes_are_masked_while_the_organization_masks(
    two: tuple[Membership, Membership, AnnotationTask],
) -> None:
    owner, _, task = two
    Organization.objects.filter(pk=owner.org_id).update(mask_pii=True)
    owner.org.refresh_from_db()
    item = items_of(task)[0]

    annotation = record_annotation(
        actor=owner,
        task_id=task.pk,
        item_id=item.pk,
        label=INT,
        note="  rang back from 98765 43210, wrote to asha@example.com  ",
    )

    assert annotation.note == "rang back from [phone], wrote to [email]"


def test_another_organizations_task_is_not_found(
    two: tuple[Membership, Membership, AnnotationTask],
) -> None:
    from intentguard.accounts.models import User
    from intentguard.orgs.services import create_organization

    owner, _, task = two
    stranger = User.objects.create_user(email="stranger@example.com", password="x" * 12)
    elsewhere = create_organization(name="Elsewhere", slug="elsewhere", owner=stranger)
    outsider = Membership.objects.select_related("org", "user").get(org=elsewhere)
    item = items_of(task)[0]

    for write in (
        lambda: record_annotation(actor=outsider, task_id=task.pk, item_id=item.pk, label=INT),
        lambda: record_adjudication(actor=outsider, task_id=task.pk, item_id=item.pk, label=INT),
        lambda: close_task(actor=outsider, task_id=task.pk),
    ):
        with pytest.raises(NotFoundError):
            write()
    assert not Annotation.objects.exists()
    other_task = task_over(owner, 1, name="other")
    with pytest.raises(NotFoundError):  # an item of another task
        record_annotation(
            actor=owner, task_id=other_task.pk, item_id=items_of(task)[1].pk, label=INT
        )
    assert AnnotationItem.objects.filter(task=task, state="open").count() == 3


def _annotate_as(
    membership_id: uuid.UUID, task: AnnotationTask, item_id: uuid.UUID, label: str
) -> Annotation:
    """An annotation by the member, read afresh on the racing thread's connection."""
    actor = Membership.objects.select_related("org", "user").get(pk=membership_id)
    return record_annotation(actor=actor, task_id=task.pk, item_id=item_id, label=label)


@pytest.mark.django_db(transaction=True)
def test_two_submissions_at_once_are_counted_under_the_items_lock(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An item holds one annotation; two more people submit at once. The first holds
    the item's lock while it counts; the second waits, counts two, and is refused."""
    calls(owner, CALLS[:1])
    task = task_over(owner, 1)
    item = items_of(task)[0]
    record_annotation(actor=owner, task_id=task.pk, item_id=item.pk, label=INT)
    second, third = reviewer(owner.org), researcher(owner.org)
    readings = annotation_services._readings

    def held(locked: AnnotationItem) -> object:
        race.hold()
        return readings(locked)

    monkeypatch.setattr(annotation_services, "_readings", held)

    outcomes = race.run(
        lambda: _annotate_as(second.pk, task, item.pk, INT),
        lambda: _annotate_as(third.pk, task, item.pk, D),
        in_turn=True,
    )

    assert race.lock_waits == 1  # the second waited for the first's locks
    assert sorted(type(outcome).__name__ for outcome in outcomes) == [
        "Annotation",
        "ItemCompleteError",
    ]
    item.refresh_from_db()
    assert item.state == "agreed"
    assert Annotation.objects.filter(item=item).count() == 2
    assert LabeledExample.objects.filter(annotation_item=item).count() == 1


@pytest.mark.django_db(transaction=True)
def test_two_first_annotations_at_once_both_count(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls(owner, CALLS[:1])
    task = task_over(owner, 1)
    item = items_of(task)[0]
    second = reviewer(owner.org)
    readings = annotation_services._readings

    def held(locked: AnnotationItem) -> object:
        race.hold()
        return readings(locked)

    monkeypatch.setattr(annotation_services, "_readings", held)

    outcomes = race.run(
        lambda: _annotate_as(owner.pk, task, item.pk, D),
        lambda: _annotate_as(second.pk, task, item.pk, D),
        in_turn=True,
    )

    assert [type(outcome).__name__ for outcome in outcomes] == ["Annotation", "Annotation"]
    item.refresh_from_db()
    assert item.state == "agreed"
    assert LabeledExample.objects.filter(annotation_item=item, label=D).count() == 1


def test_a_task_read_without_its_counts_counts_its_items(
    two: tuple[Membership, Membership, AnnotationTask],
) -> None:
    owner, second, task = two
    item = items_of(task)[0]
    for annotator in (owner, second):
        record_annotation(actor=annotator, task_id=task.pk, item_id=item.pk, label=D)

    plain = AnnotationTask.objects.get(pk=task.pk)  # no `with_progress` annotations

    assert plain.progress == selectors.task_or_404(owner.org, task.pk).progress
    assert plain.progress["agreed"] == 1 and plain.progress["total"] == 3
    assert plain.raw_agreement == {"value": 1.0, "n": 1}


def test_a_purge_moves_no_agreement_figure(owner: Membership, product: Product) -> None:
    """Three items agree and one is disputed; purging the disputed one's text makes it
    unavailable, and every figure, in the list and in the detail, stays as it was."""
    calls(owner, CALLS[:4])
    second = reviewer(owner.org)
    task = task_over(owner, 4)
    items = items_of(task)
    for item, (first, other) in zip(items, [(INT, INT), (D, D), (U, U), (INT, D)], strict=True):
        record_annotation(actor=owner, task_id=task.pk, item_id=item.pk, label=first)
        record_annotation(actor=second, task_id=task.pk, item_id=item.pk, label=other)

    def figures() -> tuple[object, ...]:
        view = selectors.task_agreement(selectors.task_or_404(owner.org, task.pk))
        listed = next(t for t in selectors.tasks_of(owner.org) if t.pk == task.pk)
        return (view.raw, view.alpha, [k.value for k in view.kappa], listed.raw_agreement)

    before = figures()
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    Communication.objects.filter(pk__in=[items[3].communication_id]).update(
        created_at=timezone.now() - timedelta(days=31)
    )
    purge_expired()

    assert selectors.item_or_404(task, items[3].pk).state == "unavailable"
    assert figures() == before
    assert before[3] == {"value": 0.75, "n": 4}
    assert close_task(actor=owner, task_id=task.pk).raw_agreement == {"value": 0.75, "n": 4}


def test_each_listed_task_counts_its_own_unavailable_items(
    owner: Membership, product: Product
) -> None:
    """Two tasks over the same two calls, the second call read alike in one task and
    apart in the other. Once its text is purged, the disputed item is unavailable and
    the agreed one complete, and each task in the list counts its own items alone."""
    made = calls(owner, CALLS[:2])
    second = reviewer(owner.org)
    readings = {
        "alike": {made[0].pk: (INT, INT), made[1].pk: (D, D)},
        "apart": {made[0].pk: (INT, INT), made[1].pk: (D, U)},
    }
    tasks = {name: task_over(owner, 2, name=name) for name in readings}
    for name, task in tasks.items():
        for item in items_of(task):
            assert item.communication_id is not None
            first, other = readings[name][item.communication_id]
            record_annotation(actor=owner, task_id=task.pk, item_id=item.pk, label=first)
            record_annotation(actor=second, task_id=task.pk, item_id=item.pk, label=other)
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    Communication.objects.filter(pk=made[1].pk).update(
        created_at=timezone.now() - timedelta(days=31)
    )

    purge_expired()

    listed = {task.name: task for task in selectors.tasks_of(owner.org)}
    assert listed["alike"].raw_agreement == {"value": 1.0, "n": 2}
    assert listed["apart"].raw_agreement == {"value": 0.5, "n": 2}
    assert {name: listed[name].progress["unavailable"] for name in tasks} == {
        "alike": 0,
        "apart": 1,
    }


@pytest.fixture
def raced(
    owner: Membership, product: Product
) -> tuple[Membership, AnnotationTask, list[AnnotationItem]]:
    """Four calls in a task, past a 30-day window if a test moves them back."""
    calls(owner, CALLS[:4])
    task = task_over(owner, 4)
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    return reviewer(owner.org), task, items_of(task)


def _expire_all(owner: Membership) -> None:
    Communication.objects.filter(org=owner.org).update(
        created_at=timezone.now() - timedelta(days=31)
    )


def _close_as(membership_id: uuid.UUID, task: AnnotationTask) -> AnnotationTask:
    actor = Membership.objects.select_related("org", "user").get(pk=membership_id)
    return close_task(actor=actor, task_id=task.pk)


@pytest.mark.django_db(transaction=True)
def test_an_annotation_waiting_for_a_close_reads_the_task_closed(
    owner: Membership,
    raced: tuple[Membership, AnnotationTask, list[AnnotationItem]],
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The close holds the task and every item; the annotation waits for its item, then
    reads the task's status afresh."""
    _, task, items = raced
    mark = annotation_services._mark_unavailable

    def held(queryset: object) -> int:
        race.hold()
        return mark(queryset)  # type: ignore[arg-type]

    monkeypatch.setattr(annotation_services, "_mark_unavailable", held)

    outcomes = race.run(
        lambda: _close_as(owner.pk, task),
        lambda: _annotate_as(owner.pk, task, items[0].pk, INT),
        in_turn=True,
    )

    assert race.lock_waits == 1
    closed, refused = outcomes
    assert isinstance(closed, AnnotationTask) and closed.status == "closed"
    assert isinstance(refused, TaskClosedError)
    assert not Annotation.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_a_close_waits_for_an_adjudication_in_flight_and_then_closes(
    owner: Membership,
    raced: tuple[Membership, AnnotationTask, list[AnnotationItem]],
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second, task, items = raced
    for item, (first, other) in zip(items, [(INT, D), (INT, INT), (D, D), (U, U)], strict=True):
        record_annotation(actor=owner, task_id=task.pk, item_id=item.pk, label=first)
        record_annotation(actor=second, task_id=task.pk, item_id=item.pk, label=other)
    readings = annotation_services._readings

    def held(locked: AnnotationItem) -> object:
        race.hold()
        return readings(locked)

    monkeypatch.setattr(annotation_services, "_readings", held)

    def adjudicate() -> Adjudication:
        actor = Membership.objects.select_related("org", "user").get(pk=owner.pk)
        return record_adjudication(actor=actor, task_id=task.pk, item_id=items[0].pk, label=U)

    adjudicated, closed = race.run(adjudicate, lambda: _close_as(owner.pk, task), in_turn=True)

    assert race.lock_waits == 1  # the close waited for the adjudication's item lock
    assert isinstance(adjudicated, Adjudication)
    assert isinstance(closed, AnnotationTask) and closed.status == "closed"
    assert closed.progress["adjudicated"] == 1 and closed.progress["disputed"] == 0


@pytest.mark.django_db(transaction=True)
def test_the_purge_skips_a_communication_an_annotation_holds(
    owner: Membership,
    raced: tuple[Membership, AnnotationTask, list[AnnotationItem]],
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, task, items = raced
    _expire_all(owner)
    readings = annotation_services._readings

    def held(locked: AnnotationItem) -> object:
        race.hold()
        return readings(locked)

    monkeypatch.setattr(annotation_services, "_readings", held)

    annotated, report = race.run(
        lambda: _annotate_as(owner.pk, task, items[0].pk, INT), purge_expired, in_turn=True
    )

    assert isinstance(annotated, Annotation)
    assert report.communications == 3  # type: ignore[attr-defined]
    assert Communication.objects.get(pk__in=[items[0].communication_id]).text is not None
    assert purge_expired().communications == 1  # its turn comes on the next run
    states = {item.pk: item.state for item in items_of(task)}
    assert states[items[0].pk] == "unavailable"


@pytest.mark.django_db(transaction=True)
def test_an_annotation_waits_for_a_purge_in_flight_and_finds_the_item_unavailable(
    owner: Membership,
    raced: tuple[Membership, AnnotationTask, list[AnnotationItem]],
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, task, items = raced
    _expire_all(owner)
    mark = annotation_services.mark_purged_unavailable

    def held(org: Organization, ids: list[uuid.UUID]) -> int:
        race.hold()
        return mark(org, ids)

    monkeypatch.setattr(annotation_services, "mark_purged_unavailable", held)

    report, refused = race.run(
        purge_expired, lambda: _annotate_as(owner.pk, task, items[0].pk, INT), in_turn=True
    )

    assert race.lock_waits == 1  # the annotation waited for the purge's communication lock
    assert report.communications == 4  # type: ignore[attr-defined]
    assert isinstance(refused, ItemUnavailableError)
    assert {item.state for item in items_of(task)} == {"unavailable"}
