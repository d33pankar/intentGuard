"""Replaying contact events changes nothing (ADR-0020, EC1). A known event id is a
`duplicate` when it repeats the stored event and an `event_conflict` when it
contradicts it; neither writes a row. A rejected record creates nothing either."""

from __future__ import annotations

import pytest
from django.test import Client
from django.utils import timezone

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, CampaignStatus, Product
from intentguard.catalog.services import (
    create_campaign,
    create_product,
    update_campaign,
    update_product,
)
from intentguard.contacts.models import ContactAttempt
from intentguard.customers.models import Customer, IdentityConflict
from intentguard.customers.services import resolve_customer
from intentguard.orgs.models import Membership
from support.contacts import as_json_body, at, import_file, row, statuses, submit
from support.db import db_fingerprint

pytestmark = pytest.mark.django_db

JSON = "application/json"
TABLES = (
    "contacts_contactattempt",
    "customers_customer",
    "customers_customeridentifier",
    "customers_identityconflict",
    "customers_identityconflict_candidate_customers",
    "audit_auditevent",
    "orgs_organization",
)
KNOWN_PHONE = "+91 98765 40000"
OTHER_EMAIL = "b@example.com"


def _mixed_rows(known_mid: str) -> list[dict[str, object]]:
    return [
        row("crm-1", phone="+91 98765 40001", full_name="Asha", outcome="connected"),
        row("crm-2", phone="+91 98765 40002", occurred_at=at(1), duration_seconds="90"),
        row("crm-3", mid=known_mid, occurred_at=at(2), agent_ref="agent-7"),
        row("crm-4", phone=KNOWN_PHONE, email=OTHER_EMAIL, occurred_at=at(3)),  # a conflict
        row("crm-5", phone="+91 98765 40005", outcome="maybe"),  # not a vocabulary word
    ]


def test_replaying_events_changes_nothing(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    known = resolve_customer(actor=owner, phone=KNOWN_PHONE).customer
    resolve_customer(actor=owner, email=OTHER_EMAIL)
    rows = _mixed_rows(known.mid)

    first = import_file(owner, rows)
    assert (first.created, first.identity_conflicts, first.rejected) == (3, 1, 1)
    assert (first.duplicates, first.event_conflicts, first.total) == (0, 0, 5)
    # A file's report lists the rows that were neither created nor duplicates.
    assert [(r.row, r.status) for r in first.results] == [(5, "identity_conflict"), (6, "rejected")]
    conflict_id = first.results[0].conflict_id
    assert conflict_id is not None and not first.results_truncated
    snapshot = db_fingerprint(*TABLES)

    replays = [
        import_file(owner, rows),
        import_file(owner, rows),
        import_file(owner, rows, fmt="jsonl"),
        import_file(owner, rows, fmt="jsonl"),
    ]
    through_the_api = owner_client.post("/api/v1/contact-attempts", as_json_body(rows), JSON)

    assert through_the_api.status_code == 200, through_the_api.json()
    for replay in replays:
        assert (replay.created, replay.duplicates, replay.rejected) == (0, 3, 1)
        assert replay.identity_conflicts == 1 and replay.event_conflicts == 0
        assert replay.results[0].conflict_id == conflict_id
    data = through_the_api.json()["data"]
    assert (data["created"], data["duplicates"], data["identity_conflicts"]) == (0, 3, 1)
    assert [r["status"] for r in data["results"]] == [
        "duplicate",
        "duplicate",
        "duplicate",
        "identity_conflict",
        "rejected",
    ]
    assert data["results"][3]["conflict_id"] == str(conflict_id)
    assert db_fingerprint(*TABLES) == snapshot


def test_replay_by_mid_of_events_imported_by_phone_is_duplicate(
    owner: Membership, product: Product
) -> None:
    first = submit(owner, [row("crm-1", phone="+91 98765 40001", outcome="connected")])
    [created] = first.results
    assert created.status == "created" and created.customer_mid is not None

    by_mid = submit(owner, [row("crm-1", mid=created.customer_mid, outcome="connected")])

    [result] = by_mid.results
    assert result.status == "duplicate" and result.attempt_id == created.attempt_id
    assert ContactAttempt.objects.count() == 1


def test_same_event_id_with_new_outcome_is_event_conflict_and_writes_nothing(
    owner: Membership, product: Product
) -> None:
    submit(owner, [row("crm-2", phone="+91 98765 40002", outcome="connected")])
    snapshot = db_fingerprint(*TABLES)

    changed = submit(owner, [row("crm-2", phone="+91 98765 40002", outcome="no_answer")])
    someone_else = submit(owner, [row("crm-2", phone="+91 98765 40009", outcome="connected")])
    offset = submit(
        owner,
        [
            row(
                "crm-2",
                phone="+91 98765 40002",
                outcome="connected",
                occurred_at=at(0).replace("+00:00", "Z"),
            )
        ],
    )

    [result] = changed.results
    assert result.status == "event_conflict"
    assert [(p.field, p.message) for p in result.problems] == [
        ("event_id", "already recorded with another outcome")
    ]
    assert someone_else.results[0].status == "event_conflict"
    assert "customer" in someone_else.results[0].problems[0].message
    assert offset.results[0].status == "duplicate"  # the same instant, written otherwise
    assert db_fingerprint(*TABLES) == snapshot


def test_the_same_event_twice_in_one_batch_is_recorded_once(
    owner: Membership, product: Product
) -> None:
    report = submit(
        owner,
        [
            row("crm-7", phone="+91 98765 40007"),
            row("crm-7", phone="+91 98765 40007"),
            row("crm-7", phone="+91 98765 40007", outcome="busy"),
        ],
    )

    assert statuses(report) == ["created", "duplicate", "event_conflict"]
    assert ContactAttempt.objects.filter(event_id="crm-7").count() == 1
    assert Customer.objects.count() == 1


def test_rejected_rows_create_no_customers(owner: Membership, product: Product) -> None:
    paused = create_campaign(actor=owner, product=product, name="Paused")
    update_campaign(actor=owner, campaign=paused, status=CampaignStatus.PAUSED)
    archived = create_campaign(actor=owner, product=product, name="Archived")
    update_campaign(actor=owner, campaign=archived, status=CampaignStatus.ARCHIVED)
    rows = [
        row("bad-1", phone="+91 98765 40011", outcome="maybe"),
        row("bad-2", phone="+91 98765 40012", product_code="no-such-card"),
        row("bad-3", phone="+91 98765 40013", campaign_id=str(archived.pk)),
        row("bad-4", phone="+91 98765 40014", campaign_id="not-a-uuid"),
        row("bad-5", phone="not a phone"),
        row("bad-6", mid="MID-999999"),
        row("bad-7", phone="+91 98765 40017", occurred_at="2026-10-30T09:00:00"),  # no offset
        row("ok-1", phone="+91 98765 40018", campaign_id=str(paused.pk)),  # paused takes attempts
    ]
    events_before = AuditEvent.objects.count()

    report = import_file(owner, rows)

    assert (report.rejected, report.created) == (7, 1)
    problems = {r.event_id: [(p.field, p.message) for p in r.problems] for r in report.results}
    assert problems["bad-1"] == [("outcome", f"must be one of {', '.join(_OUTCOMES)}")]
    assert problems["bad-2"] == [("product_code", "Product 'no-such-card' not found")]
    assert problems["bad-3"] == [("campaign_id", "Campaign 'Archived' is archived")]
    assert problems["bad-4"] == [("campaign_id", "is not a UUID")]
    assert problems["bad-5"] == [("phone", "is not a valid phone number")]
    assert problems["bad-6"] == [("mid", "no customer holds this MID")]
    assert problems["bad-7"] == [("occurred_at", "must be an RFC 3339 time with a UTC offset")]
    assert Customer.objects.count() == 1  # ok-1's only
    assert ContactAttempt.objects.get().campaign == paused
    assert AuditEvent.objects.count() == events_before + 2  # ok-1's customer and the import
    # An archived product refuses its campaigns too.
    update_product(actor=owner, product=product, is_archived=True)
    again = import_file(owner, [row("bad-8", phone="+91 98765 40019")])
    assert [(p.field, p.message) for p in again.results[0].problems] == [
        ("product_code", "Product 'gold-card' is archived")
    ]


_OUTCOMES = (
    "connected",
    "no_answer",
    "busy",
    "declined",
    "voicemail",
    "unreachable",
    "wrong_number",
)


def test_a_conflicting_record_is_recorded_for_review_once(
    owner: Membership, product: Product
) -> None:
    resolve_customer(actor=owner, phone=KNOWN_PHONE)
    resolve_customer(actor=owner, email=OTHER_EMAIL)

    report = submit(
        owner,
        [
            row("crm-4", phone=KNOWN_PHONE, email=OTHER_EMAIL),
            row("crm-5", phone=KNOWN_PHONE, email=OTHER_EMAIL, occurred_at=at(1)),
        ],
    )

    assert statuses(report) == ["identity_conflict", "identity_conflict"]
    [conflict] = IdentityConflict.objects.all()
    assert {r.conflict_id for r in report.results} == {conflict.pk}
    assert conflict.source == "contact_attempt"
    assert ContactAttempt.objects.count() == 0


def test_a_replay_is_a_duplicate_whatever_changed_since(
    owner: Membership, product: Product
) -> None:
    """The campaign's status and the product's are checked for new events only: a
    dialer resending its file after the card was archived gets duplicates, not refusals."""
    rows = [row("late-1", phone="+91 98765 40021", outcome="connected")]
    assert submit(owner, rows).created == 1
    update_product(actor=owner, product=product, is_archived=True)

    replay = submit(owner, rows)
    fresh = submit(owner, [row("late-2", phone="+91 98765 40021")])

    assert statuses(replay) == ["duplicate"] and statuses(fresh) == ["rejected"]
    assert fresh.results[0].problems[0].message == "Product 'gold-card' is archived"


def test_a_repeated_event_id_in_one_batch_creates_only_the_first_copys_customer(
    owner: Membership, product: Product
) -> None:
    """The second copy of an event id is classified against the first, after it is
    written, and never resolves an identity of its own: no spurious customer."""
    report = submit(
        owner,
        [
            row("dup-1", phone="+91 98765 40031"),
            row("dup-1", phone="+91 98765 40032"),  # another customer under the same id
            row("dup-2", phone="+91 98765 40033", email="nope@@example"),  # rejected
            row("dup-2", phone="+91 98765 40033"),  # so this copy is the event
            row("dup-2", phone="+91 98765 40033"),
        ],
    )

    assert statuses(report) == ["created", "event_conflict", "rejected", "created", "duplicate"]
    assert "customer" in report.results[1].problems[0].message
    assert sorted(Customer.objects.values_list("identifiers__value_normalized", flat=True)) == [
        "+919876540031",
        "+919876540033",
    ]


def test_a_hostile_value_rejects_its_row_and_nothing_else(
    owner: Membership, product: Product
) -> None:
    """A value the database would refuse (a NUL, a value wider than its column, an
    instant before the epoch) is a rejected row, found before any customer is made."""
    rows = [
        row("ok-1", phone="+91 98765 40041"),
        row("bad-nul", phone="+91 98765 40042", agent_ref="a\x00b"),
        row("bad-email", email="e" * 310 + "@example.com"),
        row("bad-year", phone="+91 98765 40043", occurred_at="0001-01-01T00:00:00+14:00"),
        row("bad-mid", mid="MID-\x00001"),
    ]

    report = import_file(owner, rows)

    assert (report.created, report.rejected) == (1, 4)
    fields = {r.event_id: [p.field for p in r.problems] for r in report.results}
    assert fields == {
        "bad-nul": ["agent_ref"],
        "bad-email": ["email"],
        "bad-year": ["occurred_at"],
        "bad-mid": ["mid"],
    }
    assert Customer.objects.count() == 1


def test_a_campaign_and_a_product_code_that_disagree_reject_the_row(
    owner: Membership, product: Product
) -> None:
    other = create_product(actor=owner, code="silver-card", name="Silver Card")
    silver = Campaign.objects.get(product=other, is_default=True)
    gold = Campaign.objects.get(product=product, is_default=True)

    report = submit(
        owner,
        [
            row("c-1", phone="+91 98765 40051", campaign_id=str(gold.pk)),  # agree
            row("c-2", phone="+91 98765 40051", campaign_id=str(silver.pk)),  # disagree
            row("c-3", phone="+91 98765 40051", product_code="", campaign_id=str(silver.pk)),
        ],
    )

    assert statuses(report) == ["created", "rejected", "created"]
    assert [(p.field, p.message) for p in report.results[1].problems] == [
        ("campaign_id", "Campaign 'Default' belongs to another product")
    ]


def test_a_batch_follows_merges(owner: Membership, product: Product) -> None:
    """A merged customer's phone or MID names its survivor, for a new event and for a
    replay alike (ADR-0017)."""
    survivor = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    merged = resolve_customer(actor=owner, phone="+91 90000 00002").customer
    first = submit(owner, [row("m-1", phone="+91 90000 00002")])  # before the merge
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())

    after = submit(
        owner,
        [
            row("m-1", phone="+91 90000 00002"),  # a replay through the merged phone
            row("m-1", mid=survivor.mid),  # and through the survivor's MID
            row("m-2", mid=merged.mid),  # a new event through the merged MID
            row("m-3", phone="+91 90000 00002"),
        ],
    )

    assert statuses(first) == ["created"]
    assert statuses(after) == ["duplicate", "duplicate", "created", "created"]
    assert {r.customer_mid for r in after.results} == {survivor.mid}
    assert set(ContactAttempt.objects.values_list("customer_id", flat=True)) == {
        merged.pk,
        survivor.pk,
    }


def test_a_file_report_lists_at_most_a_thousand_rows(owner: Membership, product: Product) -> None:
    rows = [row(f"t-{i}", phone="+91 98765 40061", outcome="maybe") for i in range(1_001)]
    rows.append(row("t-ok", phone="+91 98765 40061"))

    report = import_file(owner, rows)

    assert (report.rejected, report.created, len(report.results)) == (1_001, 1, 1_000)
    assert report.results_truncated is True
    assert [r.event_id for r in report.results[:2]] == ["t-0", "t-1"]


def test_the_initial_migration_refuses_to_drop_recorded_attempts(
    owner: Membership, product: Product
) -> None:
    """`migrate contacts zero` is stopped while attempts exist (the append-only trigger
    cannot stop a DROP TABLE), as the other history tables' first migrations do."""
    from importlib import import_module

    from django.apps import apps

    initial = import_module("intentguard.contacts.migrations.0001_initial")
    initial.refuse_to_drop_history(apps, None)  # nothing recorded yet: allowed
    submit(owner, [row("keep-1", phone="+91 98765 40081")])
    with pytest.raises(RuntimeError, match="contacts_contactattempt holds 1 row"):
        initial.refuse_to_drop_history(apps, None)
