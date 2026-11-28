"""A decision computed again on request (ADR-0035, slice 4.8): its window decided anew
with the campaign's current policy and the stored scores, scoring nothing.

`recompute` locks in the scoring job's order: the current policy's model held active
(its fair queue shared, then its row `FOR SHARE`), then the effective customer (`FOR NO
KEY UPDATE`), under which the window's current version is read. It writes a new engine
version only when something differs (409 `no_change` otherwise), and records
`decision.recomputed` in the same transaction. It is refused (409) for a `default`
version of a windowed campaign (`legacy_decision`: a version from before the campaign
decided by windows, which, written again, would outrank its windows), on any version but
its window's current one (`decision_superseded`), while a person's verdict holds the
window (`human_verdict_current`: only new evidence or another verdict replaces it), and
while the window waits for more channels (`window_waiting`: it is decided at its cutoff,
or when the next channel arrives)."""

from __future__ import annotations

import uuid
from datetime import datetime

from django.db import transaction

from intentguard.audit.services import record
from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog.models import Campaign, Policy
from intentguard.core.errors import ConflictError, NotFoundError
from intentguard.customers import selectors as customer_selectors
from intentguard.decisions import selectors as decision_selectors
from intentguard.decisions import services as core
from intentguard.decisions.models import Decision, DecisionInput
from intentguard.decisions.services.fusing import fusion_input_of, params_of, single_reason
from intentguard.domain import fusion
from intentguard.domain.audit import AuditAction, changes_between
from intentguard.domain.auth import Permission
from intentguard.domain.labels import DecisionSource
from intentguard.domain.windows import (
    DEFAULT_WINDOW,
    ROLLING_30D,
    Window,
    is_windowed,
    rolling_window,
)
from intentguard.modelregistry.services import ModelVersionInactiveError
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import Membership
from intentguard.orgs.services import require

_STATE_FIELDS = ("status", "engine_resolution", "to_stop", "aggregate_score")


class HumanVerdictCurrentError(ConflictError):
    """A person's verdict holds the window (`decisions.selectors.verdict_holder`): only
    new evidence or another verdict replaces it."""

    code = "human_verdict_current"
    title = "Human verdict current"


class LegacyDecisionError(ConflictError):
    """A `default` version of a windowed campaign, from before it decided by windows."""

    code = "legacy_decision"
    title = "Legacy decision"


class WindowWaitingError(ConflictError):
    """The window waits for more channels: the cutoff or the next channel decides it."""

    code = "window_waiting"
    title = "Window waiting"


class PolicyModelInactiveError(ConflictError):
    """The current policy's model is no longer active (a policy change racing the
    request): nothing is decided with it."""

    code = "model_inactive"
    title = "Policy model inactive"


def recompute(actor: Membership, decision: Decision) -> Decision:
    """The decision's window decided again (the module note), as `actor`, who needs
    `catalog.manage`. A per-communication decision (window `default`) is decided again
    from its one assessment; a windowed one over what its window holds now. Returns the
    new version, with its payload relations."""
    require(actor, Permission.CATALOG_MANAGE)
    if decision.org_id != actor.org_id:
        raise NotFoundError("Decision not found")
    campaign = decision.campaign
    if decision.window_id == DEFAULT_WINDOW and is_windowed(campaign.window_policy):
        raise LegacyDecisionError(
            "This decision was made before the campaign decided by windows; it is not recomputed"
        )
    with transaction.atomic():
        policy = catalog_selectors.current_policy(campaign)
        _hold(policy)
        effective = core.lock_effective_customer(decision.org_id, decision.customer_id)
        group = customer_selectors.merge_group_ids(effective)
        current = _recomputable(decision, group, effective.pk)
        if current.window_id == DEFAULT_WINDOW:
            written = _redecide_one(current, policy)
        else:
            written = core.decide_window(
                current.org_id,
                group,
                current.campaign_id,
                _window_of_version(current, group, campaign),
                policy,
                writer=current.customer_id,
                force=True,
            )
        if written is None:
            raise core.NoChangeError("The current policy and the stored scores say the same")
        _record(actor, decision, current, written, policy)
    return decision_selectors.decision_or_404(actor.org, written.pk)


def _hold(policy: Policy) -> None:
    try:
        core.hold_policy_model(policy)
    except ModelVersionInactiveError:
        raise PolicyModelInactiveError(
            "The campaign's policy names a model that is no longer active; reload"
        ) from None


def _recomputable(decision: Decision, group: list[uuid.UUID], effective_id: uuid.UUID) -> Decision:
    """The window's current version, read under the effective customer's lock, when it
    is `decision` and nothing holds it from being decided again; refused otherwise."""
    current = decision_selectors.current_in_window(
        decision.org_id, group, decision.campaign_id, decision.window_id
    )
    if current is None or current.pk != decision.pk:
        raise core.DecisionSupersededError("A newer version of this decision exists; reload")
    if decision_selectors.verdict_holder(current) is not None:
        raise HumanVerdictCurrentError(
            "A person's verdict holds this window: only new evidence or a verdict replaces it"
        )
    if decision_selectors.waiting_window(
        decision.org_id, effective_id, decision.campaign_id, decision.window_id
    ):
        raise WindowWaitingError(
            "This window waits for more channels: it is decided at its cutoff, or when the "
            "next channel arrives"
        )
    return current


def _record(
    actor: Membership, decision: Decision, current: Decision, written: Decision, policy: Policy
) -> None:
    """`decision.recomputed`, in the recompute's transaction: ids, the version numbers and
    the window it decided (its id and bounds); no text."""
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=AuditAction.DECISION_RECOMPUTED,
        subject_type="decision",
        subject_id=written.pk,
        subject_label=decision.customer.mid,
        changes=changes_between(_state_of(current), _state_of(written)),
        context={
            "decision_id": str(current.pk),
            "resulting_decision_id": str(written.pk),
            "version": current.version,
            "resulting_version": written.version,
            "window_id": written.window_id,
            "window_start": _instant(written.window_start),
            "window_end": _instant(written.window_end),
            "campaign_id": str(current.campaign_id),
            "policy_id": str(policy.pk),
        },
    )


def _instant(at: datetime | None) -> str | None:
    return None if at is None else at.isoformat()


def _state_of(decision: Decision) -> dict[str, object]:
    return {field: getattr(decision, field) for field in _STATE_FIELDS}


def _window_of_version(current: Decision, group: list[uuid.UUID], campaign: Campaign) -> Window:
    """The version's window as it stands now (`decisions.services.series_window`), or,
    for a rolling series with nothing scored (a window of failed communications), the
    rolling window its version ended at."""
    window = core.series_window(current.org_id, group, campaign, current.window_id)
    if window is not None:
        return window
    if current.window_id != ROLLING_30D or current.window_end is None:  # pragma: no cover
        msg = "a windowed version of this campaign has a window"
        raise ValueError(msg)
    return rolling_window(current.window_end)


def _redecide_one(current: Decision, policy: Policy) -> Decision | None:
    """A per-communication version decided again from its one assessment under `policy`:
    one input fuses to itself, so this is the scoring job's rule
    (`domain.decisions.engine_decision` through the band), except that a score whose
    model version is no longer active counts for nothing (ADR-0030: review). None when
    the version already says it."""
    assessment = decision_selectors.assessment_behind(current)
    if assessment is None:  # pragma: no cover - a per-communication version has its input
        return None
    fused = fusion.fuse(
        [fusion_input_of(assessment, policy)], fusion.FusionPolicy(params=params_of(policy))
    )
    if core.unchanged(current, fused, policy, inputs_only=False):
        return None
    (used,) = fused.inputs
    decision = Decision.objects.create(
        org_id=current.org_id,
        customer_id=current.customer_id,
        campaign_id=current.campaign_id,
        window_id=DEFAULT_WINDOW,
        version=core._next_version(current.customer_id, current.campaign_id, DEFAULT_WINDOW),
        status=fused.decision.status,
        engine_resolution=fused.decision.engine_resolution,
        to_stop=fused.decision.to_stop,
        aggregate_score=fused.aggregate_score,
        policy=policy,
        reason=single_reason(fused, policy),
        source=DecisionSource.ENGINE,
        supersedes=current,
    )
    DecisionInput.objects.create(
        decision=decision,
        assessment=assessment,
        channel=used.input.channel,
        score_used=used.input.score_used,
        score_kind=used.input.score_kind,
        review_reason=used.input.review_reason,
        weight_used=used.weight,
        availability=used.availability,
    )
    return decision
