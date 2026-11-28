"""Polling a provider batch and storing its results (ADR-0036, slice 4.11), by the
`poll_provider_batches` job of the `llm` queue, every five minutes, one run at a time.

Each unsettled batch is asked where it stands. While it runs nothing changes. When it ends, its
results are read (they arrive in any order, each by the key it was submitted under) and each is
stored through `shadow.store_batched`, the path `score_shadow` writes by: it reads the credential
and the consent again, so an answer received after a revocation is discarded.

- **Only what was sent is stored.** A result is matched to the backfill's **items**: it is stored
  only when its key is an item of this backfill that was `sent` in this batch. A key that is
  not one (the organization's other communications included), or that comes twice, is not stored;
  those are counted, by number only, in one log line. A result for an item already settled (a poll
  repeated after a failure) changes nothing.
- A request that ended `errored`, `expired` or `canceled`, a refusal, an answer that broke its
  schema, and a request nobody answered settle as failed with their own fixed codes; a batch the
  provider failed or let expire as a whole settles the backfill `failed`; one older than 48 hours
  is cancelled and given up.
- Once a credential is revoked, its host's consent is gone, its host is off the operator's
  allowlist or the version is disabled, the batch is **not read at all** and the backfill
  settles `failed` with that code at once (a cancelled one stays `cancelled` and settles): the
  decision is final, the items stay unscored, and the model is free to be backfilled again. A
  batch older than 48 hours is given up even when this worker has no key to cancel it with.
- Reading holds no lock while it waits on the provider (4.10's rule), and a poll that fails after
  storing is repeated from the same items: the move out of `sent` is the count.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

import structlog
from django.utils import timezone

from intentguard.communications import selectors
from intentguard.communications.models import (
    Backfill,
    BackfillItem,
    BackfillItemStatus,
    BackfillStatus,
    Communication,
    LlmCallPurpose,
)
from intentguard.communications.services import backfill_items as items
from intentguard.communications.services import llm, shadow
from intentguard.communications.services.provider_batches import (
    BATCH_EXPIRED,
    BATCH_FAILED,
    BATCH_TIMEOUT,
    CHUNK,
    ITEM_CANCELED,
    ITEM_ERRORED,
    ITEM_EXPIRED,
    ITEM_MISSING,
    REQUEUED,
    SETTLED,
    STOPPED,
    SUBMIT_UNKNOWN,
    WAITING,
    PollReport,
    cancel_quietly,
    queue_submission,
    settle,
    settle_unsent,
)
from intentguard.core.db import database_error_fields, is_database_error
from intentguard.core.tenancy import org_scope, starts_unscoped, system_scope
from intentguard.customers import selectors as customer_selectors
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs.models import ProviderCredential
from intentguard.scoring import pipeline
from intentguard.scoring.llm import batch as batch_api
from intentguard.scoring.llm import errors, prompt
from intentguard.scoring.llm.exchange import OK, REFUSED
from intentguard.scoring.llm.grounding import ground
from intentguard.scoring.llm.scorer import LlmVerdict

log = structlog.get_logger(__name__)

GIVE_UP_AFTER: Final = timedelta(hours=48)  # providers end a batch within 24 hours
_ITEM_CODES: Final = {
    batch_api.ERRORED: ITEM_ERRORED,
    batch_api.CANCELED: ITEM_CANCELED,
    batch_api.EXPIRED_ITEM: ITEM_EXPIRED,
}


@starts_unscoped
def poll() -> PollReport:
    """Ask every unsettled provider batch where it stands, read the ones that ended and queue
    the unsubmitted ones again; one backfill's trouble never stops the others."""
    llm.require_permit()
    polled = settled = requeued = failed = 0
    # Across organizations: selected in system scope, each backfill polled in its own
    # organization's (ADR-0039).
    with system_scope("poll_provider_batches selects the backfills with a batch at a provider"):
        unsettled = list(selectors.unsettled_batches().values_list("pk", "org_id"))
    for backfill_id, org_id in unsettled:
        try:
            with org_scope(org_id):
                outcome = _poll_one(backfill_id)
        except Exception as exc:
            fields = (
                dict(database_error_fields(exc))
                if is_database_error(exc)
                else {"error_type": type(exc).__name__}
            )
            log.warning("backfill_poll_failed", backfill_id=str(backfill_id), **fields)
            failed += 1
            continue
        polled += outcome != REQUEUED
        settled += outcome == SETTLED
        requeued += outcome == REQUEUED
    return PollReport(polled=polled, settled=settled, requeued=requeued, failed=failed)


def _poll_one(backfill_id: uuid.UUID) -> str:
    backfill = selectors.backfill_by_id(backfill_id)
    if backfill is None or backfill.completed_at is not None:
        return STOPPED
    if not backfill.provider_batch_id:
        return _adopt(backfill, timezone.now())
    model = model_selectors.version_by_id(backfill.model_version_id)
    if model is None:
        return STOPPED
    try:
        credential = llm.checked_credential(model, LlmCallPurpose.BACKFILL_BATCH)
    except (errors.LlmCallError, model_services.ModelVersionDisabledError) as exc:
        # Final, whoever made the decision: a credential revoked, a consent withdrawn, a host
        # taken off the allowlist, a version disabled. No answer received after it is used, so
        # the batch is not read, its items stay unscored and the model is free to be backfilled
        # again (the unsettled backfill would otherwise hold `uniq_backfill_unsettled`).
        code = exc.code if isinstance(exc, errors.LlmCallError) else "model_disabled"
        settle(backfill.pk, code=code, fatal=True)
        return SETTLED
    return _poll_provider_guarded(backfill, model, credential)


def _poll_provider_guarded(
    backfill: Backfill, model: ModelVersion, credential: ProviderCredential
) -> str:
    """The provider asked; its refusals are outcomes: one that running again may fix leaves the
    backfill for the next tick, any other settles it `failed` with its fixed code."""
    try:
        return _poll_provider(backfill, model, credential, timezone.now())
    except errors.LlmCallError as exc:
        if exc.retryable:
            log.warning("backfill_poll_retry", backfill_id=str(backfill.pk), code=exc.code)
            return WAITING
        settle(backfill.pk, code=exc.code, fatal=True)
        return SETTLED


def _adopt(backfill: Backfill, now: datetime) -> str:
    """An unsubmitted backfill the poller found, its lease lapsed or never taken: settled when
    it was cancelled before anything was sent, failed when its upload's outcome is unknown (it is
    not sent again), else queued for submission again."""
    if backfill.submitting_until is not None and backfill.submitting_until > now:
        return WAITING
    if backfill.status == BackfillStatus.CANCELLED:
        settle_unsent(backfill, now)
        return SETTLED
    if backfill.upload_started_at is not None:
        settle(backfill.pk, code=SUBMIT_UNKNOWN, fatal=True)
        return SETTLED
    return REQUEUED if queue_submission(backfill) else WAITING


def _give_up(backfill: Backfill, credential: ProviderCredential) -> None:
    """A batch older than the providers' limit is cancelled, when this worker can (a worker
    with no key to open the credential with cannot: the operator cancels it at the provider),
    and given up."""
    try:
        cancel_quietly(llm.batch_client_for(credential), backfill)
    except errors.LlmCallError as exc:
        log.warning("backfill_cancel_skipped", backfill_id=str(backfill.pk), code=exc.code)
    settle(backfill.pk, code=BATCH_TIMEOUT, fatal=True)


def _poll_provider(
    backfill: Backfill, model: ModelVersion, credential: ProviderCredential, now: datetime
) -> str:
    if backfill.submitted_at is not None and now - backfill.submitted_at > GIVE_UP_AFTER:
        _give_up(backfill, credential)
        return SETTLED
    client = llm.batch_client_for(credential)
    owed = BackfillItem.objects.filter(backfill=backfill, status=BackfillItemStatus.SENT).count()
    state = client.status(backfill.provider_batch_id, expected=owed).state
    if state == batch_api.IN_PROGRESS:
        Backfill.objects.filter(pk=backfill.pk).update(last_polled_at=now)
        return WAITING
    if state in (batch_api.FAILED, batch_api.EXPIRED):
        code = BATCH_FAILED if state == batch_api.FAILED else BATCH_EXPIRED
        settle(backfill.pk, code=code, fatal=True)
        return SETTLED
    results = client.results(backfill.provider_batch_id, expected=owed)
    _store_results(backfill, model, credential, results)
    return SETTLED


def _store_results(
    backfill: Backfill,
    model: ModelVersion,
    credential: ProviderCredential,
    results: list[batch_api.BatchItem],
) -> None:
    """Each result stored under the key it was submitted under, in whatever order it came, for
    the items of this batch alone; then the requests nobody answered failed and the backfill
    settled. Nothing is counted but by an item's move out of `sent`, so a repeated poll counts
    the same results once."""
    org = org_selectors.organization(backfill.org_id)
    assert org is not None  # noqa: S101 - PROTECT keeps it
    codes: Counter[str] = Counter()
    seen: set[uuid.UUID] = set()
    stored = other = repeated = 0
    keyed = _keyed(results)
    for chunk in _chunks(keyed):
        statuses = items.status_of_items(backfill.pk, [key for key, _ in chunk])
        sent = [key for key, _ in chunk if statuses.get(key) == BackfillItemStatus.SENT]
        found = {c.pk: c for c in selectors.communications_by_id(backfill, sent)}
        context = _Context(
            backfill,
            model,
            credential,
            org.default_region,
            customer_selectors.identifier_values_many(
                org.pk, {c.customer_id for c in found.values()}
            ),
        )
        for key, result in chunk:
            status = statuses.get(key)
            if status is None:
                other += 1  # not an item of this backfill: never stored
            elif status != BackfillItemStatus.SENT or key in seen or key not in found:
                repeated += 1  # settled already, or a second answer for the key
            else:
                seen.add(key)
                code = _store_item(context, found[key], result)
                if code:
                    codes[code] += 1
                else:
                    stored += 1
    missing = items.close_open_items(backfill.pk, ITEM_MISSING, statuses=[BackfillItemStatus.SENT])
    if missing:
        codes[ITEM_MISSING] += missing
    log.info(
        "backfill_results_stored",
        backfill_id=str(backfill.pk),
        stored=stored,
        not_stored=sum(codes.values()),
        by_code=dict(codes),
        not_ours=other,
        repeated=repeated,
    )
    settle(backfill.pk, code=codes.most_common(1)[0][0] if codes else "", fatal=False)


def _keyed(results: list[batch_api.BatchItem]) -> list[tuple[uuid.UUID, batch_api.BatchItem]]:
    """The results whose key is a communication id, in the order the provider gave them."""
    keyed: list[tuple[uuid.UUID, batch_api.BatchItem]] = []
    for result in results:
        try:
            keyed.append((uuid.UUID(result.key), result))
        except ValueError:
            continue
    return keyed


def _chunks(
    keyed: list[tuple[uuid.UUID, batch_api.BatchItem]],
) -> Iterator[list[tuple[uuid.UUID, batch_api.BatchItem]]]:
    for start in range(0, len(keyed), CHUNK):
        yield keyed[start : start + CHUNK]


@dataclass(frozen=True, slots=True)
class _Context:
    """What storing a chunk of results needs."""

    backfill: Backfill
    model: ModelVersion
    credential: ProviderCredential
    region: str
    identifiers: dict[uuid.UUID, tuple[list[str], list[str]]]


def _store_item(
    context: _Context, communication: Communication, result: batch_api.BatchItem
) -> str | None:
    """One result stored and its item moved: the fixed code of why it failed, or None (it is in,
    or needed no row). The answer is validated and grounded here as a live call's is."""
    code, status = _verdict(context, communication, result)
    items.settle_item(context.backfill.pk, communication.pk, status, code or "")
    return code


def _failure_of(result: batch_api.BatchItem) -> str | None:
    """The fixed code of why a result gave no answer to store, or None when it holds one."""
    exchange = result.exchange
    if result.result != batch_api.SUCCEEDED or exchange is None:
        return _ITEM_CODES.get(result.result, ITEM_ERRORED)
    if exchange.outcome == REFUSED:
        return errors.LlmProviderRefusalError.code
    if exchange.outcome != OK or exchange.answer is None:
        return errors.LlmInvalidOutputError.code
    return None


def _verdict(
    context: _Context, communication: Communication, result: batch_api.BatchItem
) -> tuple[str | None, str]:
    """The item's end: (the failure's code or None, the status it moves to)."""
    failure = _failure_of(result)
    if failure is not None:
        return failure, BackfillItemStatus.FAILED
    if communication.text is None:
        return None, BackfillItemStatus.SKIPPED  # purged since: nothing to shadow, nothing owed
    assert result.exchange is not None and result.exchange.answer is not None  # noqa: S101
    answer = result.exchange.answer
    phones, emails = context.identifiers.get(communication.customer_id, ([], []))
    outgoing = prompt.outgoing_text(
        pipeline.prepare(communication.text).scoped,
        region=context.region,
        phones=phones,
        emails=emails,
    )
    verdict = LlmVerdict(
        answer=answer,
        grounding=ground(answer.quotes, outgoing.text),
        truncated=outgoing.truncated,
        provider=context.credential.provider,
        provider_model=context.credential.model,
        prompt_version=prompt.PROMPT_VERSION,
    )
    try:
        outcome = shadow.store_batched(communication, context.model, context.backfill, verdict)
    except (errors.LlmCredentialRevokedError, errors.LlmConsentMissingError) as exc:
        return exc.code, BackfillItemStatus.FAILED  # an answer after a revocation is discarded
    if outcome == shadow.TEXT_PURGED:
        return None, BackfillItemStatus.SKIPPED
    if outcome in shadow.BACKFILL_DONE:
        return None, BackfillItemStatus.DONE
    return outcome, BackfillItemStatus.FAILED
