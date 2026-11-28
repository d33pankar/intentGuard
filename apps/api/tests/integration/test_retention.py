"""EC5 (ADR-0024): after an organization's retention window the transcript text, every
evidence snippet and the raw objects are gone, on the local folder and on S3, while what
the window leaves (hashes, metadata, assessments, decisions, reviews, labelled examples,
annotation tasks, annotations and their notes, contact history, current state, shadow
assessments) is byte-identical; the shadow assessments' evidence text goes with the rest
(ADR-0032); an email's subject and reply and a form's answers go too (ADR-0034); an
annotation item whose text went is unavailable (ADR-0029); a second run changes nothing;
rows inside the window and organizations without a window are untouched; a raw object
whose delete failed is deleted by the next run; every batch has its audit row."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest
from django.db import connection
from django.test import Client
from django.utils import timezone
from pytest_django import Settings

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import create_product
from intentguard.communications import services as communication_services
from intentguard.communications.models import Batch, BatchRecord, Communication, IngestedFile
from intentguard.communications.services import (
    BatchDefaults,
    IngestRequest,
    connect_purge_receiver,
    form_submission,
    ingest,
    mark_record_failed,
    purge_expired,
    read_email,
    retention,
    text_purged,
    upload_batch,
    with_email,
)
from intentguard.communications.services.discovery import discover
from intentguard.core import objects
from intentguard.customers.models import IdentityConflict
from intentguard.customers.services import IdentityConflictError, resolve_customer
from intentguard.datasets.apps import PURGE_RECEIVER
from intentguard.datasets.models import AnnotationItem, AnnotationTask
from intentguard.datasets.services import (
    TaskSelection,
    close_task,
    create_task,
    record_annotation,
)
from intentguard.datasets.services.annotation import on_text_purged
from intentguard.decisions.models import Decision
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization
from intentguard.reviews.services import record_conflict_review, record_review
from support.batches import drain, jsonl, record, zip_bytes
from support.contacts import at, row, submit
from support.db import columns_holding, db_fingerprint
from support.emails import eml
from support.llm import Provider, completion, consent, credential, llm_model
from support.models import promoted
from support.shadow import model_cache, run_shadow_jobs, shadowed_candidate
from support.storage import object_store, objects_holding

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

# One lower-case token, so it stays whole through normalization and tokenizing; put
# together here so no source line holds it.
CANARY = "quokka" + "lantern" + "4431"
NOTE = "decided from the review queue"  # review notes are kept (question 16): no canary
# Annotation notes are kept too (ADR-0029): no canary in them either.
ANNOTATION_NOTE = "sounded keen on the details"
KEPT_TABLES = (
    "communications_assessment",
    "communications_shadowassessment",
    "decisions_decision",
    "decisions_decisioninput",
    "reviews_review",
    "datasets_labeledexample",
    "datasets_annotationtask",
    "datasets_annotation",
    "datasets_adjudication",
    "contacts_contactattempt",
    "customers_customer",
    "customers_customeridentifier",
    "decisions_current",
    "customer_campaign_status",
)
PHONES = ("+91 98765 45001", "+91 98765 45002", "+91 98765 45003")


@pytest.fixture(params=["filesystem", "moto"])
def backend(
    request: pytest.FixtureRequest,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[str]:
    with object_store(request.param, settings, monkeypatch, tmp_path):
        yield str(request.param)


@dataclass
class World:
    owner: Membership
    org: Organization
    old: list[Communication]  # received 31 days ago, scored, one reviewed
    fresh: Communication  # inside the window
    keys: list[str]  # the old rows' raw object keys
    conflict: IdentityConflict  # resolved, 31 days old
    open_conflict: IdentityConflict  # open, kept
    batch: Batch  # a zip batch staged 31 days ago: one record pending, one failed
    task: AnnotationTask  # over the three calls; the interested one annotated once


def _ingest(owner: Membership, text: str, phone: str, filename: str) -> Communication:
    request = IngestRequest(
        text=text,
        raw=text.encode("utf-8"),
        filename=filename,
        product_code="gold-card",
        phone=phone,
        metadata={"batch": "retention"},
    )
    return ingest(actor=owner, request=request).communication


def _score(communication: Communication) -> Decision:
    outcome = process_communication(communication.pk)
    assert outcome.decision is not None, outcome
    return outcome.decision


def _conflict(owner: Membership, phone: str, email: str) -> IdentityConflict:
    resolve_customer(actor=owner, email=email)
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone=phone, email=email)
    return refused.value.conflict


@pytest.fixture
def world(
    backend: str,
    owner: Membership,
    product: Product,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> World:
    org = owner.org
    org.retention_days = 30
    org.save(update_fields=["retention_days"])
    # A candidate shadows every call (ADR-0032): its quotes hold the canary too.
    model_cache(monkeypatch, tmp_path)
    shadowed_candidate(owner, Campaign.objects.get(product=product, is_default=True), tmp_path)
    interested = _ingest(
        owner,
        f"Customer: Yes, send me the details about {CANARY}. I'm interested.",
        PHONES[0],
        f"call-{CANARY}-1.txt",
    )
    _score(interested)
    bare = _ingest(
        owner, f"Agent: Can you hear me about {CANARY}? Customer: Yes.", PHONES[1], f"{CANARY}.txt"
    )
    in_review = _score(bare)
    assert in_review.status == "REQUIRES_REVIEW"
    record_review(
        actor=owner,
        kind="decide",
        decision_id=in_review.pk,
        verdict="interested",
        label="INTERESTED",
        note=NOTE,
    )
    submit(owner, [row("ret-1", phone=PHONES[0], outcome="connected", occurred_at=at(1))])
    conflict = _conflict(owner, PHONES[0], "resolved@example.com")
    record_conflict_review(
        actor=owner, conflict_id=conflict.pk, verdict="different_customers", survivor_mid=None
    )
    open_conflict = _conflict(owner, PHONES[1], "open@example.com")
    # Inside the window: no canary, so the scan below proves the old rows alone held it.
    fresh = _ingest(owner, "Customer: Yes, send me the details please.", PHONES[2], "fresh.txt")
    _score(fresh)
    # An annotation task over the three calls, with one reading and its note (ADR-0029).
    task = create_task(
        actor=owner,
        name="retention calls",
        instructions="",
        label_rule="wts-label-rule-1",
        selection=TaskSelection(sample_size=3),
    )
    first = AnnotationItem.objects.get(task=task, communication=interested)
    record_annotation(
        actor=owner, task_id=task.pk, item_id=first.pk, label="INTERESTED", note=ANNOTATION_NOTE
    )
    assert set(run_shadow_jobs()) == {"scored"}
    then = timezone.now() - timedelta(days=31)
    old = [interested, bare]
    Communication.objects.filter(pk__in=[c.pk for c in old]).update(created_at=then)
    IdentityConflict.objects.filter(pk=conflict.pk).update(created_at=then)
    keys = [Communication.objects.get(pk=c.pk).raw_object_key for c in old]
    assert all(keys)
    # A batch staged and never finished: its records keep their text until the window.
    batch = upload_batch(
        actor=owner,
        filename=f"{CANARY}.zip",
        data=zip_bytes(
            {
                f"{CANARY}-1.txt": f"Customer: Yes, tell me about {CANARY}.",
                f"{CANARY}-2.txt": f"Customer: No, not {CANARY}.",
            }
        ),
        defaults=BatchDefaults(),
    )
    _pending, failed = BatchRecord.objects.filter(batch=batch).order_by("position")
    mark_record_failed(failed.pk, "OperationalError: SQLSTATE 08006", attempt=4)
    Batch.objects.filter(pk=batch.pk).update(created_at=then)
    BatchRecord.objects.filter(batch=batch).update(created_at=then)
    return World(owner, org, old, fresh, keys, conflict, open_conflict, batch, task)


def _purged_events() -> list[AuditEvent]:
    return list(AuditEvent.objects.filter(action="retention.purged").order_by("created_at", "id"))


def test_after_window_text_and_objects_are_gone_and_decisions_remain(
    owner_client: Client, world: World
) -> None:
    kept_before = db_fingerprint(*KEPT_TABLES)
    assert columns_holding(CANARY)  # the canary is stored to begin with
    shadowed = Communication.objects.get(pk=world.old[0].pk).evidence_text
    assert any(key.startswith("shadow:") and CANARY in str(text) for key, text in shadowed.items())
    assert objects_holding(CANARY.encode("utf-8")) and all(map(objects.object_exists, world.keys))

    report = purge_expired()

    assert (report.communications, report.conflicts, report.batch_records) == (2, 1, 2)
    assert (report.objects_deleted, report.objects_pending) == (2, 0)
    assert columns_holding(CANARY) == []
    assert objects_holding(CANARY.encode("utf-8")) == []
    assert not any(map(objects.object_exists, world.keys))
    assert db_fingerprint(*KEPT_TABLES) == kept_before
    for before in world.old:
        after = Communication.objects.get(pk=before.pk)
        assert after.text is None and after.evidence_text == {} and after.text_purged_at
        assert (after.raw_object_key, after.raw_filename, after.raw_object_pending_delete) == (
            "",
            "",
            "",
        )
        assert (after.text_sha256, after.text_chars, after.metadata, after.status) == (
            before.text_sha256,
            before.text_chars,
            {"batch": "retention"},
            "scored",
        )
    fresh = Communication.objects.get(pk=world.fresh.pk)
    assert fresh.text and fresh.evidence_text and fresh.text_purged_at is None
    conflict = IdentityConflict.objects.get(pk=world.conflict.pk)
    assert conflict.submitted == {"redacted": True} and conflict.submitted_redacted_at
    kept = IdentityConflict.objects.get(pk=world.open_conflict.pk)
    assert kept.submitted.get("phone") and kept.submitted_redacted_at is None

    detail = owner_client.get(f"/api/v1/communications/{world.old[0].pk}").json()["data"]
    communication = detail["communication"]
    assert communication["has_text"] is False and communication["text"] is None
    assert communication["text_purged_at"] and communication["masked"] is False
    evidence = detail["assessment"]["evidence"]
    assert evidence["redacted"] is True and evidence["excerpt"] == ""
    assert evidence["cues"] and all(cue["quote"] == "" for cue in evidence["cues"])
    assert evidence["verdict"] and detail["decision"]["status"] == "DECIDED"

    # The staged batch: the pending record can no longer be ingested, the failed one
    # can no longer be retried, and neither holds text or a name.
    batch = Batch.objects.get(pk=world.batch.pk)
    assert batch.source_name == ""
    staged = BatchRecord.objects.filter(batch=batch).order_by("position")
    assert [(r.outcome, r.payload, r.member) for r in staged] == [
        ("cancelled", None, ""),
        ("failed", None, ""),
    ]
    assert staged[0].error_code == "purged"

    # The annotation items of the purged calls can no longer be read; the fresh one can.
    states = dict(
        AnnotationItem.objects.filter(task=world.task).values_list("communication_id", "state")
    )
    assert states == {
        world.old[0].pk: "unavailable",
        world.old[1].pk: "unavailable",
        world.fresh.pk: "open",
    }

    events = _purged_events()
    assert [(e.context["kind"], e.context["count"]) for e in events] == [
        ("communications", 2),
        ("identity_conflicts", 1),
        ("batch_records", 2),
        ("batches", 1),
    ]
    assert {(e.actor_kind, e.actor_display, e.subject_label) for e in events} == {
        ("system", "retention", world.org.slug)
    }
    assert all(e.context["retention_days"] == 30 and e.context["cutoff"] for e in events)
    assert CANARY not in json.dumps([e.context for e in events])


def test_a_canary_in_a_subject_a_reply_and_a_form_answer_survives_nowhere(
    backend: str, owner: Membership, product: Product
) -> None:
    """ADR-0034: an email's subject and reply and a form's answers live in the text the
    purge empties, never in `metadata` or the interaction ref, which it keeps; so does an
    email staged in a batch, its member name included."""
    org = owner.org
    org.retention_days = 30
    org.save(update_fields=["retention_days"])
    email = ingest(
        actor=owner,
        request=with_email(
            IngestRequest(product_code="gold-card", filename=f"{CANARY}.eml"),
            read_email(
                filename="reply.eml",
                data=eml(f"Yes, send the {CANARY} details.", subject=f"About {CANARY}"),
            ),
        ),
    ).communication
    _score(email)
    form = ingest(
        actor=owner,
        request=IngestRequest(
            form=form_submission(
                rating=5,
                max_rating=5,
                answers=[(f"Did you like {CANARY}?", f"Yes, {CANARY} was great.")],
                comment="",
            ),
            channel="form",
            product_code="gold-card",
            phone=PHONES[0],
        ),
    ).communication
    _score(form)
    staged = upload_batch(
        actor=owner,
        filename="mail.zip",
        data=zip_bytes(
            {
                f"{CANARY}.eml": eml(
                    f"Tell me about {CANARY}.", subject=f"{CANARY} plan", message_id="<c@x>"
                )
            }
        ),
        defaults=BatchDefaults(product_code="gold-card"),
    )
    then = timezone.now() - timedelta(days=31)
    Communication.objects.filter(pk__in=[email.pk, form.pk]).update(created_at=then)
    Batch.objects.filter(pk=staged.pk).update(created_at=then)
    BatchRecord.objects.filter(batch=staged).update(created_at=then)
    assert {"communications_communication.text", "communications_batchrecord.payload"} <= set(
        columns_holding(CANARY)
    )
    assert objects_holding(CANARY.encode("utf-8"))

    report = purge_expired()

    assert (report.communications, report.batch_records) == (2, 1)
    assert columns_holding(CANARY) == []
    assert objects_holding(CANARY.encode("utf-8")) == []
    kept = {c.pk: c for c in Communication.objects.filter(pk__in=[email.pk, form.pk])}
    assert kept[email.pk].metadata == {"email": {"attachments": 0, "quoted_lines": 0}}
    assert kept[email.pk].interaction_ref.startswith("msgid:")
    assert kept[form.pk].form_rating == 5


def test_second_run_changes_nothing(world: World) -> None:
    purge_expired()
    tables = (
        *KEPT_TABLES,
        "communications_communication",
        "customers_identityconflict",
        "datasets_annotationitem",
    )
    before = db_fingerprint(*tables, "audit_auditevent")

    report = purge_expired()

    assert report == communication_services.PurgeReport()
    assert db_fingerprint(*tables, "audit_auditevent") == before


def test_rows_inside_the_window_and_orgs_without_retention_are_untouched(
    world: World,
) -> None:
    other_user = User.objects.create_user(email="keeper@example.com", password="x" * 12)
    other = create_organization(name="Keeper", slug="keeper", owner=other_user)
    other.retention_days = None
    other.save(update_fields=["retention_days"])
    keeper = Membership.objects.get(org=other, user=other_user)
    create_product(actor=keeper, code="gold-card", name="Gold Card")  # with its Default campaign
    kept = _ingest(keeper, f"Customer: Yes, send the {CANARY} details.", "+91 98765 45009", "k.txt")
    Communication.objects.filter(pk=kept.pk).update(created_at=timezone.now() - timedelta(days=400))

    dry = purge_expired(dry_run=True)
    assert (dry.communications, dry.conflicts, dry.objects_pending) == (2, 1, 0)
    assert Communication.objects.filter(text_purged_at__isnull=False).count() == 0

    report = purge_expired(only=world.org)

    assert report.communications == 2
    assert Communication.objects.get(pk=kept.pk).text is not None
    assert Communication.objects.get(pk=world.fresh.pk).text is not None
    assert "communications_communication.text" in columns_holding(CANARY)  # the keeper's


def test_failed_object_delete_is_retried(
    world: World, monkeypatch: pytest.MonkeyPatch, rendered_logs: RenderedLogs
) -> None:
    real_delete = objects.delete_object
    failing_key = world.keys[0]

    def delete_once_failing(key: str) -> None:
        if key == failing_key and not getattr(delete_once_failing, "failed", False):
            delete_once_failing.failed = True  # type: ignore[attr-defined]
            raise OSError("bucket said no")
        real_delete(key)

    monkeypatch.setattr(retention, "delete_object", delete_once_failing)

    first = purge_expired()

    assert (first.communications, first.objects_deleted, first.objects_pending) == (2, 1, 1)
    parked = Communication.objects.get(pk=world.old[0].pk)
    assert parked.raw_object_pending_delete == failing_key and parked.raw_object_key == ""
    assert parked.text is None and objects.object_exists(failing_key)
    assert not objects.object_exists(world.keys[1])
    lines = rendered_logs.lines
    assert any("raw_object_delete_failed" in line for line in lines)
    assert not any(CANARY in line or "bucket said no" in line for line in lines)

    second = purge_expired()

    assert (second.communications, second.objects_deleted, second.objects_pending) == (0, 1, 0)
    assert Communication.objects.get(pk=world.old[0].pk).raw_object_pending_delete == ""
    assert not objects.object_exists(failing_key)


def test_every_batch_has_its_audit_row(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retention, "PURGE_BATCH", 1)

    report = purge_expired()

    assert report.communications == 2 and report.batch_records == 2
    assert [(e.context["kind"], e.context["count"]) for e in _purged_events()] == [
        ("communications", 1),
        ("communications", 1),
        ("identity_conflicts", 1),
        ("batch_records", 1),
        ("batch_records", 1),
        ("batches", 1),
    ]


def test_a_parked_object_is_deleted_even_after_the_window_is_cleared(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key parked by a failed delete is retried for any organization that has one,
    window or not: the row says purged, so the object must go."""
    failing_key = world.keys[0]

    def refuse(key: str) -> None:
        if key == failing_key:
            raise OSError("bucket said no")
        objects.delete_object(key)

    monkeypatch.setattr(retention, "delete_object", refuse)
    assert purge_expired().objects_pending == 1
    monkeypatch.setattr(retention, "delete_object", objects.delete_object)
    world.org.retention_days = None
    world.org.save(update_fields=["retention_days"])

    report = purge_expired()

    assert (report.communications, report.objects_deleted, report.objects_pending) == (0, 1, 0)
    assert not objects.object_exists(failing_key)
    assert Communication.objects.get(pk=world.old[0].pk).raw_object_pending_delete == ""


def test_the_canary_scan_covers_every_text_like_column_type() -> None:
    """`columns_holding` reads text, varchar and json columns; no other text-like type
    may appear in the schema without joining that list."""
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT DISTINCT data_type FROM information_schema.columns "
            "WHERE table_schema = 'public'"
        )
        types = {row[0] for row in cursor.fetchall()}
    assert not types & {"character", "citext", "xml", "tsvector", "name"}, types


# ---- the inbox (ADR-0027) ---------------------------------------------------------------------


@pytest.fixture
def inbox(backend: str, owner: Membership, org: Organization, product: Product) -> Organization:
    org.retention_days = 30
    org.inbox_enabled = True
    org.save(update_fields=["retention_days", "inbox_enabled"])
    return org


def _drop(org: Organization, name: str, text: str = "Customer: Yes, tell me more.") -> str:
    key = f"{org.inbox_prefix}{name}"
    objects.put_object(key, jsonl([record(1, text=text)]))
    return key


def _discover(org: Organization) -> None:
    discover(org.pk, now=timezone.now() + timedelta(minutes=5))
    for batch in Batch.objects.filter(org=org, status="processing"):
        drain(batch)


def test_inbox_files_and_their_names_go_after_the_window(inbox: Organization) -> None:
    key = _drop(inbox, f"{CANARY}-calls.jsonl", f"Customer: Yes, tell me about {CANARY}.")
    _discover(inbox)
    assert "communications_ingestedfile.name" in columns_holding(CANARY)
    month_later = timezone.now() + timedelta(days=31)

    report = purge_expired(now=month_later)

    assert (report.inbox_files, report.file_names) == (1, 1)
    assert not objects.object_exists(key)
    assert objects_holding(CANARY.encode("utf-8")) == [] and columns_holding(CANARY) == []
    row = IngestedFile.objects.get(org=inbox)
    assert row.name == "" and row.key_sha256  # the version is still known
    kinds = [(e.context["kind"], e.context["count"]) for e in _purged_events()]
    assert ("inbox_files", 1) in kinds and ("ingested_files", 1) in kinds
    assert purge_expired(now=month_later) == communication_services.PurgeReport()


def test_inbox_files_inside_the_window_stay(inbox: Organization) -> None:
    key = _drop(inbox, "calls.jsonl")
    _discover(inbox)

    dry = purge_expired(dry_run=True)
    report = purge_expired()

    assert (dry.inbox_files, dry.file_names) == (report.inbox_files, report.file_names) == (0, 0)
    assert objects.object_exists(key)
    assert IngestedFile.objects.get(org=inbox).name == "calls.jsonl"


def test_an_unread_inbox_file_waits_for_discovery_while_the_inbox_is_on(
    inbox: Organization,
) -> None:
    """While the inbox is on, discovery reads a file before retention may take it; once
    it is off, a file never read ages from its arrival."""
    key = _drop(inbox, "unread.jsonl")  # never discovered
    month_later = timezone.now() + timedelta(days=31)

    assert purge_expired(now=month_later).inbox_files == 0
    assert objects.object_exists(key)

    inbox.inbox_enabled = False
    inbox.save(update_fields=["inbox_enabled"])
    dry = purge_expired(now=month_later, dry_run=True)
    assert dry.inbox_files == purge_expired(now=month_later).inbox_files == 1
    assert not objects.object_exists(key)


def test_a_copy_that_kept_an_old_time_ages_from_its_arrival(
    inbox: Organization, backend: str, tmp_path: Path
) -> None:
    """A copy may keep a modification time from long before it arrived; a folder's file
    ages from the later of its modification and status-change times, so it is not taken
    at once. Only a folder lets a test set a file's time."""
    if backend != "filesystem":
        pytest.skip("S3 stamps an object with the time it was put")
    inbox.inbox_enabled = False
    inbox.save(update_fields=["inbox_enabled"])
    key = _drop(inbox, "copied.jsonl")
    long_ago = (timezone.now() - timedelta(days=40)).timestamp()
    os.utime(tmp_path / key, (long_ago, long_ago))

    assert purge_expired().inbox_files == 0
    assert objects.object_exists(key)


def test_a_failed_inbox_delete_is_logged_without_the_name(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch, rendered_logs: RenderedLogs
) -> None:
    key = _drop(inbox, f"{CANARY}.jsonl")
    _discover(inbox)

    def refuse(info: objects.ObjectInfo) -> None:
        if info.key == key:
            raise OSError(f"cannot delete {info.key}")
        objects.delete_listed(info)

    monkeypatch.setattr(retention, "delete_listed", refuse)

    report = purge_expired(now=timezone.now() + timedelta(days=31))

    assert report.inbox_files == 0 and objects.object_exists(key)
    lines = rendered_logs.lines
    assert any("inbox_file_delete_failed" in line for line in lines)
    assert not any(CANARY in line for line in lines)
    monkeypatch.setattr(retention, "delete_listed", objects.delete_listed)
    assert purge_expired(now=timezone.now() + timedelta(days=31)).inbox_files == 1


def test_one_inbox_that_cannot_be_listed_leaves_the_others_purged(
    inbox: Organization,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    rendered_logs: RenderedLogs,
) -> None:
    """An inbox that cannot be listed (a broken store, a folder that cannot be read) is
    logged by the error's type, never its message, and the next organization is still
    purged."""
    other = create_organization(name="Beta", slug="beta", owner=user)
    other.retention_days = 30
    other.save(update_fields=["retention_days"])
    kept = _drop(inbox, "calls.jsonl")
    gone = _drop(other, "calls.jsonl")
    real = objects.iter_objects

    def listing(prefix: str) -> Iterator[objects.ObjectInfo]:
        if prefix == inbox.inbox_prefix:
            raise PermissionError(f"[Errno 13] Permission denied: '{prefix}{CANARY}.jsonl'")
        return real(prefix)

    monkeypatch.setattr(retention, "iter_objects", listing)
    inbox.inbox_enabled = False  # both unread: aged from their arrival
    inbox.save(update_fields=["inbox_enabled"])

    report = purge_expired(now=timezone.now() + timedelta(days=31))

    assert report.inbox_files == 1
    assert objects.object_exists(kept) and not objects.object_exists(gone)
    lines = rendered_logs.lines
    assert any("inbox_purge_failed" in line and "PermissionError" in line for line in lines)
    assert not any(CANARY in line for line in lines)


def test_a_failing_receiver_never_stops_the_purge(
    owner: Membership,
    product: Product,
    rendered_logs: RenderedLogs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`text_purged` is sent robustly, in a savepoint the purge holds: when the receiver
    fails, both organizations' texts are purged all the same, and the log names the
    failure by type, never by its message."""
    from intentguard.datasets.services import annotation as annotation_services

    other_user = User.objects.create_user(email="second-org@example.com", password="x" * 12)
    other = create_organization(name="Second", slug="second", owner=other_user)
    second = Membership.objects.select_related("org", "user").get(org=other)
    create_product(actor=second, code="gold-card", name="Gold Card")
    for member, phone in ((owner, "+91 98765 45101"), (second, "+91 98765 45102")):
        _ingest(member, f"Customer: Yes, the {CANARY} plan please.", phone, "c.txt")
    Organization.objects.update(retention_days=30)
    Communication.objects.update(created_at=timezone.now() - timedelta(days=31))

    def failing(*_: object, **__: object) -> int:
        raise RuntimeError(f"receiver down near {CANARY}")

    monkeypatch.setattr(annotation_services, "mark_purged_unavailable", failing)

    report = purge_expired()

    assert report.communications == 2
    assert list(Communication.objects.values_list("text", flat=True)) == [None, None]
    failures = rendered_logs.named("text_purged_receiver_failed")
    assert len(failures) == 2 and {f["error_type"] for f in failures} == {"RuntimeError"}
    assert CANARY not in rendered_logs.text and "receiver down" not in rendered_logs.text


def _purged_calls_in_a_task(owner: Membership) -> AnnotationTask:
    """Two calls past a 30-day window, both items of one open task."""
    owner.org.retention_days = 30
    owner.org.save(update_fields=["retention_days"])
    for n, phone in enumerate(PHONES[:2]):
        _ingest(owner, f"Customer: Yes, the {CANARY} plan please, call {n}.", phone, f"c{n}.txt")
    task = create_task(
        actor=owner,
        name="purged calls",
        instructions="",
        label_rule="wts-label-rule-1",
        selection=TaskSelection(sample_size=2),
    )
    Communication.objects.update(created_at=timezone.now() - timedelta(days=31))
    return task


def test_a_receiver_in_its_own_savepoint_fails_alone(
    owner: Membership, product: Product, rendered_logs: RenderedLogs
) -> None:
    """A receiver connected by `connect_purge_receiver` runs first, writes, then makes a
    database error. Its savepoint takes its own write back; the datasets receiver after
    it still runs and its writes are kept; the purge goes on."""
    task = _purged_calls_in_a_task(owner)

    def failing(*_: object, communication_ids: list[uuid.UUID], **__: object) -> None:
        Communication.objects.filter(pk__in=communication_ids).update(masked=True)
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 / 0")

    text_purged.disconnect(dispatch_uid=PURGE_RECEIVER)
    connect_purge_receiver(failing, dispatch_uid="test-failing-receiver")
    connect_purge_receiver(on_text_purged, dispatch_uid=PURGE_RECEIVER)
    try:
        report = purge_expired()
    finally:
        text_purged.disconnect(dispatch_uid="test-failing-receiver")

    assert report.communications == 2
    assert list(Communication.objects.values_list("text", "masked")) == [(None, False)] * 2
    assert set(AnnotationItem.objects.filter(task=task).values_list("state", flat=True)) == {
        "unavailable"
    }
    assert [(e.context["kind"], e.context["count"]) for e in _purged_events()] == [
        ("communications", 2)
    ]
    failures = rendered_logs.named("text_purged_receiver_failed")
    assert [(str(f["receiver"]).rsplit(".", 1)[-1], f["error_type"]) for f in failures] == [
        ("failing", "DataError")
    ]


def test_a_receiver_that_breaks_the_transaction_never_stops_the_purge(
    owner: Membership, product: Product, rendered_logs: RenderedLogs
) -> None:
    """A receiver connected without `connect_purge_receiver` makes a database error with
    no savepoint of its own, which leaves the transaction aborted. The purge rolls back
    its savepoint around the receivers, so the texts go, the batch keeps its audit row,
    the failure is logged by type alone, and the datasets receiver's writes go with the
    savepoint: the items stay open until a close finds their text gone."""
    task = _purged_calls_in_a_task(owner)

    def breaking(*_: object, **__: object) -> None:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 / 0")

    text_purged.connect(breaking, dispatch_uid="test-breaking-receiver")
    try:
        report = purge_expired()
    finally:
        text_purged.disconnect(dispatch_uid="test-breaking-receiver")

    assert report.communications == 2
    assert list(Communication.objects.values_list("text", flat=True)) == [None, None]
    assert [(e.context["kind"], e.context["count"]) for e in _purged_events()] == [
        ("communications", 2)
    ]
    failures = rendered_logs.named("text_purged_receiver_failed")
    assert [(str(f["receiver"]).rsplit(".", 1)[-1], f["error_type"]) for f in failures] == [
        ("breaking", "DataError")
    ]
    assert "division by zero" not in rendered_logs.text
    items = AnnotationItem.objects.filter(task=task)
    assert set(items.values_list("state", flat=True)) == {"open"}
    close_task(actor=owner, task_id=task.pk)
    assert set(items.values_list("state", flat=True)) == {"unavailable"}


@pytest.mark.usefixtures("llm_enabled", "llm_calls_allowed")
def test_an_llms_rationale_and_quotes_go_with_the_text(
    owner: Membership, product: Product, provider: Provider
) -> None:
    """ADR-0036: an LLM's rationale and its grounded quotes are text, kept beside the
    communication with its evidence (schema 3), never on the assessment row or the call
    row; the purge removes them with the transcript and keeps the structure."""
    org = owner.org
    org.retention_days = 30
    org.save(update_fields=["retention_days"])
    consent(owner)
    promoted(owner, llm_model(owner, credential(owner)))
    answer = {
        "label": "INTERESTED",
        "p_interested": 0.9,
        "p_uncertain": 0.05,
        "p_disengaged": 0.05,
        "rationale": f"Asked for the {CANARY} details.",
        "quotes": [f"send me the {CANARY} details"],
    }
    provider.handler = lambda request: httpx.Response(200, json=completion(json.dumps(answer)))
    call = ingest(
        actor=owner,
        request=IngestRequest(
            text=f"Agent: Shall I? Customer: Yes, send me the {CANARY} details.",
            product_code="gold-card",
            phone=PHONES[1],
            model="acme-llm",
        ),
    ).communication
    _score(call)
    assert set(columns_holding(CANARY)) == {
        "communications_communication.text",
        "communications_communication.evidence_text",
    }
    Communication.objects.filter(pk=call.pk).update(created_at=timezone.now() - timedelta(days=31))

    purge_expired()

    assert columns_holding(CANARY) == []
    shown = Communication.objects.get(pk=call.pk).assessments.get().evidence
    assert shown.redacted and shown.llm is not None
    assert shown.llm.rationale == "" and shown.llm.quotes == [] and shown.llm.grounded
