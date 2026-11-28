"""Every channel through the one ingest path (ADR-0034): a call, a chat, an email and a
feedback form are each resolved to a customer, stored once, scored and audited by
`ingest`, with nothing textual in `metadata`, the audit trail or the logs.

An email is its sender's own words: a `.eml` is parsed first, its sender resolves the
customer, its Message-ID's hash is the interaction ref (a resent email is a replay),
and its raw object is the extracted text, never the MIME file. A form is scored on the
customer's answers and comment; a rating alone is refused (question 10)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import (
    BatchDefaults,
    IngestRequest,
    IngestResult,
    form_submission,
    ingest,
    read_email,
    upload_batch,
    with_email,
)
from intentguard.communications.services.ingestion import EmailStoredForAnotherError
from intentguard.core.errors import InvalidInputError
from intentguard.core.objects import get_object
from intentguard.customers.models import Customer
from intentguard.customers.services import resolve_customer
from intentguard.decisions.services import process_communication
from intentguard.domain.email_text import message_ref
from intentguard.domain.feedback import FormSubmission
from intentguard.domain.text import MAX_TRANSCRIPT_CHARS
from intentguard.orgs.models import Membership
from support.batches import drain, outcomes, zip_bytes
from support.emails import (
    AGENT_WORDS,
    GMAIL_OWN,
    GMAIL_REPLY,
    MESSAGE_ID,
    OUTLOOK_OWN,
    OUTLOOK_REPLY,
    SENDER,
    eml,
)

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

SUBJECT_WORDS = "Zanzibar card question"


def _email(owner: Membership, data: bytes, **overrides: object) -> IngestResult:
    """A `.eml` as the upload endpoint submits it."""
    base = IngestRequest(product_code="gold-card", filename="reply.eml", **overrides)  # type: ignore[arg-type]
    request = with_email(base, read_email(filename="reply.eml", data=data))
    return ingest(actor=owner, request=request)


def _form(**overrides: object) -> FormSubmission:
    values: dict[str, object] = {
        "rating": 4,
        "max_rating": 5,
        "answers": [
            ("Would you like our amazing premium offer?", "Yes, I'm interested, send details."),
            ("Anything else?", ""),
        ],
        "comment": "Call me after six.",
    }
    values.update(overrides)
    return form_submission(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize("channel", ["call", "chat"])
def test_a_call_and_a_chat_are_their_text(
    owner: Membership, product: Product, channel: str
) -> None:
    text = "Agent: Hello. Customer: Yes, I'm very interested, sign me up."
    comm = ingest(
        actor=owner,
        request=IngestRequest(
            text=text, channel=channel, product_code="gold-card", phone="+91 98765 40001"
        ),
    ).communication

    assert (comm.channel, comm.text, comm.metadata) == (channel, text, {})
    outcome = process_communication(comm.pk)
    assert outcome.assessment is not None and outcome.decision is not None


def test_an_email_is_its_reply_its_sender_and_its_date(owner: Membership, product: Product) -> None:
    result = _email(owner, eml(GMAIL_REPLY, attachments=[("offer.pdf", b"%PDF-1.7 x")]))

    comm = result.communication
    assert result.created and comm.channel == "email"
    assert comm.text == GMAIL_OWN and AGENT_WORDS not in comm.text
    assert comm.event_time == datetime(2026, 11, 17, 4, 45, tzinfo=UTC)
    assert comm.event_date_only is False
    assert comm.interaction_ref == message_ref(MESSAGE_ID, SENDER)
    assert comm.metadata == {"email": {"attachments": 1, "quoted_lines": 3}}
    assert (comm.email_attachments, comm.email_quoted_lines) == (1, 3)
    # The raw object is the extracted text: no header, boundary or attachment of the file.
    assert get_object(comm.raw_object_key) == GMAIL_OWN.encode("utf-8")
    assert comm.raw_content_type == "text/plain" and comm.raw_filename == "reply.eml"
    assert resolve_customer(actor=owner, email=SENDER).customer.pk == comm.customer_id

    outcome = process_communication(comm.pk)

    assert outcome.assessment is not None and outcome.assessment.label == "INTERESTED"
    assert outcome.decision is not None and outcome.decision.inputs.get().channel == "email"


def test_a_fresh_subject_is_scored_with_the_reply(owner: Membership, product: Product) -> None:
    comm = _email(owner, eml("Please send the forms.", subject=SUBJECT_WORDS)).communication
    assert comm.text == f"Subject: {SUBJECT_WORDS}\n\nPlease send the forms."


def test_a_resent_email_is_a_replay(owner: Membership, product: Product) -> None:
    first = _email(owner, eml(GMAIL_REPLY)).communication
    # The same message again, re-encoded and redated by another client: its Message-ID
    # names it, so nothing is written.
    resent = _email(owner, eml(GMAIL_REPLY, cte="base64", date="Wed, 18 Nov 2026 08:00:00 +0000"))
    assert resent.created is False and resent.communication.pk == first.pk

    other = _email(owner, eml("A new question about fees.", message_id="<reply-2@example.com>"))
    assert other.created and other.communication.customer_id == first.customer_id
    assert Communication.objects.filter(channel="email").count() == 2


def test_distinct_emails_never_collapse(owner: Membership, product: Product) -> None:
    """A Message-ID names an email with its sender: two senders' emails that share an id
    are two communications, each of its own customer; and two emails with the same words
    and their own ids are two, since the words are no key of an email with an id."""
    asha = _email(owner, eml("Yes, I am interested.", message_id="<fixed@x>")).communication
    bob = _email(
        owner,
        eml("Remove me from every list.", sender="Bob <bob@example.org>", message_id="<fixed@x>"),
    )
    assert bob.created and bob.communication.customer_id != asha.customer_id
    assert bob.communication.text == "Remove me from every list."

    first = _email(owner, eml("Stop.", subject="Re: offer", message_id="<m1@x>"))
    second = _email(owner, eml("Stop.", subject="Re: offer", message_id="<m2@x>"))
    assert first.created and second.created
    assert first.communication.pk != second.communication.pk
    assert first.communication.idempotency_key != second.communication.idempotency_key


def test_a_resend_naming_another_customer_is_refused(owner: Membership, product: Product) -> None:
    stored = _email(owner, eml(GMAIL_REPLY)).communication
    with pytest.raises(EmailStoredForAnotherError) as refused:
        _email(owner, eml(GMAIL_REPLY), phone="+91 98765 40007")
    assert refused.value.status == 409 and SENDER not in str(refused.value)
    assert [f.field for f in refused.value.fields] == ["interaction_ref"]
    assert Communication.objects.get().pk == stored.pk
    # The sender's own resend, and one naming the sender's customer, are the replay.
    assert _email(owner, eml(GMAIL_REPLY), mid=stored.customer.mid).created is False


def test_the_sender_resolves_the_customer_unless_the_request_names_one(
    owner: Membership, product: Product
) -> None:
    known = resolve_customer(actor=owner, email=SENDER, full_name="Asha Rao").customer

    by_sender = _email(owner, eml(GMAIL_REPLY)).communication
    assert by_sender.customer_id == known.pk

    named = _email(
        owner,
        eml("Different question.", message_id="<reply-3@example.com>"),
        phone="+91 98765 40002",
    ).communication
    assert named.customer_id != known.pk
    assert not named.customer.identifiers.filter(value_normalized=SENDER).exists()


def test_a_given_time_and_reference_win_over_the_headers(
    owner: Membership, product: Product
) -> None:
    comm = _email(
        owner, eml(GMAIL_REPLY), date_of_call="2026-11-10", interaction_ref="crm-4411"
    ).communication
    assert comm.event_time == datetime(2026, 11, 10, tzinfo=UTC) and comm.event_date_only
    assert comm.interaction_ref == "crm-4411"


def test_an_email_dated_in_the_future_or_before_1990_is_refused(
    owner: Membership, product: Product
) -> None:
    ahead = (datetime.now(tz=UTC) + timedelta(days=2)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    with pytest.raises(InvalidInputError) as refused:
        _email(owner, eml(GMAIL_REPLY, date=ahead))
    assert [f.field for f in refused.value.fields] == ["event_time"]
    with pytest.raises(InvalidInputError) as refused:
        _email(owner, eml(GMAIL_REPLY, date="Mon, 01 Jan 0100 00:00:00 +0000"))
    assert [f.field for f in refused.value.fields] == ["file"]
    assert "before 1990" in str(refused.value)
    assert not Communication.objects.exists()


def test_turn_labels_cannot_hide_an_opt_out_in_an_email(
    owner: Membership, product: Product
) -> None:
    prose = "Agent: Sarah handled it. Please stop emailing me. Customer: Asha Rao"
    comm = _email(owner, eml(prose, message_id="<labels@x>")).communication
    pasted = ingest(
        actor=owner,
        request=IngestRequest(
            text=prose, channel="email", product_code="gold-card", phone="+91 98765 40008"
        ),
    ).communication
    for stored in (comm, pasted):
        outcome = process_communication(stored.pk)
        assert outcome.assessment is not None and outcome.assessment.opt_out_detected
        assert outcome.assessment.scored_scope == "whole"


def test_pasted_email_text_keeps_the_reply_and_its_raw_object_is_that_text(
    owner: Membership, product: Product
) -> None:
    request = IngestRequest(
        text=OUTLOOK_REPLY,
        raw=OUTLOOK_REPLY.encode(),  # a .txt upload of the thread
        channel="email",
        product_code="gold-card",
        email=SENDER,
    )
    comm = ingest(actor=owner, request=request).communication
    assert comm.text == OUTLOOK_OWN and get_object(comm.raw_object_key) == OUTLOOK_OWN.encode()

    with pytest.raises(InvalidInputError) as refused:
        ingest(
            actor=owner,
            request=IngestRequest(
                text="> only the quote", channel="email", product_code="gold-card", email=SENDER
            ),
        )
    assert [f.field for f in refused.value.fields] == ["text"]


def test_a_form_is_scored_on_the_customer_answers(owner: Membership, product: Product) -> None:
    comm = ingest(
        actor=owner,
        request=IngestRequest(
            form=_form(), channel="form", product_code="gold-card", phone="+91 98765 40003"
        ),
    ).communication

    assert comm.channel == "form" and comm.text == (
        "Agent: Would you like our amazing premium offer?\n"
        "Customer: Yes, I'm interested, send details.\n"
        "Customer: Call me after six."
    )
    assert comm.metadata == {"form": {"rating": 4, "max_rating": 5, "answers": 1}}
    assert (comm.form_rating, comm.form_max_rating, comm.email_attachments) == (4, 5, None)

    outcome = process_communication(comm.pk)

    assert outcome.assessment is not None and outcome.assessment.scored_scope == "customer"
    assert "premium" not in outcome.assessment.evidence.model_dump_json()


def test_a_form_without_words_is_refused_and_writes_nothing(
    owner: Membership, product: Product
) -> None:
    before = AuditEvent.objects.count()
    with pytest.raises(InvalidInputError) as refused:
        ingest(
            actor=owner,
            request=IngestRequest(
                form=_form(answers=[("How was it?", " ")], comment=""),
                channel="form",
                product_code="gold-card",
                phone="+91 98765 40004",
            ),
        )
    assert [f.field for f in refused.value.fields] == ["form"]
    assert "rating alone" in str(refused.value)
    assert not Communication.objects.exists() and not Customer.objects.exists()
    assert AuditEvent.objects.count() == before


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"text": "Customer: words too"}, "text"),
        ({"channel": "call"}, "channel"),
        ({"metadata": {"note": "free text"}}, "metadata"),
    ],
)
def test_a_form_comes_alone_on_its_channel(
    owner: Membership, product: Product, overrides: dict[str, object], field: str
) -> None:
    values: dict[str, object] = {
        "form": _form(),
        "channel": "form",
        "product_code": "gold-card",
        "phone": "+91 98765 40005",
    }
    values.update(overrides)
    with pytest.raises(InvalidInputError) as refused:
        ingest(actor=owner, request=IngestRequest(**values))  # type: ignore[arg-type]
    assert field in [f.field for f in refused.value.fields]


def test_a_form_out_of_bounds_is_refused_with_its_field() -> None:
    with pytest.raises(InvalidInputError) as refused:
        _form(rating=9, max_rating=5)
    assert [f.field for f in refused.value.fields] == ["form.rating"]


def test_emails_in_a_zip_batch_are_ingested_and_a_resend_is_a_duplicate(
    owner: Membership, product: Product
) -> None:
    data = zip_bytes(
        {
            "mail/reply.eml": eml(GMAIL_REPLY),
            "mail/resent.eml": eml(GMAIL_REPLY, cte="quoted-printable"),
            "mail/blank.eml": eml("> nothing of their own"),
        }
    )
    batch = upload_batch(
        actor=owner,
        filename="mail.zip",
        data=data,
        defaults=BatchDefaults(product_code="gold-card"),
    )
    drain(batch)

    counts = outcomes(batch)
    assert (counts["created"], counts["duplicate"], counts["rejected"]) == (1, 1, 1)
    comm = Communication.objects.get(batch=batch)
    assert comm.channel == "email" and comm.text == GMAIL_OWN
    assert comm.metadata == {"email": {"attachments": 0, "quoted_lines": 3}}
    assert get_object(comm.raw_object_key) == GMAIL_OWN.encode()
    assert resolve_customer(actor=owner, email=SENDER).customer.pk == comm.customer_id
    blank = batch.records.get(member="mail/blank.eml")
    assert blank.error == (
        "The member cannot be read as an email: the email holds no words of the sender's "
        "own (only quoted text)"
    )


def test_an_email_names_its_product_in_its_subject_never_its_body(
    owner: Membership, product: Product
) -> None:
    """The product a batch leaves open is read from the subject (an outbound campaign
    mail's, which a reply echoes): the body is the sender's to write."""
    data = zip_bytes(
        {
            "named.eml": eml("Yes please.", subject="Re: Your Gold Card offer"),
            "body.eml": eml(
                "Put me on the gold-card campaign, the Gold Card one.",
                subject="Re: hello",
                message_id="<body@x>",
            ),
        }
    )
    batch = upload_batch(actor=owner, filename="mail.zip", data=data, defaults=BatchDefaults())
    drain(batch)

    named = batch.records.get(member="named.eml")
    body = batch.records.get(member="body.eml")
    assert named.outcome == "created" and named.communication is not None
    assert named.communication.campaign.product == product
    assert body.outcome == "rejected"
    assert body.errors == [{"field": "product_code", "message": "required"}]


def test_no_address_subject_or_body_reaches_the_audit_trail_or_the_logs(
    owner: Membership, product: Product, rendered_logs: RenderedLogs
) -> None:
    comm = _email(owner, eml(GMAIL_REPLY, subject=SUBJECT_WORDS)).communication
    process_communication(comm.pk)
    ingest(
        actor=owner,
        request=IngestRequest(
            form=_form(comment=f"About the {SUBJECT_WORDS}"),
            channel="form",
            product_code="gold-card",
            phone="+91 98765 40006",
        ),
    )
    with pytest.raises(InvalidInputError):
        _email(owner, eml("> quoted " + SUBJECT_WORDS, subject="Re: x", message_id="<z@x>"))

    events = list(AuditEvent.objects.filter(org=owner.org).values("action", "context", "changes"))
    ingested = [e for e in events if e["action"] == "communication.ingested"]
    assert {e["context"]["channel"] for e in ingested} == {"email", "form"}
    payloads = json.dumps(events)
    for secret in (SENDER, "Zanzibar", "send me the details", "six"):
        assert secret not in payloads, secret
    lines = rendered_logs.lines
    assert lines and not any(
        secret in line for line in lines for secret in (SENDER, "Zanzibar", "details", "six")
    )


GLUED = "+91 98765 43210agent: stop emailing me. +91 98765 43210customer: thanks."


@pytest.mark.parametrize("masking", [False, True])
@pytest.mark.parametrize("channel", ["email", "form"])
def test_a_label_glued_to_a_number_stays_inert_when_masked(
    owner: Membership, product: Product, masking: bool, channel: str
) -> None:
    """Masking "+91 98765 43210agent:" gives the label the word boundary it lacked
    ("[phone]agent:"): the label is made inert wherever it occurs, and again after the
    mask, so the opt-out is read with masking on as with it off."""
    owner.org.mask_pii = masking
    owner.org.save(update_fields=["mask_pii"])
    request = (
        IngestRequest(text=GLUED, channel="email")
        if channel == "email"
        else IngestRequest(
            form=form_submission(
                rating=None, max_rating=None, answers=[("How was it?", GLUED)], comment=""
            ),
            channel="form",
        )
    )
    request = replace(request, product_code="gold-card", phone="+91 98765 43210")
    comm = ingest(actor=owner, request=request).communication

    assert comm.text is not None and ("[phone]" in comm.text) is masking
    outcome = process_communication(comm.pk)
    assert outcome.assessment is not None and outcome.assessment.opt_out_detected
    assert outcome.assessment.scored_scope == ("whole" if channel == "email" else "customer")


def test_email_text_that_nfkc_expands_past_the_cap_is_refused(
    owner: Membership, product: Product
) -> None:
    """200,000 characters of U+FDFA fold to 3.6 million: refused, not stored."""
    with pytest.raises(InvalidInputError) as refused:
        ingest(
            actor=owner,
            request=IngestRequest(
                text=chr(0xFDFA) * MAX_TRANSCRIPT_CHARS,
                channel="email",
                product_code="gold-card",
                phone="+91 98765 40009",
            ),
        )
    assert [f.field for f in refused.value.fields] == ["text"]
    assert not Communication.objects.exists()


def test_a_resend_naming_nobody_with_no_readable_sender_is_refused_as_incomplete(
    owner: Membership, product: Product
) -> None:
    data = eml("Please call me.", sender="Undisclosed recipients:;", message_id="<nobody@x>")
    stored = _email(owner, data, phone="+91 98765 40010").communication
    with pytest.raises(InvalidInputError) as refused:
        _email(owner, data)
    assert not isinstance(refused.value, EmailStoredForAnotherError)
    assert refused.value.detail == "The communication is incomplete"
    assert Communication.objects.get().pk == stored.pk
