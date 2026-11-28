"""The shadow-scoring endpoints (ADR-0032): `research.manage`, session only, throttled.

A campaign's shadow rules are listed, started (201) and stopped (the row kept, a second
stop writes nothing); a fourth rule is 409 `shadow_limit`, the same model and style
twice 409 `shadow_rule_exists`, a disabled model, another organization's or none 422 with
one answer; a communication's shadow assessments come with their evidence; the
comparison and its disagreements answer counts and ids, never text, over a period
given as `from` and `to`. Analysts, reviewers, API keys and anonymous callers are
refused; another organization's campaign, communication and model are not found."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.core.cache import caches
from django.test import Client, override_settings
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product, ShadowRule
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest
from intentguard.decisions.services import process_communication
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import set_status, sync_registry
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import create_api_key, create_organization
from intentguard.scoring import artifacts, registry
from support.models import candidate
from support.shadow import run_shadow_jobs

pytestmark = pytest.mark.django_db

JSON = "application/json"
CALLS = (
    "Agent: About the card. Customer: Yes, I'm interested, send me the details today.",
    "Agent: About the card. Customer: No thanks, I'm not interested in the card at all.",
    "Agent: About the card. Customer: Maybe later, I'm not sure about it, call some time.",
)


@pytest.fixture(autouse=True)
def _setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "model-cache")
    registry.forget_bundle_scorers()
    sync_registry()
    caches["throttle"].clear()


def _client_for(org: Organization, role: str) -> Client:
    user = User.objects.create_user(email=f"{role}@example.com", password="x" * 12)
    Membership.objects.create(org=org, user=user, role=role)
    client = Client()
    client.force_login(user)
    return client


def _campaign(product: Product) -> Campaign:
    return Campaign.objects.get(product=product, is_default=True)


def _rules_url(campaign: Campaign) -> str:
    return f"/api/v1/campaigns/{campaign.pk}/shadow-rules"


def _start(client: Client, campaign: Campaign, model: ModelVersion, **body: object) -> Any:
    return client.post(_rules_url(campaign), {"model_version_id": str(model.pk), **body}, JSON)


def _error(response: Any) -> tuple[int, str, list[str]]:
    error = response.json()["error"]
    return response.status_code, error["code"], [f["field"] for f in error["fields"]]


@pytest.fixture
def model(owner: Membership, tmp_path: Path) -> ModelVersion:
    return candidate(owner, tmp_path)


@pytest.fixture
def shadowed(
    owner: Membership, owner_client: Client, product: Product, model: ModelVersion
) -> dict[str, str]:
    """The candidate shadows the campaign, three calls are scored and shadowed."""
    campaign = _campaign(product)
    assert _start(owner_client, campaign, model).status_code == 201
    calls = []
    for n, text in enumerate(CALLS):
        request = IngestRequest(text=text, product_code="gold-card", phone=f"+91 98765 5100{n}")
        call = ingest(actor=owner, request=request).communication
        assert process_communication(call.pk).status == "scored"
        calls.append(call)
    assert set(run_shadow_jobs()) == {"scored"}
    return {
        "campaign": str(campaign.pk),
        "model": str(model.pk),
        "communication": str(calls[0].pk),
    }


def _reads(ids: dict[str, str]) -> list[str]:
    scope = f"campaign_id={ids['campaign']}"
    return [
        f"/api/v1/campaigns/{ids['campaign']}/shadow-rules",
        f"/api/v1/communications/{ids['communication']}/shadow-assessments",
        f"/api/v1/models/{ids['model']}/comparison?{scope}",
        f"/api/v1/models/{ids['model']}/comparison/disagreements?{scope}",
    ]


# ---- rules -------------------------------------------------------------------------------


def test_a_rule_is_started_listed_and_stopped_and_its_row_kept(
    owner_client: Client, product: Product, model: ModelVersion
) -> None:
    campaign = _campaign(product)

    started = _start(owner_client, campaign, model, sample_percent=25)

    assert started.status_code == 201, started.content
    rule = started.json()["data"]
    assert (rule["model_version"]["id"], rule["model_status"], rule["prompt_style"]) == (
        str(model.pk),
        "candidate",
        "",
    )
    assert (rule["sample_percent"], rule["enabled"], rule["stopped_at"]) == (25, True, None)
    assert rule["created_by"]["email"] == "owner@example.com"
    url = f"{_rules_url(campaign)}/{rule['id']}"
    stopped = owner_client.delete(url)
    assert stopped.status_code == 200, stopped.content
    assert stopped.json()["data"]["enabled"] is False and stopped.json()["data"]["stopped_at"]
    assert owner_client.delete(url).status_code == 200  # stopping a stopped rule: nothing
    assert AuditEvent.objects.filter(action="shadow.stopped").count() == 1
    [listed] = owner_client.get(_rules_url(campaign)).json()["data"]
    assert listed["id"] == rule["id"] and listed["enabled"] is False
    again = _start(owner_client, campaign, model)  # a stopped rule frees its model
    assert again.status_code == 201
    listing = owner_client.get(_rules_url(campaign)).json()["data"]
    assert [r["enabled"] for r in listing] == [True, False]  # enabled first


def test_the_started_event_says_what_was_shadowed_and_nothing_else(
    owner_client: Client, product: Product, model: ModelVersion
) -> None:
    _start(owner_client, _campaign(product), model, sample_percent=40)

    [event] = AuditEvent.objects.filter(action="shadow.started")
    assert event.subject_type == "shadow_rule" and event.actor_kind == "member"
    assert event.subject_label == f"{model.name} {model.version}"
    assert event.context == {
        "campaign_id": str(_campaign(product).pk),
        "model_version_id": str(model.pk),
        "prompt_style": "",
        "sample_percent": 40,
    }


def test_a_campaign_shadows_three_models_at_most_and_each_once_per_style(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path
) -> None:
    campaign = _campaign(product)
    models = [candidate(owner, tmp_path, name=f"shadow-{n}") for n in range(4)]
    for model in models[:3]:
        assert _start(owner_client, campaign, model).status_code == 201

    assert _error(_start(owner_client, campaign, models[3])) == (409, "shadow_limit", [])
    assert _error(_start(owner_client, campaign, models[0])) == (409, "shadow_rule_exists", [])
    assert ShadowRule.objects.filter(campaign=campaign, enabled=True).count() == 3


def test_a_model_that_may_not_be_shadowed_is_refused_with_one_answer(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path
) -> None:
    campaign = _campaign(product)
    disabled = candidate(owner, tmp_path, name="disabled")
    set_status(model=disabled, enable=False, reason="Disabled before it is shadowed")
    outsider = User.objects.create_user(email="outsider@example.com", password="x" * 12)
    elsewhere = create_organization(name="Elsewhere", slug="elsewhere", owner=outsider)
    theirs = candidate(Membership.objects.get(org=elsewhere), tmp_path, name="theirs")
    missing = ModelVersion(pk="01a20000-0000-7000-8000-000000000000")

    answers = {
        json.dumps(_start(owner_client, campaign, refused).json()["error"], sort_keys=True)
        for refused in (disabled, theirs, missing)
    }

    [answer] = answers  # the same words whatever the reason: nothing of what exists
    assert json.loads(answer)["fields"] == [
        {"field": "model_version_id", "message": "is not a candidate or active model"}
    ]
    assert not ShadowRule.objects.exists()


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"sample_percent": 0}, "sample_percent"),
        ({"sample_percent": 101}, "sample_percent"),
        ({"prompt_style": "direct"}, "prompt_style"),  # the tfidf family takes none
    ],
)
def test_a_rule_out_of_bounds_is_refused(
    owner_client: Client, product: Product, model: ModelVersion, body: dict[str, object], field: str
) -> None:
    refused = _start(owner_client, _campaign(product), model, **body)

    assert refused.status_code == 422, refused.content
    assert field in json.dumps(refused.json()["error"])
    assert not ShadowRule.objects.exists()


def test_a_rule_of_the_deciding_model_is_taken_and_takes_its_own_style(
    owner_client: Client, product: Product
) -> None:
    """A built-in takes its own default style when the rule names none, as a request
    does; the baseline takes none. Its rule shadows only calls another model or style
    decided (a request's other model, or after a cutover): never one it decided itself."""
    baseline = ModelVersion.objects.get(is_default=True)

    started = _start(owner_client, _campaign(product), baseline)

    assert started.status_code == 201 and started.json()["data"]["prompt_style"] == ""


# ---- reads ---------------------------------------------------------------------------------


def test_shadow_assessments_come_with_their_evidence_and_never_decide(
    owner_client: Client, shadowed: dict[str, str]
) -> None:
    url = f"/api/v1/communications/{shadowed['communication']}/shadow-assessments"

    [row] = owner_client.get(url).json()["data"]

    primary = owner_client.get(f"/api/v1/communications/{shadowed['communication']}").json()
    assessment = primary["data"]["assessment"]
    assert row["primary_id"] == assessment["id"] and row["policy_id"] == assessment["policy_id"]
    assert row["model_version"]["id"] == shadowed["model"]
    assert row["score_used"] == row["score"] and row["score_kind"] == "raw"
    assert row["evidence"]["redacted"] is False and row["evidence"]["excerpt"]
    # The communication's decision is the active model's, whatever the shadow said.
    assert primary["data"]["decision"]["inputs"][0]["assessment_id"] == assessment["id"]


def test_the_comparison_answers_counts_over_the_period_given(
    owner_client: Client, shadowed: dict[str, str]
) -> None:
    now = timezone.now()
    since = (now - timedelta(hours=1)).isoformat()
    until = (now + timedelta(minutes=5)).replace(tzinfo=None).isoformat()  # naive: UTC
    url = (
        f"/api/v1/models/{shadowed['model']}/comparison"
        f"?campaign_id={shadowed['campaign']}&from={since}&to={until}"
    )

    response = owner_client.get(url.replace("+00:00", "Z"))

    assert response.status_code == 200, response.content
    data = response.json()["data"]
    assert (data["model"]["id"], data["campaign"]["id"], data["prompt_style"]) == (
        shadowed["model"],
        shadowed["campaign"],
        "",
    )
    assert (data["scored"], data["self_scored"], data["active_model"]) == (3, 0, None)
    [decided_by] = data["active_models"]
    assert decided_by["model"]["name"] == "baseline" and decided_by["prompt_style"] == ""
    assert (decided_by["scored"], decided_by["shadowed"]) == (3, 3)
    assert data["coverage"]["count"] == 3 and data["guard_decided"] == 0
    assert data["coverage"]["estimate"] == 1.0 and data["coverage"]["low"] < 1.0
    assert data["agreement"]["n"] == 3 and len(data["confusion"]) == 9
    assert (data["changes"][0]["before"], data["changes"][0]["after"]) == ("continue", "stop")
    assert data["replayed"] == 3
    assert [people["source"] for people in data["against_people"]] == [
        "annotation",
        "review",
        "override",
    ]
    assert set(data["against_people"][0]) == {
        "source",
        "n",
        "active",
        "candidate",
        "b",
        "c",
        "p_value",
    }
    assert data["by_scenario"] == [] and data["by_style"] == []
    # Nothing in the payload is a call's text.
    for text in CALLS:
        assert text not in response.content.decode()


def test_the_period_defaults_to_the_last_thirty_days_and_must_run_forward(
    owner_client: Client, shadowed: dict[str, str]
) -> None:
    base = f"/api/v1/models/{shadowed['model']}/comparison?campaign_id={shadowed['campaign']}"
    data = owner_client.get(base).json()["data"]
    assert data["scored"] == 3
    end, start = data["end"], data["start"]
    assert start < end

    backwards = owner_client.get(f"{base}&from={end}&to={start}".replace("+", "%2B"))
    assert _error(backwards) == (422, "invalid_input", ["from"])
    assert owner_client.get(f"/api/v1/models/{shadowed['model']}/comparison").status_code == 422
    style = owner_client.get(f"{base}&prompt_style=direct")
    assert _error(style) == (422, "invalid_input", ["prompt_style"])


def test_odd_periods_answer_422_or_200_never_500(
    owner_client: Client, shadowed: dict[str, str]
) -> None:
    """A `to` in year 1 without a `from` cannot have 30 days before it: 422 on `to`. A
    period from year 1, a date without a time and the far future are answered."""
    for path in ("comparison", "comparison/disagreements"):
        base = f"/api/v1/models/{shadowed['model']}/{path}?campaign_id={shadowed['campaign']}"
        early = owner_client.get(f"{base}&to=0001-01-10T00:00:00Z")
        assert _error(early) == (422, "invalid_input", ["to"]), path
        for query in (
            "&from=0001-01-01T00:00:00Z",
            "&from=2026-11-01&to=2026-11-30",
            "&to=9999-12-31T23:59:59Z",
        ):
            assert owner_client.get(base + query).status_code == 200, (path, query)


def test_the_comparison_may_read_one_active_model(
    owner: Membership, owner_client: Client, shadowed: dict[str, str], tmp_path: Path
) -> None:
    """`active_model_id` compares against the calls one model decided: the default model
    decided all three; a model that decided none has nothing; one the organization may
    not read is not found."""
    baseline = ModelVersion.objects.get(is_default=True)
    base = f"/api/v1/models/{shadowed['model']}/comparison?campaign_id={shadowed['campaign']}"
    data = owner_client.get(f"{base}&active_model_id={baseline.pk}").json()["data"]
    assert data["active_model"]["id"] == str(baseline.pk) and data["coverage"]["count"] == 3
    idle = candidate(owner, tmp_path, name="idle")
    nothing = owner_client.get(f"{base}&active_model_id={idle.pk}").json()["data"]
    assert (nothing["scored"], nothing["coverage"]["n"], nothing["active_models"]) == (0, 0, [])
    outsider = User.objects.create_user(email="outsider@example.com", password="x" * 12)
    elsewhere = create_organization(name="Elsewhere", slug="elsewhere", owner=outsider)
    theirs = candidate(Membership.objects.get(org=elsewhere), tmp_path, name="theirs")
    assert owner_client.get(f"{base}&active_model_id={theirs.pk}").status_code == 404


def test_disagreements_are_a_keyset_page_of_ids_labels_and_scores(
    owner_client: Client, shadowed: dict[str, str]
) -> None:
    base = (
        f"/api/v1/models/{shadowed['model']}/comparison/disagreements"
        f"?campaign_id={shadowed['campaign']}&limit=1"
    )
    comparison = owner_client.get(
        f"/api/v1/models/{shadowed['model']}/comparison?campaign_id={shadowed['campaign']}"
    ).json()["data"]
    disagreeing = comparison["agreement"]["n"] - comparison["agreement"]["count"]

    seen: list[dict[str, Any]] = []
    cursor = None
    while True:
        url = base if cursor is None else f"{base}&cursor={cursor}"
        page = owner_client.get(url).json()["data"]
        seen.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert len(seen) == disagreeing == len({row["id"] for row in seen})
    for row in seen:
        assert set(row) == {
            "id",
            "communication_id",
            "created_at",
            "active_label",
            "active_score",
            "active_score_used",
            "candidate_label",
            "candidate_score",
            "candidate_score_used",
            "candidate_guard",
            "active_model_version_id",
        }
        assert row["active_label"] != row["candidate_label"]
    bad = owner_client.get(f"{base}&active_label=MAYBE")
    assert bad.status_code == 422


# ---- who may ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "status"),
    [(Role.ADMIN, 200), (Role.RESEARCHER, 200), (Role.ANALYST, 403), (Role.REVIEWER, 403)],
)
def test_research_manage_reads_and_writes_shadows(
    owner: Membership, shadowed: dict[str, str], tmp_path: Path, role: str, status: int
) -> None:
    client = _client_for(owner.org, role)
    campaign = Campaign.objects.get(pk=shadowed["campaign"])
    for url in _reads(shadowed):
        assert client.get(url).status_code == status, url
    other = candidate(owner, tmp_path, name=f"by-{role}")
    started = _start(client, campaign, other)
    assert started.status_code == (201 if status == 200 else 403), started.content
    rule = ShadowRule.objects.filter(model_version=other).first()
    if rule is None:
        rule = ShadowRule.objects.get(model_version_id=uuid.UUID(shadowed["model"]))
    stop = client.delete(f"{_rules_url(campaign)}/{rule.pk}")
    assert stop.status_code == status
    assert ShadowRule.objects.get(pk=rule.pk).enabled is (status != 200)


def test_api_keys_and_anonymous_callers_are_refused(
    owner: Membership, owner_client: Client, product: Product, shadowed: dict[str, str]
) -> None:
    secret = create_api_key(actor=owner, name="crm", scopes=["catalog.manage"]).secret
    key_client = Client(HTTP_AUTHORIZATION=f"Bearer {secret}")
    campaign = _campaign(product)
    rule = ShadowRule.objects.get(campaign=campaign)
    body = {"model_version_id": shadowed["model"]}

    for client in (key_client, Client()):
        for url in _reads(shadowed):
            assert client.get(url).status_code == 401, url
        assert client.post(_rules_url(campaign), body, JSON).status_code == 401
        assert client.delete(f"{_rules_url(campaign)}/{rule.pk}").status_code == 401
    assert ShadowRule.objects.get(pk=rule.pk).enabled


@override_settings(THROTTLE_RATES={"read": "2/min", "write": "2/min", "export": "2/min"})
def test_shadow_reads_and_writes_are_throttled(
    owner_client: Client, shadowed: dict[str, str], product: Product
) -> None:
    caches["throttle"].clear()
    for url in _reads(shadowed):
        caches["throttle"].clear()
        assert owner_client.get(url).status_code == 200, url
        assert owner_client.get(url).status_code == 200, url
        refused = owner_client.get(url)
        assert refused.status_code == 429 and refused.json()["error"]["code"] == "rate_limited"
    caches["throttle"].clear()
    rule = ShadowRule.objects.get(campaign=_campaign(product))
    url = f"{_rules_url(_campaign(product))}/{rule.pk}"
    for _ in range(2):
        assert owner_client.delete(url).status_code == 200
    assert owner_client.delete(url).status_code == 429


def test_communications_without_shadows_list_none(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    call = ingest(
        actor=owner,
        request=IngestRequest(text=CALLS[0], product_code="gold-card", phone="+91 98765 51999"),
    ).communication
    process_communication(call.pk)

    response = owner_client.get(f"/api/v1/communications/{call.pk}/shadow-assessments")

    assert response.status_code == 200 and response.json()["data"] == []
    assert Communication.objects.get(pk=call.pk).status == "scored"
