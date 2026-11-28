"""What the engine reads from a policy and an assessment to fuse a window (ADR-0035), and
the words a version's `reason` says: pure helpers of the decision services, which
import them (`decisions.services` re-exports the public ones). Nothing here touches the
ORM beyond the attributes of rows its callers loaded."""

from __future__ import annotations

from intentguard.catalog.models import Policy
from intentguard.communications.models import Assessment
from intentguard.decisions.models import Decision
from intentguard.domain import fusion
from intentguard.domain.decisions import PolicyParams, label_for_score
from intentguard.domain.labels import DecisionStatus
from intentguard.modelregistry.models import ModelStatus
from intentguard.scoring import pipeline
from intentguard.scoring.calibration import CALIBRATED

# A windowed version sent back to a person: one decided the window, and evidence that
# arrived since fuses to another outcome (ADR-0035).
CONTESTED_REASON = "new evidence disagrees with a person's verdict in the window: review"
# A window decided at its cutoff with no assessment at all (slice 4.8, open question 14).
NO_VALID_INPUT_REASON = "no valid channel assessment"


def params_of(policy: Policy) -> PolicyParams:
    return PolicyParams(
        threshold=policy.threshold, review_low=policy.review_low, review_high=policy.review_high
    )


def fusion_policy_of(policy: Policy) -> fusion.FusionPolicy:
    """What a policy version says about fusing. `learned` fuses with the numbers in
    `config["learned"]` (slice 4.9); a version stored with `learned` before the service
    held it to them (no form offered it) has none that validate, and fuses as
    `average`."""
    learned = fusion.learned_from_config(
        policy.config.get("learned") if isinstance(policy.config, dict) else None
    )
    method = policy.fusion if policy.fusion in fusion.FUSION_METHODS else fusion.AVERAGE
    if method == fusion.LEARNED and learned is None:
        method = fusion.AVERAGE
    return fusion.FusionPolicy(
        params=params_of(policy),
        method=method,
        weights=dict(policy.channel_weights),
        expected_channels=tuple(policy.expected_channels),
        within_channel=policy.within_channel,
        review_on_conflict=policy.review_on_conflict,
        learned=learned if method == fusion.LEARNED else None,
    )


def fusion_input_of(
    assessment: Assessment, policy: Policy, *, witness_only: bool = False
) -> fusion.FusionInput:
    """An assessment as a window's candidate under `policy`: the score its band reads
    (its own model version's calibration, if it had one for its style, where the policy
    reads calibrated scores; ADR-0031's code otherwise). Its communication is loaded."""
    used, kind, reason = fusion.input_score(
        score=assessment.score,
        calibrated_score=assessment.calibrated_score,
        guarded=bool(assessment.guard),
        score_kind=policy.score_kind,
        policy_model=assessment.model_version_id == policy.model_version_id,
    )
    communication = assessment.communication
    return fusion.FusionInput(
        key=str(assessment.pk),
        channel=communication.channel,
        event_time=communication.event_time,
        score=assessment.score,
        score_used=used,
        score_kind=kind,
        opt_out=assessment.opt_out_detected or assessment.guard == pipeline.GUARD_OPT_OUT,
        no_signal=assessment.insufficient_signal,
        review_reason=reason,
        witness_only=witness_only,
        # Read without a lock (ADR-0035): a demotion racing this is as one just after a
        # decision made before it. A guard needs no model, so its input always counts.
        model_inactive=not assessment.guard
        and assessment.model_version.status != ModelStatus.ACTIVE,
    )


def contests_a_verdict(holder: Decision | None, fused: fusion.Fused) -> bool:
    """Whether new inputs fuse to another outcome than the human verdict that holds the
    window (`decisions.selectors.verdict_holder`). An opt-out always stops (rule 1
    first), whatever the verdict; a fused outcome that agrees writes the engine version
    that agrees, which ends the contest."""
    if holder is None or fused.rule == fusion.RULE_OPT_OUT:
        return False
    verdict = (holder.status, holder.engine_resolution, holder.to_stop)
    decision = fused.decision
    return verdict != (decision.status, decision.engine_resolution, decision.to_stop)


def input_reasons(fused: fusion.Fused, contested: Decision | None) -> dict[str, str]:
    """Each input's review code: its own (ADR-0031's), and `verdict_contested` on the
    inputs the contested verdict had not read, all the evidence since it (on every input
    without a code of its own when it had read them all: one dropped out of the
    window)."""
    reasons = {used.input.key: used.input.review_reason for used in fused.inputs}
    if contested is None:
        return reasons
    read = {str(given.assessment_id) for given in contested.inputs.all()}
    unread = [key for key in reasons if key not in read] or list(reasons)
    for key in unread:
        reasons[key] = reasons[key] or fusion.VERDICT_CONTESTED
    return reasons


def fused_reason(fused: fusion.Fused, policy: Policy) -> str:
    """Why the window decided so, in words that quote no text: the rule, the channels,
    the fused score and the band."""
    if not fused.inputs:
        return NO_VALID_INPUT_REASON
    if fused.rule == fusion.RULE_OPT_OUT:
        return "explicit opt-out request in the window (deterministic rule)"
    if fused.rule == fusion.RULE_NO_VALID_INPUT:
        return "no channel with a usable score in the window: review"
    if fused.rule == fusion.RULE_CONFLICT:
        return "an interested and a disengaged channel in the window: review"
    if fused.rule == fusion.RULE_CALIBRATION_MISSING:
        return "no calibration for a scoring model on a calibrated policy: review"
    params = params_of(policy)
    channels = "+".join(
        sorted({u.input.channel for u in fused.inputs if u.availability == fusion.PRESENT})
    )
    kind = " calibrated" if policy.score_kind == CALIBRATED else ""
    verb = "decided" if fused.decision.status == DecisionStatus.DECIDED else "review"
    band = f"band {params.review_low:.2f}-{params.review_high:.2f}"
    score = fused.score_used if fused.score_used is not None else fused.aggregate_score
    return (
        f"{fusion_policy_of(policy).method} of {channels} at {score:.2f}{kind}, "
        f"threshold {params.threshold:.2f}, {band}: {verb}"
    )


def single_reason(fused: fusion.Fused, policy: Policy) -> str:
    """Why a per-communication version recomputed from its one assessment decided so, in
    the words the scoring job's version uses (`_reason`); no text quoted."""
    (used,) = fused.inputs
    given = used.input
    if given.opt_out:
        return "explicit opt-out request (deterministic rule)"
    if given.no_signal:
        return "bare reply: not enough signal, routed to review"
    if given.model_inactive:
        return "the scoring model version is no longer active: review"
    if given.review_reason:
        return "no calibration for the scoring model on a calibrated policy: review"
    params = params_of(policy)
    band = f"band {params.review_low:.2f}-{params.review_high:.2f}"
    verb = "decided" if fused.decision.status == DecisionStatus.DECIDED else "review"
    kind = " calibrated" if given.score_kind == CALIBRATED else ""
    label = label_for_score(given.score_used, params)
    return (
        f"{label} at {given.score_used:.2f}{kind}, threshold {params.threshold:.2f}, {band}: {verb}"
    )


def per_communication_reason(
    result: pipeline.AssessmentResult, params: PolicyParams, status: DecisionStatus
) -> str:
    """Why a per-communication version decided so, from the pipeline's result."""
    if result.opt_out_detected:
        return "explicit opt-out request (deterministic rule)"
    if result.insufficient_signal:
        return "bare reply: not enough signal, routed to review"
    if result.calibration_missing:
        return "no calibration for the scoring model on a calibrated policy: review"
    band = f"band {params.review_low:.2f}-{params.review_high:.2f}"
    verb = "decided" if status == DecisionStatus.DECIDED else "review"
    kind = " calibrated" if result.score_kind == CALIBRATED else ""
    return (
        f"{result.label} at {result.score_used:.2f}{kind}, threshold {params.threshold:.2f}, "
        f"{band}: {verb}"
    )
