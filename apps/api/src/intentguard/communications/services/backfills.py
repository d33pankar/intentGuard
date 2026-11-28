"""Backfills (ADR-0036, slice 4.11): a model version scoring a campaign's past communications
in bulk, as shadow assessments and nothing else.

A backfill never writes an assessment that decides and never a decision: its only writes are
`ShadowAssessment` rows, the call rows of what it sent, its own items and counts, and its audit
events (`tests/integration/test_backfill.py` holds the decision tables to a fingerprint before and
after). It covers **items** (`backfill_items`): one per communication, written when it starts,
each moved out of `pending` once, the counts following. Two modes:

- **`jobs`**: one `shadow_score` job per communication, on the `shadow` queue for a local
  version and on the `llm` queue for a remote one, at priority 1, the lowest, with the live
  shadow job's key for the same prompt style (`domain.shadow.job_key`: a communication, a
  version and a style, which is what makes a shadow row unique): a backfill and a live rule
  queue one waiting job between them, and one in another style is no obstacle to it. An item
  whose key already waits is `skipped` (the live job writes its row). Each job moves its item
  once it ran (`settle_job`), so a job counted twice counts once, and the run that closes the
  last item completes the backfill. A job of a backfill that is no longer running makes no call.
- **`provider_batch`** (a provider with a batch interface): one batch of requests submitted by
  `provider_batches.submit`, polled and read by `provider_batches.poll` (see there).

**The estimate** (`estimate`) writes nothing and does no work linear in the backfill's text: the
communications the range holds, the characters that would be sent (an upper bound from the stored
lengths, each at most the 12,000 a call sends: nothing is masked in a request), the credential's
cap left today, and a `count_token`, a keyed hash of the count and the range. **Starting**
(`start`) counts again and answers 422 `backfill_changed` when the count is not the one the token
names, so a client cannot start what it did not see; 409 `consent_missing` without an owner's
consent for the credential's host, and 409 `llm_daily_cap_reached` when the credential has fewer
requests left today than there are communications to score (every request counts against the
day's cap the day it is sent, in jobs mode, or reserved, in provider-batch mode).

**Cancelling** stops what has not been sent: queued jobs are dropped; a provider batch is asked
to cancel (best effort) and the results of the requests the provider had already processed are
stored when it ends, since they were sent.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final

import structlog
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import QuerySet, Sum, Value
from django.db.models.functions import Least
from django.utils import timezone

from intentguard.audit.services import record
from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog.models import Campaign
from intentguard.communications import selectors
from intentguard.communications.models import (
    BACKFILL_LIMIT_MAX,
    Backfill,
    BackfillItemStatus,
    BackfillMode,
    BackfillStatus,
    Communication,
)
from intentguard.communications.services import backfill_items as items
from intentguard.communications.services.llm import LlmCapReachedError, cap_left_today
from intentguard.communications.services.shadow import (
    BACKFILL_DONE,
    BACKFILL_FAILED,
    BACKFILL_STOPPED,
    SHADOW_TASK,
    TEXT_PURGED,
    shadow_job,
)
from intentguard.core import queue
from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError, FieldError, InvalidInputError, NotFoundError
from intentguard.domain.audit import AuditAction
from intentguard.domain.auth import Permission
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import BATCH_PROVIDERS, Membership, Organization, ProviderCredential
from intentguard.orgs.services import require
from intentguard.scoring.llm import batch as batch_api
from intentguard.scoring.llm.prompt import MAX_SENT_CHARS

log = structlog.get_logger(__name__)

UNIQUE_UNSETTLED: Final = "uniq_backfill_unsettled"
# What a request costs beyond its text, bytes: the system prompt, the schema and the envelope
# (about 2.1 KB measured); and what a character costs at most, bytes (UTF-8).
REQUEST_OVERHEAD_BYTES: Final = 3_000
BYTES_PER_CHARACTER: Final = 3
ID_CHUNK: Final = 1_000  # ids in one `IN (...)`


class BackfillChangedError(InvalidInputError):
    code = "backfill_changed"
    title = "The communications in range changed since the estimate"


class BackfillEmptyError(InvalidInputError):
    code = "backfill_empty"
    title = "There is nothing to score in this range"


class BackfillTooLargeError(InvalidInputError):
    code = "backfill_too_large_for_batch"
    title = "The range is too large for one provider batch"


class BackfillModeError(InvalidInputError):
    code = "backfill_mode_unsupported"
    title = "This model version cannot be backfilled this way"


class BackfillInProgressError(ConflictError):
    code = "backfill_in_progress"
    title = "This model version is already being backfilled on this campaign"


class BackfillNotRunningError(ConflictError):
    code = "backfill_not_running"
    title = "The backfill is no longer running"


@dataclass(frozen=True, slots=True)
class BackfillRange:
    """What a client asks to backfill: validated, not yet counted."""

    model_version_id: uuid.UUID
    campaign_id: uuid.UUID
    range_from: datetime
    range_to: datetime
    limit: int
    mode: str
    prompt_style: str | None = None


@dataclass(frozen=True, slots=True)
class BackfillEstimate:
    count: int  # the communications that would be scored
    requests: int  # the calls that may be made: `count` for a remote version, 0 for a local one
    characters: int  # sent, after masking and the cut; from a sample when `sampled`
    sampled: bool
    request_bytes: int  # a provider batch's size, estimated
    cap_remaining: int | None  # the credential's requests left today; None for a local version
    consent_granted: bool | None  # an owner's consent for the credential's host; None if local
    batch_supported: bool  # the version's provider has a batch interface
    fits_one_batch: bool  # in `provider_batch` mode, the range fits one batch of the provider
    count_token: str


@dataclass(frozen=True, slots=True)
class _Plan:
    """A request resolved: the version and campaign as the organization may use them."""

    model: ModelVersion
    campaign: Campaign
    credential: ProviderCredential | None
    style: str
    asked: BackfillRange

    @property
    def remote(self) -> bool:
        return self.credential is not None


def _checked(actor: Membership, asked: BackfillRange) -> _Plan:
    require(actor, Permission.RESEARCH_MANAGE)
    if not asked.range_from < asked.range_to:
        raise InvalidInputError(
            "The range ends after it starts",
            fields=[FieldError("range_to", "must be after `range_from`")],
        )
    if not 1 <= asked.limit <= BACKFILL_LIMIT_MAX:
        raise InvalidInputError(
            "The limit is a number of communications",
            fields=[FieldError("limit", f"1 to {BACKFILL_LIMIT_MAX}")],
        )
    if asked.mode not in BackfillMode.values:
        raise InvalidInputError(
            "Unknown mode", fields=[FieldError("mode", " or ".join(BackfillMode.values))]
        )
    model = model_selectors.shadowable_model(actor.org, asked.model_version_id)
    if model is None:
        raise NotFoundError("Not a model this organization may shadow")
    campaign = catalog_selectors.campaign_or_404(actor.org, asked.campaign_id)
    try:
        style = model_services.check_prompt_style(model, asked.prompt_style or None) or ""
    except InvalidInputError as exc:
        raise InvalidInputError(
            "The model takes no such prompt style",
            fields=[FieldError("prompt_style", str(exc))],
        ) from None
    credential = (
        model_services.credential_of_model(model)
        if model.family == model_services.LLM_FAMILY
        else None
    )
    if asked.mode == BackfillMode.PROVIDER_BATCH and (
        credential is None or credential.provider not in BATCH_PROVIDERS
    ):
        raise BackfillModeError(
            "Only an Anthropic or a Google model version can be backfilled through the "
            "provider's batch interface",
            fields=[FieldError("mode", "use `jobs` for this model version")],
        )
    return _Plan(model=model, campaign=campaign, credential=credential, style=style, asked=asked)


def _candidate_ids(org: Organization, plan: _Plan) -> list[uuid.UUID]:
    """What the backfill would cover: the campaign's candidates in range, oldest first, the
    first `limit` of them (`selectors.backfill_candidates`)."""
    candidates = selectors.backfill_candidates(
        org,
        campaign_id=plan.campaign.pk,
        start=plan.asked.range_from,
        end=plan.asked.range_to,
        model_version_id=plan.model.pk,
        prompt_style=plan.style,
    )
    return list(candidates.values_list("pk", flat=True)[: plan.asked.limit])


def count_token(plan_range: BackfillRange, *, org_id: uuid.UUID, style: str, count: int) -> str:
    """A hash of the count and the range, keyed (`SECRET_KEY`): what the estimate hands out
    and `start` checks the fresh count against."""
    message = "|".join(
        [
            str(org_id),
            str(plan_range.model_version_id),
            str(plan_range.campaign_id),
            style,
            plan_range.range_from.isoformat(),
            plan_range.range_to.isoformat(),
            str(plan_range.limit),
            plan_range.mode,
            str(count),
        ]
    )
    return hmac.new(settings.SECRET_KEY.encode(), message.encode(), hashlib.sha256).hexdigest()


def estimate(*, actor: Membership, asked: BackfillRange) -> BackfillEstimate:
    """What starting `asked` now would do. Writes nothing, and reads no transcript."""
    plan = _checked(actor, asked)
    ids = _candidate_ids(actor.org, plan)
    count = len(ids)
    credential = plan.credential
    characters = _characters(actor.org, ids) if plan.remote else 0
    request_bytes = count * REQUEST_OVERHEAD_BYTES + characters * BYTES_PER_CHARACTER
    return BackfillEstimate(
        count=count,
        requests=count if plan.remote else 0,
        characters=characters,
        sampled=plan.remote and count > 0,
        request_bytes=request_bytes if plan.remote else 0,
        cap_remaining=None if credential is None else cap_left_today(credential),
        consent_granted=(
            None
            if credential is None
            else org_selectors.consent_granted(credential.org_id, credential.host)
        ),
        batch_supported=credential is not None and credential.provider in BATCH_PROVIDERS,
        fits_one_batch=_fits_one_batch(plan, count=count, request_bytes=request_bytes),
        count_token=count_token(asked, org_id=actor.org_id, style=plan.style, count=count),
    )


def _fits_one_batch(plan: _Plan, *, count: int, request_bytes: int) -> bool:
    """Whether a `provider_batch` backfill of this size is one batch of the provider's, by its
    documented limits; always true for any other mode."""
    credential = plan.credential
    if plan.asked.mode != BackfillMode.PROVIDER_BATCH or credential is None:
        return True
    return not batch_api.too_large_for_one_batch(
        credential.provider, count=count, request_bytes=request_bytes
    )


def _characters(org: Organization, ids: list[uuid.UUID]) -> int:
    """An upper bound on the characters the communications would send: the stored length of
    each, at most the `MAX_SENT_CHARS` a call sends (a transcript's agent turns, which a call
    does not send, count here, and masking, which only shortens, is not applied). One SUM in
    the database, by id: no text is read, so the cost does not grow with the text."""
    total = 0
    for start in range(0, len(ids), ID_CHUNK):
        chunk = ids[start : start + ID_CHUNK]
        total += (
            Communication.objects.for_org(org)
            .filter(pk__in=chunk)
            .aggregate(total=Sum(Least("text_chars", Value(MAX_SENT_CHARS))))["total"]
            or 0
        )
    return int(total)


def start(*, actor: Membership, asked: BackfillRange, token: str) -> Backfill:
    """Start the backfill the estimate described: 422 `backfill_changed` when the count is no
    longer the one `token` names, 409 `consent_missing`, 409 `llm_daily_cap_reached`, 422
    `backfill_too_large_for_batch`, 409 `backfill_in_progress`; its items and its jobs (jobs
    mode) or its submission (provider batch) written, with its event, in one transaction."""
    plan = _checked(actor, asked)
    model_services.check_llm_consent(plan.model)  # 409 `consent_missing`
    ids = _candidate_ids(actor.org, plan)
    _check_start(actor, plan, ids, token)
    try:
        with transaction.atomic():
            backfill = _insert(actor, plan, ids)
            _record(actor, backfill, plan.model, AuditAction.BACKFILL_STARTED)
    except IntegrityError as exc:
        if violated_constraint(exc) != UNIQUE_UNSETTLED:
            raise
        raise BackfillInProgressError(
            "This model version is already being backfilled on this campaign"
        ) from None
    backfill.refresh_from_db()
    return backfill


def _check_start(actor: Membership, plan: _Plan, ids: list[uuid.UUID], token: str) -> None:
    """The refusals before anything is written."""
    expected = count_token(plan.asked, org_id=actor.org_id, style=plan.style, count=len(ids))
    if not hmac.compare_digest(expected.encode(), token.encode("utf-8")):
        raise BackfillChangedError(
            "The communications in range changed since the estimate: estimate again"
        )
    if not ids:
        raise BackfillEmptyError("There is nothing to score in this range")
    credential = plan.credential
    if credential is None:
        return
    if cap_left_today(credential) < len(ids):
        raise LlmCapReachedError(
            "The credential has fewer requests left today than the range holds"
        )
    size = len(ids) * REQUEST_OVERHEAD_BYTES + _characters(actor.org, ids) * BYTES_PER_CHARACTER
    if not _fits_one_batch(plan, count=len(ids), request_bytes=size):
        raise BackfillTooLargeError(
            "The range is too large for one provider batch: narrow it, or use `jobs`"
        )


def _insert(actor: Membership, plan: _Plan, ids: list[uuid.UUID]) -> Backfill:
    """The backfill, its items, and its jobs or its submission, in the caller's transaction."""
    asked = plan.asked
    backfill = Backfill.objects.create(
        org=actor.org,
        model_version=plan.model,
        campaign=plan.campaign,
        prompt_style=plan.style,
        range_from=asked.range_from,
        range_to=asked.range_to,
        limit=asked.limit,
        mode=asked.mode,
        total=len(ids),
        created_by=actor.user,
    )
    items.create_items(backfill, ids)
    if asked.mode == BackfillMode.JOBS:
        _queue_jobs(backfill, ids, remote=plan.remote)
    else:
        from intentguard.communications.services import provider_batches as batches

        batches.queue_submission(backfill)
    return backfill


def _queue_jobs(backfill: Backfill, ids: list[uuid.UUID], *, remote: bool) -> None:
    """One job per communication, in the caller's transaction. A key that already waits (a
    live shadow job in the same style, or another run) is left to that job: its item is
    `skipped`."""
    jobs = [
        shadow_job(
            communication_id,
            backfill.model_version_id,
            prompt_style=backfill.prompt_style,
            remote=remote,
            backfill_id=backfill.pk,
        )
        for communication_id in ids
    ]
    refused = queue.defer_unclaimed(jobs)
    items.skip_items(
        backfill.pk, [uuid.UUID(str(job.task_kwargs["communication_id"])) for job in refused]
    )


def backfills_of(*, actor: Membership, model_id: uuid.UUID) -> QuerySet[Backfill]:
    """The model version's backfills in the organization, newest first (`research.manage`);
    404 for a version the organization may not read."""
    require(actor, Permission.RESEARCH_MANAGE)
    if not model_selectors.models_visible_to(actor.org).filter(pk=model_id).exists():
        raise NotFoundError("Model not found")
    return selectors.backfills_of_model(actor.org, model_id)


def backfill_of(*, actor: Membership, backfill_id: uuid.UUID) -> Backfill:
    """One of the organization's backfills (`research.manage`); 404 for any other."""
    require(actor, Permission.RESEARCH_MANAGE)
    return selectors.backfill_or_404(actor.org, backfill_id)


def cancel(*, actor: Membership, backfill_id: uuid.UUID) -> Backfill:
    """Stop what has not been sent. Jobs mode: its queued jobs make no call, and it is over.
    Provider batch: the provider is asked to cancel (best effort, by a job on the `llm`
    queue); the results of requests it had already processed are stored when the batch ends,
    and only then is the backfill over. 409 `backfill_not_running` once it is."""
    require(actor, Permission.RESEARCH_MANAGE)
    with transaction.atomic():
        backfill = (
            Backfill.objects.for_org(actor.org)
            .select_for_update(of=("self",))
            .filter(pk=backfill_id)
            .first()
        )
        if backfill is None:
            raise NotFoundError("Backfill not found")
        if backfill.status != BackfillStatus.RUNNING:
            raise BackfillNotRunningError("The backfill is no longer running")
        backfill.status = BackfillStatus.CANCELLED
        out = bool(backfill.provider_batch_id) or backfill.upload_started_at is not None
        if backfill.mode == BackfillMode.JOBS or not out:
            backfill.completed_at = timezone.now()  # nothing is out there to wait for
        if not out:  # nothing was uploaded: what was held for a retry is released
            backfill.reserved_requests = 0
            backfill.reserved_at = None
        backfill.save(
            update_fields=[
                "status",
                "completed_at",
                "reserved_requests",
                "reserved_at",
                "updated_at",
            ]
        )
        _drop_waiting_work(backfill)
        model = model_selectors.version_by_id(backfill.model_version_id)
        if model is not None:
            _record(actor, backfill, model, AuditAction.BACKFILL_CANCELLED)
    return backfill


def _drop_waiting_work(backfill: Backfill) -> None:
    """What a cancelled backfill still has waiting is dropped, so its keys are free: its jobs
    (one a worker holds finishes, and one that gets through later makes no call), or its
    submission; and a submitted batch is asked to cancel."""
    if backfill.mode == BackfillMode.JOBS:
        queue.drop_waiting(SHADOW_TASK, backfill_id=str(backfill.pk))
        return
    from intentguard.communications.services import provider_batches as batches

    queue.drop_waiting(batches.SUBMIT_TASK, backfill_id=str(backfill.pk))
    if backfill.provider_batch_id:
        batches.queue_cancellation(backfill)


def _record(
    actor: Membership, backfill: Backfill, model: ModelVersion, action: AuditAction
) -> None:
    """The backfill's event: ids, counts and the range, never a communication's text."""
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=action,
        subject_type="backfill",
        subject_id=backfill.pk,
        subject_label=f"{model.name} {model.version}"[:120],
        context={
            "model_version_id": str(backfill.model_version_id),
            "campaign_id": str(backfill.campaign_id),
            "mode": backfill.mode,
            "prompt_style": backfill.prompt_style,
            "range_from": backfill.range_from.isoformat(),
            "range_to": backfill.range_to.isoformat(),
            "limit": backfill.limit,
            "total": backfill.total,
            "done": backfill.done,
            "failed": backfill.failed,
        },
    )


# ---- progress ------------------------------------------------------------------------------
# A job moves its item once (`backfill_items.settle_item`): run twice, it counts once.


def settle_job(backfill_id: uuid.UUID, communication_id: uuid.UUID, outcome: str) -> None:
    """What a backfill's job did, on its item: done (scored, already scored, needing no row),
    skipped (the text was purged since), failed with the outcome's code, or, when the backfill
    was cancelled, nothing."""
    if outcome in BACKFILL_DONE and outcome != TEXT_PURGED:
        items.settle_item(backfill_id, communication_id, BackfillItemStatus.DONE)
    elif outcome == TEXT_PURGED:
        items.settle_item(backfill_id, communication_id, BackfillItemStatus.SKIPPED)
    elif outcome in BACKFILL_FAILED:
        items.settle_item(backfill_id, communication_id, BackfillItemStatus.FAILED, outcome)
    elif outcome != BACKFILL_STOPPED:
        items.settle_item(backfill_id, communication_id, BackfillItemStatus.FAILED, "shadow_failed")


def fail_job(backfill_id: uuid.UUID, communication_id: uuid.UUID, code: str) -> None:
    """A job no retry follows failed: its item fails with the fixed code of why."""
    items.settle_item(backfill_id, communication_id, BackfillItemStatus.FAILED, code)
