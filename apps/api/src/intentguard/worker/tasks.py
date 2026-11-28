"""Procrastinate tasks: scoring and batch ingestion are the hot paths (ADR-0025); shadow
scoring runs below them on a queue of its own (ADR-0032); the batch sweep runs every
minute, the windows' cutoff sweep every five (ADR-0035, slice 4.8) and retention
nightly.

Log lines carry ids, never transcript text (a test asserts it). A database
error's message repeats the values that failed (Postgres' DETAIL line quotes the
row or key), so neither the logs nor the stored error ever carry it.

Every task declares its tenancy scope with one decorator, under `@app.task` (ADR-0039,
`core/task_scope.py`): the worker's process holds none, so a task that declared nothing
would see no tenant row. `tests/unit/test_task_scopes.py` holds every task to it."""

from __future__ import annotations

import traceback
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime

import structlog
from asgiref.sync import sync_to_async
from django.conf import settings
from procrastinate import JobContext, RetryDecision, RetryStrategy
from procrastinate import exceptions as queue_errors
from procrastinate.contrib.django import app
from procrastinate.jobs import Job, Status
from procrastinate.manager import JobManager

from intentguard.communications import selectors as communication_selectors
from intentguard.communications.services import (
    BACKFILL_PRIORITY,
    BATCH_QUEUE,
    CANCEL_TASK,
    DISCOVERY_TASK,
    INGEST_TASK,
    LLM_QUEUE,
    POLL_TASK,
    SCORING_QUEUE,
    SCORING_TASK,
    SHADOW_PRIORITY,
    SHADOW_QUEUE,
    SHADOW_TASK,
    SUBMIT_TASK,
    cancel_provider_batch,
    discover,
    fail_backfill,
    fail_backfill_job,
    finish_after_scoring,
    ingest_record,
    mark_record_failed,
    poll_provider_batches,
    purge_expired,
    queue_discovery,
    remote_calls,
    score_shadow,
    settle_backfill_job,
    submit_provider_batch,
    sweep_batches,
)
from intentguard.communications.services.sweep import SweepReport
from intentguard.core.db import (
    database_error_fields,
    database_error_summary,
    is_database_error,
)
from intentguard.core.task_scope import (
    entity_scope,
    no_tenant_data,
    per_entity,
    per_org,
    selects_work,
)
from intentguard.core.tenancy import starts_unscoped
from intentguard.decisions.services import (
    CloseReport,
    close_windows,
    fail_scoring,
    process_communication,
)
from intentguard.modelregistry.services import ModelVersionDisabledError
from intentguard.scoring.llm.errors import LlmCallError
from intentguard.scoring.llm.exchange import RETRY_AFTER_MAX
from intentguard.scoring.protocol import ScorerError
from intentguard.worker.metrics import (
    CLOSE_WINDOWS,
    FAILED,
    SHADOW_ABANDONED,
    SHADOW_DEFER_FAILED,
    SHADOW_DEFERRED,
    SHADOW_GAVE_UP,
    SHADOW_RETRYING,
    SUCCEEDED,
    worker_metrics,
)

log = structlog.get_logger(__name__)

MAX_ERROR_CHARS = 200
# Procrastinate's max_attempts counts retries, not runs: job.attempts is 0 on the
# first run and a failed run is retried while job.attempts < max_attempts, so a
# scoring job runs up to MAX_RETRIES + 1 times.
MAX_RETRIES = 3


class CallAwareRetry(RetryStrategy):
    """Procrastinate's strategy, except for what an LLM call says of itself (ADR-0036):
    - an error running again cannot fix (`retryable` false: a person's refusal before the
      call, the provider refusing the key, declining to answer or rejecting the request)
      is not retried;
    - one with a `retry_limit` (an answer that broke its schema: once) is retried at most
      that many times;
    - one that names when to come back (`retry_after`, the provider's `Retry-After`)
      waits that long, capped at 10 minutes, but never less than the backoff, so a
      `Retry-After: 0` cannot spend the runs back to back;
    - one that names a queue (`retry_queue`: a remote version's job that landed where no
      call may be made) runs again there."""

    def get_retry_decision(self, *, exception: BaseException, job: Job) -> RetryDecision | None:
        if not getattr(exception, "retryable", True):
            return None
        limit = getattr(exception, "retry_limit", None)
        if isinstance(limit, int) and job.attempts >= limit:
            return None
        if super().get_retry_decision(exception=exception, job=job) is None:
            return None
        wait = float(self.wait + self.linear_wait * job.attempts)
        wait += float(self.exponential_wait ** (job.attempts + 1))
        after = getattr(exception, "retry_after", None)
        if isinstance(after, int | float) and not isinstance(after, bool):
            wait = max(wait, min(max(float(after), 0.0), RETRY_AFTER_MAX))
        queue = getattr(exception, "retry_queue", None)
        return RetryDecision(
            retry_in={"seconds": int(wait)}, queue=queue if isinstance(queue, str) else None
        )


SCORING_RETRY = CallAwareRetry(max_attempts=MAX_RETRIES, wait=2, exponential_wait=2)
INGEST_RETRY = RetryStrategy(max_attempts=MAX_RETRIES, wait=2, exponential_wait=2)
SCAN_RETRY = RetryStrategy(max_attempts=2, wait=30, exponential_wait=2)
# A shadow job retries as scoring does, then stops: nothing waits for it (ADR-0032).
SHADOW_RETRY = CallAwareRetry(max_attempts=MAX_RETRIES, wait=2, exponential_wait=2)
# Periodic maintenance outranks batch ingestion (10), or a long batch would starve the
# sweep and the purge; scoring (50 and 100) still goes first. The stalled-job recovery
# outranks everything: a backlog of scoring must not hold up the jobs it would rescue.
MAINTENANCE_PRIORITY = 20
RECOVERY_PRIORITY = 200
# Which worker runs which queue (ADR-0032, ADR-0036). The periodic tasks run on
# Procrastinate's `default` queue. The stack runs the decision path's worker on every queue
# but `shadow` and `llm`, shadow jobs in a worker of their own, one at a time (a hanging or
# crashing candidate then stalls nothing that decides), and remote versions' jobs in the
# `llm-worker`.
DEFAULT_QUEUE = "default"
BUILTIN_QUEUE = "builtin"  # Procrastinate's own tasks
MAIN_QUEUES = (SCORING_QUEUE, BATCH_QUEUE, DEFAULT_QUEUE, BUILTIN_QUEUE)
SHADOW_QUEUES = (SHADOW_QUEUE,)
# A remote (LLM) version's scoring and shadow jobs (ADR-0036): a worker of their own, so a
# slow provider holds an `llm-worker` slot for its budget at most, never a decision's slot
# or the shadow worker's. Only this queue's jobs may call a provider.
LLM_QUEUES = (LLM_QUEUE,)


def safe_error(exc: BaseException) -> str:
    """A short, transcript-free description for the communication's error field,
    which the API returns: "Type: message"; for a database error what the database said
    about it ("IntegrityError: SQLSTATE 23505, constraint ..."); for a model's failure
    its type and the type's fixed text, never its message, which may name a path, a
    bucket or an id (ADR-0015, ADR-0030); for an LLM call's failure its fixed code alone
    (ADR-0036)."""
    name = type(exc).__name__
    if isinstance(exc, LlmCallError):
        return type(exc).code  # a fixed code: `llm_consent_missing`, `llm_timeout`, ...
    if isinstance(exc, ScorerError):
        return f"{name}: {type(exc).title}"
    if not is_database_error(exc):
        return f"{name}: {str(exc)[:MAX_ERROR_CHARS]}"
    said = database_error_summary(exc)
    return f"{name}: {said}" if said else name


def log_job_failure(event: str, exc: Exception) -> None:
    """A database error is logged as what the database said and its frames, without
    the message; anything else with its whole traceback."""
    if is_database_error(exc):
        log.error(
            event,
            **database_error_fields(exc),
            stack="".join(traceback.format_tb(exc.__traceback__)),
        )
    else:
        log.exception(event)


def log_scoring_failure(exc: Exception) -> None:
    log_job_failure("scoring_failed", exc)


@app.task(
    name=SCORING_TASK,
    queue=SCORING_QUEUE,
    retry=SCORING_RETRY,
    pass_context=True,
)
@per_entity(communication_selectors.organization_of_communication, "communication_id")
def score_communication(context: JobContext, communication_id: str) -> None:
    attempt = context.job.attempts + 1
    with structlog.contextvars.bound_contextvars(
        job_id=context.job.id, communication_id=communication_id, attempt=attempt
    ):
        try:
            # Only the `llm` queue's worker calls providers (ADR-0036): elsewhere a remote
            # version's call is refused and the job runs again there.
            with remote_calls(allowed=context.job.queue == LLM_QUEUE):
                outcome = process_communication(uuid.UUID(communication_id))
        except Exception as exc:  # a missing communication too: it cannot be, so retried
            log_scoring_failure(exc)
            # Only the run that no retry follows fails the call: an earlier one is
            # retried and may still score it. The strategy that decides the retry
            # decides this too, so the two cannot disagree.
            if SCORING_RETRY.get_retry_decision(exception=exc, job=context.job) is None:
                # In a windowed campaign its window still reaches its cutoff (slice 4.8).
                fail_scoring(uuid.UUID(communication_id), safe_error(exc))
                finish_after_scoring(uuid.UUID(communication_id))
            raise
        log.info(
            "scoring_done",
            status=outcome.status,
            decision_id=str(outcome.decision.pk) if outcome.decision else None,
        )
        worker_metrics.record_review_reason(SCORING_TASK, outcome.review_reason)
        worker_metrics.record_shadow(SCORING_TASK, SUCCEEDED, SHADOW_DEFERRED, outcome.shadow.jobs)
        if outcome.shadow.failed:
            worker_metrics.record_shadow(SCORING_TASK, FAILED, SHADOW_DEFER_FAILED)
        finish_after_scoring(uuid.UUID(communication_id))


# ---- shadow scoring (ADR-0032) -------------------------------------------------------------


class ShadowScoringFailedError(Exception):
    """A shadow run that failed, named by the error's type alone: a model's or a
    database's message may quote the text or a row's values (ADR-0015). It carries
    whether the run may be retried and when, as an LLM call's error says (ADR-0036)."""

    def __init__(
        self,
        error_type: str,
        *,
        retryable: bool = True,
        retry_after: float | None = None,
        retry_limit: int | None = None,
        retry_queue: str | None = None,
    ) -> None:
        super().__init__(error_type)
        self.retryable = retryable
        self.retry_after = retry_after
        self.retry_limit = retry_limit
        self.retry_queue = retry_queue


@app.task(
    name=SHADOW_TASK,
    queue=SHADOW_QUEUE,
    priority=SHADOW_PRIORITY,
    retry=SHADOW_RETRY,
    pass_context=True,
)
@per_entity(communication_selectors.organization_of_communication, "communication_id")
def shadow_score(
    context: JobContext,
    communication_id: str,
    model_version_id: str,
    backfill_id: str | None = None,
    prompt_style: str | None = None,
) -> None:
    """Another model version scores a communication beside the one that decided. Its
    failure is its own: logged and counted by type, retried, then given up; the
    communication, its decision and its batch never wait for it.

    A backfill's job (`backfill_id`, slice 4.11) is the same job at priority 1: once it ran
    it counts itself on its backfill, as done or, when no retry follows a failure, as failed
    with the failure's fixed code; one of a backfill that is no longer running makes no call
    and counts nothing."""
    attempt = context.job.attempts + 1
    with structlog.contextvars.bound_contextvars(
        job_id=context.job.id,
        communication_id=communication_id,
        model_version_id=model_version_id,
        attempt=attempt,
        **({} if backfill_id is None else {"backfill_id": backfill_id}),
    ):
        try:
            with remote_calls(allowed=context.job.queue == LLM_QUEUE):
                outcome = score_shadow(
                    uuid.UUID(communication_id),
                    uuid.UUID(model_version_id),
                    backfill_id=None if backfill_id is None else uuid.UUID(backfill_id),
                    prompt_style=prompt_style,
                )
        except Exception as exc:
            fields = (
                dict(database_error_fields(exc))
                if is_database_error(exc)
                else {"error_type": type(exc).__name__}
            )
            final = SHADOW_RETRY.get_retry_decision(exception=exc, job=context.job) is None
            log.warning("shadow_failed", final=final, **fields)
            worker_metrics.record_shadow(
                SHADOW_TASK, FAILED, SHADOW_GAVE_UP if final else SHADOW_RETRYING
            )
            if final and backfill_id is not None:
                fail_backfill_job(
                    uuid.UUID(backfill_id), uuid.UUID(communication_id), _failure_code(exc)
                )
            raise ShadowScoringFailedError(
                type(exc).__name__,
                retryable=bool(getattr(exc, "retryable", True)),
                retry_after=getattr(exc, "retry_after", None),
                retry_limit=getattr(exc, "retry_limit", None),
                retry_queue=getattr(exc, "retry_queue", None),
            ) from None
        if backfill_id is not None:
            settle_backfill_job(uuid.UUID(backfill_id), uuid.UUID(communication_id), outcome)
        worker_metrics.record_shadow(SHADOW_TASK, SUCCEEDED, outcome)
        log.info("shadow_done", outcome=outcome)


def _failure_code(exc: BaseException) -> str:
    """The fixed code a backfill keeps of why a communication could not be scored: an LLM
    call's own code, a disabled version's, else a generic one; never a message."""
    if isinstance(exc, LlmCallError):
        return type(exc).code
    return "model_disabled" if isinstance(exc, ModelVersionDisabledError) else "shadow_failed"


# ---- backfills through a provider's batch interface (ADR-0036, slice 4.11) -----------------
# Jobs of the `llm` queue: the one worker that may open a credential and call a provider.


class BackfillTaskFailedError(ShadowScoringFailedError):
    """A batch task that failed, named by the error's type alone and carrying what the retry
    strategy reads of the failure."""


def _task_failure(exc: Exception) -> BackfillTaskFailedError:
    return BackfillTaskFailedError(
        type(exc).__name__,
        retryable=bool(getattr(exc, "retryable", True)),
        retry_after=getattr(exc, "retry_after", None),
        retry_limit=getattr(exc, "retry_limit", None),
        retry_queue=getattr(exc, "retry_queue", None),
    )


@app.task(
    name=SUBMIT_TASK,
    queue=LLM_QUEUE,
    priority=BACKFILL_PRIORITY,
    retry=SHADOW_RETRY,
    pass_context=True,
)
@per_entity(communication_selectors.organization_of_backfill, "backfill_id")
def submit_backfill_batch(context: JobContext, backfill_id: str) -> None:
    """Submit a provider-batch backfill's requests as one batch. A failure no retry follows
    settles the backfill `failed` with the failure's fixed code."""
    with structlog.contextvars.bound_contextvars(
        job_id=context.job.id, backfill_id=backfill_id, attempt=context.job.attempts + 1
    ):
        try:
            with remote_calls(allowed=context.job.queue == LLM_QUEUE):
                outcome = submit_provider_batch(uuid.UUID(backfill_id))
        except Exception as exc:
            fields = (
                dict(database_error_fields(exc))
                if is_database_error(exc)
                else {"error_type": type(exc).__name__}
            )
            final = SHADOW_RETRY.get_retry_decision(exception=exc, job=context.job) is None
            log.warning("backfill_submit_failed", final=final, **fields)
            if final:
                fail_backfill(uuid.UUID(backfill_id), _failure_code(exc))
            raise _task_failure(exc) from None
        log.info("backfill_submit_done", outcome=outcome)


@app.task(
    name=CANCEL_TASK,
    queue=LLM_QUEUE,
    priority=BACKFILL_PRIORITY,
    retry=SHADOW_RETRY,
    pass_context=True,
)
@per_entity(communication_selectors.organization_of_backfill, "backfill_id")
def cancel_backfill_batch(context: JobContext, backfill_id: str) -> None:
    """Ask the provider to cancel a backfill's batch, best effort."""
    with structlog.contextvars.bound_contextvars(job_id=context.job.id, backfill_id=backfill_id):
        with remote_calls(allowed=context.job.queue == LLM_QUEUE):
            outcome = cancel_provider_batch(uuid.UUID(backfill_id))
        log.info("backfill_cancel_done", outcome=outcome)


@app.periodic(cron="*/5 * * * *")
@app.task(
    name=POLL_TASK,
    queue=LLM_QUEUE,  # it calls providers, so it runs where the keys and the permit are
    lock=POLL_TASK,  # one run at a time
    queueing_lock=POLL_TASK,  # one queued job at a time
    priority=MAINTENANCE_PRIORITY,
    pass_context=True,
)
@selects_work("the backfills with a batch at a provider; each is polled in its organization")
def poll_backfill_batches(context: JobContext, timestamp: int) -> None:
    """Ask each unsettled provider batch where it stands, store the results of the ones
    that ended, and queue the unsubmitted ones again. Holds no lock while it waits on a
    provider. It logs counts only: never a result, a text or a provider's words."""
    with structlog.contextvars.bound_contextvars(job_id=str(context.job.id)):
        with remote_calls(allowed=context.job.queue == LLM_QUEUE):
            report = poll_provider_batches()
        if report.polled or report.settled or report.requeued or report.failed:
            log.info(
                "backfill_batches_polled",
                polled=report.polled,
                settled=report.settled,
                requeued=report.requeued,
                failed=report.failed,
            )


@app.task(name=INGEST_TASK, queue=BATCH_QUEUE, retry=INGEST_RETRY, pass_context=True)
@per_entity(communication_selectors.organization_of_batch_record, "record_id")
def ingest_batch_record(context: JobContext, record_id: str) -> None:
    """One batch record through ingest (ADR-0025). The record's id is the only argument;
    its text stays in the database."""
    attempt = context.job.attempts + 1
    with structlog.contextvars.bound_contextvars(
        job_id=context.job.id, batch_record_id=record_id, attempt=attempt
    ):
        try:
            outcome = ingest_record(uuid.UUID(record_id), attempt=attempt)
        except Exception as exc:
            log_job_failure("batch_record_failed", exc)
            if INGEST_RETRY.get_retry_decision(exception=exc, job=context.job) is None:
                mark_record_failed(uuid.UUID(record_id), safe_error(exc), attempt=attempt)
            raise
        worker_metrics.record_batch_record(outcome)  # after the job's try: never its failure
        log.info("batch_record_done", outcome=outcome)


@app.periodic(cron="* * * * *")
@app.task(
    name="sweep_batches",
    lock="sweep_batches",
    queueing_lock="sweep_batches",
    priority=MAINTENANCE_PRIORITY,
    pass_context=True,
)
@selects_work("the batches to complete or expire; each is handled in its organization")
def sweep_batches_task(context: JobContext, timestamp: int) -> None:
    """Complete the batches whose finisher never ran, and expire the stale open ones."""
    with structlog.contextvars.bound_contextvars(job_id=str(context.job.id)):
        report = sweep_batches()
        if report != SweepReport():
            log.info(
                "batches_swept",
                completed=report.completed,
                expired=report.expired,
                requeued_records=report.requeued_records,
                requeued_scoring=report.requeued_scoring,
            )


# ---- windows that wait (ADR-0035, slice 4.8) ----------------------------------------------
CLOSE_WINDOWS_TASK = CLOSE_WINDOWS


@app.periodic(cron="*/5 * * * *")
@app.task(
    name=CLOSE_WINDOWS_TASK,
    lock=CLOSE_WINDOWS_TASK,  # one run at a time
    queueing_lock=CLOSE_WINDOWS_TASK,  # one queued job at a time
    priority=RECOVERY_PRIORITY,  # a backlog of scoring must not hold a cutoff back
    pass_context=True,
)
@selects_work(
    "the due windows and the communications the guard pass retries; each is handled in "
    "its organization"
)
def close_windows_task(context: JobContext, timestamp: int) -> None:
    """Decide every waiting window whose cutoff has come, with what it has. `now` is the
    tick's time (`timestamp`), never a clock read here: a run that started late decides
    what was due at its tick, and the next tick the rest. The system decides, as the
    scoring job does: no audit event; it logs and counts by outcome only."""
    with structlog.contextvars.bound_contextvars(job_id=str(context.job.id)):
        report = close_windows(now=datetime.fromtimestamp(timestamp, tz=UTC))
        worker_metrics.record_windows_closed(CLOSE_WINDOWS_TASK, report)
        if report != CloseReport():
            log.info(
                "windows_closed",
                decided=report.decided,
                no_input=report.no_input,
                skipped=report.skipped,
                failed=report.failed,
                adopted=report.adopted,
                guard_retried=report.guard_retried,
            )


@app.periodic(cron="30 3 * * *")
@app.task(
    name="purge_expired_text",
    lock="purge_expired_text",  # one run at a time (the batches are safe anyway: SKIP LOCKED)
    queueing_lock="purge_expired_text",  # one queued job at a time
    priority=MAINTENANCE_PRIORITY,
    pass_context=True,
)
@selects_work("the organizations with something past its window; each is purged in its own")
def purge_expired_text(context: JobContext, timestamp: int) -> None:
    # The job id travels on the log context, so the purge's audit rows carry it.
    with structlog.contextvars.bound_contextvars(job_id=str(context.job.id)):
        report = purge_expired()
        log.info(
            "retention_purge_done",
            communications=report.communications,
            conflicts=report.conflicts,
            batch_records=report.batch_records,
            objects_deleted=report.objects_deleted,
            objects_pending=report.objects_pending,
        )


# ---- inbox discovery (ADR-0027) ------------------------------------------------------------


class InboxScanFailedError(Exception):
    """A scan that failed, named by the error's type alone: an operating system's or a
    store's message can carry a file's path, and a file's name a phone number."""


# A queueing lock and no lock: queueing scans is idempotent (each organization's has a
# key of its own), and a lock held by a killed run would wait for the stalled-job
# recovery (ADR-0026).
@app.periodic(cron=settings.DISCOVERY_CRON)
@app.task(
    name="discover_inbox",
    queueing_lock="discover_inbox",
    priority=MAINTENANCE_PRIORITY,
    pass_context=True,
)
@selects_work("the organizations whose inbox is on; it queues one scan each and reads no more")
def discover_inbox(context: JobContext, timestamp: int) -> None:
    """A scan for every organization whose inbox is on, unless one already waits."""
    with structlog.contextvars.bound_contextvars(job_id=str(context.job.id)):
        queued = queue_discovery()
        if queued:
            log.info("inbox_scans_queued", queued=queued)


@app.task(name=DISCOVERY_TASK, queue=BATCH_QUEUE, retry=SCAN_RETRY, pass_context=True)
@per_org("org_id")
def discover_inbox_org(context: JobContext, org_id: str) -> None:
    """One organization's inbox, read once (its key: one scan at a time per inbox). A
    scan that fails (the store or the database away) runs again a few times, so a "Scan
    now" is not lost; one file's failure is the file's, never the scan's."""
    with structlog.contextvars.bound_contextvars(job_id=str(context.job.id), org_id=org_id):
        try:
            discover(uuid.UUID(org_id))
        except Exception as exc:
            fields = (
                database_error_fields(exc)
                if is_database_error(exc)
                else {"error_type": type(exc).__name__}
            )
            log.error("inbox_scan_failed", **fields)
            raise InboxScanFailedError(type(exc).__name__) from None


# ---- reliability (ADR-0026) ----------------------------------------------------------------
# A worker that dies (SIGKILL, OOM, a lost host) leaves its running jobs `doing`, and their
# locks held. Once its heartbeat has been silent for `WORKER_STALLED_AFTER_SECONDS` (longer
# than a stopping worker's graceful shutdown) they are run again; a job that keeps killing
# its worker is given up after its runs, as a failing one would be, and what it was for is
# settled `failed`, so the batch sweep cannot queue it forever.
FINISHED_JOBS_KEPT_HOURS = 7 * 24
FAILED_JOBS_KEPT_HOURS = 30 * 24
ABANDONED = "the worker stopped while running it, {runs} times"


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    retried: int = 0  # queued to run again
    superseded: int = 0  # a successor already waited under its key: it ends failed
    given_up: int = 0  # it had used its runs: it and what it was for end failed
    skipped: int = 0  # finished meanwhile, or could not be handled: the next pass looks again


# Not locked: a recovery killed mid-run would hold its lock, and nothing would recover it.
# Two passes at once are safe: each job is moved once, and the other pass skips it.
@app.periodic(cron="* * * * *")
@app.task(
    name="retry_stalled_jobs",
    queueing_lock="retry_stalled_jobs",
    priority=RECOVERY_PRIORITY,
    pass_context=True,
)
@selects_work(
    "nothing of a tenant (Procrastinate's tables); what an abandoned job was for is settled "
    "in its organization (`settle_abandoned`)"
)
async def retry_stalled_jobs(context: JobContext, timestamp: int) -> None:
    report = await recover_stalled(
        context.app.job_manager,
        seconds=settings.WORKER_STALLED_AFTER_SECONDS,
        llm_seconds=settings.LLM_STALLED_AFTER_SECONDS,
    )
    if report != RecoveryReport():
        log.info(
            "stalled_jobs_recovered",
            retried=report.retried,
            superseded=report.superseded,
            given_up=report.given_up,
            skipped=report.skipped,
        )


async def recover_stalled(
    manager: JobManager, *, seconds: float, llm_seconds: float | None = None
) -> RecoveryReport:
    """Every job running on a worker silent for `seconds`, handled one by one: an error
    with one is logged and leaves it to the next pass. A job of the `llm` queue waits
    `llm_seconds` instead (`seconds` when None), past the `llm-worker`'s longer graceful
    shutdown (ADR-0036): a stopping worker's heartbeat ends when its shutdown begins, and
    a call cut short would be paid for twice. Then the workers silent for the longer of
    the two are pruned: a pruned worker's jobs lose their worker, and Procrastinate takes
    such a job for stalled at any threshold."""
    remote = LLM_QUEUE
    waited = seconds if llm_seconds is None else llm_seconds
    stalled = [
        job
        for job in await manager.get_stalled_jobs(seconds_since_heartbeat=seconds)
        if job.queue != remote
    ]
    stalled += await manager.get_stalled_jobs(seconds_since_heartbeat=waited, queue=remote)
    outcomes: Counter[str] = Counter()
    for job in stalled:
        if job.id is None:  # a job read from the table always has one
            continue
        try:
            outcomes[await _recover(manager, job, job.id)] += 1
        except Exception as exc:
            _log_unrecovered(job, exc)
            outcomes["skipped"] += 1
    await manager.prune_stalled_workers(max(seconds, waited))
    return RecoveryReport(
        retried=outcomes["retried"],
        superseded=outcomes["superseded"],
        given_up=outcomes["given_up"],
        skipped=outcomes["skipped"],
    )


async def _recover(manager: JobManager, job: Job, job_id: int) -> str:
    if job.attempts >= MAX_RETRIES:
        # Settled first: a crash before the finish leaves the job stalled, and the next
        # pass settles again (it changes nothing) and finishes it.
        await sync_to_async(settle_abandoned)(job)
        await manager.finish_job_by_id_async(job_id, status=Status.FAILED, delete_job=False)
        log.warning("stalled_job_given_up", job_id=job_id, task=job.task_name)
        return "given_up"
    try:
        await manager.retry_job(job)
    except queue_errors.UniqueViolation:
        # A successor waits under the job's queueing lock (a periodic task's next tick,
        # or its key queued again): it does the work, so this run ends and frees its lock.
        await manager.finish_job_by_id_async(job_id, status=Status.FAILED, delete_job=False)
        log.warning("stalled_job_superseded", job_id=job_id, task=job.task_name)
        return "superseded"
    log.warning("stalled_job_retried", job_id=job_id, task=job.task_name)
    return "retried"


def _log_unrecovered(job: Job, exc: Exception) -> None:
    """Ids and what the database said, never its message (it may repeat values)."""
    cause = exc.__cause__ if isinstance(exc, queue_errors.ConnectorException) else exc
    fields = (
        database_error_fields(cause)
        if isinstance(cause, Exception) and is_database_error(cause)
        else {"error_type": type(cause or exc).__name__}
    )
    log.warning("stalled_job_not_recovered", job_id=job.id, task=job.task_name, **fields)


@starts_unscoped
def settle_abandoned(job: Job) -> None:
    """What a given-up job was for, settled as its last failed run would have (already
    settled: nothing changes). A shadow job was for nothing anyone waits on (ADR-0032):
    its communication stays as its scoring left it, and it is only counted. Each is
    settled in the scope of the organization its entity belongs to, as the job itself
    would have run (ADR-0039), and starts with none whatever the caller held."""
    error = ABANDONED.format(runs=job.attempts + 1)
    arguments = job.task_kwargs
    if job.task_name == SCORING_TASK and "communication_id" in arguments:
        communication_id = uuid.UUID(str(arguments["communication_id"]))
        with entity_scope(communication_selectors.organization_of_communication, communication_id):
            fail_scoring(communication_id, error)  # its window still waits for its cutoff
            finish_after_scoring(communication_id)
    elif job.task_name == INGEST_TASK and "record_id" in arguments:
        record_id = uuid.UUID(str(arguments["record_id"]))
        with entity_scope(communication_selectors.organization_of_batch_record, record_id):
            mark_record_failed(record_id, error, attempt=job.attempts + 1)
    elif job.task_name == SHADOW_TASK:
        worker_metrics.record_shadow("retry_stalled_jobs", FAILED, SHADOW_ABANDONED)
        if arguments.get("backfill_id") and "communication_id" in arguments:  # a backfill's job
            backfill_id = uuid.UUID(str(arguments["backfill_id"]))
            with entity_scope(communication_selectors.organization_of_backfill, backfill_id):
                fail_backfill_job(
                    backfill_id, uuid.UUID(str(arguments["communication_id"])), "shadow_abandoned"
                )
    elif job.task_name == SUBMIT_TASK and arguments.get("backfill_id"):
        backfill_id = uuid.UUID(str(arguments["backfill_id"]))
        with entity_scope(communication_selectors.organization_of_backfill, backfill_id):
            fail_backfill(backfill_id, "worker_stopped")


@app.periodic(cron="15 4 * * *")
@app.task(
    name="remove_old_jobs",
    lock="remove_old_jobs",
    queueing_lock="remove_old_jobs",
    priority=MAINTENANCE_PRIORITY,
    pass_context=True,
)
@no_tenant_data()
async def remove_old_jobs(context: JobContext, timestamp: int) -> None:
    """The queue keeps a week of finished jobs and a month of failed ones, the dead
    letter an operator reads (`docs/runbooks/jobs.md`)."""
    manager = context.app.job_manager
    await manager.delete_old_jobs(nb_hours=FINISHED_JOBS_KEPT_HOURS)
    await manager.delete_old_jobs(
        nb_hours=FAILED_JOBS_KEPT_HOURS,
        include_failed=True,
        include_cancelled=True,
        include_aborted=True,
    )
