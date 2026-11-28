"""A person's verdict as a decision version (ADR-0018, ADR-0019, ADR-0035), written
through the engine's lock and numbering (`decisions.services.lock_effective_customer`,
`_next_version`), inside the review's transaction."""

from __future__ import annotations

from intentguard.decisions import selectors as decision_selectors
from intentguard.decisions import services as core
from intentguard.decisions.models import Decision, DecisionInput
from intentguard.domain.labels import DecisionSource, DecisionStatus
from intentguard.domain.reviews import Verdict, outcome_of, override_allowed
from intentguard.orgs.models import Membership


def record_human_decision(
    *, reviewed: Decision, verdict: Verdict, author: Membership, source: DecisionSource
) -> Decision:
    """A reviewer's version of the pair `reviewed` belongs to (ADR-0018), inside the
    caller's transaction: the review that records it writes the review row and the
    audit event the database requires at commit.

    The new version joins the reviewed decision's own series and window, under the
    effective customer's lock like every writer, with the policy, the score, the window
    bounds and the inputs copied from the version it supersedes. It is refused when
    `reviewed` is no longer the pair's current version (an older window's is never
    current: the pair's current decision is its newest window's, ADR-0035), when a
    decide meets a version not in review, when the verdict changes nothing, and when it
    would turn an explicit opt-out back into "continue": an opt-out in any of its
    inputs, which a fused version may hold beside other channels.
    """
    if source not in (DecisionSource.REVIEW, DecisionSource.OVERRIDE):
        msg = f"a human decision is a review or an override, not {source!r}"
        raise ValueError(msg)
    outcome = outcome_of(verdict)
    core.lock_effective_customer(reviewed.org_id, reviewed.customer_id)
    current = decision_selectors.current_decision_for(
        reviewed.org, reviewed.customer, reviewed.campaign
    )
    if current is None or current.pk != reviewed.pk:
        raise core.DecisionSupersededError("A newer version of this decision exists; reload")
    if source == DecisionSource.REVIEW and reviewed.status != DecisionStatus.REQUIRES_REVIEW:
        raise core.NotInReviewError("This decision is not in review; override it instead")
    if (reviewed.status, reviewed.engine_resolution, reviewed.to_stop) == (
        outcome.status,
        outcome.engine_resolution,
        outcome.to_stop,
    ):
        raise core.NoChangeError("The current decision already says that")
    guards = decision_selectors.guards_behind(reviewed)
    if not all(override_allowed(guard, verdict) for guard in guards):
        raise core.OptOutLockedError("The customer opted out; the decision stays stopped")
    verb = "reviewed" if source == DecisionSource.REVIEW else "overridden"
    decision = Decision.objects.create(
        org_id=reviewed.org_id,
        customer_id=reviewed.customer_id,
        campaign_id=reviewed.campaign_id,
        window_id=reviewed.window_id,
        window_start=reviewed.window_start,
        window_end=reviewed.window_end,
        version=core._next_version(reviewed.customer_id, reviewed.campaign_id, reviewed.window_id),
        status=outcome.status,
        engine_resolution=outcome.engine_resolution,
        to_stop=outcome.to_stop,
        aggregate_score=reviewed.aggregate_score,
        policy_id=reviewed.policy_id,
        reason=f"{verb} as {outcome.engine_resolution} (version {reviewed.version})",
        source=source,
        created_by=author.user,
        supersedes=reviewed,
        scored_communication_id=reviewed.scored_communication_id,
        fusion_method=reviewed.fusion_method,
    )
    DecisionInput.objects.bulk_create(
        [
            DecisionInput(
                decision=decision,
                assessment_id=given.assessment_id,
                channel=given.channel,
                score_used=given.score_used,
                score_kind=given.score_kind,
                review_reason=given.review_reason,
                weight_used=given.weight_used,
                availability=given.availability,
            )
            for given in reviewed.inputs.all()
        ]
    )
    return decision
