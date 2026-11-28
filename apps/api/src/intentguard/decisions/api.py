"""Scoring endpoints: communications in, assessments and decisions out.

Ingestion is synchronous and transactional; scoring runs in the worker
(ADR-0006). `wait` long-polls for the result so one transcript feels
immediate without the API ever loading a model.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import replace

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import File, Form, Query, Router, Status, UploadedFile
from ninja.throttling import BaseThrottle

from intentguard.communications import selectors as communication_selectors
from intentguard.communications import services
from intentguard.communications.models import Channel, Communication, CommunicationStatus, Source
from intentguard.communications.schemas import CommunicationCreateIn
from intentguard.communications.services import IngestRequest, Preview
from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.errors import FieldError, InvalidInputError
from intentguard.core.pagination import paginate
from intentguard.core.throttling import ActorRateThrottle
from intentguard.decisions import selectors
from intentguard.decisions import services as decision_services
from intentguard.decisions.schemas import (
    AssessmentOut,
    CommunicationDetailOut,
    CommunicationFormIn,
    CommunicationPage,
    DecisionOut,
    DecisionPage,
    EmailPreviewOut,
    ExtractOut,
    FieldOut,
    RecomputeRefusedOut,
    ShadowAssessmentOut,
)
from intentguard.decisions.selectors import CommunicationDetail
from intentguard.domain.auth import Permission
from intentguard.domain.feedback import FormSubmission
from intentguard.orgs.auth import api_key_auth
from intentguard.orgs.context import current_actor, current_membership, current_org
from intentguard.orgs.services import require

MAX_WAIT_SECONDS = 10.0
RECOMPUTE: list[BaseThrottle] = [ActorRateThrottle("write")]  # added in 4.8: throttled
POLL_INTERVAL_SECONDS = 0.25
SHADOW_READ: list[BaseThrottle] = [ActorRateThrottle("read")]  # added in 4.4: throttled
# From 4.6 the file endpoints parse outsiders' emails (ADR-0034): throttled as writes.
FILE_WRITE: list[BaseThrottle] = [ActorRateThrottle("write")]

communications_router = Router(tags=["communications"], auth=[session_auth, api_key_auth])
decisions_router = Router(tags=["decisions"], auth=[session_auth, api_key_auth])

CreateResponse = Envelope[CommunicationDetailOut]
CREATE_RESPONSES = {200: CreateResponse, 201: CreateResponse, 202: CreateResponse}
CREATE_DESCRIPTION = (
    "Stores the communication once and queues scoring. 201 when it was created and "
    "scored within `wait` seconds, 202 when it was created and is still queued (poll "
    "`GET /communications/{id}`), 200 when it replays one already stored. A replay has "
    "the same `idempotency_key`, the same `interaction_ref` on the channel, or, without "
    "an `idempotency_key`, the same transcript for the same customer, campaign and "
    "channel. It returns the stored record and stores nothing, even if the campaign was "
    "paused, the product archived or the validation policy tightened since."
)
CHANNELS_DESCRIPTION = (
    " Only what the customer wrote is a communication: an outbound campaign email or "
    "message is a contact attempt (`contact_attempts_import`), and ingest cannot tell "
    "direction, so submit replies alone. An `email` keeps the sender's own words: quoted "
    'lines, an "On ... wrote:" attribution and what follows, a forwarded or original '
    "message and a signature after `-- ` are dropped, and a reply that is only a quote is "
    "refused (422)."
)
UPLOAD_CHANNELS_DESCRIPTION = (
    " A `.eml` file (at most 1 MiB) is an email: its text is the reply, with "
    "`Subject: <subject>` first unless it is a reply's or a forward's (`Re:`, `Fwd:`); "
    "its sender is the email identifier unless the form names a MID, phone or email; its "
    "`Date` the event time unless one is given; its Message-ID's hash the "
    "`interaction_ref` unless one is given, so a resent email is a replay. Attachments "
    "are counted and never read, and the raw object is the extracted text, never the "
    "file. A message that cannot be read is a 422 naming the reason."
)
CREATE_CHANNELS_DESCRIPTION = (
    " A feedback `form` (channel `form`) is sent in place of `text`: each answer and the "
    "comment are scored as the customer's turns, the questions as the agent's; the rating "
    "is kept as a number (`form_rating`), and a form with no words is refused (422)."
)
UPLOAD_SUFFIXES = (".txt", ".eml")


# ---- helpers ----------------------------------------------------------------------


def _detail_out(detail: CommunicationDetail) -> CommunicationDetailOut:
    # ORM objects in; Ninja resolves nested schemas from attributes.
    return CommunicationDetailOut.model_validate(
        {
            "communication": detail.communication,
            "assessment": detail.assessment,
            "decision": detail.decision,
            "waiting": detail.waiting,
        }
    )


def _source(request: HttpRequest) -> str:
    return Source.UI if getattr(request, "membership", None) is not None else Source.API


async def _wait_for_scoring(communication_id: uuid.UUID, wait: float) -> None:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
        status = (
            await Communication.objects.filter(pk=communication_id)
            .values_list("status", flat=True)
            .afirst()
        )
        if status != CommunicationStatus.PENDING:
            return


async def _submit(
    request: HttpRequest, ingest_request: IngestRequest, wait: float
) -> Status[CreateResponse]:
    actor = current_actor(request)
    result = await sync_to_async(services.ingest)(actor=actor, request=ingest_request)
    communication = result.communication
    if result.created and wait > 0 and communication.status == CommunicationStatus.PENDING:
        await _wait_for_scoring(communication.pk, wait)
    detail = await sync_to_async(selectors.communication_detail)(actor.org, communication.pk)
    if not result.created:
        code = 200
    elif detail.communication.status == CommunicationStatus.PENDING:
        code = 202
    else:
        code = 201
    return Status(code, ok(_detail_out(detail)))


# ---- communications ----------------------------------------------------------------


def _check_upload_name(name: str) -> None:
    if not name.lower().endswith(UPLOAD_SUFFIXES):
        message = "Upload a .txt transcript or a .eml email"
        raise InvalidInputError(message, fields=[FieldError("file", "must be a .txt or .eml file")])


def _email_bytes(file: UploadedFile) -> bytes:
    """An uploaded `.eml`, refused before it is read whole when it is too large."""
    if (file.size or 0) > services.MAX_EMAIL_UPLOAD_BYTES:
        message = f"The email exceeds {services.MAX_EMAIL_UPLOAD_BYTES // (1024 * 1024)} MiB"
        raise InvalidInputError(message, fields=[FieldError("file", message)])
    data: bytes = file.read(services.MAX_EMAIL_UPLOAD_BYTES + 1)
    return data


def _extract_out(preview: Preview) -> ExtractOut:
    parsed = preview.email
    email = (
        None
        if parsed is None
        else EmailPreviewOut(
            sender=parsed.sender,
            sent_at=parsed.sent_at,
            reply_chars=len(parsed.reply),
            subject_scored=parsed.subject_scored,
            attachments=parsed.attachments,
            quoted_lines=parsed.quoted_lines,
            has_message_id=parsed.message_ref is not None,
        )
    )
    return ExtractOut(
        fields={k: FieldOut(value=v.value, found=v.found) for k, v in preview.fields.items()},
        missing=preview.missing,
        scope=preview.scope,
        customer_turns=preview.customer_turns,
        body_chars=preview.body_chars,
        email=email,
    )


@communications_router.post(
    "/extract",
    response=Envelope[ExtractOut],
    throttle=FILE_WRITE,
    operation_id="communications_extract",
    summary="Preview the fields a transcript or an email contains (nothing is stored)",
    description="A `.txt` transcript, or a `.eml` email: then `email` holds its sender, "
    "date, the length of its reply and its attachment count, and the fields its sender "
    "(`customer_email`) and `Date` (`date_of_call`) fill, and a product its subject names "
    "fills `product_id`. Needs `communications.ingest`, checked before the file is read. "
    "422 for any other file or a message that cannot be read.",
)
def extract(request: HttpRequest, file: File[UploadedFile]) -> Envelope[ExtractOut]:
    require(current_actor(request), Permission.COMMUNICATIONS_INGEST)  # before the file
    name = file.name or ""
    _check_upload_name(name)
    org = current_org(request)
    if services.is_email_file(name):
        parsed = services.read_email(filename=name, data=_email_bytes(file))
        return ok(_extract_out(services.email_preview(org, parsed)))
    text = services.read_transcript(filename=name, data=file.read())
    return ok(_extract_out(services.extract_preview(org, text)))


@communications_router.post(
    "",
    response=CREATE_RESPONSES,
    operation_id="communications_create",
    summary="Submit a communication as JSON: a transcript, an email's text or a form",
    description=CREATE_DESCRIPTION + CHANNELS_DESCRIPTION + CREATE_CHANNELS_DESCRIPTION,
)
async def create_communication(
    request: HttpRequest,
    payload: CommunicationCreateIn,
    wait: float = Query(default=0.0, ge=0.0, le=MAX_WAIT_SECONDS),
) -> Status[CreateResponse]:
    form = _form_of(payload)
    ingest_request = IngestRequest(
        text=payload.text or "",
        form=form,
        channel=_channel_of(payload, form),
        product_id=payload.product_id,
        product_code=payload.product_code,
        campaign_id=payload.campaign_id,
        event_time=payload.event_time,
        date_of_call=payload.date_of_call,
        mid=payload.customer.mid,
        phone=payload.customer.phone,
        email=payload.customer.email,
        full_name=payload.customer.full_name,
        address=payload.customer.address,
        interaction_ref=payload.interaction_ref,
        idempotency_key=payload.idempotency_key,
        model=payload.model,
        prompt_style=payload.prompt_style,
        source=_source(request),
        metadata=payload.metadata,
    )
    return await _submit(request, ingest_request, wait)


def _channel_of(payload: CommunicationCreateIn, form: FormSubmission | None) -> str:
    """A form implies its channel; a channel named beside it is checked by ingest."""
    if form is not None and "channel" not in payload.model_fields_set:
        return Channel.FORM
    return payload.channel


def _form_of(payload: CommunicationCreateIn) -> FormSubmission | None:
    """The payload's form, checked; exactly one of `text` and `form` is sent."""
    if (payload.text is None) == (payload.form is None):
        message = "Send the text or a form, not both"
        if payload.text is None:
            message = "Send the text or a form"
        raise InvalidInputError(
            message,
            fields=[FieldError("text", message), FieldError("form", message)],
        )
    if payload.form is None:
        return None
    return services.form_submission(
        rating=payload.form.rating,
        max_rating=payload.form.max_rating,
        answers=[(pair.question, pair.answer) for pair in payload.form.answers],
        comment=payload.form.comment,
    )


@communications_router.post(
    "/upload",
    response=CREATE_RESPONSES,
    throttle=FILE_WRITE,
    operation_id="communications_upload",
    summary="Submit a communication as a .txt transcript or a .eml email",
    description=CREATE_DESCRIPTION + CHANNELS_DESCRIPTION + UPLOAD_CHANNELS_DESCRIPTION,
)
async def upload_communication(
    request: HttpRequest,
    details: Form[CommunicationFormIn],
    file: File[UploadedFile],
    wait: float = Query(default=0.0, ge=0.0, le=MAX_WAIT_SECONDS),
) -> Status[CreateResponse]:
    require(current_actor(request), Permission.COMMUNICATIONS_INGEST)  # before the file
    name = file.name or ""
    _check_upload_name(name)
    base = IngestRequest(
        filename=name,
        channel=details.channel,
        product_id=details.product_id,
        product_code=details.product_code,
        campaign_id=details.campaign_id,
        event_time=details.event_time,
        date_of_call=details.date_of_call,
        mid=details.mid,
        phone=details.phone,
        email=details.email,
        full_name=details.full_name,
        address=details.address,
        interaction_ref=details.interaction_ref,
        idempotency_key=details.idempotency_key,
        model=details.model,
        prompt_style=details.prompt_style,
        source=_source(request),
    )
    if services.is_email_file(name):
        if "channel" in details.model_fields_set and details.channel != Channel.EMAIL:
            message = "A .eml file is an email"
            raise InvalidInputError(message, fields=[FieldError("channel", "must be email")])
        data = _email_bytes(file)
        # Off the event loop: a hostile message is bounded, not free to read.
        parsed = await sync_to_async(services.read_email)(filename=name, data=data)
        ingest_request = services.with_email(base, parsed)
    else:
        data = file.read()
        text = services.read_transcript(filename=name, data=data)
        content_type = file.content_type or "text/plain"
        ingest_request = replace(base, text=text, raw=data, content_type=content_type)
    return await _submit(request, ingest_request, wait)


@communications_router.get(
    "", response=Envelope[CommunicationPage], operation_id="communications_list"
)
def list_communications(
    request: HttpRequest,
    customer: str | None = Query(default=None, max_length=32),
    campaign_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    batch_id: uuid.UUID | None = Query(default=None),
    channel: Channel | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[CommunicationPage]:
    queryset = communication_selectors.communications_of(
        current_org(request),
        customer_mid=customer,
        campaign_id=campaign_id,
        status=status,
        batch_id=batch_id,
        channel=channel,
    )
    page = paginate(queryset, cursor=cursor, limit=limit)
    return ok(CommunicationPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@communications_router.get(
    "/{communication_id}",
    response=Envelope[CommunicationDetailOut],
    operation_id="communications_get",
)
def get_communication(
    request: HttpRequest, communication_id: uuid.UUID
) -> Envelope[CommunicationDetailOut]:
    detail = selectors.communication_detail(current_org(request), communication_id)
    return ok(_detail_out(detail))


@communications_router.get(
    "/{communication_id}/assessments",
    response=Envelope[list[AssessmentOut]],
    operation_id="assessments_list",
)
def list_assessments(
    request: HttpRequest, communication_id: uuid.UUID
) -> Envelope[list[AssessmentOut]]:
    communication = communication_selectors.communication_or_404(
        current_org(request), communication_id
    )
    rows = communication_selectors.assessments_of(communication)
    return ok([AssessmentOut.from_orm(a) for a in rows])


@communications_router.get(
    "/{communication_id}/shadow-assessments",
    response=Envelope[list[ShadowAssessmentOut]],
    auth=session_auth,
    throttle=SHADOW_READ,
    operation_id="shadow_assessments_list",
    summary="Shadow models' assessments of the communication, newest first (research.manage)",
)
def list_shadow_assessments(
    request: HttpRequest, communication_id: uuid.UUID
) -> Envelope[list[ShadowAssessmentOut]]:
    membership = require(current_membership(request), Permission.RESEARCH_MANAGE)
    communication = communication_selectors.communication_or_404(membership.org, communication_id)
    rows = communication_selectors.shadow_assessments_of(communication)
    return ok([ShadowAssessmentOut.from_orm(row) for row in rows])


# ---- decisions -------------------------------------------------------------------------


@decisions_router.get("", response=Envelope[DecisionPage], operation_id="decisions_list")
def list_decisions(
    request: HttpRequest,
    customer: str | None = Query(default=None, max_length=32),
    campaign_id: uuid.UUID | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[DecisionPage]:
    queryset = selectors.decisions_of(
        current_org(request), customer_mid=customer, campaign_id=campaign_id
    )
    page = paginate(queryset, cursor=cursor, limit=limit)
    return ok(DecisionPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@decisions_router.get(
    "/{decision_id}", response=Envelope[DecisionOut], operation_id="decisions_get"
)
def get_decision(request: HttpRequest, decision_id: uuid.UUID) -> Envelope[DecisionOut]:
    return ok(DecisionOut.from_orm(selectors.decision_or_404(current_org(request), decision_id)))


@decisions_router.post(
    "/{decision_id}/recompute",
    response={201: Envelope[DecisionOut], 409: RecomputeRefusedOut},
    auth=session_auth,
    throttle=RECOMPUTE,
    operation_id="decisions_recompute",
    summary="Decide a decision's window again with the current policy (catalog.manage)",
    description=(
        "Decides the decision's window again with the campaign's current policy and the "
        "stored scores; nothing is scored again. A per-communication decision (window "
        "`default`) is decided from its one assessment; a windowed one over what its window "
        "holds now. 201 with the new engine version, which supersedes this one, and a "
        "`decision.recomputed` audit event naming the window. 409 `no_change` when the "
        "result is what this version says; 409 `decision_superseded` when this is not its "
        "window's current version; 409 `human_verdict_current` while a person's verdict "
        "holds the window (a human version, or a review of evidence that disagrees with "
        "one): only new evidence or another verdict replaces it; 409 `window_waiting` while "
        "the window waits for more channels (it is decided at its cutoff, or when the next "
        "channel arrives); 409 `legacy_decision` for a `default` version of a windowed "
        "campaign (made before the campaign decided by windows: it is not recomputed); 409 "
        "`model_inactive` when the policy's model is no longer active. Session only."
    ),
)
def recompute_decision(
    request: HttpRequest, decision_id: uuid.UUID
) -> Status[Envelope[DecisionOut]]:
    membership = current_membership(request)
    require(membership, Permission.CATALOG_MANAGE)  # before the decision is read
    decision = selectors.decision_or_404(membership.org, decision_id)
    written = decision_services.recompute(membership, decision)
    return Status(201, ok(DecisionOut.from_orm(written)))
