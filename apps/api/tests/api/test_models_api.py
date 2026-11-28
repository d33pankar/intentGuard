"""The model endpoints (ADR-0030): every operation for every role, API keys and
anonymous callers refused, the payloads, the refusals' codes, and what one organization
may see or touch of another's models and of the built-ins. The isolation cases of the
research registry's kind are in `test_org_isolation.py`, the audit cases in
`test_audit_coverage.py`, the reason canary in `test_audit_leak.py`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from django.core.cache import caches
from django.test import Client

from intentguard.accounts.models import User
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version_for
from intentguard.core.objects import get_object, put_object
from intentguard.experiments.models import ExperimentRun
from intentguard.modelregistry.models import MAX_EVIDENCE, ModelVersion
from intentguard.modelregistry.services import artifact_key, set_status, sync_registry
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import create_api_key, create_organization
from support.calibration import calibrate
from support.models import REASON, candidate, evaluation_run, promoted

pytestmark = pytest.mark.django_db

JSON = "application/json"
ROLES = (Role.OWNER, Role.ADMIN, Role.ANALYST, Role.REVIEWER, Role.RESEARCHER)
PROMOTERS = {Role.OWNER, Role.ADMIN}
DEMOTION = "Moved back while we measure a newer version."


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _data(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.content
    return response.json()["data"]


def _code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


@pytest.fixture(autouse=True)
def _no_throttle_carry_over() -> None:
    caches["throttle"].clear()


@pytest.fixture
def model(owner: Membership, tmp_path: Path) -> ModelVersion:
    sync_registry()
    return candidate(owner, tmp_path)


@pytest.fixture
def run(owner: Membership, model: ModelVersion) -> ExperimentRun:
    return evaluation_run(model, owner=owner.org)


@pytest.fixture
def outsider() -> Membership:
    user = User.objects.create_user(email="outsider@example.com", password=None)
    org = create_organization(name="Elsewhere", slug="elsewhere", owner=user)
    return Membership.objects.select_related("org", "user").get(org=org, user=user)


def _members(org: Organization, owner: Membership) -> dict[Role, Client]:
    clients = {Role.OWNER: _client(owner.user)}
    for role in ROLES[1:]:
        user = User.objects.create_user(email=f"{role}-models@example.com", password=None)
        Membership.objects.create(org=org, user=user, role=role)
        clients[role] = _client(user)
    return clients


def test_the_list_holds_the_built_ins_and_the_organizations_own(
    owner_client: Client, model: ModelVersion
) -> None:
    rows = _data(owner_client.get("/api/v1/models"))

    assert [(r["name"], r["owned"]) for r in rows] == [
        ("baseline", False),
        ("zeroshot", False),
        ("acme-tfidf", True),
    ]
    baseline, _, mine = rows
    assert baseline["is_default"] and baseline["family"] == "baseline"
    assert baseline["artifact_sha256"] == "" and baseline["calibrated"] is False
    assert {
        k: mine[k] for k in ("family", "kind", "status", "artifact_sha256", "prompt_styles")
    } == {
        "family": "tfidf",
        "kind": "linear",
        "status": "candidate",
        "artifact_sha256": model.artifact_sha256,
        "prompt_styles": [],
    }


def test_a_model_shows_its_configuration_and_metrics(
    owner: Membership, owner_client: Client, model: ModelVersion
) -> None:
    ModelVersion.objects.filter(pk=model.pk).update(metrics={"accuracy": 0.5, "n": 17})
    detail = _data(owner_client.get(f"/api/v1/models/{model.pk}"))

    assert detail["config"]["trainer"] == "experiments/demo-candidate/train.py"
    assert detail["metrics"] == {"accuracy": 0.5, "n": 17}
    assert detail["artifact_size"] == model.artifact_size and detail["base_model"] == ""
    assert detail["created_by"]["email"] == owner.user.email
    assert detail["owned"] is True and detail["status"] == "candidate"
    assert "artifact_uri" not in detail  # the store's key stays the server's


def test_promote_and_demote_through_the_api(
    owner_client: Client, model: ModelVersion, run: ExperimentRun, product: Product
) -> None:
    body = {"reason": REASON, "evidence_run_ids": [str(run.pk)]}
    promoted_ = _data(owner_client.post(f"/api/v1/models/{model.pk}/promote", body, JSON))
    assert promoted_["status"] == "active" and promoted_["owned"] is True

    page = _data(owner_client.get(f"/api/v1/models/{model.pk}/promotions"))
    [row] = page["items"]
    assert (row["action"], row["from_status"], row["to_status"], row["reason"]) == (
        "promote",
        "candidate",
        "active",
        REASON,
    )
    assert row["evidence_run_ids"] == [str(run.pk)] and row["actor"]["email"] == "owner@example.com"
    assert page["next_cursor"] is None

    campaign = Campaign.objects.get(product=product, is_default=True)
    owner = Membership.objects.get(user__email="owner@example.com")
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    in_use = owner_client.post(f"/api/v1/models/{model.pk}/demote", {"reason": DEMOTION}, JSON)
    assert _code(in_use) == (409, "model_in_use")
    add_policy_version_for(actor=owner, campaign=campaign)
    demoted = _data(
        owner_client.post(f"/api/v1/models/{model.pk}/demote", {"reason": DEMOTION}, JSON)
    )
    assert demoted["status"] == "candidate"
    items = _data(owner_client.get(f"/api/v1/models/{model.pk}/promotions?limit=1"))
    assert [i["action"] for i in items["items"]] == ["demote"] and items["next_cursor"]


def test_the_refusals_have_their_codes(
    owner_client: Client, model: ModelVersion, run: ExperimentRun
) -> None:
    url = f"/api/v1/models/{model.pk}"
    assert _code(owner_client.post(f"{url}/promote", {"reason": REASON}, JSON)) == (
        409,
        "model_not_evaluated",
    )
    assert _code(owner_client.post(f"{url}/demote", {"reason": DEMOTION}, JSON)) == (
        409,
        "model_not_active",
    )
    body = {"reason": REASON, "evidence_run_ids": [str(run.pk)]}
    _data(owner_client.post(f"{url}/promote", body, JSON))
    assert _code(owner_client.post(f"{url}/promote", body, JSON)) == (409, "model_not_candidate")
    short = owner_client.post(f"{url}/demote", {"reason": "short"}, JSON)
    assert _code(short) == (422, "validation_error")
    too_many = {"reason": REASON, "evidence_run_ids": [str(run.pk)] * (MAX_EVIDENCE + 1)}
    assert _code(owner_client.post(f"{url}/promote", too_many, JSON)) == (422, "validation_error")
    nul = owner_client.post(f"{url}/demote", {"reason": "Rolled back \u0000 for now"}, JSON)
    assert _code(nul) == (422, "invalid_input")
    surrogate = owner_client.post(
        f"{url}/demote", '{"reason": "Rolled back \\ud800 for now"}', JSON
    )
    assert surrogate.status_code == 422, surrogate.content  # never a 500
    assert ModelVersion.objects.get(pk=model.pk).status == "active"


def test_another_active_version_and_a_changed_bundle_have_their_codes(
    owner: Membership, owner_client: Client, model: ModelVersion, run: ExperimentRun, tmp_path: Path
) -> None:
    promoted(owner, model)
    v2 = candidate(owner, tmp_path, version="v2")
    body = {"reason": REASON, "evidence_run_ids": [str(evaluation_run(v2, owner=owner.org).pk)]}
    url = f"/api/v1/models/{v2.pk}/promote"
    assert _code(owner_client.post(url, body, JSON)) == (409, "model_name_active")

    _data(owner_client.post(f"/api/v1/models/{model.pk}/demote", {"reason": DEMOTION}, JSON))
    put_object(artifact_key(v2), get_object(artifact_key(v2)) + b"\0")
    assert _code(owner_client.post(url, body, JSON)) == (409, "artifact_mismatch")
    assert ModelVersion.objects.get(pk=v2.pk).status == "candidate"


def test_a_built_ins_reasons_are_withheld_from_every_organization(
    owner_client: Client, outsider: Membership
) -> None:
    """An operator's reason is staff's free text: the rows of a project's version show
    to every organization, their reasons to none."""
    sync_registry()
    zeroshot = ModelVersion.objects.get(name="zeroshot", org__isnull=True)
    set_status(model=zeroshot, enable=False, reason="Disabled after a customer's complaint")
    for client in (owner_client, _client(outsider.user)):
        [row] = _data(client.get(f"/api/v1/models/{zeroshot.pk}/promotions"))["items"]
        assert (row["action"], row["reason"]) == ("disable", "")


def test_every_operation_for_every_role(
    owner: Membership, model: ModelVersion, run: ExperimentRun
) -> None:
    clients = _members(owner.org, owner)
    url = f"/api/v1/models/{model.pk}"
    for role, client in clients.items():
        assert client.get("/api/v1/models").status_code == 200, role
        assert client.get(url).status_code == 200, role
        assert client.get(f"{url}/promotions").status_code == 200, role
        if role in PROMOTERS:
            continue
        body = {"reason": REASON, "evidence_run_ids": [str(run.pk)]}
        assert _code(client.post(f"{url}/promote", body, JSON)) == (403, "forbidden"), role
        assert _code(client.post(f"{url}/demote", {"reason": DEMOTION}, JSON)) == (
            403,
            "forbidden",
        ), role
    body = {"reason": REASON, "evidence_run_ids": [str(run.pk)]}
    assert _data(clients[Role.ADMIN].post(f"{url}/promote", body, JSON))["status"] == "active"


def test_api_keys_and_anonymous_callers_are_refused(
    owner: Membership, model: ModelVersion, run: ExperimentRun
) -> None:
    issued = create_api_key(
        actor=owner, name="all scopes", scopes=["org.view", "catalog.manage", "data.export"]
    )
    key = Client(enforce_csrf_checks=True, HTTP_AUTHORIZATION=f"Bearer {issued.secret}")
    anonymous = Client()
    url = f"/api/v1/models/{model.pk}"
    body = {"reason": REASON, "evidence_run_ids": [str(run.pk)]}
    for client in (key, anonymous):
        for response in (
            client.get("/api/v1/models"),
            client.get(url),
            client.get(f"{url}/promotions"),
            client.post(f"{url}/promote", body, JSON),
            client.post(f"{url}/demote", {"reason": DEMOTION}, JSON),
        ):
            assert response.status_code in (401, 403), response.content
    assert ModelVersion.objects.get(pk=model.pk).status == "candidate"


def test_another_organizations_model_is_never_seen_nor_touched(
    owner: Membership, outsider: Membership, model: ModelVersion, run: ExperimentRun
) -> None:
    outside = _client(outsider.user)
    url = f"/api/v1/models/{model.pk}"
    assert str(model.pk) not in {r["id"] for r in _data(outside.get("/api/v1/models"))}
    assert _code(outside.get(url)) == (404, "not_found")
    assert _code(outside.get(f"{url}/promotions")) == (404, "not_found")
    body = {"reason": REASON, "evidence_run_ids": [str(run.pk)]}
    assert _code(outside.post(f"{url}/promote", body, JSON)) == (404, "not_found")
    assert _code(outside.post(f"{url}/demote", {"reason": DEMOTION}, JSON)) == (404, "not_found")
    assert ModelVersion.objects.get(pk=model.pk).status == "candidate"


def test_no_organization_promotes_or_demotes_a_built_in(
    owner_client: Client, outsider: Membership, model: ModelVersion, run: ExperimentRun
) -> None:
    baseline = ModelVersion.objects.get(name="baseline")
    for client in (owner_client, _client(outsider.user)):
        url = f"/api/v1/models/{baseline.pk}"
        assert _data(client.get(url))["owned"] is False  # every organization reads it
        assert client.get(f"{url}/promotions").status_code == 200
        body = {"reason": REASON, "evidence_run_ids": [str(run.pk)]}
        assert _code(client.post(f"{url}/promote", body, JSON)) == (404, "not_found")
        assert _code(client.post(f"{url}/demote", {"reason": DEMOTION}, JSON)) == (
            404,
            "not_found",
        )
    assert ModelVersion.objects.get(pk=baseline.pk).status == "active"


def test_a_promotion_is_refused_on_another_organizations_run(
    owner_client: Client, outsider: Membership, model: ModelVersion, tmp_path: Path
) -> None:
    theirs = promoted(outsider, candidate(outsider, tmp_path, name="acme-tfidf"))
    their_run = evaluation_run(theirs, owner=outsider.org)
    body = {"reason": REASON, "evidence_run_ids": [str(their_run.pk)]}
    assert _code(owner_client.post(f"/api/v1/models/{model.pk}/promote", body, JSON)) == (
        409,
        "model_not_evaluated",
    )


def test_the_runs_that_evaluated_a_version_are_listed_for_its_promotion(
    owner_client: Client, model: ModelVersion, run: ExperimentRun, tmp_path: Path
) -> None:
    """The promote dialog lists a version's evidence: `experiment_runs_list` by version."""
    owner = Membership.objects.get(user__email="owner@example.com")
    other = candidate(owner, tmp_path, name="acme-other")
    evaluation_run(other, owner=owner.org)
    page = _data(owner_client.get("/api/v1/experiments/runs", {"model_version_id": str(model.pk)}))
    assert [item["id"] for item in page["items"]] == [str(run.pk)]
    assert page["items"][0]["registered_model"]["id"] == str(model.pk)


def test_a_calibrated_model_shows_its_calibration_card(
    owner_client: Client, model: ModelVersion
) -> None:
    """`models_list` says which versions are calibrated; `models_get` carries each
    calibration with its method, numbers, data and figures (ADR-0031)."""
    fitted = calibrate(model)

    listed = {r["name"]: r["calibrated"] for r in _data(owner_client.get("/api/v1/models"))}
    detail = _data(owner_client.get(f"/api/v1/models/{model.pk}"))
    baseline = next(r for r in _data(owner_client.get("/api/v1/models")) if r["name"] == "baseline")
    plain = _data(owner_client.get(f"/api/v1/models/{baseline['id']}"))

    assert listed == {"baseline": False, "zeroshot": False, "acme-tfidf": True}
    [card] = detail["calibrations"]
    assert (card["method"], card["prompt_style"], card["run_id"]) == (
        "isotonic",
        "",
        str(fitted.run_id),
    )
    assert set(card["params"]) == {"x", "y"} and card["fit"]["split"] == "val"
    assert card["fit"]["left_out"] == {"guard": 0, "uncertain": 0}
    figures = card["metrics"]
    assert figures["n"] == fitted.metrics["n"] and set(figures["brier"]) == {"before", "after"}
    assert figures["ece"]["after"]["method"] == "percentile_bootstrap"
    assert len(figures["reliability"]["before"]) == figures["reliability"]["bins"] == 10
    assert plain["calibrations"] == [] and plain["calibrated"] is False
