"""Case annotation through the services (slice 4.9, ADR-0029's addendum): a case item
names a customer, a campaign and a window; its view is the window's texts of the merge
group in time order; two annotators agree or an adjudicator settles, and the case-scoped
example that writes carries 4.7's case key, which text-level readers skip; and the
refusals, the purge and the close."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign
from intentguard.communications.models import Communication
from intentguard.communications.services import purge_expired
from intentguard.core.errors import InvalidInputError, NotFoundError
from intentguard.customers.models import Customer
from intentguard.datasets import selectors
from intentguard.datasets.models import AnnotationItem, LabeledExample
from intentguard.datasets.selectors import cases as case_selectors
from intentguard.datasets.services import (
    CaseEmptyError,
    CaseInTaskError,
    CaseNotWindowedError,
    CaseRequest,
    CaseTooLargeError,
    ItemUnavailableError,
    TaskClosedError,
    TaskFullError,
    TaskKindMismatchError,
    TaskSelection,
    add_case,
    close_task,
    create_task,
    record_adjudication,
    record_annotation,
)
from intentguard.datasets.services import annotation as annotation_services
from intentguard.datasets.services import cases as case_services
from intentguard.domain.cases import CASE_MAX_TEXTS, CASE_TASK_MAX_ITEMS
from intentguard.orgs.models import Membership, Organization
from support.annotation import reviewer, task_over
from support.cases import (
    OCTOBER,
    add,
    adder,
    annotate,
    at,
    case_task,
    label,
    month,
    monthly,
    read,
    write,
)

pytestmark = pytest.mark.django_db

INT, U, D = "INTERESTED", "UNCERTAIN", "DISENGAGED"


def test_a_case_item_names_its_window_and_reads_its_texts_in_time_order(
    owner: Membership, product: Product
) -> None:
    campaign = monthly(owner, product)
    # The form is answered first and the call comes last: time order, not channel order.
    october = month(owner, campaign, 0, days=(20, 9, 2))
    write(
        owner,
        campaign,
        channel="call",
        text="Customer: November is another month.",
        when=at(2, month=11),
        phone="+91 98765 50000",
    )
    task = case_task(owner)

    item = add(owner, task, october)

    assert (item.kind, item.communication_id) == ("case", None)
    assert (item.customer_id, item.campaign_id, item.window_id) == (
        october.customer_id,
        campaign.pk,
        OCTOBER,
    )
    assert (item.window_start, item.window_end) == (
        datetime(2026, 10, 1, tzinfo=UTC),
        datetime(2026, 11, 1, tzinfo=UTC),
    )
    detail = selectors.item_detail(item, viewer=owner, sees_complete=True)
    assert detail.communication is None and detail.case is not None
    assert [c.channel for c in detail.case.texts] == ["form", "email", "call"]
    assert [c.pk for c in detail.case.texts] == [c.pk for c in reversed(october.communications)]
    event = AuditEvent.objects.get(action="annotation_item.created")
    assert event.subject_id == item.pk
    # The task, the item, the window and the count: never the customer or the campaign.
    assert event.context == {
        "task_id": str(task.pk),
        "item_id": str(item.pk),
        "window_id": OCTOBER,
        "texts": 3,
    }
    assert selectors.task_or_404(owner.org, task.pk).progress["open"] == 1


def test_two_annotators_agree_and_write_a_case_scoped_example(
    owner: Membership, product: Product
) -> None:
    october = month(owner, monthly(owner, product), 1)
    task = case_task(owner)
    item = add(owner, task, october)
    second = reviewer(owner.org)

    label(task, item, [owner, second], [D, D])

    item.refresh_from_db()
    assert item.state == "agreed"
    example = LabeledExample.objects.get(annotation_item=item)
    newest = october.communications[-1]
    assert (example.scope, example.label, example.agreement, example.source) == (
        "case",
        D,
        "unanimous",
        "annotation",
    )
    assert example.case_key == f"{october.customer_id}/{october.campaign.pk}/{OCTOBER}"
    assert (example.communication_id, example.text_sha256) == (newest.pk, newest.text_sha256)
    # Text-level readers take communication-scoped examples only.
    assert not selectors.review_examples(owner.org, start=None, end=None).exists()
    assert not selectors.annotation_examples(owner.org, [task.pk]).exists()
    assert list(selectors.annotation_examples(owner.org, [task.pk], scope="case")) == [example]
    recorded = AuditEvent.objects.filter(action="annotation.recorded").order_by("created_at")
    assert [e.context["kind"] for e in recorded] == ["case", "case"]
    assert {e.context["communication_id"] for e in recorded} == {None}
    assert "label" not in recorded[0].context


def test_a_disputed_case_is_adjudicated_and_counts_in_the_agreement(
    owner: Membership, product: Product
) -> None:
    campaign = monthly(owner, product)
    months = [month(owner, campaign, n) for n in range(3)]
    task = case_task(owner)
    items = [add(owner, task, m) for m in months]
    second = reviewer(owner.org)
    for item, labels in zip(items, [(INT, INT), (D, D), (INT, U)], strict=True):
        label(task, item, [owner, second], labels)

    record_adjudication(
        actor=owner,
        task_id=task.pk,
        item_id=items[2].pk,
        label=U,
        scenario="all_vague",
        texts_digest=read(items[2]),
    )

    example = LabeledExample.objects.get(annotation_item=items[2])
    assert (example.scope, example.label, example.agreement, example.scenario) == (
        "case",
        U,
        "adjudicated",
        "all_vague",
    )
    view = selectors.task_agreement(selectors.task_or_404(owner.org, task.pk))
    assert (view.items, view.raw.value, view.raw.n) == (3, 2 / 3, 3)
    closed = close_task(actor=owner, task_id=task.pk)
    assert closed.progress == {
        "total": 3,
        "open": 0,
        "agreed": 2,
        "disputed": 0,
        "adjudicated": 1,
        "unavailable": 0,
    }


def test_a_case_takes_the_multichannel_scenarios_and_a_communication_the_benchmarks(
    owner: Membership, product: Product
) -> None:
    october = month(owner, monthly(owner, product), 2)
    task = case_task(owner)
    item = add(owner, task, october)

    with pytest.raises(InvalidInputError) as refused:
        annotate(owner, task, item, U, scenario="not_now")
    assert [f.field for f in refused.value.fields] == ["scenario"]
    annotate(owner, task, item, U, scenario="all_vague")
    calls_task = task_over(owner, 1)
    call_item = AnnotationItem.objects.get(task=calls_task)
    with pytest.raises(InvalidInputError):
        record_annotation(
            actor=owner,
            task_id=calls_task.pk,
            item_id=call_item.pk,
            label=U,
            scenario="all_vague",
        )


def test_a_case_that_cannot_be_added_is_refused(owner: Membership, product: Product) -> None:
    campaign = monthly(owner, product)
    october = month(owner, campaign, 3)
    task = case_task(owner)
    add(owner, task, october)

    def request(**changes: object) -> CaseRequest:
        fields: dict[str, object] = {
            "customer_id": october.customer_id,
            "campaign_id": campaign.pk,
            "window_id": OCTOBER,
        }
        return CaseRequest(**{**fields, **changes})  # type: ignore[arg-type]

    per_communication = create_campaign(actor=owner, product=product, name="Calls")
    refusals: list[tuple[CaseRequest, type[Exception]]] = [
        (request(), CaseInTaskError),
        (request(campaign_id=per_communication.pk), CaseNotWindowedError),
        (request(window_id="October"), CaseNotWindowedError),
        # Nothing happened in November (the texts were only received in it, and are no
        # opt-outs: a case holds what the engine holds).
        (request(window_id="2026-11"), CaseEmptyError),
        (request(window_end=datetime(2026, 10, 20, tzinfo=UTC)), CaseNotWindowedError),
        (request(window_id="rolling_30d"), CaseNotWindowedError),
    ]
    for case, error in refusals:
        with pytest.raises(error):
            add_case(actor=owner, task_id=task.pk, case=case)
    calls_task = task_over(owner, 1)
    with pytest.raises(TaskKindMismatchError):
        add_case(actor=owner, task_id=calls_task.pk, case=request(window_id="2026-10"))
    with pytest.raises(InvalidInputError):  # a case task draws nothing
        create_task(
            actor=owner,
            name="x",
            instructions="",
            label_rule="wts-case-rule-1",
            selection=TaskSelection(sample_size=1),
            kind="case",
        )
    other_task = case_task(owner, "Second")
    close_task(actor=owner, task_id=other_task.pk)
    with pytest.raises(TaskClosedError):
        add_case(actor=owner, task_id=other_task.pk, case=request())
    assert AnnotationItem.objects.filter(kind="case").count() == 1


def test_a_case_over_its_cap_is_refused_and_a_task_at_its_cap_is_full(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = monthly(owner, product)
    months = [month(owner, campaign, n) for n in range(4, 6)]
    task = case_task(owner)
    monkeypatch.setattr(case_selectors, "CASE_MAX_TEXTS", 2)

    with pytest.raises(CaseTooLargeError):
        add(owner, task, months[0])
    monkeypatch.setattr(case_selectors, "CASE_MAX_TEXTS", CASE_MAX_TEXTS)
    monkeypatch.setattr(case_services, "CASE_TASK_MAX_ITEMS", 1)
    add(owner, task, months[0])
    with pytest.raises(TaskFullError):
        add(owner, task, months[1])
    assert (CASE_MAX_TEXTS, CASE_TASK_MAX_ITEMS) == (50, 2_000)
    assert AnnotationItem.objects.filter(task=task).count() == 1


def _outsider() -> Membership:
    from intentguard.accounts.models import User
    from intentguard.catalog.services import create_product
    from intentguard.orgs.services import create_organization

    stranger = User.objects.create_user(email="stranger@example.com", password="x" * 12)
    elsewhere = create_organization(name="Elsewhere", slug="elsewhere", owner=stranger)
    outsider = Membership.objects.select_related("org", "user").get(org=elsewhere)
    create_product(actor=outsider, code="gold-card", name="Gold Card")
    return outsider


def test_another_organizations_customer_or_campaign_is_not_found(
    owner: Membership, product: Product
) -> None:
    other_owner = _outsider()
    mine = month(owner, monthly(owner, product), 0)
    theirs = month(other_owner, monthly(other_owner, Product.objects.get(org=other_owner.org)), 1)
    task = case_task(owner)

    for case in (
        CaseRequest(theirs.customer_id, mine.campaign.pk, OCTOBER),
        CaseRequest(mine.customer_id, theirs.campaign.pk, OCTOBER),
    ):
        with pytest.raises(NotFoundError):
            add_case(actor=owner, task_id=task.pk, case=case)
    with pytest.raises(NotFoundError):
        add(other_owner, task, theirs)
    assert not AnnotationItem.objects.filter(kind="case").exists()


def test_a_rolling_case_is_the_thirty_days_up_to_its_end(
    owner: Membership, product: Product
) -> None:
    campaign = create_campaign(
        actor=owner, product=product, name="Rolling", window_policy="rolling_30d"
    )
    phone = "+91 98765 59999"
    early = write(
        owner,
        campaign,
        channel="call",
        text="Customer: Early in September, no.",
        when=at(1, month=9),
        phone=phone,
    )
    inside = [
        write(
            owner,
            campaign,
            channel=channel,
            text=f"Customer: {word} in the window.",
            when=at(day),
            phone=phone,
        )
        for channel, word, day in (("call", "Calling", 5), ("email", "Writing", 20))
    ]
    task = case_task(owner)
    end = at(20)

    item = add_case(
        actor=adder(owner.org),
        task_id=task.pk,
        case=CaseRequest(early.customer_id, campaign.pk, "rolling_30d", end),
    )
    annotate(owner, task, item, INT)
    annotate(reviewer(owner.org), task, item, INT)

    assert (item.window_start, item.window_end) == (end - timedelta(days=30), end)
    texts = selectors.case_texts(item).communications
    assert [c.pk for c in texts] == [c.pk for c in inside]
    example = LabeledExample.objects.get(annotation_item=item)
    assert example.case_key == f"{early.customer_id}/{campaign.pk}/20261020T090000Z"


def test_a_case_reads_its_customers_merge_group_as_it_is_now(
    owner: Membership, product: Product
) -> None:
    campaign = monthly(owner, product)
    survivor = month(owner, campaign, 0, channels=("call",))
    merged = month(owner, campaign, 1, channels=("email",), days=(12,))
    task = case_task(owner)
    item = add(owner, task, survivor)
    Customer.objects.filter(pk=merged.customer_id).update(
        merged_into_id=survivor.customer_id, merged_at=timezone.now()
    )

    texts = selectors.case_texts(item).communications

    assert [c.pk for c in texts] == [
        survivor.communications[0].pk,
        merged.communications[0].pk,
    ]


def test_a_purge_of_one_text_makes_the_case_unavailable(
    owner: Membership, product: Product
) -> None:
    campaign = monthly(owner, product)
    months = [month(owner, campaign, n) for n in range(2)]
    task = case_task(owner)
    items = [add(owner, task, m) for m in months]
    annotate(owner, task, items[0], INT)
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    Communication.objects.filter(pk=months[0].communications[1].pk).update(
        created_at=timezone.now() - timedelta(days=31)
    )

    assert purge_expired().communications == 1

    states = {i.pk: i.state for i in AnnotationItem.objects.filter(task=task)}
    assert states == {items[0].pk: "unavailable", items[1].pk: "open"}
    with pytest.raises(ItemUnavailableError):
        annotate(reviewer(owner.org), task, items[0], D)
    detail = selectors.item_detail(items[0], viewer=owner, sees_complete=True)
    assert detail.case is not None
    assert [c.text is None for c in detail.case.texts] == [False, True, False]
    assert selectors.next_item(task, viewer=owner) == items[1]


def test_a_close_makes_a_case_the_purge_missed_unavailable(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    october = month(owner, monthly(owner, product), 5)
    task = case_task(owner)
    item = add(owner, task, october)
    monkeypatch.setattr(annotation_services, "mark_purged_unavailable", lambda org, ids: 0)
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    Communication.objects.filter(pk=october.communications[0].pk).update(
        created_at=timezone.now() - timedelta(days=31)
    )
    purge_expired()
    assert AnnotationItem.objects.get(pk=item.pk).state == "open"

    closed = close_task(actor=owner, task_id=task.pk)

    assert closed.progress["unavailable"] == 1


def test_the_kind_check_holds_a_case_to_its_columns(owner: Membership, product: Product) -> None:
    october = month(owner, monthly(owner, product), 0)
    task = case_task(owner)
    item = add(owner, task, october)

    for changes in (
        {"communication_id": october.communications[0].pk},
        {"window_id": "default"},
        {"campaign_id": None},
        {"kind": "communication"},
    ):
        with pytest.raises(IntegrityError) as refused, transaction.atomic():
            AnnotationItem.objects.filter(pk=item.pk).update(**changes)
        # The kind's shape, or (for a kind change) a case's adder and order key too.
        names = ("ck_annotationitem_kind_shape", "ck_annotationitem_case_order")
        assert any(name in str(refused.value) for name in names)


def test_a_case_item_leaves_in_no_other_task_selecting_the_unannotated_calls(
    owner: Membership, product: Product
) -> None:
    """A case item holds no communication (its `communication_id` is null), and SQL `NOT
    IN` over a list holding a null matches nothing: the organization's case items must
    leave "in no other task" choosing every communication no other task holds (the web
    journey's regression)."""
    october = month(owner, monthly(owner, product), 0)
    add(owner, case_task(owner), october)
    calls_task = task_over(owner, 1, name="Called once")
    held = AnnotationItem.objects.get(task=calls_task).communication_id

    task = task_over(owner, 3, name="In no other task", not_in_other_task=True)

    chosen = set(
        AnnotationItem.objects.filter(task=task).values_list("communication_id", flat=True)
    )
    assert chosen == {c.pk for c in october.communications} - {held}
    assert task.selection["matched"] == 2
