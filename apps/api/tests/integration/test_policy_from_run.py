"""A policy version's numbers come from a named run, or are stated by hand (ADR-0033).

With `source_run_id`, `policies_create` checks that the run is one the organization may
read, is a `threshold` run, and holds the threshold, band, costs, score kind and model
the new version carries, in the prompt style the model scores with: 422
`policy_run_mismatch` otherwise, with nothing written. The version's audit event names
the run. The engine does not change: the costs act through the choice of threshold.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from django.test import Client

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.catalog.services import create_campaign
from intentguard.experiments.models import ExperimentRun
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization
from support.calibration import calibrate
from support.thresholds import threshold_run

pytestmark = pytest.mark.django_db

JSON = "application/json"
NUMBERS = {"x": [0.0, 1.0], "y": [0.1, 0.9]}


@pytest.fixture
def campaign(product: Product) -> Campaign:
    return Campaign.objects.get(product=product, is_default=True)


@pytest.fixture
def baseline() -> ModelVersion:
    sync_registry()
    return ModelVersion.objects.owned_by(None).get(name="baseline")


def _url(campaign: Campaign) -> str:
    return f"/api/v1/campaigns/{campaign.pk}/policies"


def _choice(
    run: ExperimentRun, policy: str, ratio: float, objective: str | None, review: float = 0.0
) -> dict[str, Any]:
    block = run.threshold
    assert block is not None
    return next(
        c
        for c in block["choices"]
        if (c["policy"], c["cost_ratio"], c["objective"], c["costs"]["review"])
        == (policy, ratio, objective, review)
    )


def _body(
    run: ExperimentRun, choice: dict[str, Any], model: ModelVersion, **changes: object
) -> dict[str, object]:
    block = run.threshold
    assert block is not None
    body: dict[str, object] = {
        "threshold": choice["threshold"],
        "review_low": choice["review_low"],
        "review_high": choice["review_high"],
        "cost_false_stop": choice["costs"]["false_stop"],
        "cost_false_continue": choice["costs"]["false_continue"],
        "cost_review": choice["costs"]["review"],
        "model_version_id": str(model.pk),
        "score_kind": block["score_kind"],
        "source_run_id": str(run.pk),
    }
    return {**body, **changes}


def _data(response: Any, status: int) -> Any:
    assert response.status_code == status, response.content
    return response.json()["data"]


def test_a_policy_version_from_a_threshold_run(
    owner_client: Client, campaign: Campaign, baseline: ModelVersion
) -> None:
    run = threshold_run(baseline)
    two_way = _choice(run, "two_way", 5.0, "expected_loss")
    band = _choice(run, "three_way", 5.0, "expected_loss", 0.1)
    assert band["review_low"] < band["review_high"]  # a real band to carry

    first = _data(owner_client.post(_url(campaign), _body(run, two_way, baseline), JSON), 201)
    second = _data(owner_client.post(_url(campaign), _body(run, band, baseline), JSON), 201)

    assert (first["source_run_id"], first["cost_review"]) == (str(run.pk), 0.0)
    assert (first["threshold"], first["review_low"], first["review_high"]) == (
        two_way["threshold"],
        two_way["threshold"],
        two_way["threshold"],
    )
    assert (second["cost_review"], second["review_low"], second["review_high"]) == (
        0.1,
        band["review_low"],
        band["review_high"],
    )
    events = AuditEvent.objects.filter(action="policy.version_created").order_by("created_at", "id")
    named = [event.context["source_run_id"] for event in events]
    assert named == [str(run.pk), str(run.pk)]
    assert events[0].changes["source_run_id"] == {"before": None, "after": str(run.pk)}
    assert events[1].changes["cost_review"] == {"before": 0.0, "after": 0.1}
    listed = _data(owner_client.get(_url(campaign)), 200)
    assert [p["source_run_id"] for p in listed] == [str(run.pk), str(run.pk), None]
    # A version stated by hand names no run, and its event says so.
    by_hand = _data(owner_client.post(_url(campaign), {"cost_review": 0.2}, JSON), 201)
    assert (by_hand["source_run_id"], by_hand["cost_review"]) == (None, 0.2)
    assert (
        AuditEvent.objects.filter(action="policy.version_created")
        .latest("created_at")
        .context["source_run_id"]
        is None
    )


def _refused(owner_client: Client, campaign: Campaign, body: dict[str, object], field: str) -> None:
    versions = Policy.objects.filter(campaign=campaign).count()
    events = AuditEvent.objects.count()
    response = owner_client.post(_url(campaign), body, JSON)
    assert response.status_code == 422, response.content
    error = response.json()["error"]
    assert error["code"] == "policy_run_mismatch"
    assert [f["field"] for f in error["fields"]] == [field]
    assert Policy.objects.filter(campaign=campaign).count() == versions
    assert AuditEvent.objects.count() == events


def test_a_version_whose_numbers_are_not_its_runs_is_refused(
    owner_client: Client, campaign: Campaign, baseline: ModelVersion
) -> None:
    run = threshold_run(baseline)
    choice = _choice(run, "two_way", 5.0, "expected_loss")
    t = choice["threshold"]
    zeroshot = ModelVersion.objects.owned_by(None).get(name="zeroshot")

    # No choice sits at five decimals: the candidates are midpoints of three-digit scores.
    nudged = 0.98765
    assert t != nudged
    for changes, field in (
        ({"threshold": nudged, "review_low": nudged, "review_high": nudged}, "source_run_id"),
        ({"cost_false_stop": 10.0, "cost_false_continue": 2.0}, "source_run_id"),  # same ratio
        ({"cost_review": 0.1}, "source_run_id"),
        ({"model_version_id": str(zeroshot.pk)}, "model_version_id"),
        ({"model_version_id": None}, "model_version_id"),  # the default model is no model
    ):
        _refused(owner_client, campaign, _body(run, choice, baseline, **changes), field)
    # The analytic row is a comparison, never a policy's source: calibrated scores give
    # one; a calibrated policy on those numbers is refused, and the raw kind too.
    calibrate(baseline, NUMBERS)
    calibrated = threshold_run(baseline, calibration={"method": "isotonic", "params": NUMBERS})
    analytic = _choice(calibrated, "analytic", 5.0, None)
    _refused(owner_client, campaign, _body(calibrated, analytic, baseline), "source_run_id")
    chosen = _choice(calibrated, "two_way", 5.0, "expected_loss")
    _refused(
        owner_client,
        campaign,
        _body(calibrated, chosen, baseline, score_kind="raw"),
        "source_run_id",
    )
    taken = _data(owner_client.post(_url(campaign), _body(calibrated, chosen, baseline), JSON), 201)
    assert (taken["score_kind"], taken["source_run_id"]) == ("calibrated", str(calibrated.pk))


def test_a_run_it_may_not_read_or_no_threshold_run_gets_one_answer(
    owner_client: Client, campaign: Campaign, baseline: ModelVersion, org: Organization
) -> None:
    other = create_organization(
        name="Beta",
        slug="beta",
        owner=User.objects.create_user(email="b@example.com", password=None),
    )
    theirs = threshold_run(baseline, owner=other)
    mine = threshold_run(baseline, owner=org)
    choice = _choice(theirs, "two_way", 1.0, "accuracy")
    source = ExperimentRun.objects.get(pk=mine.threshold["source_run_id"])  # type: ignore[index]

    answers = []
    for run_id in (theirs.pk, source.pk, uuid.uuid7()):
        body = _body(theirs, choice, baseline, source_run_id=str(run_id))
        _refused(owner_client, campaign, body, "source_run_id")
        answers.append(owner_client.post(_url(campaign), body, JSON).json()["error"])
    assert answers[0] == answers[1] == answers[2]  # nothing says which runs exist
    assert all(str(theirs.pk) not in str(answer) for answer in answers)
    # The organization's own threshold run, and the project's, may be named.
    own = _choice(mine, "two_way", 1.0, "accuracy")
    _data(owner_client.post(_url(campaign), _body(mine, own, baseline), JSON), 201)
    project = threshold_run(baseline)
    _data(
        owner_client.post(
            _url(campaign),
            _body(project, _choice(project, "two_way", 1.0, "accuracy"), baseline),
            JSON,
        ),
        201,
    )


def test_a_run_chosen_for_another_prompt_style_is_refused(
    owner_client: Client, campaign: Campaign
) -> None:
    sync_registry()
    zeroshot = ModelVersion.objects.owned_by(None).get(name="zeroshot")
    assert zeroshot.default_prompt_style == "direct"
    literal = threshold_run(zeroshot, prompt_style="literal")
    direct = threshold_run(zeroshot, prompt_style="direct")

    _refused(
        owner_client,
        campaign,
        _body(literal, _choice(literal, "two_way", 5.0, "expected_loss"), zeroshot),
        "source_run_id",
    )
    taken = owner_client.post(
        _url(campaign),
        _body(direct, _choice(direct, "two_way", 5.0, "expected_loss"), zeroshot),
        JSON,
    )
    assert _data(taken, 201)["source_run_id"] == str(direct.pk)


def test_a_windowed_campaigns_version_from_a_run_matches_on_the_runs_numbers_alone(
    owner: Membership, owner_client: Client, product: Product, baseline: ModelVersion
) -> None:
    """ADR-0035: the fusion fields are part of the version, not of the run's match; the
    run's choice must still hold the threshold, band, costs, score kind and model."""
    windowed = create_campaign(actor=owner, product=product, name="Q4", window_policy="monthly")
    run = threshold_run(baseline)
    choice = _choice(run, "two_way", 5.0, "expected_loss")
    fusion: dict[str, object] = {
        "fusion": "weighted",
        "channel_weights": {"call": 2, "email": 1},
        "expected_channels": ["call", "email"],
        "within_channel": "mean",
        "review_on_conflict": False,
    }

    taken = _data(
        owner_client.post(_url(windowed), _body(run, choice, baseline, **fusion), JSON), 201
    )

    assert (taken["source_run_id"], taken["fusion"], taken["within_channel"]) == (
        str(run.pk),
        "weighted",
        "mean",
    )
    _refused(
        owner_client,
        windowed,
        _body(run, choice, baseline, cost_review=0.1, **fusion),
        "source_run_id",
    )


def test_readiness_is_not_part_of_a_runs_match_either(
    owner: Membership, owner_client: Client, product: Product, baseline: ModelVersion
) -> None:
    """Slice 4.8: when a window is ready is the version's, not the run's choice."""
    windowed = create_campaign(actor=owner, product=product, name="Q4", window_policy="monthly")
    run = threshold_run(baseline)
    choice = _choice(run, "two_way", 5.0, "expected_loss")

    taken = _data(
        owner_client.post(
            _url(windowed),
            _body(run, choice, baseline, min_channels=2, cutoff_hours=24),
            JSON,
        ),
        201,
    )

    assert (taken["source_run_id"], taken["min_channels"], taken["cutoff_hours"]) == (
        str(run.pk),
        2,
        24,
    )
