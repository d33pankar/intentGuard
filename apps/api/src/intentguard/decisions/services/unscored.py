"""Communications that will not be scored (ADR-0035, slice 4.8): one whose scoring failed
for good, and one whose text retention removed first.

A failure still runs the opt-out guard over the stored text (`fail_scoring`): the rule is
deterministic and needs no model, so an opt-out whose scoring failed is recorded and
decided as the job would have, never lost. Anything else settles `failed`, or `skipped`,
and in a windowed campaign the window still waits for its cutoff. Every writer here takes
the scoring job's order: the communication's row, then the effective customer; the guard
needs no model, so no version is held. The names a test may patch on the package are
called through it (`core.<name>`)."""

from __future__ import annotations

import uuid
from typing import Final

import structlog
from django.db import DatabaseError, transaction

from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog.models import Campaign
from intentguard.communications import services as communication_services
from intentguard.communications.models import (
    UNGUARDED_ERROR_PREFIX,
    Communication,
    CommunicationStatus,
)
from intentguard.core.db import database_error_fields, is_database_error
from intentguard.core.guards import guards_named
from intentguard.customers import selectors as customer_selectors
from intentguard.decisions import services as core
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.services import resolve_model
from intentguard.scoring import pipeline

log = structlog.get_logger(__name__)

# What the opt-out guard did with a communication that will not be scored.
STOPPED: Final = "stopped"
NOT_OPT_OUT: Final = "not_opt_out"
TEXT_GONE: Final = "text_gone"
GUARD_FAILED: Final = "guard_failed"
# What a retry of the guard did (`retry_guard`).
RETRY_STOPPED: Final = "stopped"
RETRY_CLEARED: Final = "cleared"
RETRY_UNGUARDED: Final = "unguarded"
RETRY_SKIPPED: Final = "skipped"


def skip_scoring(communication_id: uuid.UUID, campaign: Campaign) -> core.ProcessOutcome:
    """A communication whose text retention removed before it was scored: skipped, under
    its row lock, and in a windowed campaign its window waits all the same."""
    with transaction.atomic():
        locked = (
            Communication.objects.select_for_update(of=("self",))
            .select_related("customer")
            .get(pk=communication_id)
        )
        if locked.status == CommunicationStatus.SCORED:
            return core.ProcessOutcome("already_scored")
        communication_services.mark_skipped(locked, core.TEXT_PURGED)
        wait_unscored(locked, campaign)
    return core.ProcessOutcome("skipped")


def fail_scoring(communication_id: uuid.UUID, error: str) -> None:
    """A communication whose scoring failed for good (its last run, or a job the stalled
    recovery gave up), unless it was scored meanwhile. Its stored text first meets the
    opt-out guard alone (`guard_outcome`): an opt-out is recorded and decided as the
    job would have (`scored`), so a customer's stop is never lost to a failing model or
    database; a guard step that raises leaves the error's fixed code `unguarded: `, so the
    cutoff sweep runs the guard again (`retry_guard`). Otherwise it ends `failed`, with
    an error that quotes no text, and in a
    windowed campaign its window still reaches its cutoff: it waits as a window that heard
    nothing usable does. One transaction, in the scoring job's order: the communication's
    row, then the effective customer; the window's part in a savepoint, so a database
    error or a merge in flight there leaves the communication `failed` all the same
    (logged, `window_wait_failed`; the `close_windows` backstop adopts the window). A
    communication that does not exist (it cannot, but a job named it) changes nothing."""
    with transaction.atomic():
        locked = (
            Communication.objects.select_for_update(of=("self",))
            .select_related("org", "customer", "campaign", "requested_model_version")
            .filter(pk=communication_id)
            .first()
        )
        if locked is None or locked.status == CommunicationStatus.SCORED:
            return
        guard = guard_outcome(locked)
        if guard == STOPPED:
            return
        # A guard that could not run is tried again by the cutoff sweep (`retry_guard`).
        code = f"{UNGUARDED_ERROR_PREFIX}{error}" if guard == GUARD_FAILED else error
        communication_services.mark_failed(communication_id, code)
        try:
            with transaction.atomic():
                wait_unscored(locked, locked.campaign)
        except (DatabaseError, core.MergeInProgressError) as exc:
            # The failure settles whatever the window's evaluation met (a job never
            # poisons a batch): the savepoint goes, the error is logged by type, SQLSTATE
            # and constraint. A savepoint that could not be rolled back (the connection
            # is gone) loses the transaction: that goes up, and the job is run again.
            if transaction.get_rollback():
                raise
            log.error("window_wait_failed", communication_id=str(communication_id), **_fields(exc))


def settled_by_guard(locked: Communication) -> bool:
    """Whether the opt-out guard settled the communication (`guard_outcome`)."""
    return guard_outcome(locked) == STOPPED


def guard_outcome(locked: Communication) -> str:
    """The opt-out guard over a communication that will not be scored, the caller holding
    its row: `stopped` (an opt-out: its assessment, its decision, the per-communication
    version or its windows through `evaluate_window`, and `scored`, in a savepoint),
    `not_opt_out`, `text_gone` (retention emptied it: logged), or `guard_failed` (the step
    raised: logged by ids and type; the communication is tried again)."""
    if locked.text is None:
        log.warning("failed_unguarded", communication_id=str(locked.pk), reason="text_purged")
        return TEXT_GONE
    try:
        with transaction.atomic():
            return STOPPED if _record_guarded_stop(locked) else NOT_OPT_OUT
    except Exception as exc:
        if transaction.get_rollback():
            raise
        log.error("failed_unguarded", communication_id=str(locked.pk), **_fields(exc))
        return GUARD_FAILED


def retry_guard(communication_id: uuid.UUID) -> str:
    """The opt-out guard run again for a communication it could not settle (its error
    `unguarded: ...`), in the job's own guard order: its row (`FOR UPDATE SKIP LOCKED`: one
    a job or another retry holds is left to the next pass), then the effective customer,
    no model. `stopped`: the opt-out decided, and the batch, if any, finishes;
    `cleared`: the text holds no opt-out, or is gone, and the plain error stays, so it is
    never tried again; `unguarded`: the step raised again, and it stays to be tried;
    `skipped`: locked, or settled meanwhile."""
    with transaction.atomic():
        locked = (
            Communication.objects.select_for_update(of=("self",), skip_locked=True)
            .select_related("org", "customer", "campaign", "requested_model_version")
            .filter(
                pk=communication_id,
                status=CommunicationStatus.FAILED,
                error__startswith=UNGUARDED_ERROR_PREFIX,
            )
            .first()
        )
        if locked is None:
            return RETRY_SKIPPED
        guard = guard_outcome(locked)
        if guard == GUARD_FAILED:
            return RETRY_UNGUARDED
        if guard != STOPPED:
            communication_services.mark_failed(
                communication_id, locked.error.removeprefix(UNGUARDED_ERROR_PREFIX)
            )
    if guard == STOPPED:
        communication_services.finish_after_scoring(communication_id)
    return RETRY_STOPPED if guard == STOPPED else RETRY_CLEARED


def _record_guarded_stop(locked: Communication) -> bool:
    prepared = pipeline.prepare(locked.text or "")
    guards = guards_named(locked.guard_set)
    if not guards.opt_out(prepared.scoped):
        return False
    campaign = locked.campaign
    policy = catalog_selectors.current_policy(campaign)
    style = locked.requested_prompt_style or None
    pinned = locked.requested_model_version
    model_version = pinned or resolve_model(locked.org, locked.requested_model or None, style)
    # The scorer names the assessment's model; the guard never asks it to score.
    scorer = model_services.job_scorer(
        model_version, style, pinned=pinned is not None, org_id=locked.org_id
    )
    result = pipeline.opt_out_guard(prepared, scorer, guards)
    if result is None:  # pragma: no cover - the check above found the opt-out
        return False
    assessment = communication_services.record_assessment(locked, model_version, policy, result)
    if core.is_windowed(campaign.window_policy):
        decision = core.evaluate_window(
            locked, assessment, policy, window_policy=campaign.window_policy
        )
    else:
        decision = core.record_decision(locked, assessment, policy, result)
    communication_services.mark_scored(locked)
    log.info(
        "scoring_settled_by_guard",
        communication_id=str(locked.pk),
        decision_id=str(decision.pk) if decision is not None else None,
        guard=pipeline.GUARD_OPT_OUT,
    )
    return True


def wait_unscored(communication: Communication, campaign: Campaign) -> None:
    """A windowed campaign's communication that will not be scored (failed, skipped)
    brings its window no input, yet the window must reach its cutoff: under the effective
    customer's lock (the caller holds the communication's), a window with no version
    waits, or is decided when it is ready without it; a decided window is left as it
    is. A per-communication campaign has no window to wait in."""
    if not core.is_windowed(campaign.window_policy):
        return
    effective = core.lock_effective_customer(communication.org_id, communication.customer_id)
    group = customer_selectors.merge_group_ids(effective)
    window = core.window_of(communication, group, campaign.window_policy)
    policy = catalog_selectors.current_policy(campaign)
    core.decide_window(
        communication.org_id,
        group,
        communication.campaign_id,
        window,
        policy,
        writer=communication.customer_id,
        unscored=True,
    )


def _fields(exc: BaseException) -> dict[str, object]:
    if is_database_error(exc):
        return dict(database_error_fields(exc))
    return {"error_type": type(exc).__name__}
