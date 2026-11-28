"""Masking (ADR-0024): with `mask_pii` on, a new communication is stored with the
submitted phone and email, and every other phone or email, replaced by `[phone]` and
`[email]` in its text, its raw object and its evidence; identity is still resolved from
what was submitted; the hash is the original's, so a resubmission is a replay; review
notes and verdict reasons are stored masked too; an email's text and raw object are
masked and hold no MIME bytes (ADR-0034). With masking off nothing changes."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

import pytest
from django.test import Client

from intentguard.catalog.models import Product
from intentguard.communications.services import IngestRequest, ingest, read_email, with_email
from intentguard.core.objects import get_object
from intentguard.customers.models import IdentityConflict
from intentguard.customers.services import IdentityConflictError, resolve_customer
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership
from intentguard.reviews.services import record_conflict_review, record_review
from support.emails import eml

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

PHONE = "+91 98765 47001"
EMAIL = "masked.person@example.com"
TEXT = (
    f"Agent: Can I reach you on {PHONE} or {EMAIL}? "
    f"Customer: Yes, send me the details to {EMAIL}; my number is 98765 47001."
)
SECRETS = (PHONE, "+919876547001", "9876547001", "98765 47001", EMAIL)


def _masking(owner: Membership, on: bool) -> None:
    """Set on the instance the services read (`actor.org`), as a fresh request would."""
    owner.org.mask_pii = on
    owner.org.save(update_fields=["mask_pii"])


def _request(**overrides: object) -> IngestRequest:
    base: dict[str, object] = {
        "text": TEXT,
        "raw": TEXT.encode("utf-8"),
        "filename": f"call-{PHONE}.txt",  # recordings are often named by number
        "product_code": "gold-card",
        "phone": PHONE,
        "email": EMAIL,
        "full_name": "Masked Person",
    }
    base.update(overrides)
    return IngestRequest(**base)  # type: ignore[arg-type]


def _holds_none(blob: str) -> bool:
    return not any(secret in blob for secret in SECRETS)


def _conflict(owner: Membership, phone: str, email: str) -> IdentityConflict:
    """A phone and an email that belong to two customers, submitted together."""
    resolve_customer(actor=owner, phone=phone)
    resolve_customer(actor=owner, email=email)
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone=phone, email=email)
    return refused.value.conflict


def test_a_masked_ingest_stores_no_identifier_and_still_resolves_and_dedupes(
    owner: Membership, product: Product, owner_client: Client, rendered_logs: RenderedLogs
) -> None:
    _masking(owner, True)

    result = ingest(actor=owner, request=_request())

    comm = result.communication
    assert result.created and comm.masked
    assert comm.text and _holds_none(comm.text)
    assert comm.text.count("[phone]") == 2 and comm.text.count("[email]") == 2
    assert get_object(comm.raw_object_key).decode("utf-8") == comm.text  # the upload replaced
    assert comm.raw_filename == "call-[phone].txt"
    assert comm.text_sha256 == hashlib.sha256(TEXT.encode("utf-8")).hexdigest()
    assert comm.text_chars == len(comm.text)
    # Identity came from the submitted fields, not from the stored text.
    assert resolve_customer(actor=owner, phone=PHONE).customer.pk == comm.customer_id
    assert resolve_customer(actor=owner, email=EMAIL).customer.pk == comm.customer_id
    assert comm.customer.full_name == "Masked Person"

    outcome = process_communication(comm.pk)

    assert outcome.assessment is not None
    comm.refresh_from_db()
    stored = json.dumps(comm.evidence_text) + json.dumps(outcome.assessment.evidence_structure)
    assert _holds_none(stored) and "[phone]" in json.dumps(comm.evidence_text)

    again = ingest(actor=owner, request=_request())

    assert again.created is False and again.communication.pk == comm.pk
    detail = owner_client.get(f"/api/v1/communications/{comm.pk}").json()["data"]
    assert detail["communication"]["masked"] is True and _holds_none(json.dumps(detail))
    assert "[email]" in detail["communication"]["text"]
    quotes = [cue["quote"] for cue in detail["assessment"]["evidence"]["cues"]]
    assert quotes and _holds_none(json.dumps(quotes))
    # The masking path logs nothing of what was submitted either.
    lines = rendered_logs.lines
    assert lines and all(_holds_none(line) for line in lines)


def test_with_masking_off_nothing_changes(owner: Membership, product: Product) -> None:
    _masking(owner, False)

    comm = ingest(actor=owner, request=_request()).communication

    assert comm.masked is False and comm.text == TEXT
    assert get_object(comm.raw_object_key) == TEXT.encode("utf-8")
    assert comm.raw_filename == f"call-{PHONE}.txt"


def test_notes_and_verdict_reasons_are_stored_masked_while_masking_is_on(
    owner: Membership, product: Product
) -> None:
    _masking(owner, True)
    bare = ingest(
        actor=owner,
        request=_request(
            text="Agent: Can you hear me? Customer: Yes.",
            raw=None,
            phone="+91 98765 47002",
            email=None,
        ),
    ).communication
    decision = process_communication(bare.pk).decision
    assert decision is not None and decision.status == "REQUIRES_REVIEW"

    review = record_review(
        actor=owner,
        kind="decide",
        decision_id=decision.pk,
        verdict="interested",
        label="INTERESTED",
        note=f"call back on {PHONE}, or write to {EMAIL}",
    )
    assert review.note == "call back on [phone], or write to [email]"

    conflict = _conflict(owner, "+91 98765 47003", "c1@example.com")
    verdict = record_conflict_review(
        actor=owner,
        conflict_id=conflict.pk,
        verdict="not_actionable",
        survivor_mid=None,
        note=f"ask {EMAIL} first",
    )
    assert verdict.note == "ask [email] first"

    _masking(owner, False)
    other = _conflict(owner, "+91 98765 47004", "c2@example.com")
    plain = record_conflict_review(
        actor=owner,
        conflict_id=other.pk,
        verdict="not_actionable",
        survivor_mid=None,
        note=f"ask {EMAIL} first",
    )
    assert plain.note == f"ask {EMAIL} first"


def test_masking_is_forward_only_across_resubmissions(owner: Membership, product: Product) -> None:
    """A transcript stored before masking was turned on stays as it was, and its
    resubmission under masking is the replay of that row (the hash is the original's);
    a new transcript after the switch is masked."""
    _masking(owner, False)
    before = ingest(actor=owner, request=_request()).communication
    _masking(owner, True)

    replay = ingest(actor=owner, request=_request())
    fresh = ingest(
        actor=owner, request=_request(text=TEXT + " Thanks.", raw=None, filename="later.txt")
    ).communication

    assert replay.created is False and replay.communication.pk == before.pk
    assert replay.communication.text == TEXT and replay.communication.masked is False
    assert fresh.masked is True and _holds_none(fresh.text or "")


def test_a_masked_email_keeps_its_text_and_raw_object_masked_and_no_mime(
    owner: Membership, product: Product
) -> None:
    """ADR-0034: an email is stored as its extracted text, masked like any other (its
    subject included), and its raw object is that masked text: no header, boundary or
    encoded part of the file, which masking could not read through."""
    _masking(owner, True)
    body = (
        f"Yes, write to {EMAIL} or call {PHONE}.\n\n"
        "On Tue, 17 Nov 2026 at 09:00, Offers <offers@bank.example> wrote:\n"
        f"> Dear {EMAIL}, an offer\n"
    )
    data = eml(
        body,
        sender=f"Masked Person <{EMAIL}>",
        subject=f"Call me on {PHONE}",
        cte="base64",
        attachments=[("card.pdf", f"%PDF {EMAIL}".encode())],
    )
    request = with_email(
        IngestRequest(product_code="gold-card", filename=f"reply-{PHONE}.eml"),
        read_email(filename="reply.eml", data=data),
    )

    comm = ingest(actor=owner, request=request).communication

    assert comm.masked and comm.text is not None and _holds_none(comm.text)
    assert comm.text == "Subject: Call me on [phone]\n\nYes, write to [email] or call [phone]."
    raw = get_object(comm.raw_object_key)
    assert raw == comm.text.encode("utf-8") and _holds_none(raw.decode("utf-8"))
    for mime in (b"Content-Type", b"MIME-Version", b"boundary", b"Message-ID", b"base64", b"PDF"):
        assert mime not in raw, mime
    assert comm.raw_filename == "reply-[phone].eml" and comm.raw_content_type == "text/plain"
    assert resolve_customer(actor=owner, email=EMAIL).customer.pk == comm.customer_id
