import hashlib
import logging
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest
from django.db import IntegrityError, connection
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.catalog.models import Campaign, CampaignStatus, Product
from intentguard.catalog.services import update_campaign, update_product
from intentguard.communications.models import Communication
from intentguard.communications.services import (
    MAX_UPLOAD_BYTES,
    IngestRequest,
    IngestResult,
    ingest,
    ingestion,
    purge_expired,
    read_transcript,
)
from intentguard.core.db import violated_constraint
from intentguard.core.errors import InvalidInputError
from intentguard.core.objects import get_object, object_exists
from intentguard.customers.models import Customer, IdentityConflict
from intentguard.customers.services import IdentityConflictError, resolve_customer
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership, Organization, ValidationPolicy

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

SAMPLE = (
    "Customer Name: Asha\nDate of Call: 2026-10-17\n---\n"
    "Agent: Hello Asha, this is about our gold card offer.\n"
    "Customer: Yes, send me the details please."
)
PHONE = "+91 98765 43210"
OTHER_TEXT = "Customer: A different call, please send me the details."


def _request(**overrides: object) -> IngestRequest:
    base: dict[str, object] = {
        "text": SAMPLE,
        "product_code": "gold-card",
        "phone": PHONE,
        "full_name": "Asha",
        "date_of_call": "2026-10-17",
        "source": "ui",
    }
    base.update(overrides)
    return IngestRequest(**base)  # type: ignore[arg-type]


def _job_ids() -> set[int]:
    """Every queued job. Compared before and after rather than counted, because
    transactional tests leave other tests' jobs behind."""
    return set(ProcrastinateJob.objects.values_list("id", flat=True))


def _jobs_for(communication: Communication) -> int:
    return ProcrastinateJob.objects.filter(
        task_name="score_communication", args={"communication_id": str(communication.pk)}
    ).count()


def _events(caplog: pytest.LogCaptureFixture, event: str) -> list[dict[str, Any]]:
    """structlog event dicts captured from the stdlib records (their `msg`)."""
    return [
        record.msg
        for record in caplog.records
        if isinstance(record.msg, dict) and record.msg.get("event") == event
    ]


def _pause_default_campaign(owner: Membership, product: Product) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    update_campaign(actor=owner, campaign=campaign, status=CampaignStatus.PAUSED)


def _tighten_validation_policy(owner: Membership, org: Organization) -> None:
    org.validation_policy = ValidationPolicy.STRICT
    org.save(update_fields=["validation_policy"])
    owner.org.refresh_from_db()


def test_ingest_creates_customer_communication_object_and_job(
    owner: Membership, product: Product
) -> None:
    result = ingest(actor=owner, request=_request())
    assert result.created
    c = result.communication
    assert c.status == "pending" and c.customer.mid == "MID-000001"
    assert c.campaign.product_id == product.pk and c.campaign.is_default
    assert c.text == SAMPLE and c.text_sha256 == hashlib.sha256(SAMPLE.encode()).hexdigest()
    assert c.event_time == datetime(2026, 10, 17, tzinfo=UTC)
    assert c.requested_model == "baseline" and c.source == "ui"
    assert object_exists(c.raw_object_key) and get_object(c.raw_object_key) == SAMPLE.encode()
    job = ProcrastinateJob.objects.get(args={"communication_id": str(c.pk)})
    assert job.status == "todo" and job.task_name == "score_communication"
    assert job.queue_name == "scoring"


def test_a_date_of_call_is_a_date_only_event_time(owner: Membership, product: Product) -> None:
    c = ingest(actor=owner, request=_request(date_of_call="17-10-2026")).communication
    c.refresh_from_db()
    # Midnight UTC of that day, so ordering by event_time is unchanged.
    assert c.event_time == datetime(2026, 10, 17, tzinfo=UTC)
    assert c.event_date_only is True


def test_an_explicit_event_time_is_not_date_only(owner: Membership, product: Product) -> None:
    when = datetime(2026, 10, 17, 9, 45, tzinfo=UTC)
    # _request also sends a date_of_call: the explicit time wins over it.
    c = ingest(actor=owner, request=_request(event_time=when)).communication
    c.refresh_from_db()
    assert c.event_time == when
    assert c.event_date_only is False


def test_no_time_given_means_now_and_not_date_only(owner: Membership, product: Product) -> None:
    before = timezone.now()
    c = ingest(
        actor=owner,
        request=_request(text="Customer: Yes, send me the details please.", date_of_call=None),
    ).communication
    c.refresh_from_db()
    assert before <= c.event_time <= timezone.now()
    assert c.event_date_only is False


def test_resubmission_returns_the_existing_record(owner: Membership, product: Product) -> None:
    first = ingest(actor=owner, request=_request())
    again = ingest(actor=owner, request=_request())
    assert not again.created and again.communication.pk == first.communication.pk
    assert Communication.objects.count() == 1
    by_ref = ingest(
        actor=owner,
        request=_request(interaction_ref="call-42", text="Customer: call 42, send me details"),
    )
    assert by_ref.created
    same_ref = ingest(
        actor=owner, request=_request(interaction_ref="call-42", text=SAMPLE + "\nCustomer: ok")
    )
    assert not same_ref.created and same_ref.communication.pk == by_ref.communication.pk
    explicit = ingest(
        actor=owner, request=_request(idempotency_key="k-1", text="Customer: hi there")
    )
    assert explicit.created and explicit.communication.idempotency_key == "k-1"
    created = {first.communication.pk, by_ref.communication.pk, explicit.communication.pk}
    jobs = [
        j
        for j in ProcrastinateJob.objects.filter(task_name="score_communication")
        if j.args.get("communication_id") in {str(pk) for pk in created}
    ]
    assert len(jobs) == 3


# ---- identical submissions at the same time ----------------------------------------


class Duplicate(NamedTuple):
    first: dict[str, str]  # the stored submission's overrides
    again: dict[str, str]  # the duplicate's overrides on top of them
    constraint: str  # the unique constraint the duplicate's insert hits


DUPLICATES = [
    pytest.param(Duplicate({}, {}, "uniq_communication_org_idempotency"), id="same-content"),
    pytest.param(
        Duplicate(
            {"idempotency_key": "k-race"},
            {"text": OTHER_TEXT},
            "uniq_communication_org_idempotency",
        ),
        id="same-idempotency-key",
    ),
    pytest.param(
        Duplicate(
            {"interaction_ref": "call-race"},
            {"text": OTHER_TEXT},
            "uniq_communication_org_channel_ref",
        ),
        id="same-interaction-ref",
    ),
]


@pytest.mark.parametrize("duplicate", DUPLICATES)
def test_concurrent_duplicate_returns_stored_row(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    rendered_logs: RenderedLogs,
    *,
    duplicate: Duplicate,
) -> None:
    """The identical submission commits after this one looked for it: the insert hits
    the unique constraint, and the stored row comes back as a replay instead of a 500."""
    stored = ingest(actor=owner, request=_request(**duplicate.first)).communication
    jobs = _job_ids()
    # Every lookup misses, as when the other submission commits just after it.
    monkeypatch.setattr(ingestion, "_existing", lambda *args, **kwargs: None)

    with caplog.at_level(logging.INFO):
        again = ingest(actor=owner, request=_request(**duplicate.first, **duplicate.again))

    assert not again.created and again.communication.pk == stored.pk
    assert Communication.objects.count() == 1
    assert _job_ids() == jobs  # no second scoring job
    assert object_exists(stored.raw_object_key)
    [event] = _events(caplog, "ingest_duplicate_race")
    assert event["constraint"] == duplicate.constraint
    assert event["communication_id"] == str(stored.pk)
    assert "ingest_duplicate_race" in rendered_logs.text  # the line the leak check reads
    assert "98765" not in rendered_logs.text and "send me" not in rendered_logs.text


@pytest.mark.django_db(transaction=True)
def test_two_identical_ingests_at_once_store_one_row(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The same race on two connections: both submissions look for a stored row before
    either inserts. One stores the row and queues its job; the other returns that row."""
    sync_registry()  # flushed by an earlier transactional test; self-healing it twice races
    resolve_customer(actor=owner, phone=PHONE)  # both match this customer: no identifier race
    real_existing = ingestion._existing
    both_looked = threading.Barrier(2, timeout=10)

    def look_then_wait(*args: Any, **kwargs: Any) -> Communication | None:
        found = real_existing(*args, **kwargs)
        both_looked.wait()
        return found

    monkeypatch.setattr(ingestion, "_existing", look_then_wait)
    results: list[IngestResult] = []
    errors: list[Exception] = []

    def submit() -> None:
        try:
            results.append(ingest(actor=owner, request=_request()))
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=submit) for _ in range(2)]
    with caplog.at_level(logging.INFO):
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

    assert errors == []
    assert sorted(result.created for result in results) == [False, True]
    [stored] = {result.communication.pk for result in results}
    assert list(Communication.objects.values_list("pk", flat=True)) == [stored]
    assert _jobs_for(Communication.objects.get(pk=stored)) == 1
    [event] = _events(caplog, "ingest_duplicate_race")  # the loser's insert hit the constraint
    assert event["constraint"] == "uniq_communication_org_idempotency"


def test_another_integrity_error_is_raised_and_leaves_nothing(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the two duplicate constraints mean "already stored": any other violation
    propagates, and the raw object written before it is deleted."""
    taken = resolve_customer(actor=owner, email="taken@example.com").customer
    written: list[str] = []

    def violate_another_constraint(communication: Communication) -> None:
        written.append(communication.raw_object_key)
        Customer.objects.create(org=communication.org, mid=taken.mid)

    monkeypatch.setattr(ingestion, "enqueue_scoring", violate_another_constraint)
    with pytest.raises(IntegrityError) as raised:
        ingest(actor=owner, request=_request())

    assert violated_constraint(raised.value) == "uniq_customer_org_mid"
    assert Communication.objects.count() == 0
    assert written and not object_exists(written[0])


# ---- raw objects of failed ingests -------------------------------------------------


def test_failed_ingest_deletes_the_raw_object(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The raw object is written inside the transaction: when a later step fails, the
    row rolls back and the object is deleted before the error propagates."""
    written: list[str] = []

    def fail_to_queue(communication: Communication) -> None:
        written.append(communication.raw_object_key)
        assert object_exists(communication.raw_object_key)
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(ingestion, "enqueue_scoring", fail_to_queue)
    with pytest.raises(RuntimeError, match="queue unavailable"):
        ingest(actor=owner, request=_request())

    assert Communication.objects.count() == 0
    assert written and not object_exists(written[0])


def test_a_failed_cleanup_keeps_the_original_error(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    rendered_logs: RenderedLogs,
) -> None:
    """Deleting the orphan is best effort: a failed delete is logged by id, and the
    error that rolled the transaction back is the one raised."""

    def fail_to_queue(communication: Communication) -> None:
        raise RuntimeError("queue unavailable")

    def fail_to_delete(key: str) -> None:
        raise OSError("storage unavailable")

    monkeypatch.setattr(ingestion, "enqueue_scoring", fail_to_queue)
    monkeypatch.setattr(ingestion, "delete_object", fail_to_delete)
    with caplog.at_level(logging.INFO), pytest.raises(RuntimeError, match="queue unavailable"):
        ingest(actor=owner, request=_request())

    [event] = _events(caplog, "raw_object_orphaned")
    assert event["org_id"] == str(owner.org_id)
    assert uuid.UUID(event["communication_id"])
    assert "raw_object_orphaned" in rendered_logs.text  # the line the leak check reads
    assert "98765" not in rendered_logs.text and "send me" not in rendered_logs.text
    assert "storage unavailable" not in rendered_logs.text


# ---- replays after the campaign, product or policy changed -------------------------

REPLAY_KEYS = [
    pytest.param({"interaction_ref": "call-7"}, id="interaction_ref"),
    pytest.param({"idempotency_key": "replay-7"}, id="idempotency_key"),
]


def _new_submission(replay_key: dict[str, str]) -> IngestRequest:
    """A different transcript under a key that names nothing stored."""
    return _request(text=OTHER_TEXT, **{name: f"{value}-new" for name, value in replay_key.items()})


def _assert_replayed(again: IngestResult, stored: Communication, jobs: set[int]) -> None:
    assert not again.created and again.communication.pk == stored.pk
    assert Communication.objects.count() == 1
    assert _job_ids() == jobs


@pytest.mark.parametrize("replay_key", REPLAY_KEYS)
def test_replay_into_a_paused_campaign_returns_the_stored_row(
    owner: Membership, product: Product, replay_key: dict[str, str]
) -> None:
    stored = ingest(actor=owner, request=_request(**replay_key)).communication
    _pause_default_campaign(owner, product)
    jobs = _job_ids()

    _assert_replayed(ingest(actor=owner, request=_request(**replay_key)), stored, jobs)
    # A new submission is refused exactly as before.
    with pytest.raises(InvalidInputError, match="Campaign 'Default' is paused"):
        ingest(actor=owner, request=_new_submission(replay_key))


@pytest.mark.parametrize("replay_key", REPLAY_KEYS)
def test_replay_after_the_product_is_archived_returns_the_stored_row(
    owner: Membership, product: Product, replay_key: dict[str, str]
) -> None:
    stored = ingest(actor=owner, request=_request(**replay_key)).communication
    update_product(actor=owner, product=product, is_archived=True)
    jobs = _job_ids()

    _assert_replayed(ingest(actor=owner, request=_request(**replay_key)), stored, jobs)
    with pytest.raises(InvalidInputError, match="Product 'gold-card' is archived"):
        ingest(actor=owner, request=_new_submission(replay_key))


@pytest.mark.parametrize("replay_key", REPLAY_KEYS)
def test_replay_under_a_stricter_validation_policy_returns_the_stored_row(
    owner: Membership, org: Organization, product: Product, replay_key: dict[str, str]
) -> None:
    stored = ingest(actor=owner, request=_request(**replay_key)).communication
    _tighten_validation_policy(owner, org)
    jobs = _job_ids()

    _assert_replayed(ingest(actor=owner, request=_request(**replay_key)), stored, jobs)
    with pytest.raises(InvalidInputError) as refused:
        ingest(actor=owner, request=_new_submission(replay_key))
    assert {f.field for f in refused.value.fields} == {"email", "address"}


@pytest.mark.parametrize("identified_by", ["phone", "email", "mid"])
def test_a_resubmitted_transcript_into_a_paused_campaign_returns_the_stored_row(
    owner: Membership, product: Product, identified_by: str
) -> None:
    """No key or ref: the derived key (channel, customer, campaign, transcript) finds
    the stored row, with the customer looked up by MID or by its identifiers."""
    stored = ingest(actor=owner, request=_request(email="asha@example.com")).communication
    _pause_default_campaign(owner, product)
    jobs = _job_ids()
    identities: dict[str, dict[str, object]] = {
        "phone": {"email": None},
        "email": {"phone": None, "email": "asha@example.com"},
        "mid": {"phone": None, "mid": stored.customer.mid},
    }

    _assert_replayed(
        ingest(actor=owner, request=_request(**identities[identified_by])), stored, jobs
    )


def test_a_resubmitted_transcript_under_a_stricter_policy_returns_the_stored_row(
    owner: Membership, org: Organization, product: Product
) -> None:
    stored = ingest(actor=owner, request=_request()).communication
    _tighten_validation_policy(owner, org)
    jobs = _job_ids()

    _assert_replayed(ingest(actor=owner, request=_request()), stored, jobs)


def test_looking_for_a_replay_writes_nothing(owner: Membership, product: Product) -> None:
    """The derived key embeds the customer, yet the replay lookup only reads: the same
    transcript from someone else is a new submission, refused by the paused campaign
    before any customer is created or any conflict recorded, as before."""
    ingest(actor=owner, request=_request())
    resolve_customer(actor=owner, email="b@example.com")
    _pause_default_campaign(owner, product)
    customers = Customer.objects.count()

    with pytest.raises(InvalidInputError, match="paused"):
        ingest(actor=owner, request=_request(phone="+91 90000 00001"))
    with pytest.raises(InvalidInputError, match="paused"):
        ingest(actor=owner, request=_request(email="b@example.com"))  # phone and email disagree

    assert Customer.objects.count() == customers
    assert IdentityConflict.objects.count() == 0
    assert Communication.objects.count() == 1


def test_a_resubmission_with_an_invalid_identifier_is_refused(
    owner: Membership, product: Product
) -> None:
    """Without a key, the identifiers say whose transcript it is. An invalid one names
    no customer, so the request is refused as malformed, as before, even though its
    transcript and email match a stored row."""
    ingest(actor=owner, request=_request(email="asha@example.com"))

    with pytest.raises(InvalidInputError) as refused:
        ingest(actor=owner, request=_request(phone="12", email="asha@example.com"))

    assert [(f.field, f.message) for f in refused.value.fields] == [
        ("phone", "is not a valid phone number")
    ]
    assert Communication.objects.count() == 1


def test_header_only_transcript_is_rejected(owner: Membership, product: Product) -> None:
    with pytest.raises(InvalidInputError, match="header"):
        ingest(
            actor=owner, request=_request(text="Customer Name: Asha\nDate of Call: 2026-10-17\n")
        )
    assert Communication.objects.count() == 0


def test_standard_policy_requires_one_identifier(owner: Membership, product: Product) -> None:
    with pytest.raises(InvalidInputError) as exc:
        ingest(actor=owner, request=_request(phone=None, email=None))
    assert [f.field for f in exc.value.fields] == ["phone"]
    ok = ingest(actor=owner, request=_request(phone=None, email="asha@example.com"))
    assert ok.created


def test_strict_policy_requires_every_field(
    owner: Membership, org: Organization, product: Product
) -> None:
    org.validation_policy = ValidationPolicy.STRICT
    org.save(update_fields=["validation_policy"])
    owner.org.refresh_from_db()
    with pytest.raises(InvalidInputError) as exc:
        ingest(actor=owner, request=_request())
    assert {f.field for f in exc.value.fields} == {"email", "address"}
    ok = ingest(
        actor=owner, request=_request(email="asha@example.com", address="12 MG Road, Patna")
    )
    assert ok.created


def test_mid_selects_the_customer_without_matching(owner: Membership, product: Product) -> None:
    customer = resolve_customer(actor=owner, email="asha@example.com").customer
    result = ingest(actor=owner, request=_request(phone=None, mid=customer.mid))
    assert result.communication.customer_id == customer.pk
    with pytest.raises(Exception, match="Customer not found"):
        ingest(actor=owner, request=_request(mid="MID-999999", text="Customer: other"))


def test_identity_conflict_is_recorded_and_refused(owner: Membership, product: Product) -> None:
    resolve_customer(actor=owner, phone="1111111111")
    resolve_customer(actor=owner, email="b@example.com")
    with pytest.raises(IdentityConflictError):
        ingest(actor=owner, request=_request(phone="1111111111", email="b@example.com"))
    assert IdentityConflict.objects.count() == 1 and Communication.objects.count() == 0


def test_a_date_of_call_that_is_already_today_east_of_utc_is_accepted(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 20:00 UTC on 30 October is 01:30 on 31 October in India: a call dated
    # the 31st happened today there, so it is not in the future.
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 10, 30, 20, 0, tzinfo=UTC))
    c = ingest(actor=owner, request=_request(date_of_call="2026-10-31")).communication
    assert c.event_date_only and c.event_time == datetime(2026, 10, 31, tzinfo=UTC)
    # The 1st of November has not started anywhere yet.
    with pytest.raises(InvalidInputError, match="future"):
        ingest(
            actor=owner,
            request=_request(text="Customer: Call me next week.", date_of_call="2026-11-01"),
        )


def test_campaign_and_model_validation(owner: Membership, product: Product) -> None:
    with pytest.raises(InvalidInputError, match="future"):
        ingest(actor=owner, request=_request(date_of_call="2099-01-01"))
    with pytest.raises(InvalidInputError, match="Unknown or inactive model"):
        ingest(actor=owner, request=_request(model="oracle"))
    with pytest.raises(InvalidInputError, match="prompt style"):
        ingest(actor=owner, request=_request(prompt_style="direct"))
    with pytest.raises(InvalidInputError, match="Provide a product"):
        ingest(actor=owner, request=_request(product_code=None))
    campaign = Campaign.objects.get(product=product, is_default=True)
    update_campaign(actor=owner, campaign=campaign, status=CampaignStatus.PAUSED)
    with pytest.raises(InvalidInputError, match="paused"):
        ingest(actor=owner, request=_request())
    assert Communication.objects.count() == 0


def test_purge_expired_nulls_text_and_deletes_the_object(
    owner: Membership, org: Organization, product: Product
) -> None:
    org.retention_days = 30
    org.save(update_fields=["retention_days"])
    kept = ingest(actor=owner, request=_request()).communication
    old = ingest(
        actor=owner, request=_request(text="Customer: an older call, send me details")
    ).communication
    Communication.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=31))
    key = old.raw_object_key
    assert purge_expired().communications == 1
    old.refresh_from_db()
    kept.refresh_from_db()
    assert old.text is None and old.raw_object_key == "" and old.text_sha256
    assert not object_exists(key)
    assert kept.text is not None and object_exists(kept.raw_object_key)
    assert purge_expired().communications == 0


def test_read_transcript_limits() -> None:
    assert read_transcript(filename="call.TXT", data="﻿Customer: hi".encode()) == "Customer: hi"
    with pytest.raises(InvalidInputError, match=r"\.txt"):
        read_transcript(filename="call.pdf", data=b"x")
    with pytest.raises(InvalidInputError, match="KiB"):
        read_transcript(filename="call.txt", data=b"x" * (MAX_UPLOAD_BYTES + 1))
    with pytest.raises(InvalidInputError, match="UTF-8"):
        read_transcript(filename="call.txt", data=b"\xff\xfe")
    with pytest.raises(InvalidInputError, match="empty"):
        read_transcript(filename="call.txt", data=b"   \n")


def test_a_campaign_id_wins_over_the_product_named_beside_it(
    owner: Membership, product: Product
) -> None:
    """As before slice 2.4 extracted the lookup: a request naming a campaign is served
    by it, whatever product code or id it also names (attempts require agreement)."""
    campaign = Campaign.objects.get(product=product, is_default=True)

    stored = ingest(
        actor=owner,
        request=_request(product_code="no-such-card", campaign_id=campaign.pk),
    ).communication
    again = ingest(
        actor=owner,
        request=_request(product_code="no-such-card", campaign_id=campaign.pk),
    )

    assert stored.campaign_id == campaign.pk
    assert again.created is False and again.communication.pk == stored.pk
