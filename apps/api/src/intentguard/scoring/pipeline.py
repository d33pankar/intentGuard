"""From a raw transcript to one assessment: the same path for the worker, the
benchmark command and the research scripts.

    raw text -> normalize -> strip header -> speaker scope
             -> guards (opt-out, then bare reply) -> scorer -> calibration
             -> label by policy band -> structured evidence

A remote scorer (an LLM, ADR-0036) is called only for text no guard decided: an opt-out
takes the cap without it, and a bare reply calls no model at all. `decided_by_guard` is
that rule, public: it is how a job is routed to a worker that may call out or to one that
may not (`needs_model`), so what queues a job and what runs it cannot disagree.

The band reads the score the policy names (`score_kind`, ADR-0031): the model's raw
score, or its calibrated value. The calibration, when the model version has one for its
prompt style, is applied to every score the model gives for a text it judges; a guard's
score is a rule's and is never calibrated, so a guard decides as it always did. When
the policy reads calibrated scores and the version has no calibration (a call settled on
another model before the policy changed, or a request that named another model or
style), `calibration_missing` is set: the assessment keeps the model's own label (its
raw score through the band, as a raw policy would read it) and the raw score, and the
decision goes to review (`decisions.services`). A band set on calibrated scores never
decides on a raw one.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from intentguard.domain.decisions import PolicyParams, label_for_score
from intentguard.domain.extraction import strip_leading_header
from intentguard.domain.guards import V1, GuardSet
from intentguard.domain.labels import Label
from intentguard.domain.signals import (
    BARE_REPLY_VERDICT,
    OPT_OUT_VERDICT,
    Evidence,
    build_evidence,
    cue_words,
)
from intentguard.domain.speakers import Scope, Turn, scoped_text, split_turns
from intentguard.domain.text import collapse_whitespace, normalize_text
from intentguard.scoring.calibration import CALIBRATED, RAW, Calibration, calibrated
from intentguard.scoring.protocol import NonFiniteScoreError, Scorer, ScorerUnavailableError

OPT_OUT_SCORE_CAP = 0.15  # an explicit stop never shows as interest
BARE_REPLY_SCORE = 0.5  # dead centre of the band: review, never a decision
GUARD_OPT_OUT = "opt_out"
GUARD_BARE_REPLY = "bare_reply"


def parameters(guards: GuardSet = V1) -> dict[str, object]:
    """The pipeline's own parameters, which a run's config key records (ADR-0028): the
    guards in the order they run, the scores they set, and the hash of what decides
    them (their patterns and word lists: the guard set's own, ADR-0037). The default set
    is the one every key recorded before guard sets existed hashed, so those keys stand."""
    return {
        "guards": [GUARD_OPT_OUT, GUARD_BARE_REPLY],
        "opt_out_score_cap": OPT_OUT_SCORE_CAP,
        "bare_reply_score": BARE_REPLY_SCORE,
        "guard_rules_sha256": guards.rules_sha256(),
    }


@dataclass(frozen=True, slots=True)
class Prepared:
    text: str  # normalized full transcript
    body: str  # header block removed
    scope: Scope
    scoped: str  # what the scorer sees
    turns: tuple[Turn, ...]

    @property
    def has_content(self) -> bool:
        return bool(collapse_whitespace(self.body))


@dataclass(frozen=True, slots=True)
class AssessmentResult:
    label: Label
    score: float
    scope: Scope
    evidence: Evidence
    model_name: str
    model_version: str
    prompt_style: str | None
    guard: str | None = None
    opt_out_detected: bool = False
    insufficient_signal: bool = False
    latency_ms: int = 0
    # The model's score calibrated (ADR-0031): None for a guard's score, or when the
    # version has no calibration for its prompt style.
    calibrated_score: float | None = None
    score_kind: str = RAW  # the score the band read: `raw` or `calibrated`
    # The policy reads calibrated scores and the version has no calibration for its
    # style: the label is the raw score's through the band, and the decision is review.
    calibration_missing: bool = False
    guard_set: str = V1.name  # the guard set that read the text (ADR-0037)

    @property
    def score_used(self) -> float:
        """The score the label and the decision read."""
        if self.score_kind == CALIBRATED and self.calibrated_score is not None:
            return self.calibrated_score
        return self.score


def prepare(raw: str) -> Prepared:
    text = normalize_text(raw)
    body = strip_leading_header(text)
    scope, scoped = scoped_text(body)
    return Prepared(
        text=text, body=body, scope=scope, scoped=scoped, turns=tuple(split_turns(body))
    )


def decided_by_guard(prepared: Prepared, guards: GuardSet = V1) -> str | None:
    """The guard of `guards` that decides this text with no model, in the order the
    pipeline applies them: the opt-out rule (`GUARD_OPT_OUT`), then the bare-reply rule
    (`GUARD_BARE_REPLY`); None when the model must judge it. `assess` asks this very
    function."""
    text = prepared.scoped
    if guards.opt_out(text):
        return GUARD_OPT_OUT
    if guards.bare_reply(text):
        return GUARD_BARE_REPLY
    return None


def needs_model(stored_text: str | None, guards: GuardSet = V1) -> bool:
    """Whether scoring a communication with this stored text asks its model anything:
    not when the text is gone (retention purged it: the job is skipped) and not when a
    guard decides it. A remote scorer's job is then no job for the worker that calls
    providers: it is routed to the decision path's own (ADR-0036), which makes no call and
    so cannot be held by a provider. Asked once, at ingest, where the text is in hand and
    the guards cost one pass; a job queued again routes by its version alone. `guards` is the
    communication's own set (settled at ingest, `Communication.guard_set`), which the worker
    that runs the job reads too, so the routing and the decision cannot disagree."""
    if stored_text is None:
        return False
    return decided_by_guard(prepare(stored_text), guards) is None


def _opt_out_score(scorer: Scorer, text: str) -> float:
    """An opt-out's score: the model's, capped, when it gives a finite one; the cap when
    it may not score now (the worker's lazy scorer: a model that cannot be loaded, a
    version no longer active) or gives no number. A model that fails otherwise fails the
    assessment, as it does any other text, so a research run on a failing model still
    fails instead of recording its opt-outs.

    A remote scorer (an LLM, ADR-0036) is never asked: the guard has decided, so sending
    the text would expose it, and cost, for nothing. Its score is the cap."""
    if scorer.remote:
        return OPT_OUT_SCORE_CAP
    try:
        score = scorer.score(text).score
    except ScorerUnavailableError, NonFiniteScoreError:
        return OPT_OUT_SCORE_CAP
    return min(score, OPT_OUT_SCORE_CAP) if math.isfinite(score) else OPT_OUT_SCORE_CAP


def assess(
    prepared: Prepared,
    scorer: Scorer,
    params: PolicyParams,
    *,
    calibration: Calibration | None = None,
    score_kind: str = RAW,
    guards: GuardSet = V1,
) -> AssessmentResult:
    """Guards first (deterministic, model-independent), then the model. An opt-out and a
    bare reply are decided even when the model may not score now
    (`ScorerUnavailableError`); text the model must judge fails with the scorer's error,
    and a score that is not a finite number fails it with `NonFiniteScoreError`. The
    model's score is calibrated when `calibration` is given; the band reads the
    calibrated value when `score_kind` is `calibrated`. With no calibration then, the
    label is the raw score's and `calibration_missing` is set, so the decision goes to
    review: the raw score never decides in the calibrated one's place."""
    if score_kind not in (RAW, CALIBRATED):
        msg = f"unknown score kind {score_kind!r}"
        raise ValueError(msg)
    text = prepared.scoped
    skipped = guards.skips_cues(text)
    cues = () if skipped else cue_words(text)
    started = time.perf_counter()
    guard = decided_by_guard(prepared, guards)
    if guard == GUARD_OPT_OUT:
        score = _opt_out_score(scorer, text)
        return _result(
            prepared,
            scorer,
            label=Label.DISENGAGED,
            score=score,
            evidence=build_evidence(
                OPT_OUT_VERDICT, text, cues, guard=GUARD_OPT_OUT, cues_skipped=skipped
            ),
            guard=GUARD_OPT_OUT,
            opt_out=True,
            started=started,
            guards=guards,
        )
    if guard == GUARD_BARE_REPLY:
        return _result(
            prepared,
            scorer,
            label=Label.UNCERTAIN,
            score=BARE_REPLY_SCORE,
            evidence=build_evidence(BARE_REPLY_VERDICT, text, (), guard=GUARD_BARE_REPLY),
            guard=GUARD_BARE_REPLY,
            insufficient=True,
            started=started,
            guards=guards,
        )
    result = scorer.score(text)
    if not math.isfinite(result.score):
        raise NonFiniteScoreError(f"{scorer.name} gave a score that is not a number")
    score = min(max(result.score, 0.0), 1.0)
    calibrated_score = None if calibration is None else calibrated(calibration, score)
    evidence = build_evidence(
        result.verdict, text, cues, prompt=result.prompt, llm=result.llm, cues_skipped=skipped
    )
    if score_kind == CALIBRATED and calibrated_score is None:
        return _result(
            prepared,
            scorer,
            label=label_for_score(score, params),  # the model's own verdict, kept
            score=score,
            evidence=evidence,
            started=started,
            calibration_missing=True,
            guards=guards,
        )
    used = score if calibrated_score is None or score_kind != CALIBRATED else calibrated_score
    return _result(
        prepared,
        scorer,
        label=label_for_score(used, params),
        score=score,
        evidence=evidence,
        started=started,
        calibrated_score=calibrated_score,
        score_kind=score_kind,
        guards=guards,
    )


def opt_out_guard(
    prepared: Prepared, scorer: Scorer, guards: GuardSet = V1
) -> AssessmentResult | None:
    """The opt-out guard alone, never the model: what a communication whose scoring
    failed for good still decides (slice 4.8), since the rule is deterministic and needs
    no model. Its score is the cap; `scorer` gives the assessment its identity only and is
    never asked to score. None when the text holds no opt-out."""
    text = prepared.scoped
    if not guards.opt_out(text):
        return None
    skipped = guards.skips_cues(text)
    return _result(
        prepared,
        scorer,
        label=Label.DISENGAGED,
        score=OPT_OUT_SCORE_CAP,
        evidence=build_evidence(
            OPT_OUT_VERDICT,
            text,
            () if skipped else cue_words(text),
            guard=GUARD_OPT_OUT,
            cues_skipped=skipped,
        ),
        guard=GUARD_OPT_OUT,
        opt_out=True,
        started=time.perf_counter(),
        guards=guards,
    )


def _result(
    prepared: Prepared,
    scorer: Scorer,
    *,
    label: Label,
    score: float,
    evidence: Evidence,
    started: float,
    guard: str | None = None,
    opt_out: bool = False,
    insufficient: bool = False,
    calibrated_score: float | None = None,
    score_kind: str = RAW,
    calibration_missing: bool = False,
    guards: GuardSet = V1,
) -> AssessmentResult:
    return AssessmentResult(
        label=label,
        score=score,
        scope=prepared.scope,
        evidence=evidence,
        model_name=scorer.name,
        model_version=scorer.version,
        prompt_style=scorer.prompt_style,
        guard=guard,
        opt_out_detected=opt_out,
        insufficient_signal=insufficient,
        latency_ms=int((time.perf_counter() - started) * 1000),
        calibrated_score=calibrated_score,
        score_kind=score_kind,
        calibration_missing=calibration_missing,
        guard_set=guards.name,
    )
