"""Ingestion: validate a transcript, resolve the customer and campaign, store it
once (idempotent), keep the raw object, and queue scoring. The API never
scores; the worker does (ADR-0006).

Every channel comes through the one path (ADR-0034). A call or a chat is its text. An
email is its sender's own words: a `.eml` is parsed first (`read_email`, `with_email`),
and any email text keeps only its sender's words (`domain.email_reply.email_words`); its
raw object is that text, never the MIME file. An email's Message-ID reference names it
alone: a hit must be the same customer's, and its text is no key of its own. A feedback
form is rendered as turns (`domain.feedback.render`), so only the customer's answers and
comment are scored; its rating is kept as a number. `metadata` then holds counts only."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

import structlog
from django.db import IntegrityError, transaction
from django.utils import timezone
from procrastinate.jobs import Job

from intentguard.audit.services import record
from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog.models import Campaign, Policy
from intentguard.communications import selectors as communication_selectors
from intentguard.communications.models import (
    Assessment,
    BatchRecord,
    Channel,
    Communication,
    CommunicationStatus,
    RecordOutcome,
    Source,
)
from intentguard.core import queue
from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError, FieldError, InvalidInputError, NotFoundError
from intentguard.core.guards import configured_guards, guards_named
from intentguard.core.objects import delete_object, put_object
from intentguard.customers import selectors as customer_selectors
from intentguard.customers import services as customer_services
from intentguard.customers.models import Customer
from intentguard.domain.audit import AuditAction
from intentguard.domain.auth import Permission
from intentguard.domain.email_reply import email_words
from intentguard.domain.email_text import (
    MAX_EML_BYTES,
    EmailRefusedError,
    ParsedEmail,
    is_message_ref,
    parse_eml,
)
from intentguard.domain.extraction import (
    FieldStatus,
    extract_fields,
    missing_fields,
    parse_date,
)
from intentguard.domain.feedback import (
    FormAnswer,
    FormRefusedError,
    FormSubmission,
    inert_values,
    render,
)
from intentguard.domain.guards import GuardSet
from intentguard.domain.identity import ConflictSource, normalize_email, normalize_phone
from intentguard.domain.masking import mask_text
from intentguard.domain.signals import split_evidence
from intentguard.domain.speakers import Scope, Speaker, without_turn_labels
from intentguard.domain.text import (
    MAX_TRANSCRIPT_BYTES,
    MAX_TRANSCRIPT_CHARS,
    NUL,
    TextTooLongError,
    collapse_whitespace,
)
from intentguard.domain.windows import EARLIEST_EVENT
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import LLM_FAMILY, check_prompt_style, resolve_model
from intentguard.orgs.context import Actor, audit_actor
from intentguard.orgs.models import Organization, ValidationPolicy
from intentguard.orgs.services import require
from intentguard.scoring import pipeline
from intentguard.scoring.llm import errors as llm_errors

log = structlog.get_logger(__name__)

MAX_UPLOAD_BYTES = MAX_TRANSCRIPT_BYTES
MAX_EMAIL_UPLOAD_BYTES = MAX_EML_BYTES
ALLOWED_SUFFIXES = (".txt",)
EMAIL_SUFFIX = ".eml"
EMAIL_CONTENT_TYPE = "text/plain"  # an email's raw object is its extracted text
FUTURE_TOLERANCE = timedelta(minutes=5)
# A date alone is "today" somewhere until the last timezone (UTC+14) has left it.
LATEST_UTC_OFFSET = timedelta(hours=14)
SCORING_TASK = "score_communication"
SCORING_QUEUE = "scoring"
LLM_QUEUE = llm_errors.LLM_QUEUE  # remote (LLM) versions' scoring and shadow jobs (ADR-0036)
# Job priorities (ADR-0025): Procrastinate fetches the highest first, across queues, so
# a single upload is scored before any queued batch work and a batch's scoring keeps
# pace with its ingestion.
INTERACTIVE_SCORING_PRIORITY = 100
BATCH_SCORING_PRIORITY = 50
# The unique constraints (Communication.Meta) an identical submission violates when
# it commits between another one's lookups and its insert.
IDEMPOTENCY_CONSTRAINT = "uniq_communication_org_idempotency"
CHANNEL_REF_CONSTRAINT = "uniq_communication_org_channel_ref"


# ---- reading and validating text ---------------------------------------------


def read_transcript(*, filename: str, data: bytes) -> str:
    """Decode an uploaded `.txt` transcript strictly as UTF-8 within the size limits."""
    if not filename.lower().endswith(ALLOWED_SUFFIXES):
        raise InvalidInputError(
            "Only .txt transcripts are accepted", fields=[FieldError("file", "must be a .txt file")]
        )
    if len(data) > MAX_UPLOAD_BYTES:
        raise InvalidInputError(f"Transcript exceeds {MAX_UPLOAD_BYTES // 1024} KiB")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidInputError("Transcript must be UTF-8 text") from exc
    return validate_text(text)


def validate_text(text: str) -> str:
    text = text.lstrip("﻿")
    if not text.strip():
        raise InvalidInputError("Transcript is empty", fields=[FieldError("text", "is empty")])
    if NUL in text:  # Postgres stores no NUL in text: refused here, not a 500 at the insert
        raise InvalidInputError(
            "Transcript contains a NUL character",
            fields=[FieldError("text", "contains a NUL character")],
        )
    if len(text) > MAX_TRANSCRIPT_CHARS:
        raise InvalidInputError(f"Transcript exceeds {MAX_TRANSCRIPT_CHARS} characters")
    return text


def is_email_file(filename: str) -> bool:
    return filename.lower().endswith(EMAIL_SUFFIX)


def read_email(*, filename: str, data: bytes) -> ParsedEmail:
    """An uploaded `.eml` read into its sender's words (`domain.email_text.parse_eml`): a
    message that cannot be read is a 422 naming the reason, never its content."""
    if not is_email_file(filename):
        raise InvalidInputError(
            "Only .eml emails are accepted", fields=[FieldError("file", "must be a .eml file")]
        )
    try:
        return parse_eml(data)
    except EmailRefusedError as exc:
        raise InvalidInputError(exc.message, fields=[FieldError("file", exc.message)]) from exc


def with_email(request: IngestRequest, parsed: ParsedEmail) -> IngestRequest:
    """The submission of a parsed email: its text, its sender as the email identifier
    unless the request names an identity, its `Date` unless the request gives a time or a
    date, and its Message-ID's reference unless the request gives one. The raw object is
    the text, and `metadata` the attachment count alone."""
    named = bool(request.mid or request.phone or request.email)
    dated = request.event_time is not None or bool(request.date_of_call)
    return replace(
        request,
        text=parsed.text,
        raw=None,
        content_type=EMAIL_CONTENT_TYPE,
        channel=Channel.EMAIL,
        email=request.email if named else parsed.sender,
        event_time=request.event_time if dated else parsed.sent_at,
        interaction_ref=request.interaction_ref.strip() or (parsed.message_ref or ""),
        metadata=parsed.metadata(),
        form=None,
    )


def form_submission(
    *,
    rating: int | None,
    max_rating: int | None,
    answers: Sequence[tuple[str, str]],
    comment: str,
) -> FormSubmission:
    """A feedback form, checked (`domain.feedback`); a value out of bounds is a 422
    naming its field."""
    try:
        return FormSubmission(
            rating=rating,
            max_rating=max_rating,
            answers=tuple(FormAnswer(question=q, answer=a) for q, a in answers),
            comment=comment,
        )
    except FormRefusedError as exc:
        raise InvalidInputError(
            "The form is not valid", fields=[FieldError(exc.field, exc.message)]
        ) from exc


# ---- extraction preview ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Preview:
    fields: dict[str, FieldStatus]
    missing: list[str]
    scope: Scope
    customer_turns: int
    body_chars: int
    email: ParsedEmail | None = None  # a `.eml`'s sender, date and reply


def extract_preview(org: Organization, text: str) -> Preview:
    """What the header and the dialogue reveal; nothing is stored."""
    products = [(p.code, p.name) for p in catalog_selectors.products_of(org)]
    status = extract_fields(text, products)
    prepared = pipeline.prepare(text)
    return Preview(
        fields=status,
        missing=missing_fields(status),
        scope=prepared.scope,
        customer_turns=sum(1 for t in prepared.turns if t.speaker == Speaker.CUSTOMER),
        body_chars=len(collapse_whitespace(prepared.body)),
    )


def email_preview(org: Organization, parsed: ParsedEmail) -> Preview:
    """What a `.eml` would be scored on and the identity and date it brings: its sender
    fills the email field, its `Date` the date, and a product its subject names (a reply's
    subject repeats the offer's) the product, never one its body names, which the sender
    writes; nothing is stored or logged."""
    preview = extract_preview(org, parsed.text)
    fields = dict(preview.fields)
    named = product_named_in(org, parsed.subject)
    fields["product_id"] = FieldStatus(value=named[0] if named else None, found=bool(named))
    fields["product_name"] = FieldStatus(value=named[1] if named else None, found=bool(named))
    if parsed.sender:
        fields["customer_email"] = FieldStatus(value=parsed.sender, found=True)
    if parsed.sent_at is not None:
        fields["date_of_call"] = FieldStatus(value=parsed.sent_at.date().isoformat(), found=True)
    return replace(preview, fields=fields, missing=missing_fields(fields), email=parsed)


def product_named_in(org: Organization, subject: str) -> tuple[str, str] | None:
    """The code and name of the product an email's subject names (its code as a word, or
    its name), as a transcript's dialogue is read; None when it names none. Only the
    subject: an outbound campaign mail's, which a reply echoes. The body is the sender's
    to write, so it never picks the campaign (ADR-0034)."""
    products = [(p.code, p.name) for p in catalog_selectors.products_of(org)]
    found = extract_fields(subject, products)
    for status, by_code in ((found["product_id"], True), (found["product_name"], False)):
        if status.found and status.value:
            for code, name in products:
                if (code if by_code else name) == status.value:
                    return code, name
    return None


# ---- ingestion -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IngestRequest:
    text: str = ""
    raw: bytes | None = None
    filename: str = ""
    content_type: str = "text/plain"
    channel: str = Channel.CALL
    product_id: uuid.UUID | None = None
    product_code: str | None = None
    campaign_id: uuid.UUID | None = None
    event_time: datetime | None = None
    date_of_call: str | None = None
    mid: str | None = None
    phone: str | None = None
    email: str | None = None
    full_name: str = ""
    address: str = ""
    interaction_ref: str = ""
    idempotency_key: str | None = None
    model: str | None = None
    prompt_style: str | None = None
    source: str = Source.API
    metadata: dict[str, object] = field(default_factory=dict)
    # A batch record's submission (ADR-0025): the communication joins the batch, and the
    # record is marked `created` in the transaction that creates it.
    batch_id: uuid.UUID | None = None
    batch_record_id: uuid.UUID | None = None
    # A feedback form (channel `form`), rendered as turns in place of `text` (ADR-0034).
    form: FormSubmission | None = None


class RecordSettledError(Exception):
    """The batch record a submission is for is no longer pending (a cancel, or another
    run, settled it first): nothing was written. Not a `DomainError`: the job that
    submitted the record ends quietly."""


@dataclass(frozen=True, slots=True)
class IngestResult:
    communication: Communication
    created: bool  # False for a replay: the stored record, and nothing was written


@dataclass(frozen=True, slots=True)
class _Resolved:
    """Everything a new communication is made of, checked and ready to write."""

    text: str
    text_sha256: str
    key: str
    campaign: Campaign
    customer: Customer
    model_version: ModelVersion
    event_time: datetime
    event_date_only: bool
    metadata: dict[str, object]
    masked: bool = False  # phones and emails replaced before storage (ADR-0024)
    filename: str = ""  # the upload's name, masked with the text when masked


def ingest(*, actor: Actor, request: IngestRequest) -> IngestResult:
    """Store a communication once and queue its scoring.

    A replay returns the stored record (`created=False`) and writes nothing: the
    same `idempotency_key`, the same `interaction_ref` on the channel, or the same
    transcript for the same customer and campaign on the channel (the derived
    key). Replays are looked up before the checks that read state which may have
    changed since the first submission (campaign status, archived product, model
    registry, validation policy), so those never refuse one; a new submission
    meets every check in the same order as before.
    """
    require(actor, Permission.COMMUNICATIONS_INGEST)
    org = actor.org
    text, metadata = _checked_text(request)
    text_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    # The keys the request carries name a stored record without resolving anything.
    client_keys = [request.idempotency_key] if request.idempotency_key else []
    stored = _existing(org, client_keys, request.channel, request.interaction_ref)
    if stored is not None:
        if stored.idempotency_key not in client_keys:
            _check_message_owner(org, request, stored)
        return IngestResult(stored, created=False)
    campaign = _find_campaign(org, request)
    # An email's Message-ID reference names it alone: two emails with the same words are
    # two communications, so its text is no key (the reference is, below).
    by_message = is_message_ref(request.interaction_ref.strip())
    if not request.idempotency_key and not by_message:
        stored = _resubmission(org, request, campaign, text_sha256)
        if stored is not None:
            return IngestResult(stored, created=False)
    _check_campaign_open(campaign)
    model_version = _model_for(org, request, campaign)
    event_time, event_date_only = _resolve_event_time(request)
    _apply_validation_policy(org, request)
    # Identity is resolved before the write transaction: a conflict must stay
    # recorded for review even though nothing else is written (409).
    customer = _resolve_customer(actor, request)
    key = request.idempotency_key or _derived_key(
        request.channel,
        customer.pk,
        campaign,
        request.interaction_ref.strip() if by_message else text_sha256,
    )
    stored_text, stored_filename, masked = _as_stored(org, request, text)
    resolved = _Resolved(
        text=stored_text,
        text_sha256=text_sha256,  # of the original text, so a resubmission still dedupes
        key=key,
        campaign=campaign,
        customer=customer,
        model_version=model_version,
        event_time=event_time,
        event_date_only=event_date_only,
        metadata=metadata,
        masked=masked,
        filename=stored_filename,
    )
    try:
        return IngestResult(_store(actor, request, resolved), created=True)
    except IntegrityError as exc:
        # The write transaction has rolled back. An identical submission that
        # committed after the lookups above holds the key: return its row.
        stored = _race_winner(org, request, key, exc)
        if stored is None:
            raise
        return IngestResult(stored, created=False)


class EmailStoredForAnotherError(ConflictError):
    code = "email_stored_for_another_customer"
    title = "Email stored for another customer"


def _check_message_owner(org: Organization, request: IngestRequest, stored: Communication) -> None:
    """A replay by an email's Message-ID reference is the stored email only when it is
    the same customer's: one the request names otherwise (a MID, a phone, an email that
    is not the sender's) is refused, since the reference cannot name two
    communications."""
    if not is_message_ref(request.interaction_ref.strip()):
        return
    customer = _known_customer(org, request)
    if customer is None:
        # Nobody named, or an identifier that is not valid: refused as any submission
        # would be; valid identifiers no one owns yet are another customer, below.
        _apply_validation_policy(org, request)
    if customer is None or stored.customer_id not in customer_selectors.merge_group_ids(customer):
        raise EmailStoredForAnotherError(
            "This email is already stored for another customer",
            fields=[FieldError("interaction_ref", "names an email stored for another customer")],
        )


def _model_for(org: Organization, request: IngestRequest, campaign: Campaign) -> ModelVersion:
    """The model version that will score the communication, settled now and stored with
    it (ADR-0030): the active version the request names, else the version the campaign's
    current policy names (active, which the database holds), else the default. A
    candidate never decides (422). The worker scores with exactly this version. An LLM
    scorer's consent is not checked here (ADR-0036): a communication is always stored,
    so the opt-out guard decides a customer's stop even when the call it would have made
    is refused; its job refuses the call instead."""
    if request.model:
        return resolve_model(org, request.model, request.prompt_style)
    named = catalog_selectors.current_policy(campaign).model_version
    if named is None:
        return resolve_model(org, None, request.prompt_style)
    check_prompt_style(named, request.prompt_style)
    return named


def _as_stored(org: Organization, request: IngestRequest, text: str) -> tuple[str, str, bool]:
    """The text and the upload's name as they are stored: masked when the organization
    masks (ADR-0024), after identity was resolved from the submitted fields and the hash
    taken of the original. The submitted phone and email are masked however they are
    written; a recording's file name often carries the number."""
    filename = request.filename[:255]
    if not org.mask_pii:
        return text, filename, False
    phones = [request.phone] if request.phone else []
    emails = [request.email] if request.email else []
    masked = mask_text(text, region=org.default_region, phones=phones, emails=emails)
    # A mask may give a label the word boundary it lacked ("43210agent:" becomes
    # "[phone]agent:"): an email's and a form's values are made inert again (ADR-0034).
    if request.channel == Channel.EMAIL:
        masked = without_turn_labels(masked)
    elif request.form is not None:
        masked = inert_values(masked)
    masked_name = mask_text(filename, region=org.default_region, phones=phones, emails=emails)[:255]
    return masked, masked_name, True


def _checked_text(request: IngestRequest) -> tuple[str, dict[str, object]]:
    """The text to store and the metadata beside it, after the checks that read nothing
    but the request: a form's turns, an email's reply, or the transcript as sent."""
    if request.form is not None:
        text, metadata = _form_text(request, request.form)
    else:
        text, metadata = validate_text(request.text), request.metadata
        if request.channel == Channel.EMAIL:
            text = _email_reply(text)
    if request.channel not in Channel.values:
        raise InvalidInputError(
            "Unknown channel", fields=[FieldError("channel", "is not a known channel")]
        )
    if not pipeline.prepare(text).has_content:
        raise InvalidInputError(
            "Transcript has no conversation content outside its header block",
            fields=[FieldError("text", "header only")],
        )
    return text, metadata


def _form_text(request: IngestRequest, form: FormSubmission) -> tuple[str, dict[str, object]]:
    """A form's turns and its counts. It comes alone: no text beside it, no metadata of
    the caller's (nothing textual goes there), on the form channel."""
    problems: list[FieldError] = []
    if request.text.strip():
        problems.append(FieldError("text", "send the text or the form, not both"))
    if request.channel != Channel.FORM:
        problems.append(FieldError("channel", "must be form with a form"))
    if request.metadata:
        problems.append(FieldError("metadata", "is not accepted with a form"))
    if problems:
        raise InvalidInputError("The form is not valid", fields=problems)
    try:
        text = render(form)
    except FormRefusedError as exc:
        raise InvalidInputError(
            "The form holds no words from the customer: a rating alone is not scored",
            fields=[FieldError(exc.field, exc.message)],
        ) from exc
    return validate_text(text), form.metadata()


def _email_reply(text: str) -> str:
    """An email's own words: its quoted lines, the thread it quotes and its signature go,
    and no turn label is left in it (`email_words`). Idempotent, so a parsed `.eml`'s text
    comes through unchanged. Checked again as any text is, since NFKC may lengthen it."""
    try:
        reply = email_words(text)
    except TextTooLongError as exc:
        message = f"Transcript exceeds {MAX_TRANSCRIPT_CHARS} characters once normalized"
        raise InvalidInputError(message, fields=[FieldError("text", message)]) from exc
    if not reply.strip():
        raise InvalidInputError(
            "The email holds no words of the sender's own (only quoted text)",
            fields=[FieldError("text", "only quoted text")],
        )
    return validate_text(reply)


def _store(actor: Actor, request: IngestRequest, resolved: _Resolved) -> Communication:
    """The row, its raw object, its scoring job and its audit event, in one transaction.

    The raw object is written inside the transaction, so when a later step fails
    (the save, queueing the job, the commit) the object is deleted before the
    error propagates. A process that dies between the write and the commit still
    leaves one object without a row; that is accepted. A caller's transaction
    that rolls back after `ingest` returned would leave one too, so callers do not
    wrap `ingest` in their own.
    """
    org = actor.org
    written: Communication | None = None  # its raw object may exist from here on
    try:
        with transaction.atomic():
            if request.batch_record_id is not None:
                _claim_record(request.batch_record_id)
            communication = Communication.objects.create(
                org=org,
                # The organization's origin as it is now, stamped for good (ADR-0029).
                origin=Organization.objects.filter(pk=org.pk)
                .values_list("data_origin", flat=True)
                .get(),
                customer=resolved.customer,
                campaign=resolved.campaign,
                channel=request.channel,
                interaction_ref=request.interaction_ref.strip(),
                idempotency_key=resolved.key,
                event_time=resolved.event_time,
                event_date_only=resolved.event_date_only,
                source=request.source,
                text=resolved.text,
                text_sha256=resolved.text_sha256,
                text_chars=len(resolved.text),
                raw_filename=resolved.filename,
                raw_content_type=request.content_type[:100],
                requested_model=resolved.model_version.name,
                requested_model_version=resolved.model_version,
                requested_prompt_style=request.prompt_style or "",
                # The guard set it is read with, settled here and never again (ADR-0037).
                guard_set=configured_guards().name,
                metadata=resolved.metadata,
                masked=resolved.masked,
                batch_id=request.batch_id,
            )
            # Masked: the masked bytes replace the upload (question 15 of 09). An email's
            # raw object is its stored text, never the file it came in (ADR-0034).
            raw = resolved.text.encode("utf-8")
            if request.raw is not None and not resolved.masked and request.channel != Channel.EMAIL:
                raw = request.raw
            written = communication
            communication.raw_object_key = put_object(
                _object_key(org, communication), raw, request.content_type or "text/plain"
            )
            communication.raw_size = len(raw)
            communication.save(update_fields=["raw_object_key", "raw_size", "updated_at"])
            enqueue_scoring(communication)
            _record_ingested(actor, communication)
            if request.batch_record_id is not None:
                _mark_record_created(request.batch_record_id, communication)
    except BaseException:
        if written is not None:
            _discard_raw_object(org, written)
        raise
    return communication


def _claim_record(record_id: uuid.UUID) -> None:
    """Hold the batch record for this transaction, or refuse when it is settled: a
    cancel that committed first wins, and nothing is written."""
    # `OF self`, no ordering: the record's row alone. Locking its batch too would
    # serialize every record write of the batch on one row.
    outcome = (
        BatchRecord.objects.select_for_update(of=("self",))
        .filter(pk=record_id)
        .order_by()
        .values_list("outcome", flat=True)
        .first()
    )
    if outcome != RecordOutcome.PENDING:
        raise RecordSettledError(str(record_id))


def _mark_record_created(record_id: uuid.UUID, communication: Communication) -> None:
    """The record's outcome, in the transaction of the communication it created: a worker
    that dies at any instant leaves both or neither. The staged text goes with it."""
    BatchRecord.objects.filter(pk=record_id, outcome=RecordOutcome.PENDING).update(
        outcome=RecordOutcome.CREATED,
        communication=communication,
        payload=None,
        error_code="",
        errors=[],
        error="",
        finished_at=timezone.now(),
        updated_at=timezone.now(),
    )


def _record_ingested(actor: Actor, communication: Communication) -> None:
    """The ingest's event: ids and the channel, never the transcript or the identity
    submitted with it (the customer's own event, when ingest created one, says that)."""
    record(
        org=communication.org,
        actor=audit_actor(actor),
        action=AuditAction.COMMUNICATION_INGESTED,
        subject_type="communication",
        subject_id=communication.pk,
        subject_label=communication.customer.mid,
        context={
            "customer_id": str(communication.customer_id),
            "campaign_id": str(communication.campaign_id),
            "channel": communication.channel,
        },
    )


def _discard_raw_object(org: Organization, communication: Communication) -> None:
    """Delete the raw object of a communication whose transaction rolled back.

    Best effort: the caller re-raises the error behind the rollback, which a failed
    delete must not replace. The orphan is logged by id for an operator to remove,
    since retention only finds objects through their rows.
    """
    try:
        delete_object(_object_key(org, communication))
    except Exception:
        log.error("raw_object_orphaned", org_id=str(org.pk), communication_id=str(communication.pk))


def _race_winner(
    org: Organization, request: IngestRequest, key: str, exc: IntegrityError
) -> Communication | None:
    """The row an identical submission committed between this one's lookups and its
    insert, found through the unique constraint the insert hit. None for any other
    violation, which the caller re-raises."""
    constraint = violated_constraint(exc)
    if constraint == IDEMPOTENCY_CONSTRAINT:
        winner = communication_selectors.communication_by_key(org, key)
    elif constraint == CHANNEL_REF_CONSTRAINT:
        winner = communication_selectors.communication_by_ref(
            org, request.channel, request.interaction_ref
        )
        if winner is not None:
            _check_message_owner(org, request, winner)
    else:
        return None
    if winner is not None:
        log.info(
            "ingest_duplicate_race",
            org_id=str(org.pk),
            communication_id=str(winner.pk),
            constraint=constraint,
        )
    return winner


def enqueue_scoring(communication: Communication) -> None:
    """Queue the scoring job in the current transaction, also when `ingest` runs inside
    a worker's job (`core.queue`); one job per communication, whose key is its lock and
    queueing lock. A batch's communications wait behind single uploads (ADR-0025). The
    version settled at ingest and the text being stored route it (`routed_remote`): a job
    that will call a provider goes to the `llm` queue, whose worker alone does (ADR-0036);
    every other job, a guard-decided text's included, to `scoring` at its usual priority. The
    guards that route it are the communication's own set, the one every later reader uses."""
    queue.defer(
        scoring_job(
            communication.pk,
            batched=communication.batch_id is not None,
            remote=routed_remote(
                communication.requested_model_version,
                communication.text,
                guards_named(communication.guard_set),
            ),
        )
    )


def routed_remote(pinned: ModelVersion | None, stored_text: str | None, guards: GuardSet) -> bool:
    """Whether a communication's scoring job belongs to the `llm` queue: its version,
    settled at ingest, is an LLM scorer and its stored text needs the model. An opt-out and
    a bare reply are decided by the guards, which come first and call nothing
    (`scoring.pipeline.needs_model`), so a customer's stop never waits for a worker that
    a provider may be holding (ADR-0036); text retention purged is skipped, also with no
    call. The guards are asked only for an LLM version (nothing else needs them here), and
    they are the communication's (`guards`): the set the worker will decide it by."""
    return (
        pinned is not None
        and pinned.family == LLM_FAMILY
        and pipeline.needs_model(stored_text, guards)
    )


def scoring_job(communication_id: uuid.UUID, *, batched: bool, remote: bool = False) -> Job:
    """A communication's scoring job: on the `scoring` queue, or, when it will call a
    remote version (`routed_remote`), on `llm`, at the same priority either way."""
    return queue.job(
        task=SCORING_TASK,
        queue=LLM_QUEUE if remote else SCORING_QUEUE,
        priority=BATCH_SCORING_PRIORITY if batched else INTERACTIVE_SCORING_PRIORITY,
        key=scoring_key(communication_id),
        communication_id=str(communication_id),
    )


def scoring_key(communication_id: uuid.UUID | str) -> str:
    return f"score:{communication_id}"


def _object_key(org: Organization, communication: Communication) -> str:
    return f"orgs/{org.pk}/communications/{communication.pk}/raw.txt"


def _derived_key(channel: str, customer_id: uuid.UUID, campaign: Campaign, text_sha256: str) -> str:
    digest = hashlib.sha256(
        f"{channel}|{customer_id}|{campaign.pk}|{text_sha256}".encode()
    ).hexdigest()
    return f"derived:{digest}"


def _existing(
    org: Organization, keys: Sequence[str], channel: str, interaction_ref: str
) -> Communication | None:
    """The stored communication one of these idempotency keys names (the client's, or
    the derived key of each customer of a merge group), else the one this interaction
    ref names on the channel."""
    existing = communication_selectors.communication_by_keys(org, keys) if keys else None
    if existing is None:
        existing = communication_selectors.communication_by_ref(org, channel, interaction_ref)
    return existing


def _resubmission(
    org: Organization, request: IngestRequest, campaign: Campaign, text_sha256: str
) -> Communication | None:
    """The stored submission of this transcript for the same customer and campaign
    on the channel (the derived key), found without writing anything.

    The derived key embeds the customer, and resolving one for real may create a
    customer or record an identity conflict, so `_known_customer` only reads. The
    requests it names no one for have nothing to find: a customer created now has
    no stored submissions, and the checks below refuse the rest as before. A merged
    customer's old submissions were stored under its own id (ADR-0017), so the
    lookup covers the whole merge group.
    """
    customer = _known_customer(org, request)
    if customer is None:
        return None
    # The key embeds the customer, so a transcript stored for a customer before it was
    # merged is found under its own id: the lookup tries every member of the group.
    keys = [
        _derived_key(request.channel, member_id, campaign, text_sha256)
        for member_id in customer_selectors.merge_group_ids(customer)
    ]
    return _existing(org, keys, request.channel, "")


def _known_customer(org: Organization, request: IngestRequest) -> Customer | None:
    """The customer `_resolve_customer` would return without writing, or None.

    The identifiers go through the same read-only step as in
    `customers.services.resolve_customer` (`customers.selectors.normalized_identifiers`
    and `identify`). A MID names its customer (the survivor, when it was merged), and
    valid identifiers whose owners agree name that owner. An invalid identifier or an
    unknown MID names no one (the request
    is refused below), nor do identifiers no one owns yet (resolving creates a
    customer) or owners that disagree (resolving records a conflict and refuses with
    409).
    """
    try:
        identifiers = customer_selectors.normalized_identifiers(
            org, phone=request.phone, email=request.email
        )
    except InvalidInputError:
        return None  # refused as malformed below, whatever the MID says
    if request.mid:
        try:
            return customer_selectors.effective_customer(org, request.mid.strip())
        except NotFoundError:
            return None
    return customer_selectors.identify(org, identifiers).customer


def _find_campaign(org: Organization, request: IngestRequest) -> Campaign:
    """The campaign the request names, directly or as its product's default."""
    return catalog_selectors.campaign_for(
        org,
        campaign_id=request.campaign_id,
        product_id=request.product_id,
        product_code=request.product_code,
    )


def _check_campaign_open(campaign: Campaign) -> None:
    """New communications go only to an active campaign of a product not archived."""
    catalog_selectors.require_open(campaign)


def _resolve_event_time(request: IngestRequest) -> tuple[datetime, bool]:
    """When the communication happened, and whether the source gave a date alone: not in
    the future, not before 1990 (422 either way).

    A date of call is stored as midnight UTC of that day so ordering by
    `event_time` is unchanged; the flag tells readers there is no time of day.
    A date is in the future only once no timezone has reached it yet, so a call
    dated today in India is accepted before 05:30 local time too.
    """
    now = timezone.now()
    if request.event_time is not None:
        when = request.event_time
        if timezone.is_naive(when):
            when = when.replace(tzinfo=UTC)
        if when > now + FUTURE_TOLERANCE:
            raise InvalidInputError(
                "The communication cannot be in the future",
                fields=[FieldError("event_time", "is in the future")],
            )
        if when < EARLIEST_EVENT:
            raise _before_earliest("event_time")
        return when, False
    if request.date_of_call:
        parsed = parse_date(request.date_of_call)
        if parsed is None:
            raise InvalidInputError(
                "date_of_call is not a date",
                fields=[FieldError("date_of_call", "use YYYY-MM-DD or DD-MM-YYYY")],
            )
        if parsed > (now + LATEST_UTC_OFFSET).date():
            raise InvalidInputError(
                "The communication cannot be in the future",
                fields=[FieldError("date_of_call", "is in the future")],
            )
        if parsed < EARLIEST_EVENT.date():
            raise _before_earliest("date_of_call")
        return datetime(parsed.year, parsed.month, parsed.day, tzinfo=UTC), True
    return now, False


def _before_earliest(field: str) -> InvalidInputError:
    """No communication happened before 1990 (`domain.windows.EARLIEST_EVENT`, the email
    `Date` floor too): a sentinel (the epoch, year 1) would otherwise decide a window no
    one reads, an opt-out included. A fixed message on every channel."""
    return InvalidInputError(
        "The communication cannot be dated before 1990",
        fields=[FieldError(field, "is before 1990-01-01")],
    )


def _apply_validation_policy(org: Organization, request: IngestRequest) -> None:
    """`standard`: one valid identifier. `strict`: every header field (prototype rule)."""
    problems: list[FieldError] = []
    phone_ok = normalize_phone(request.phone, region=org.default_region) is not None
    email_ok = normalize_email(request.email) is not None
    if request.phone and not phone_ok:
        problems.append(FieldError("phone", "is not a valid phone number"))
    if request.email and not email_ok:
        problems.append(FieldError("email", "is not a valid email address"))
    if not request.mid and not (phone_ok or email_ok):
        problems.append(FieldError("phone", "a valid phone number or email address is required"))
    if org.validation_policy == ValidationPolicy.STRICT:
        if not phone_ok:
            problems.append(FieldError("phone", "required by the strict validation policy"))
        if not email_ok:
            problems.append(FieldError("email", "required by the strict validation policy"))
        for name, value in (("full_name", request.full_name), ("address", request.address)):
            if not value.strip():
                problems.append(FieldError(name, "required by the strict validation policy"))
        if request.event_time is None and not request.date_of_call:
            problems.append(FieldError("date_of_call", "required by the strict validation policy"))
    if problems:
        raise InvalidInputError("The communication is incomplete", fields=problems)


def _resolve_customer(actor: Actor, request: IngestRequest) -> Customer:
    """The customer the request names: by MID (the survivor, when that customer was
    merged), else resolved from its identifiers, which may create one."""
    if request.mid:
        return customer_selectors.effective_customer(actor.org, request.mid.strip())
    return customer_services.resolve_customer(
        actor=actor,
        phone=request.phone,
        email=request.email,
        full_name=request.full_name,
        address=request.address,
        source=ConflictSource.COMMUNICATION,
    ).customer


# ---- scoring results ------------------------------------------------------------


def record_assessment(
    communication: Communication,
    model_version: ModelVersion,
    policy: Policy,
    result: pipeline.AssessmentResult,
) -> Assessment:
    """The assessment row (its evidence structure only) and, beside the communication,
    the evidence text under the assessment's id (ADR-0024): the row is append-only,
    the text is retention's to remove. `communication` is the caller's locked row."""
    structure, text = split_evidence(result.evidence)
    assessment = Assessment.objects.create(
        org=communication.org,
        communication=communication,
        model_version=model_version,
        policy=policy,
        prompt_style=result.prompt_style or "",
        scored_scope=result.scope,
        label=result.label,
        score=result.score,
        calibrated_score=result.calibrated_score,
        guard=result.guard or "",
        guard_set=result.guard_set,
        insufficient_signal=result.insufficient_signal,
        opt_out_detected=result.opt_out_detected,
        evidence_structure=structure,
        latency_ms=result.latency_ms,
    )
    communication.evidence_text = {**communication.evidence_text, str(assessment.pk): text}
    communication.save(update_fields=["evidence_text", "updated_at"])
    return assessment


def mark_scored(communication: Communication) -> None:
    communication.status = CommunicationStatus.SCORED
    communication.scored_at = timezone.now()
    communication.error = ""
    communication.save(update_fields=["status", "scored_at", "error", "updated_at"])


def mark_failed(communication_id: uuid.UUID, error: str) -> None:
    """Final failure after retries; the error text never contains transcript text."""
    Communication.objects.filter(pk=communication_id).exclude(
        status=CommunicationStatus.SCORED
    ).update(status=CommunicationStatus.FAILED, error=error[:500], updated_at=timezone.now())


def mark_skipped(communication: Communication, reason: str) -> None:
    communication.status = CommunicationStatus.SKIPPED
    communication.error = reason[:500]
    communication.save(update_fields=["status", "error", "updated_at"])
