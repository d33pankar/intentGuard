"""A windowed campaign's decisions (ADR-0035): the windows a scored communication
reaches, each decided over every channel the merge group was heard on there, the
readiness that makes a window with no version wait (slice 4.8), and a merge's re-fusion.

Every function here runs under the effective customer's lock, which its caller holds or
takes through `decisions.services.lock_effective_customer`. The names a test may patch
on the package (`decide_window`, `lock_effective_customer`, `_next_version`) are called
through it (`core.<name>`), so a patch reaches every caller."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog.models import Campaign, Policy
from intentguard.communications import selectors as communication_selectors
from intentguard.communications.models import Assessment, Communication
from intentguard.customers import selectors as customer_selectors
from intentguard.customers.models import Customer
from intentguard.decisions import selectors as decision_selectors
from intentguard.decisions import services as core
from intentguard.decisions.models import Decision, DecisionInput
from intentguard.decisions.services import pending
from intentguard.decisions.services.fusing import (
    CONTESTED_REASON,
    contests_a_verdict,
    fused_reason,
    fusion_input_of,
    fusion_policy_of,
    input_reasons,
)
from intentguard.domain import fusion
from intentguard.domain.decisions import REVIEW
from intentguard.domain.labels import DecisionSource
from intentguard.domain.windows import (
    MONTHLY,
    ROLLING_30D,
    Window,
    decided_by,
    is_ready,
    month_of,
    monthly_window,
    receipt_window,
    rolling_window,
    window_for,
)


def evaluate_window(
    communication: Communication,
    assessment: Assessment,
    policy: Policy,
    *,
    window_policy: str,
) -> Decision | None:
    """Decide the windows of a windowed campaign that `communication` (the scoring job's
    locked row) and its just-recorded `assessment` reach, inside the job's write
    transaction (ADR-0035).

    Under the effective customer's lock, the window is the communication's UTC month or
    the 30 days up to the pair's newest event. An opt-out is effective on receipt: a
    monthly campaign's opt-out also decides the month it was received in
    (`created_at`), and a rolling window holds an opt-out received at or after its
    start. Each window is decided by `decide_window`, which leaves a window with no
    version waiting while it is not ready (slice 4.8; an opt-out never waits). Returns
    the version written (the receipt month's, when both were), or None."""
    org_id = communication.org_id
    effective = core.lock_effective_customer(org_id, communication.customer_id)
    group = customer_selectors.merge_group_ids(effective)
    windows = [window_of(communication, group, window_policy)]
    by_receipt = receipt_window(window_policy, communication.created_at)
    if assessment.opt_out_detected and by_receipt is not None and by_receipt.id != windows[0].id:
        windows.append(by_receipt)
    written: Decision | None = None
    for window in windows:
        decision = core.decide_window(
            org_id,
            group,
            communication.campaign_id,
            window,
            policy,
            writer=communication.customer_id,
            including=communication.pk,
        )
        written = decision or written
    return written


def decide_window(
    org_id: uuid.UUID,
    group: list[uuid.UUID],
    campaign_id: uuid.UUID,
    window: Window,
    policy: Policy,
    *,
    writer: uuid.UUID,
    including: uuid.UUID | None = None,
    inputs_only: bool = False,
    force: bool = False,
    unscored: bool = False,
) -> Decision | None:
    """One window's decision, under the effective customer's lock, which the caller
    holds (`group` is `customers.selectors.merge_group_ids` of the effective customer,
    whose id comes first): its candidates fused under `policy` (`fused_window`) and
    compared with the window's current version.

    A window its series' current version does not decide (none yet, or a rolling series
    silent for 30 days: `domain.windows.decided_by`) waits while it is not ready
    (`is_ready_now`) unless `force` (the cutoff, a recompute): its pending row says
    until when, and nothing is written. `unscored` (a communication that failed or was
    skipped, which brings no input) leaves a decided window as it is.

    The same inputs and policy (and, for the engine's own version, the same outcome and
    score) write nothing; a human verdict, or with `inputs_only` (a merge's re-fusion)
    any version, is compared by its inputs alone, so a policy change never supersedes a
    verdict: new evidence does. Otherwise `write_version` writes the next version of
    `writer`'s series, and the window stops waiting. It scores nothing and locks nothing
    more: the inputs' recorded scores are evidence."""
    fused = fused_window(org_id, group, campaign_id, window, policy, including=including)
    current = decision_selectors.current_in_window(org_id, group, campaign_id, window.id)
    decided = current is not None and decided_by(window, current.window_end)
    if not decided and not force and not is_ready_now(fused, policy):
        pending.wait(org_id, group, campaign_id, window, policy)
        return None
    if unscored and decided:
        return None  # it brings nothing: the version stands, as a job's unchanged window
    # A person's verdict holds the window while every version after it is a contested
    # review: compared by inputs alone, it stays with a person until one decides.
    holder = decision_selectors.verdict_holder(current)
    if unchanged(current, fused, policy, inputs_only=inputs_only or holder is not None):
        pending.stop_waiting(group[0], campaign_id, window.id)
        return None
    decision = write_version(
        org_id,
        campaign_id,
        window,
        policy,
        fused,
        writer=writer,
        current=current,
        holder=holder,
        including=including,
    )
    pending.stop_waiting(group[0], campaign_id, window.id)
    return decision


def fused_window(
    org_id: uuid.UUID,
    group: list[uuid.UUID],
    campaign_id: uuid.UUID,
    window: Window,
    policy: Policy,
    *,
    including: uuid.UUID | None,
) -> fusion.Fused:
    """The window's candidates (`communications.selectors.window_assessments`: each
    channel's newest scored communications with a signal, at most
    `fusion.MEAN_INPUTS_PER_CHANNEL` under `mean`, and the window's newest opt-out),
    fused under `policy` (`domain.fusion.fuse`)."""
    per_channel = 1 if policy.within_channel == fusion.LATEST else fusion.MEAN_INPUTS_PER_CHANNEL
    candidates = communication_selectors.window_assessments(
        org_id,
        group,
        campaign_id,
        start=window.start,
        end=window.end,
        end_inclusive=window.end_inclusive,
        per_channel=per_channel,
        receipt_until=None if window.id == ROLLING_30D else window.end,
        including=including,
    )
    return fusion.fuse(
        [fusion_input_of(c.assessment, policy, witness_only=c.witness_only) for c in candidates],
        fusion_policy_of(policy),
    )


def is_ready_now(fused: fusion.Fused, policy: Policy) -> bool:
    """Whether a window with no version is decided now (`domain.windows.is_ready`): an
    opt-out never waits; otherwise the channels that count are those with an input that
    counts (`present`: a usable score with a weight above 0), so a bare reply, an
    inactive model's score or a channel the policy weighs 0 never releases a wait for a
    second channel; with `min_channels` 1 any input decides, as before 4.8."""
    return is_ready(
        counted=len({u.input.channel for u in fused.inputs if u.availability == fusion.PRESENT}),
        heard=len(fused.inputs),
        opt_out=fused.rule == fusion.RULE_OPT_OUT,
        min_channels=policy.min_channels,
    )


def write_version(
    org_id: uuid.UUID,
    campaign_id: uuid.UUID,
    window: Window,
    policy: Policy,
    fused: fusion.Fused,
    *,
    writer: uuid.UUID,
    current: Decision | None,
    holder: Decision | None,
    including: uuid.UUID | None,
) -> Decision:
    """The next version of `writer`'s series in the window: it supersedes `current`, with
    the window's bounds and an input row per input. New evidence that disagrees with the
    verdict that holds the window (`holder`) is a contested review. A window with no
    input at all (every communication failed or was skipped) is a review with the
    no-signal score and the version's own code `no_valid_input`."""
    contested = contests_a_verdict(holder, fused)
    outcome = REVIEW if contested else fused.decision
    decision = Decision.objects.create(
        org_id=org_id,
        customer_id=writer,
        campaign_id=campaign_id,
        window_id=window.id,
        window_start=window.start,
        window_end=window.end,
        version=core._next_version(writer, campaign_id, window.id),
        status=outcome.status,
        engine_resolution=outcome.engine_resolution,
        to_stop=outcome.to_stop,
        # The raw scale, as every reader of the column expects (ADR-0031): the fused
        # weights over each input's raw score; the inputs say which score decided.
        aggregate_score=fused.aggregate_score,
        policy=policy,
        reason=CONTESTED_REASON if contested and fused.inputs else fused_reason(fused, policy),
        source=DecisionSource.ENGINE,
        supersedes=current,
        # The job's own communication, never read off the inputs' timestamps, which are
        # stamped before the lock; none for a merge's re-fusion, the sweep or a recompute.
        scored_communication_id=including,
        fusion_method=fusion_policy_of(policy).method,
        review_reason="" if fused.inputs else fusion.NO_VALID_INPUT,
    )
    _write_inputs(decision, fused, holder if contested else None)
    return decision


def _write_inputs(decision: Decision, fused: fusion.Fused, contested: Decision | None) -> None:
    reasons = input_reasons(fused, contested)
    DecisionInput.objects.bulk_create(
        [
            DecisionInput(
                decision=decision,
                assessment_id=uuid.UUID(used.input.key),
                channel=used.input.channel,
                score_used=used.input.score_used,
                score_kind=used.input.score_kind,
                review_reason=reasons[used.input.key],
                weight_used=used.weight,
                availability=used.availability,
            )
            for used in fused.inputs
        ]
    )


def fuse_again_after_merge(
    org_id: uuid.UUID, survivor: Customer, merged_ids: Sequence[uuid.UUID]
) -> list[uuid.UUID]:
    """Fuse again, in the merge's own transaction, the windows of the merge group's
    windowed campaigns that hold a communication of the customers merged away
    (`merged_ids`: by its event time, and an opt-out's by its receipt), so the pair's
    current row never reads without their evidence (ADR-0035). The merge holds the
    survivor's row (the effective customer's, the lock every writer of the pair's
    decisions takes) and the merged customers'; this takes no other lock, scores
    nothing, and writes on the survivor's series only where a window's inputs changed
    (a human verdict the new evidence disagrees with goes back to review). The merged
    customers' waiting windows move to the survivor (two that both waited keep the
    earlier cutoff) and are evaluated again: one the merged evidence makes ready is
    decided now, one still short waits on. A per-communication campaign keeps ADR-0017's
    rule. Returns the ids of the versions written, for the merge's audit event.
    `customers.services.merge_customers` calls it through the receiver `decisions.apps`
    connects."""
    group = customer_selectors.merge_group_ids(survivor)
    reached = communication_selectors.windows_reached(org_id, merged_ids)
    # The merged customers' waiting windows wait on the survivor now (the earlier cutoff
    # kept), and are evaluated again with the merge group's evidence (slice 4.8).
    moved = pending.move_after_merge(org_id, survivor.pk, merged_ids)
    for campaign_id, window_ids in moved.items():
        reached.setdefault(campaign_id, set()).update(window_ids)
    campaigns = catalog_selectors.campaigns_by_id(org_id, list(reached))
    written: list[uuid.UUID] = []
    for campaign_id, window_ids in reached.items():
        campaign = campaigns[campaign_id]
        policy = catalog_selectors.current_policy(campaign)
        for window_id in sorted(window_ids):
            window = series_window(org_id, group, campaign, window_id)
            if window is None:  # a rolling series with nothing scored: it waits as it was
                continue
            decision = core.decide_window(
                org_id, group, campaign.pk, window, policy, writer=survivor.pk, inputs_only=True
            )
            if decision is not None:
                written.append(decision.pk)
    return written


def series_window(
    org_id: uuid.UUID, group: list[uuid.UUID], campaign: Campaign, window_id: str
) -> Window | None:
    """A series' window as it stands now: the month its id names, or the rolling window
    the merge group's newest event anchors (None for a window id this campaign's policy
    does not make: a `default` version, or a month of a rolling campaign)."""
    if campaign.window_policy == MONTHLY and window_id != ROLLING_30D:
        return month_of(window_id)
    if campaign.window_policy == ROLLING_30D and window_id == ROLLING_30D:
        newest = communication_selectors.newest_event_time(org_id, group, campaign.pk)
        return rolling_window(newest) if newest is not None else None
    return None


def window_of(communication: Communication, group: list[uuid.UUID], window_policy: str) -> Window:
    """The window a windowed campaign decides `communication` in: its month, or the
    rolling window up to the pair's newest event, the communication's own included."""
    if window_policy == MONTHLY:
        return monthly_window(communication.event_time)
    newest = communication_selectors.newest_event_time(
        communication.org_id, group, communication.campaign_id, including=communication.pk
    )
    return window_for(window_policy, communication.event_time, newest or communication.event_time)


def unchanged(
    current: Decision | None, fused: fusion.Fused, policy: Policy, *, inputs_only: bool
) -> bool:
    """Whether the window's current version already says what `fused` would: the same
    inputs, and, for the engine's own version (unless `inputs_only`), the same policy,
    outcome and score (the fused decision is a function of inputs and policy). A human
    verdict on the same evidence stands, whatever the policy says since."""
    if current is None:
        return False
    read = {given.assessment_id for given in current.inputs.all()}
    if read != {uuid.UUID(used.input.key) for used in fused.inputs}:
        return False
    if inputs_only or current.source != DecisionSource.ENGINE:
        return True
    return (
        current.policy_id,
        current.status,
        current.engine_resolution,
        current.to_stop,
        current.aggregate_score,
    ) == (
        policy.pk,
        fused.decision.status,
        fused.decision.engine_resolution,
        fused.decision.to_stop,
        fused.aggregate_score,
    )
