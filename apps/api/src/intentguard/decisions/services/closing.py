"""The `close_windows` sweep (ADR-0035, slice 4.8): every waiting window whose cutoff has
come is decided with what it has, through the scoring job's own core
(`decisions.services.decide_window`, forced).

The sweep reads the due rows without a lock, in batches of `CLOSE_BATCH` (oldest cutoff
first, `ix_pendingwindow_cutoff`), and decides each in a transaction of its own, in the
scoring job's order: the policy's model held active (its fair queue shared, then its row
`FOR SHARE`), then the effective customer (`FOR NO KEY UPDATE`), under which it reads
the pending row again and decides. It never locks a communication, and nothing locks a
pending row without the customer's lock first, so a job, a merge, a verdict and the
sweep take turns on the customer row and the second reads what the first committed. A
window decided meanwhile (ready, or merged away) is skipped, and a second run finds
nothing to do. One window's failure is logged by its ids and the error's type and left
to the next run; it never stops the others. The system decides, as the scoring job
does: no audit event.

First, a guard pass runs the opt-out guard again for each communication of the last 744
hours (any campaign) whose scoring failed and whose guard could not run either (its
error `unguarded: ...`, `ix_comm_unguarded_recent`): `decisions.services.unscored.
retry_guard`, under its row (`FOR UPDATE SKIP LOCKED`), then the effective customer, the
job's own guard order, with no model. An opt-out is decided as a stop; a text that holds
none clears the code, so it is never tried again; a retry that raises stays and is
counted `failed`.

Before the due windows, a backstop pass adopts what nothing would ever decide: a
windowed campaign's communication received within the longest cutoff and a day
(`BACKSTOP_SPAN`) that will not be scored (`failed`, `skipped`) and whose window has
neither a version nor a pending row (its window step failed, or the opt-out guard raised:
`decisions.services.fail_scoring`). Read in keyset batches through
`ix_comm_unscored_recent`, each is adopted in its own transaction under the effective
customer's lock (the policy's model first, as above): its window waits, its cutoff
counted from receipt, so the due pass decides it at its cutoff; one already decided, or
waiting, is left as it is.

The sweep crosses organizations, so each pass selects in system scope and works per
organization (ADR-0039): the three keyset reads are the only system reads, and each
communication and each window is handled in its own organization's scope. The sweep and
its passes start with no scope whatever their caller held, so a unit that forgot its
organization's would see nothing."""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

import structlog
from django.db import transaction

from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog.models import Campaign
from intentguard.communications import selectors as communication_selectors
from intentguard.core.db import database_error_fields, is_database_error
from intentguard.core.tenancy import org_scope, starts_unscoped, system_scope
from intentguard.customers import selectors as customer_selectors
from intentguard.decisions import selectors as decision_selectors
from intentguard.decisions import services as core
from intentguard.decisions.models import PendingWindow
from intentguard.decisions.services import unscored
from intentguard.domain import fusion
from intentguard.domain.windows import (
    CUTOFF_HOURS_MAX,
    MONTHLY,
    Window,
    is_windowed,
    month_of,
    rolling_window,
)

log = structlog.get_logger(__name__)

CLOSE_BATCH: Final = 500  # due windows read per query
DECIDED: Final = "decided"  # decided with the inputs it had
NO_INPUT: Final = "no_input"  # decided with none: a review, `no_valid_input`
SKIPPED: Final = "skipped"  # decided, merged away or moved meanwhile: nothing to do
FAILED: Final = "failed"  # an error: logged, left for the next run
ADOPTED: Final = "adopted"  # the backstop gave a window nothing would decide its wait
GUARD_RETRIED: Final = "guard_retried"  # the guard ran again: a stop decided, or none found
CLOSE_OUTCOMES: Final = (DECIDED, NO_INPUT, SKIPPED, FAILED, ADOPTED, GUARD_RETRIED)
# How far back the guard and the backstop look: the longest cutoff a policy may set, and a
# day. An older hole is not adopted: a recompute, or the pair's next communication, heals it.
BACKSTOP_SPAN: Final = timedelta(hours=CUTOFF_HOURS_MAX) + timedelta(days=1)
SELECTS: Final = (
    "close_windows selects the due windows and the communications its guard and backstop "
    "passes retry, across organizations"
)


@dataclass(frozen=True, slots=True)
class CloseReport:
    decided: int = 0
    no_input: int = 0
    skipped: int = 0
    failed: int = 0
    adopted: int = 0
    guard_retried: int = 0


@starts_unscoped
def close_windows(*, now: datetime, batch_size: int = CLOSE_BATCH) -> CloseReport:
    """Adopt what would wait forever (the backstop), then decide every waiting window
    whose cutoff is at or before `now` (a parameter: the caller's clock, never read
    here). Keyset batches by (cutoff, id), so a window that fails is passed and read
    again only by the next run."""
    counts: Counter[str] = Counter(retry_unguarded(now=now, batch_size=batch_size))
    counts.update(adopt_unscored(now=now, batch_size=batch_size))
    after: tuple[datetime, uuid.UUID] | None = None
    while True:
        with system_scope(SELECTS):
            due = decision_selectors.due_windows(now=now, after=after, limit=batch_size)
        for _cutoff, pending_id, org_id in due:
            with org_scope(org_id):
                counts[_close_logged(pending_id, now=now)] += 1
        if len(due) < batch_size:
            break
        after = due[-1][:2]
    return CloseReport(**{outcome: counts[outcome] for outcome in CLOSE_OUTCOMES})


@starts_unscoped
def retry_unguarded(*, now: datetime, batch_size: int = CLOSE_BATCH) -> Counter[str]:
    """The guard pass (the module note): each communication it finds retried in its own
    transaction, counted by outcome (`guard_retried`, `skipped`, `failed`)."""
    counts: Counter[str] = Counter()
    after: tuple[datetime, uuid.UUID] | None = None
    while True:
        with system_scope(SELECTS):
            found = communication_selectors.unguarded_recent(
                since=now - BACKSTOP_SPAN, after=after, limit=batch_size
            )
        for _received, communication_id, org_id in found:
            with org_scope(org_id):
                counts[_retry_logged(communication_id)] += 1
        if len(found) < batch_size:
            return counts
        after = found[-1][:2]


def _retry_logged(communication_id: uuid.UUID) -> str:
    try:
        result = unscored.retry_guard(communication_id)
    except Exception as exc:
        log.warning("guard_not_retried", communication_id=str(communication_id), **_fields(exc))
        return FAILED
    if result in (unscored.RETRY_STOPPED, unscored.RETRY_CLEARED):
        log.info("guard_retried", communication_id=str(communication_id), result=result)
        return GUARD_RETRIED
    return FAILED if result == unscored.RETRY_UNGUARDED else SKIPPED


@starts_unscoped
def adopt_unscored(*, now: datetime, batch_size: int = CLOSE_BATCH) -> Counter[str]:
    """The backstop pass (the module note): each communication it finds adopted in its
    own transaction, counted by outcome (`adopted`, `skipped`, `failed`)."""
    counts: Counter[str] = Counter()
    after: tuple[datetime, uuid.UUID] | None = None
    while True:
        with system_scope(SELECTS):
            found = decision_selectors.unattended_unscored(
                since=now - BACKSTOP_SPAN, after=after, limit=batch_size
            )
        for _received, communication_id, org_id in found:
            with org_scope(org_id):
                counts[_adopt_logged(communication_id)] += 1
        if len(found) < batch_size:
            return counts
        after = found[-1][:2]


def adopt(communication_id: uuid.UUID) -> str:
    """One unscored communication's window given its wait, under the effective
    customer's lock: `decide_window` with `unscored`, which leaves a decided window as it
    is and makes one with no version wait (or decides it, when it is ready without it)."""
    seen = decision_selectors.unscored_communication(communication_id)
    if seen is None or not is_windowed(seen.campaign.window_policy):  # pragma: no cover
        return SKIPPED
    with transaction.atomic():
        policy = catalog_selectors.current_policy(seen.campaign)
        core.hold_policy_model(policy)
        effective = core.lock_effective_customer(seen.org_id, seen.customer_id)
        group = customer_selectors.merge_group_ids(effective)
        window = core.window_of(seen, group, seen.campaign.window_policy)
        written = core.decide_window(
            seen.org_id,
            group,
            seen.campaign_id,
            window,
            policy,
            writer=seen.customer_id,
            unscored=True,
        )
        adopted = written is not None or decision_selectors.waiting_window(
            seen.org_id, effective.pk, seen.campaign_id, window.id
        )
    return ADOPTED if adopted else SKIPPED


def _adopt_logged(communication_id: uuid.UUID) -> str:
    try:
        return adopt(communication_id)
    except Exception as exc:
        log.warning("window_not_adopted", communication_id=str(communication_id), **_fields(exc))
        return FAILED


def _close_logged(pending_id: uuid.UUID, *, now: datetime) -> str:
    try:
        return close_window(pending_id, now=now)
    except Exception as exc:
        log.warning("window_not_closed", pending_window_id=str(pending_id), **_fields(exc))
        return FAILED


def _fields(exc: BaseException) -> dict[str, object]:
    """Ids go beside it; what the database said, never its message (it repeats values)."""
    if is_database_error(exc):
        return dict(database_error_fields(exc))
    return {"error_type": type(exc).__name__}


def close_window(pending_id: uuid.UUID, *, now: datetime) -> str:
    """One waiting window decided at its cutoff, in its own transaction (the order in
    the module note); its outcome, one of `CLOSE_OUTCOMES` but `failed`."""
    seen = decision_selectors.pending_window(pending_id)
    if seen is None or seen.cutoff_at > now:
        return SKIPPED
    with transaction.atomic():
        policy = catalog_selectors.current_policy(seen.campaign)
        core.hold_policy_model(policy)
        effective = core.lock_effective_customer(seen.org_id, seen.customer_id)
        # Again under the lock every writer of pending rows takes: a window decided
        # meanwhile (by a job that made it ready, perhaps under a policy older than the
        # one read above) is not decided again; one a merge moved is read on its
        # survivor, whose lock `lock_effective_customer` followed. A cutoff never moves
        # later, so the row is still due.
        held = decision_selectors.pending_window(pending_id)
        if held is None:
            return SKIPPED
        group = customer_selectors.merge_group_ids(effective)
        decision = core.decide_window(
            held.org_id,
            group,
            held.campaign_id,
            _window_now(held, group, seen.campaign),
            policy,
            writer=effective.pk,
            force=True,
        )
    if decision is None:
        return SKIPPED
    return NO_INPUT if decision.review_reason == fusion.NO_VALID_INPUT else DECIDED


def _window_now(held: PendingWindow, group: list[uuid.UUID], campaign: Campaign) -> Window:
    """The waiting window as it stands: the month its id names, or the rolling window up
    to the pair's newest event (its last evaluation's end, when nothing newer is scored:
    a window of failed communications)."""
    if campaign.window_policy == MONTHLY:
        return month_of(held.window_id)
    newest = communication_selectors.newest_event_time(held.org_id, group, held.campaign_id)
    return rolling_window(held.window_end if newest is None else max(newest, held.window_end))
