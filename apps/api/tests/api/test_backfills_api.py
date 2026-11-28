"""The backfill endpoints (ADR-0036, slice 4.11): an estimate that writes nothing, a start
that counts again, a model's backfills, one backfill's progress, and cancel. Session only
(API keys get 401), throttled, `research.manage` (owners, admins and researchers). Every
refusal is a typed error in the envelope; another organization's model, campaign and
backfill are not found."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.core.cache import caches
from django.test import Client
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.catalog.models import Product
from intentguard.communications.models import Backfill
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership, Role
from intentguard.orgs.services import create_api_key, revoke_consent
from support.backfills import INTERESTED, Past, run_backfill_jobs, scored_past
from support.llm import HOST, Provider, consent, credential, llm_model
from support.models import candidate
from support.shadow import model_cache

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("llm_enabled", "clean_queue")]
JSON = "application/json"
REFUSED = "Agent: Shall I send the details? Customer: No thanks, I am not interested."
TOKEN_SHAPE = "0" * 64  # what a token looks like: 64 hex characters


@pytest.fixture(autouse=True)
def _world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model_cache(monkeypatch, tmp_path)
    caches["throttle"].clear()


def _member(owner: Membership, role: str) -> Client:
    user = User.objects.create_user(email=f"{role}@example.com", password="x" * 12)
    Membership.objects.create(org=owner.org, user=user, role=role)
    client = Client()
    client.force_login(user)
    return client


def _problem(response: Any) -> tuple[int, str]:
    body = response.json()
    return response.status_code, (body.get("error") or {}).get("code", "")


def _body(past: Past, **fields: object) -> dict[str, object]:
    return {
        "campaign_id": str(past.campaign.pk),
        "range_from": past.start.isoformat(),
        "range_to": past.end.isoformat(),
        "limit": 100,
        "mode": "jobs",
        **fields,
    }


def _urls(model: ModelVersion) -> tuple[str, str]:
    return f"/api/v1/models/{model.pk}/backfills", f"/api/v1/models/{model.pk}/backfills/estimate"


def _started(client: Client, model: ModelVersion, past: Past, **fields: object) -> dict[str, Any]:
    base, estimate = _urls(model)
    token = client.post(estimate, _body(past, **fields), JSON).json()["data"]["count_token"]
    response = client.post(base, {**_body(past, **fields), "count_token": token}, JSON)
    assert response.status_code == 201, response.content
    started: dict[str, Any] = response.json()["data"]
    return started


def test_the_estimate_the_start_the_progress_and_the_list(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path
) -> None:
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED, REFUSED, INTERESTED])
    base, estimate = _urls(model)

    seen = owner_client.post(estimate, _body(past), JSON)
    assert seen.status_code == 200, seen.content
    figures = seen.json()["data"]
    assert (figures["count"], figures["requests"], figures["characters"]) == (3, 0, 0)
    assert figures["cap_remaining"] is None and figures["consent_granted"] is None
    assert figures["batch_supported"] is False and figures["characters_sampled"] is False
    assert figures["fits_one_batch"] is True
    assert not Backfill.objects.exists()  # the estimate wrote nothing

    started = _started(owner_client, model, past)
    assert started["status"] == "running" and started["mode"] == "jobs"
    assert (started["total"], started["done"], started["failed"]) == (3, 0, 0)
    assert started["submitted"] is False and started["completed_at"] is None
    assert started["created_by"]["email"] == owner.user.email
    run_backfill_jobs()

    progress = owner_client.get(f"/api/v1/backfills/{started['id']}").json()["data"]
    assert (progress["status"], progress["done"], progress["failed"]) == ("completed", 3, 0)
    assert progress["completed_at"] is not None
    listed = owner_client.get(base).json()["data"]
    assert [item["id"] for item in listed["items"]] == [started["id"]]
    assert listed["next_cursor"] is None


def test_a_count_that_moved_is_a_422_backfill_changed(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path
) -> None:
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED, REFUSED])
    base, estimate = _urls(model)
    token = owner_client.post(estimate, _body(past), JSON).json()["data"]["count_token"]
    scored_past(owner, product, [INTERESTED], phone_base=47500)

    changed = owner_client.post(base, {**_body(past), "count_token": token}, JSON)

    assert _problem(changed) == (422, "backfill_changed")
    assert not Backfill.objects.exists()


@pytest.mark.parametrize(
    "token",
    ["x", "é" * 64, "0" * 63, "0" * 65, "G" * 64, "0" * 63 + "\u0663", ""],
    ids=["short", "non_ascii", "63", "65", "not_hex", "non_ascii_digit", "empty"],
)
def test_a_token_that_is_not_64_hex_characters_is_a_422_on_the_field_never_a_500(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path, token: str
) -> None:
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED])
    base, _ = _urls(model)

    response = owner_client.post(base, {**_body(past), "count_token": token}, JSON)

    assert response.status_code == 422
    assert "count_token" in response.content.decode()
    assert not Backfill.objects.exists()


def test_a_well_formed_token_that_names_another_count_is_backfill_changed(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path
) -> None:
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED])
    base, _ = _urls(model)

    response = owner_client.post(base, {**_body(past), "count_token": TOKEN_SHAPE}, JSON)

    assert _problem(response) == (422, "backfill_changed")


def test_the_other_typed_refusals(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path, provider: Provider
) -> None:
    local = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED, REFUSED])
    consent(owner)
    remote = llm_model(owner, credential(owner, cap=1))

    # nothing to score: every communication of the range already has its row
    first = _started(owner_client, local, past)
    run_backfill_jobs()
    base, estimate = _urls(local)
    token = owner_client.post(estimate, _body(past), JSON).json()["data"]["count_token"]
    assert first["total"] == 2
    assert _problem(owner_client.post(base, {**_body(past), "count_token": token}, JSON)) == (
        422,
        "backfill_empty",
    )
    # a mode the model cannot run, and a range the day's cap cannot hold
    remote_base, remote_estimate = _urls(remote)
    assert _problem(
        owner_client.post(remote_estimate, _body(past, mode="provider_batch"), JSON)
    ) == (
        422,
        "backfill_mode_unsupported",
    )
    cap_token = owner_client.post(remote_estimate, _body(past), JSON).json()["data"]["count_token"]
    assert _problem(
        owner_client.post(remote_base, {**_body(past), "count_token": cap_token}, JSON)
    ) == (409, "llm_daily_cap_reached")
    # no consent
    revoke_consent(actor=owner, host=HOST)
    assert _problem(
        owner_client.post(remote_base, {**_body(past), "count_token": cap_token}, JSON)
    ) == (409, "consent_missing")


def test_a_second_backfill_while_one_runs_and_a_cancelled_or_unknown_one(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path
) -> None:
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED, REFUSED])
    base, estimate = _urls(model)
    started = _started(owner_client, model, past)
    token = owner_client.post(estimate, _body(past), JSON).json()["data"]["count_token"]

    assert _problem(owner_client.post(base, {**_body(past), "count_token": token}, JSON)) == (
        409,
        "backfill_in_progress",
    )
    cancelled = owner_client.post(f"/api/v1/backfills/{started['id']}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["data"]["status"] == "cancelled"
    assert _problem(owner_client.post(f"/api/v1/backfills/{started['id']}/cancel")) == (
        409,
        "backfill_not_running",
    )
    unknown = "/api/v1/backfills/00000000-0000-7000-8000-000000000000"
    assert owner_client.get(unknown).status_code == 404
    assert owner_client.post(f"{unknown}/cancel").status_code == 404


@pytest.mark.parametrize(
    "case",
    [
        ({"limit": 0}, "limit"),
        ({"limit": 10_001}, "limit"),
        ({"mode": "all"}, "mode"),
        ({"prompt_style": "x" * 40}, "prompt_style"),
    ],
)
def test_a_malformed_request_is_a_422_naming_the_field(
    owner: Membership,
    owner_client: Client,
    product: Product,
    tmp_path: Path,
    case: tuple[dict[str, object], str],
) -> None:
    fields, field = case
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED])
    _, estimate = _urls(model)

    response = owner_client.post(estimate, _body(past, **fields), JSON)

    assert response.status_code == 422
    assert field in response.content.decode()


def test_a_range_that_ends_before_it_starts_and_an_unknown_style(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path
) -> None:
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED])
    _, estimate = _urls(model)

    backwards = owner_client.post(
        estimate,
        _body(past, range_from=past.end.isoformat(), range_to=past.start.isoformat()),
        JSON,
    )
    style = owner_client.post(estimate, _body(past, prompt_style="no-such-style"), JSON)

    assert backwards.status_code == 422 and "range_to" in backwards.content.decode()
    assert style.status_code == 422 and "prompt_style" in style.content.decode()


def test_only_those_who_manage_research_may_use_them(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path
) -> None:
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED])
    started = _started(owner_client, model, past)
    base, estimate = _urls(model)
    detail = f"/api/v1/backfills/{started['id']}"

    for role in (Role.ANALYST, Role.REVIEWER):
        client = _member(owner, role)
        responses = [
            client.post(estimate, _body(past), JSON),
            client.post(base, {**_body(past), "count_token": TOKEN_SHAPE}, JSON),
            client.get(base),
            client.get(detail),
            client.post(f"{detail}/cancel"),
        ]
        for response in responses:
            assert response.status_code == 403, role
    researcher = _member(owner, Role.RESEARCHER)
    admin = _member(owner, Role.ADMIN)
    for client in (researcher, admin):
        assert client.get(detail).status_code == 200 and client.get(base).status_code == 200
    assert Backfill.objects.get().status == "running"  # the refusals changed nothing


def test_api_keys_are_refused_on_every_backfill_endpoint(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED])
    issued = create_api_key(
        actor=owner,
        name="everything",
        scopes=["org.view", "communications.ingest", "catalog.manage", "data.export"],
    )
    key = Client(enforce_csrf_checks=True, HTTP_AUTHORIZATION=f"Bearer {issued.secret}")
    base, estimate = _urls(model)
    nowhere = "/api/v1/backfills/00000000-0000-7000-8000-000000000000"

    for response in (
        key.post(estimate, _body(past), JSON),
        key.post(base, {**_body(past), "count_token": TOKEN_SHAPE}, JSON),
        key.get(base),
        key.get(nowhere),
        key.post(f"{nowhere}/cancel"),
    ):
        assert _problem(response) == (401, "unauthorized")
    assert not Backfill.objects.exists()


def test_the_endpoints_are_throttled(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path, settings: Any
) -> None:
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED])
    _, estimate = _urls(model)
    settings.THROTTLE_RATES = {**settings.THROTTLE_RATES, "write": "2/min"}
    caches["throttle"].clear()

    codes = [owner_client.post(estimate, _body(past), JSON).status_code for _ in range(4)]

    assert codes[:2] == [200, 200] and 429 in codes[2:]


def test_the_range_is_inclusive_below_and_exclusive_above(
    owner: Membership, owner_client: Client, product: Product, tmp_path: Path
) -> None:
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED, REFUSED, INTERESTED])
    _, estimate = _urls(model)
    second = past.calls[1].event_time

    def count(start: object, end: object) -> int:
        body = _body(past, range_from=start, range_to=end)
        return int(owner_client.post(estimate, body, JSON).json()["data"]["count"])

    assert count(second.isoformat(), (second + timedelta(seconds=1)).isoformat()) == 1
    assert count((second - timedelta(seconds=1)).isoformat(), second.isoformat()) == 0
    assert count(past.start.isoformat(), timezone.now().isoformat()) == 3
