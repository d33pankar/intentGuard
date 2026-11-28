"""What a case's readings are bound to, and what a case holds (slice 4.9, fix round 1;
the review's probes as tests): each reading sends the `texts_digest` it was shown and is
refused once the case changed; `next` never serves a case nobody can read whole, and a
refused reading makes it unavailable; cases are served in the seed's order; a case holds
the texts received in its window too; and the purge's receiver finds a case through
merges, receipts and a rolling window's inclusive end."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign
from intentguard.communications.models import Communication
from intentguard.communications.services import purge_expired
from intentguard.customers.models import Customer
from intentguard.datasets import selectors
from intentguard.datasets.models import Adjudication, Annotation, AnnotationItem
from intentguard.datasets.selectors import cases as case_selectors
from intentguard.datasets.services import (
    AdderNotBlindError,
    CaseChangedError,
    CaseEmptyError,
    CaseRequest,
    CaseTooLargeError,
    ItemUnavailableError,
    VersionRequest,
    add_case,
    close_task,
    create_dataset,
    preview_version,
    record_adjudication,
    record_annotation,
)
from intentguard.datasets.services import cases as case_services
from intentguard.domain.cases import stored_window
from intentguard.domain.windows import monthly_window
from intentguard.orgs.models import Membership, Organization
from support.annotation import reviewer
from support.cases import add, adder, annotate, at, case_task, label, month, monthly, read, write

pytestmark = pytest.mark.django_db

INT, U, D = "INTERESTED", "UNCERTAIN", "DISENGAGED"


def _expire(*communications: Communication) -> None:
    Communication.objects.filter(pk__in=[c.pk for c in communications]).update(
        created_at=timezone.now() - timedelta(days=31)
    )


def _merge(merged: uuid.UUID, into: uuid.UUID) -> None:
    Customer.objects.filter(pk=merged).update(merged_into_id=into, merged_at=timezone.now())


def test_a_reading_of_texts_that_changed_since_is_refused(
    owner: Membership, product: Product
) -> None:
    """The probe: a text arrives while the first annotator reads (after their GET,
    before their POST). Their reading names the two texts they saw, the case holds three
    now: 409 `case_changed`, nothing written. Read again, it is recorded with what was
    read; an adjudication is bound the same way."""
    campaign = monthly(owner, product)
    october = month(owner, campaign, 0, channels=("call", "email"))
    task = case_task(owner)
    item = add(owner, task, october)
    second = reviewer(owner.org)
    shown = read(item)
    write(
        owner,
        campaign,
        channel="email",
        text="Please stop contacting me about this card, do not contact me again.",
        when=at(15),
        phone="+91 98765 50000",
    )

    with pytest.raises(CaseChangedError):
        record_annotation(
            actor=owner, task_id=task.pk, item_id=item.pk, label=U, texts_digest=shown
        )

    assert not Annotation.objects.exists()
    label(task, item, [owner, second], [U, D])
    assert {a.texts_digest for a in Annotation.objects.all()} == {read(item)} != {shown}
    with pytest.raises(CaseChangedError):
        record_adjudication(
            actor=owner, task_id=task.pk, item_id=item.pk, label=D, texts_digest=shown
        )
    record_adjudication(
        actor=owner, task_id=task.pk, item_id=item.pk, label=D, texts_digest=read(item)
    )
    assert Adjudication.objects.get().texts_digest == read(item)


def test_a_case_whose_readings_saw_other_texts_is_left_out_of_a_cut(
    owner: Membership, product: Product
) -> None:
    """A merge between the two readings (the probe's merge path): each reading names
    what it saw, they differ, and the cut leaves the case out."""
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    campaign = monthly(owner, product)
    survivor = month(owner, campaign, 0)
    merged = month(owner, campaign, 1, channels=("email",), days=(12,))
    others = [month(owner, campaign, n) for n in range(2, 5)]
    task = case_task(owner)
    item = add(owner, task, survivor)
    second = reviewer(owner.org)
    annotate(owner, task, item, INT)
    _merge(merged.customer_id, survivor.customer_id)
    annotate(second, task, item, INT)
    for of in others:
        label(task, add(owner, task, of), [owner, second], [D, D])
    close_task(actor=owner, task_id=task.pk)
    dataset = create_dataset(actor=owner, name="merged", task="multichannel")

    preview = preview_version(
        actor=owner, dataset_id=dataset.pk, request=VersionRequest(task_ids=(task.pk,), seed=1)
    )

    assert preview.excluded["case_changed"]["count"] == 1  # type: ignore[index]


def test_next_skips_a_case_a_merge_filled_with_a_purged_text_and_a_refusal_retires_it(
    owner: Membership, product: Product
) -> None:
    """The probe: a merge brings a text purged before it into an open case, which no
    purge's receiver marks. `next` skips it; a reading of it is refused and makes it
    unavailable, committed, so it is never served again."""
    campaign = monthly(owner, product)
    mine, other = month(owner, campaign, 0), month(owner, campaign, 2)
    ghost = month(owner, campaign, 1, channels=("email",), days=(12,))
    task = case_task(owner)
    wedged, fine = add(owner, task, mine), add(owner, task, other)
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    _expire(ghost.communications[0])
    assert purge_expired().communications == 1
    _merge(ghost.customer_id, mine.customer_id)
    annotator = reviewer(owner.org)

    assert selectors.next_item(task, viewer=annotator) == fine
    with pytest.raises(ItemUnavailableError):
        annotate(annotator, task, wedged, INT)

    assert AnnotationItem.objects.get(pk=wedged.pk).state == "unavailable"
    assert AnnotationItem.objects.get(pk=fine.pk).state == "open"
    assert selectors.next_item(task, viewer=annotator) == fine


def test_cases_are_served_in_a_secret_order_shown_as_ranks(
    owner: Membership, product: Product
) -> None:
    """The probes of round 1: a public seed and the ids a member reads gave the
    customer away through `position`. A case's order key is an HMAC keyed by a key
    derived from `SECRET_KEY` over the task and the case: it changes with the secret,
    the API's `position` is the dense rank in its order, and `next` serves that order.
    (Item ids are UUIDv7: sorted, many of them still tell the order cases were added in,
    which the served order no longer follows.)"""
    campaign = monthly(owner, product)
    months = [month(owner, campaign, n) for n in range(6)]
    task = case_task(owner)
    items = [add(owner, task, of) for of in months]

    def key_of(item: AnnotationItem) -> str:
        assert item.customer_id and item.window_start and item.window_end
        window = stored_window(item.window_id, item.window_start, item.window_end)
        case = case_services.case_of(item.customer_id, campaign.pk, window)
        return case_services.order_key(task.pk, case)

    keys = {item.pk: key_of(item) for item in items}
    assert dict(AnnotationItem.objects.filter(task=task).values_list("pk", "order_key")) == keys
    with override_settings(SECRET_KEY="another-secret-for-the-test-0123456789abcdef"):
        assert key_of(items[0]) != keys[items[0].pk]
    served = sorted(items, key=lambda item: (keys[item.pk], item.pk))
    rows = {
        row.id: row.position for row in selectors.item_rows(list(selectors.items_of_task(task)))
    }
    assert [rows[item.pk] for item in served] == list(range(1, 7))
    assert selectors.item_detail(served[2], viewer=owner, sees_complete=True).position == 3
    assert selectors.next_item(task, viewer=owner) == served[0]
    assert {row.created_at for row in selectors.item_rows(items)} == {None}


def test_overlapping_rolling_cases_keep_the_first(owner: Membership, product: Product) -> None:
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    rolling = create_campaign(
        actor=owner, product=product, name="Rolling", window_policy="rolling_30d"
    )
    phone = "+91 98765 59992"
    first = write(
        owner,
        rolling,
        channel="call",
        text="Agent: A first note about the card. Customer: Hmm, perhaps later.",
        when=at(5),
        phone=phone,
    )
    for channel, text, day in (
        ("email", "Writing to confirm that I need more time to decide on the card.", 20),
        ("form", "Helpful team, still thinking about the upgrade options offered.", 25),
    ):
        write(owner, rolling, channel=channel, text=text, when=at(day), phone=phone)
    monthly_campaign = monthly(owner, product, "Monthly")
    others = [month(owner, monthly_campaign, n) for n in range(1, 4)]
    task = case_task(owner, "Rolling")
    second = reviewer(owner.org)
    for end in (at(20), at(25)):
        item = add_case(
            actor=adder(owner.org),
            task_id=task.pk,
            case=CaseRequest(first.customer_id, rolling.pk, "rolling_30d", end),
        )
        label(task, item, [owner, second], [U, U])
    for of in others:
        label(task, add(owner, task, of), [owner, second], [D, D])
    close_task(actor=owner, task_id=task.pk)
    dataset = create_dataset(actor=owner, name="roll", task="multichannel")

    preview = preview_version(
        actor=owner, dataset_id=dataset.pk, request=VersionRequest(task_ids=(task.pk,), seed=1)
    )

    assert preview.excluded["overlapping_case"]["count"] == 1  # type: ignore[index]


@pytest.mark.parametrize("named", ["survivor", "merged_away"])
def test_the_purges_receiver_finds_a_case_through_a_merge(
    owner: Membership, product: Product, named: str
) -> None:
    """A purge of a merged customer's text marks the case its survivor names, and a
    purge of the survivor's marks a case named by a customer since merged into it."""
    campaign = monthly(owner, product)
    a = month(owner, campaign, 0, channels=("call",))
    b = month(owner, campaign, 1, channels=("email",), days=(12,))
    task = case_task(owner)
    if named == "survivor":
        item = add(owner, task, a)
        _merge(b.customer_id, a.customer_id)
    else:
        item = add(owner, task, a)  # names A, effective when added
        _merge(a.customer_id, b.customer_id)
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    _expire(b.communications[0])

    assert purge_expired().communications == 1

    assert AnnotationItem.objects.get(pk=item.pk).state == "unavailable"


def test_the_purges_receiver_finds_a_text_at_a_rolling_windows_inclusive_end(
    owner: Membership, product: Product
) -> None:
    rolling = create_campaign(
        actor=owner, product=product, name="Rolling", window_policy="rolling_30d"
    )
    end = datetime(2026, 10, 20, 9, tzinfo=UTC)
    at_end = write(
        owner,
        rolling,
        channel="call",
        text="Customer: yes ok at the end.",
        when=end,
        phone="+91 98765 59990",
    )
    task = case_task(owner)
    item = add_case(
        actor=owner,
        task_id=task.pk,
        case=CaseRequest(at_end.customer_id, rolling.pk, "rolling_30d", end),
    )
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    _expire(at_end)

    assert purge_expired().communications == 1

    assert AnnotationItem.objects.get(pk=item.pk).state == "unavailable"


def test_a_close_reads_each_open_case_in_a_bounded_number_of_queries(
    owner: Membership, product: Product
) -> None:
    """The probe of the review: a close reads every open case while it holds the task
    and its items; the queries grow with the cases, by a small constant each."""
    campaign = monthly(owner, product)
    counts = {}
    for n in (5, 20):
        task = case_task(owner, f"N{n}")
        first = None
        for i in range(n):
            year, number = 2020 + i // 12, i % 12 + 1
            made = write(
                owner,
                campaign,
                channel="call",
                text=f"Customer: note {i} of {n} about the card, still thinking.",
                when=datetime(year, number, 5, tzinfo=UTC),
                phone="+91 98765 55555",
            )
            first = first or made
            add_case(
                actor=owner,
                task_id=task.pk,
                case=CaseRequest(first.customer_id, campaign.pk, f"{year}-{number:02d}"),
            )
        with CaptureQueriesContext(connection) as captured:
            close_task(actor=owner, task_id=task.pk)
        counts[n] = len(captured)

    per_case = (counts[20] - counts[5]) / 15
    assert per_case <= 4, counts  # a merge group, a member list and the texts per case


def _score(communication: Communication) -> None:
    from intentguard.decisions.services import process_communication

    process_communication(communication.pk)


def test_a_case_holds_what_the_engine_holds_by_event_time_and_opt_outs_by_receipt(
    owner: Membership, product: Product
) -> None:
    """The probe of round 1: every text received in the window was in the case, so a
    backfill made this month's case. A case holds what the engine holds: the texts whose
    event time is in the window, and the opt-outs received in it (ADR-0035), whatever
    their event time, with nothing saying why; the purge's receiver finds it so too."""
    campaign = monthly(owner, product)
    october = month(owner, campaign, 0, channels=("call",))
    phone = "+91 98765 50000"
    backfilled = write(
        owner,
        campaign,
        channel="email",
        text="A note from September, sent in late.",
        when=at(27, month=9),
        phone=phone,
    )
    opt_out = write(
        owner,
        campaign,
        channel="email",
        text="Please put me on your do not call list.",
        when=at(28, month=9),
        phone=phone,
    )
    Communication.objects.filter(pk__in=[backfilled.pk, opt_out.pk]).update(created_at=at(20))
    _score(opt_out)
    task = case_task(owner)
    item = add(owner, task, october)

    shown = selectors.item_detail(item, viewer=owner, sees_complete=True).case
    assert shown is not None
    assert [c.pk for c in shown.texts] == [opt_out.pk, october.communications[0].pk]
    Organization.objects.filter(pk=owner.org_id).update(retention_days=30)
    Communication.objects.filter(pk=backfilled.pk).update(created_at=timezone.now())
    assert purge_expired().communications == 1  # the opt-out, received on October 20
    assert AnnotationItem.objects.get(pk=item.pk).state == "unavailable"


def test_this_months_case_holds_no_backfill_received_today(
    owner: Membership, product: Product
) -> None:
    """Pinned to the clock: a text dated earlier (last October, and 2019) and ingested
    today, no opt-out, belongs to its own month's case, never to this month's."""
    campaign = monthly(owner, product)
    phone = "+91 98765 55001"
    now = timezone.now()
    today = write(
        owner,
        campaign,
        channel="call",
        text="Customer: A call today, this month.",
        when=now,
        phone=phone,
    )
    for when in (datetime(now.year - 1, 10, 9, tzinfo=UTC), datetime(2019, 3, 5, tzinfo=UTC)):
        write(
            owner,
            campaign,
            channel="email",
            text=f"A note dated {when:%Y-%m}, sent today.",
            when=when,
            phone=phone,
        )
    task = case_task(owner)

    item = add_case(
        actor=adder(owner.org),
        task_id=task.pk,
        case=CaseRequest(today.customer_id, campaign.pk, monthly_window(now).id),
    )

    assert [c.pk for c in selectors.case_texts(item).communications] == [today.pk]
    with pytest.raises(CaseEmptyError):  # April 2019: nothing happened in it
        add_case(
            actor=adder(owner.org),
            task_id=task.pk,
            case=CaseRequest(today.customer_id, campaign.pk, "2019-04"),
        )


def test_a_text_received_between_the_lock_sets_read_and_the_check_is_a_409(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round's probe: the annotation reads the case's communications to lock them,
    then a text arrives, then it reads the case again under the item's lock: the digest
    it was sent no longer matches (409 `case_changed`)."""
    campaign = monthly(owner, product)
    october = month(owner, campaign, 0, channels=("call",))
    task = case_task(owner)
    item = add(owner, task, october)
    shown = read(item)
    real = selectors.case_texts
    reads: list[int] = []

    def a_text_arrives_after_the_first_read(*args: object, **kwargs: object) -> object:
        texts = real(*args, **kwargs)  # type: ignore[arg-type]
        reads.append(1)
        if len(reads) == 1:
            write(
                owner,
                campaign,
                channel="email",
                text="A late note, received just now.",
                when=at(20),
                phone="+91 98765 50000",
            )
        return texts

    monkeypatch.setattr(selectors, "case_texts", a_text_arrives_after_the_first_read)

    with pytest.raises(CaseChangedError):
        record_annotation(
            actor=owner, task_id=task.pk, item_id=item.pk, label=U, texts_digest=shown
        )
    assert not Annotation.objects.exists()


def test_a_case_grown_past_its_cap_is_skipped_and_a_refusal_retires_it(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round's probe: a case can grow past `CASE_MAX_TEXTS` after it was added.
    `next` skips it, a reading of it is refused (409 `case_too_large`) and retires it."""
    campaign = monthly(owner, product)
    big, other = month(owner, campaign, 0), month(owner, campaign, 1)
    monkeypatch.setattr(case_selectors, "CASE_MAX_TEXTS", 4)
    task = case_task(owner)
    grown, fine = add(owner, task, big), add(owner, task, other)
    shown = read(grown)
    for n in range(2):
        write(
            owner,
            campaign,
            channel="email",
            text=f"One more note {n} for the month.",
            when=at(20 + n),
            phone="+91 98765 50000",
        )
    annotator = reviewer(owner.org)

    assert selectors.next_item(task, viewer=annotator) == fine
    with pytest.raises(CaseTooLargeError):
        record_annotation(
            actor=annotator, task_id=task.pk, item_id=grown.pk, label=U, texts_digest=shown
        )

    assert AnnotationItem.objects.get(pk=grown.pk).state == "unavailable"
    assert selectors.next_item(task, viewer=annotator) == fine


def test_the_member_who_added_a_case_never_annotates_it(
    owner: Membership, product: Product
) -> None:
    """The web review: a case is added from its decision's page, so its adder has read
    the model's score and outcome. They are refused (409 `adder_not_blind`) and `next`
    skips it for them; another person reads it; the adder may adjudicate, since an
    adjudicator reads both readings anyway."""
    campaign = monthly(owner, product)
    october = month(owner, campaign, 0)
    task = case_task(owner)
    item = add(owner, task, october)
    the_adder = adder(owner.org)
    second = reviewer(owner.org)

    with pytest.raises(AdderNotBlindError):
        annotate(the_adder, task, item, INT)
    assert selectors.next_item(task, viewer=the_adder) is None
    assert selectors.item_detail(item, viewer=the_adder, sees_complete=True).added_by_you
    assert selectors.next_item(task, viewer=owner) == item
    assert not selectors.item_detail(item, viewer=owner, sees_complete=True).added_by_you
    label(task, item, [owner, second], [INT, D])
    record_adjudication(
        actor=the_adder, task_id=task.pk, item_id=item.pk, label=U, texts_digest=read(item)
    )

    assert AnnotationItem.objects.get(pk=item.pk).state == "adjudicated"
    assert set(Annotation.objects.values_list("annotator_id", flat=True)) == {
        owner.user_id,
        second.user_id,
    }
    assert selectors.item_rows([item])[0].added_by_display == "case-adder@example.com"
