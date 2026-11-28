"""Scoring with a calibration (ADR-0031): the worker writes `calibrated_score` whenever
the scoring version has a calibration for its prompt style; a policy on calibrated
scores decides on it and says so in the decision's input, while `aggregate_score` stays
on the raw scale for every reader; a guard decides as before; a policy on calibrated
scores names its model and needs that model's calibration; and a call settled on a
model with no calibration goes to review on its raw score, never failing the job."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from django.test import Client
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core.errors import InvalidInputError
from intentguard.dashboard import selectors as dashboard_selectors
from intentguard.datasets.models import LabeledExample
from intentguard.decisions.models import Decision, DecisionInput
from intentguard.decisions.services import process_communication
from intentguard.exports import selectors as export_selectors
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import Calibration, ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership
from intentguard.reviews.services import record_review
from intentguard.scoring.calibration import Isotonic
from intentguard.scoring.protocol import ScoreResult
from intentguard.worker import tasks
from intentguard.worker.metrics import WorkerMetrics
from support.calibration import calibrate
from support.models import candidate, promoted

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

INTERESTED = "Customer: Yes, I'm very interested! Please sign me up today."
OPT_OUT = "Customer: Stop calling me, remove my number from your list."
# Every score calibrates to between 0.05 and 0.15: a stop on calibrated scores.
DOWN = {"x": [0.0, 1.0], "y": [0.05, 0.15]}


def _baseline() -> ModelVersion:
    sync_registry()
    return ModelVersion.objects.owned_by(None).get(name="baseline")


def _calibrate(model: ModelVersion, params: dict[str, list[float]] = DOWN) -> Calibration:
    return calibrate(model, params)


def _campaign(product: Product) -> Campaign:
    return Campaign.objects.get(product=product, is_default=True)


def _on_calibrated(owner: Membership, product: Product, model: ModelVersion) -> None:
    add_policy_version(
        campaign=_campaign(product),
        created_by=owner.user,
        score_kind="calibrated",
        model_version_id=model.pk,
    )


def _ingest(owner: Membership, text: str, phone: str, **extra: object) -> Communication:
    request = IngestRequest(text=text, product_code="gold-card", phone=phone, **extra)  # type: ignore[arg-type]
    return ingest(actor=owner, request=request).communication


def test_the_worker_writes_the_calibrated_score_and_a_raw_policy_decides_on_the_raw_one(
    owner: Membership, product: Product
) -> None:
    _calibrate(_baseline())
    call = _ingest(owner, INTERESTED, "+91 98765 43001")

    outcome = process_communication(call.pk)

    assessment, decision = outcome.assessment, outcome.decision
    assert assessment is not None and decision is not None
    expected = Isotonic((0.0, 1.0), (0.05, 0.15)).apply(assessment.score)
    assert assessment.calibrated_score == pytest.approx(expected)
    assert (assessment.label, decision.to_stop) == ("INTERESTED", False)
    assert decision.aggregate_score == assessment.score
    [given] = DecisionInput.objects.filter(decision=decision)
    assert (given.score_used, given.score_kind, given.review_reason) == (
        assessment.score,
        "raw",
        "",
    )


def test_a_calibrated_policy_decides_on_the_calibrated_score_and_keeps_the_raw_scale(
    owner: Membership, product: Product
) -> None:
    baseline = _baseline()
    _calibrate(baseline)
    _on_calibrated(owner, product, baseline)
    call = _ingest(owner, INTERESTED, "+91 98765 43002")

    outcome = process_communication(call.pk)

    assessment, decision = outcome.assessment, outcome.decision
    assert assessment is not None and decision is not None
    assert assessment.score >= 0.6  # raw: interested
    assert assessment.calibrated_score is not None and assessment.calibrated_score < 0.4
    assert assessment.label == "DISENGAGED"  # the band read the calibrated score
    assert decision.to_stop is True and "calibrated" in decision.reason
    assert decision.aggregate_score == assessment.score  # the raw scale, always
    [given] = DecisionInput.objects.filter(decision=decision)
    assert (given.score_used, given.score_kind) == (assessment.calibrated_score, "calibrated")


def test_the_dashboard_and_both_exports_read_one_scale(owner: Membership, product: Product) -> None:
    """A raw decision and a calibrated one: the average and the exported scores are the
    raw model scores of both, never a mix of scales."""
    baseline = _baseline()
    _calibrate(baseline)
    first = process_communication(_ingest(owner, INTERESTED, "+91 98765 43010").pk)
    _on_calibrated(owner, product, baseline)
    second = process_communication(_ingest(owner, INTERESTED, "+91 98765 43011").pk)
    assert first.assessment is not None and second.assessment is not None
    raw = sorted([first.assessment.score, second.assessment.score])

    summary = dashboard_selectors.summary(owner.org)
    versions = export_selectors.decisions(owner.org).rows
    current = export_selectors.decisions(owner.org, current_only=True).rows

    assert summary.average_score == round(sum(raw) / 2, 3)
    assert sorted(float(str(row["aggregate_score"])) for row in versions) == raw
    assert sorted(float(str(row["aggregate_score"])) for row in current) == raw


def test_a_guard_decides_as_before_under_a_calibrated_policy(
    owner: Membership, product: Product
) -> None:
    baseline = _baseline()
    _calibrate(baseline, {"x": [0.0, 1.0], "y": [0.9, 0.95]})  # everything interested
    _on_calibrated(owner, product, baseline)
    call = _ingest(owner, OPT_OUT, "+91 98765 43003")

    outcome = process_communication(call.pk)

    assessment, decision = outcome.assessment, outcome.decision
    assert assessment is not None and decision is not None
    assert (assessment.guard, assessment.label, assessment.calibrated_score) == (
        "opt_out",
        "DISENGAGED",
        None,
    )
    assert decision.to_stop is True and decision.aggregate_score == assessment.score
    [given] = DecisionInput.objects.filter(decision=decision)
    assert (given.score_used, given.score_kind, given.review_reason) == (
        assessment.score,
        "raw",
        "",
    )


def test_a_calibrated_policy_names_its_model_and_needs_its_calibration(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    campaign = _campaign(product)
    baseline = _baseline()
    _calibrate(baseline)
    with pytest.raises(InvalidInputError) as unnamed:  # never the default, whichever it is
        add_policy_version(campaign=campaign, created_by=owner.user, score_kind="calibrated")
    own = promoted(owner, candidate(owner, tmp_path))
    with pytest.raises(InvalidInputError) as uncalibrated:
        _on_calibrated(owner, product, own)
    _calibrate(own)

    _on_calibrated(owner, product, own)

    assert [(f.field, f.message) for f in unnamed.value.fields] == [
        ("score_kind", "calibrated needs model_version_id")
    ]
    assert [(f.field, f.message) for f in uncalibrated.value.fields] == [
        ("score_kind", "the policy's model has no calibration")
    ]
    current = campaign.policies.order_by("-version")[0]
    assert (current.score_kind, current.model_version_id) == ("calibrated", own.pk)
    assert add_policy_version(campaign=campaign, created_by=owner.user).score_kind == "raw"


def _queued_across_a_rollout(
    owner: Membership, product: Product, tmp_path: Path, text: str = INTERESTED
) -> tuple[Communication, ModelVersion]:
    """A call queued under the raw policy on the baseline, then the campaign moved to its
    own calibrated model: the call keeps the version ingest settled, which has none."""
    _baseline()
    own = promoted(owner, candidate(owner, tmp_path))
    _calibrate(own, {"x": [0.0, 1.0], "y": [0.1, 0.9]})
    queued = _ingest(owner, text, "+91 98765 43004")
    assert queued.requested_model_version_id == _baseline().pk
    _on_calibrated(owner, product, own)
    return queued, own


def test_a_call_settled_on_an_uncalibrated_model_goes_to_review_on_its_raw_score(
    owner: Membership, product: Product, tmp_path: Path, rendered_logs: RenderedLogs
) -> None:
    """The review's probe: the band never decides on a raw score in a calibrated one's
    place. The assessment keeps the model's own verdict (its raw score through the band,
    as a raw policy reads it); the decision goes to review with the code, logged by ids,
    and the job never fails. A guard still decides."""
    queued, _ = _queued_across_a_rollout(owner, product, tmp_path)
    stop = _ingest(owner, OPT_OUT, "+91 98765 43005")

    outcome = process_communication(queued.pk)
    guarded = process_communication(stop.pk)

    assessment, decision = outcome.assessment, outcome.decision
    assert outcome.status == "scored" and assessment is not None and decision is not None
    assert (assessment.label, assessment.calibrated_score) == ("INTERESTED", None)
    assert assessment.score >= 0.6 and decision.aggregate_score == assessment.score
    assert (decision.status, decision.to_stop) == ("REQUIRES_REVIEW", None)
    assert decision.reason == "no calibration for the scoring model on a calibrated policy: review"
    assert outcome.review_reason == "calibration_missing"
    [given] = DecisionInput.objects.filter(decision=decision)
    assert (given.score_used, given.score_kind, given.review_reason) == (
        assessment.score,
        "raw",
        "calibration_missing",
    )
    [event] = [e for e in rendered_logs.events if e.get("event") == "scoring_sent_to_review"]
    assert event["review_reason"] == "calibration_missing"
    assert event["communication_id"] == str(queued.pk)
    assert event["decision_id"] == str(decision.pk)
    assert queued.text is not None and "interested" not in rendered_logs.text.lower()
    assert guarded.decision is not None and guarded.decision.to_stop is True
    assert guarded.review_reason == ""


def test_a_style_the_policys_model_is_not_calibrated_for_has_its_own_code(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The policy names the zero-shot model, calibrated for `direct`, its default; a
    request names `literal`: the code says the policy's own model lacks that style's
    calibration. (A fixed scorer stands in for the zero-shot weights, not cached in CI.)"""
    sync_registry()
    zeroshot = ModelVersion.objects.owned_by(None).get(name="zeroshot")
    calibrate(zeroshot, {"x": [0.0, 1.0], "y": [0.1, 0.9]}, prompt_style="direct")
    _on_calibrated(owner, product, zeroshot)
    call = _ingest(owner, INTERESTED, "+91 98765 43006", prompt_style="literal")
    assert call.requested_model_version_id == zeroshot.pk

    def fixed(model: ModelVersion, style: str | None, **_: object) -> _Fixed:
        return _Fixed(model, style)

    monkeypatch.setattr(model_services, "job_scorer", fixed)
    outcome = process_communication(call.pk)

    assert outcome.decision is not None and outcome.decision.status == "REQUIRES_REVIEW"
    assert outcome.review_reason == "calibration_missing_for_style"
    [given] = DecisionInput.objects.filter(decision=outcome.decision)
    assert given.review_reason == "calibration_missing_for_style"


class _Fixed:
    """A scorer that scores 0.8 under the version's name and the requested style."""

    remote = False  # scores in this process (ADR-0036)

    kind = "test"

    def __init__(self, model: ModelVersion, style: str | None) -> None:
        self.name, self.version, self.prompt_style = model.name, model.version, style

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        return ScoreResult(score=0.8, verdict="fixed 0.8")


def test_the_worker_counts_a_review_for_a_missing_calibration(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Counted as an outcome of the scoring task, the code its only other attribute."""
    reader = InMemoryMetricReader()
    instruments = WorkerMetrics(MeterProvider(metric_readers=[reader]).get_meter("test"))
    monkeypatch.setattr(tasks, "worker_metrics", instruments)
    instruments.seed([])
    queued, _ = _queued_across_a_rollout(owner, product, tmp_path)
    context = SimpleNamespace(job=SimpleNamespace(id=7, attempts=0, queue="scoring"))

    tasks.score_communication(context, str(queued.pk))  # type: ignore[arg-type]

    data = reader.get_metrics_data()
    assert data is not None
    points: list[Any] = [
        point
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == "intentguard.scoring.review_reasons"
        for point in metric.data.data_points
    ]
    counted = {(p.attributes["task"], p.attributes["outcome"]): p.value for p in points}
    assert counted == {
        ("score_communication", "calibration_missing"): 1,
        ("score_communication", "calibration_missing_for_style"): 0,
    }


def test_the_queue_shows_why_and_the_review_keeps_the_models_own_label(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path
) -> None:
    """The queue item carries the code; a reviewer's verdict then writes the labelled
    example with the model's real label and raw score, never the review's fallback."""
    queued, _ = _queued_across_a_rollout(owner, product, tmp_path)
    outcome = process_communication(queued.pk)
    assert outcome.decision is not None and outcome.assessment is not None

    queue = owner_client.get("/api/v1/reviews/queue/decisions").json()["data"]["items"]
    [item] = [i for i in queue if i["decision"]["id"] == str(outcome.decision.pk)]
    record_review(
        actor=owner,
        kind="decide",
        decision_id=outcome.decision.pk,
        verdict="interested",
        label="INTERESTED",
    )

    assert item["review_reason"] == "calibration_missing"
    assert item["assessment"]["label"] == "INTERESTED"
    example = LabeledExample.objects.get(communication_id=queued.pk)
    assert (example.model_label, example.model_score) == ("INTERESTED", outcome.assessment.score)
    human = Decision.objects.get(supersedes_id=outcome.decision.pk)
    [copied] = DecisionInput.objects.filter(decision=human)
    assert copied.review_reason == "calibration_missing"  # inputs are copied as they were


def test_the_policy_endpoint_takes_and_shows_the_score_kind(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    url = f"/api/v1/campaigns/{_campaign(product).pk}/policies"
    baseline = str(_baseline().pk)
    named = {"score_kind": "calibrated", "model_version_id": baseline}

    unnamed = owner_client.post(url, {"score_kind": "calibrated"}, "application/json")
    refused = owner_client.post(url, named, "application/json")
    unknown = owner_client.post(url, {"score_kind": "probability"}, "application/json")
    _calibrate(_baseline())
    created = owner_client.post(url, named, "application/json")

    assert unnamed.status_code == 422, unnamed.content
    assert unnamed.json()["error"]["fields"] == [
        {"field": "score_kind", "message": "calibrated needs model_version_id"}
    ]
    assert refused.status_code == 422, refused.content
    assert refused.json()["error"]["fields"] == [
        {"field": "score_kind", "message": "the policy's model has no calibration"}
    ]
    assert unknown.status_code == 422
    assert created.status_code == 201, created.content
    assert created.json()["data"]["score_kind"] == "calibrated"
    current = owner_client.get(f"{url}/current").json()["data"]
    assert (current["score_kind"], current["model_version"]["id"]) == ("calibrated", baseline)
    event = AuditEvent.objects.filter(action="policy.version_created").latest("created_at")
    assert event.changes["score_kind"] == {"before": "raw", "after": "calibrated"}
