"""The LLM endpoints (ADR-0036): provider credentials, egress consent and LLM scorers.
Session only (every one refuses API keys), throttled; `credentials.manage` (owners and
admins) for credentials and the consent list, `egress.consent` (owners) to grant or
revoke, `research.manage` to register a scorer. The secret is in no response of any
endpoint; the provider is a `MockTransport`."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from django.core.cache import caches
from django.test import Client, override_settings

from intentguard.accounts.models import User
from intentguard.communications.models import LlmCall
from intentguard.orgs.models import (
    CONSENT_STATEMENT,
    CONSENT_STATEMENT_VERSION,
    EgressConsent,
    Membership,
    ProviderCredential,
    Role,
)
from intentguard.orgs.services import create_api_key
from support.llm import BASE_URL, HOST, SECRET, Provider, consent, credential, llm_model

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("llm_enabled")]
JSON = "application/json"
CREDENTIALS = "/api/v1/orgs/current/llm-credentials"
CONSENTS = "/api/v1/orgs/current/egress-consents"
NEW = {"label": "primary", "base_url": BASE_URL, "model": "gpt-test", "secret": SECRET}


@pytest.fixture(autouse=True)
def _no_throttle_carry_over() -> None:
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


def test_owners_and_admins_manage_credentials_and_only_owners_consent(
    owner: Membership, owner_client: Client
) -> None:
    admin = _member(owner, Role.ADMIN)
    created = admin.post(CREDENTIALS, NEW, JSON)
    assert created.status_code == 201, created.content
    data = created.json()["data"]
    assert (data["host"], data["base_url"], data["status"]) == (
        HOST,
        "https://llm.example:443/v1",
        "active",
    )
    # At most 8 characters and at most a quarter of the secret (28 characters: 7).
    assert data["secret_prefix"] == SECRET[:7] and data["calls_today"] == 0
    assert data["consent_granted"] is False
    assert _problem(admin.post(CONSENTS, {"host": HOST, "slug": "acme"}, JSON)) == (
        403,
        "forbidden",
    )
    granted = owner_client.post(CONSENTS, {"host": HOST, "slug": "acme"}, JSON)
    assert granted.status_code == 200 and granted.json()["data"]["granted"] is True
    listed = admin.get(CONSENTS).json()["data"]
    assert [item["host"] for item in listed["items"]] == [HOST]
    assert listed["statement_version"] == 4 and listed["items"][0]["stands"] is True
    for words in ("best-effort, not a guarantee", "Not detected", "names, addresses", "gateway"):
        assert words in listed["statement"], words
    assert HOST in listed["allowed_hosts"] and "http://llm-stub:8090" in listed["allowed_hosts"]
    assert admin.get(CREDENTIALS).json()["data"][0]["consent_granted"] is True


@pytest.mark.parametrize("role", [Role.ANALYST, Role.REVIEWER, Role.RESEARCHER])
def test_other_roles_are_refused(owner: Membership, role: str) -> None:
    chosen = credential(owner)
    client = _member(owner, role)

    for response in (
        client.get(CREDENTIALS),
        client.post(CREDENTIALS, {**NEW, "label": "mine"}, JSON),
        client.delete(f"{CREDENTIALS}/{chosen.pk}"),
        client.post(f"{CREDENTIALS}/{chosen.pk}/test"),
        client.get(CONSENTS),
        client.post(CONSENTS, {"host": HOST, "slug": "acme"}, JSON),
        client.post(f"{CONSENTS}/revoke", {"host": HOST}, JSON),
    ):
        assert _problem(response) == (403, "forbidden"), response.content
    assert ProviderCredential.objects.count() == 1


def test_api_keys_are_refused_on_every_llm_endpoint(owner: Membership) -> None:
    """Session only: a key with every scope a key may hold gets 401 on each, read or
    write, and none joins `KEY_WRITES`."""
    chosen = credential(owner)
    consent(owner)
    issued = create_api_key(
        actor=owner,
        name="everything",
        scopes=["org.view", "communications.ingest", "catalog.manage", "data.export"],
    )
    key = Client(enforce_csrf_checks=True, HTTP_AUTHORIZATION=f"Bearer {issued.secret}")
    calls: list[Callable[[], Any]] = [
        lambda: key.get(CREDENTIALS),
        lambda: key.post(CREDENTIALS, {**NEW, "label": "by-key"}, JSON),
        lambda: key.delete(f"{CREDENTIALS}/{chosen.pk}"),
        lambda: key.post(f"{CREDENTIALS}/{chosen.pk}/test"),
        lambda: key.get(CONSENTS),
        lambda: key.post(CONSENTS, {"host": HOST, "slug": "acme"}, JSON),
        lambda: key.post(f"{CONSENTS}/revoke", {"host": HOST}, JSON),
        lambda: key.post(
            "/api/v1/models/llm",
            {"credential_id": str(chosen.pk), "name": "by-key", "version": "v1"},
            JSON,
        ),
    ]
    for call in calls:
        assert _problem(call()) == (401, "unauthorized")
    assert ProviderCredential.objects.get().status == "active" and not LlmCall.objects.exists()


def test_the_secret_is_in_no_response(
    owner: Membership, owner_client: Client, provider: Provider
) -> None:
    created = owner_client.post(CREDENTIALS, NEW, JSON)
    credential_id = created.json()["data"]["id"]
    granted = owner_client.post(CONSENTS, {"host": HOST, "slug": "acme"}, JSON)
    scorer = owner_client.post(
        "/api/v1/models/llm",
        {"credential_id": credential_id, "name": "acme-llm", "version": "v1", "label": "LLM"},
        JSON,
    )
    assert scorer.status_code == 201, scorer.content
    model_id = scorer.json()["data"]["id"]
    responses = [
        created,
        granted,
        scorer,
        owner_client.get(CREDENTIALS),
        owner_client.get(CONSENTS),
        owner_client.post(f"{CREDENTIALS}/{credential_id}/test"),
        owner_client.get("/api/v1/models"),
        owner_client.get(f"/api/v1/models/{model_id}"),
        owner_client.post(f"{CONSENTS}/revoke", {"host": HOST}, JSON),
        owner_client.delete(f"{CREDENTIALS}/{credential_id}"),
        owner_client.get("/api/v1/orgs/current/audit-events"),
    ]

    assert all(response.status_code in (200, 201) for response in responses)
    for response in responses:
        text = response.content.decode()
        assert SECRET not in text and '"ciphertext"' not in text and '"key_id"' not in text
    assert SECRET in provider.sent_text()  # the test call did send it, in its header
    llm = scorer.json()["data"]["llm"]
    assert llm == {
        "provider": "openai_compatible",
        "host": HOST,
        "model": "gpt-test",
        "prompt_version": "wts-llm-1",
        "credential_id": credential_id,
    }
    assert scorer.json()["data"]["status"] == "candidate"


def test_without_keys_the_feature_answers_llm_unavailable(owner_client: Client) -> None:
    with override_settings(CREDENTIALS_KEYS=[]):
        response = owner_client.post(CREDENTIALS, NEW, JSON)

    assert _problem(response) == (409, "llm_unavailable")
    assert not ProviderCredential.objects.exists()


@pytest.mark.parametrize(
    ("base_url", "code"),
    [
        ("https://api.openai.com/v1", "host_not_allowed"),
        ("http://llm.example:443/v1", "host_not_allowed"),
        ("https://key@llm.example/v1", "endpoint_invalid"),
        ("https://llm.example/v1?key=1", "endpoint_invalid"),
        ("https://db:5432/", "host_not_allowed"),
    ],
)
def test_an_endpoint_off_the_rules_is_refused(
    owner_client: Client, base_url: str, code: str
) -> None:
    response = owner_client.post(CREDENTIALS, {**NEW, "base_url": base_url}, JSON)

    assert _problem(response) == (422, code)
    assert base_url not in response.content.decode()


def test_a_secret_that_could_split_a_header_is_refused(owner_client: Client) -> None:
    response = owner_client.post(CREDENTIALS, {**NEW, "secret": "sk-1\r\nX-Evil: 1"}, JSON)

    assert _problem(response) == (422, "invalid_input")
    assert "X-Evil" not in response.content.decode()


def test_a_label_is_the_organizations_once(owner_client: Client) -> None:
    assert owner_client.post(CREDENTIALS, NEW, JSON).status_code == 201

    assert _problem(owner_client.post(CREDENTIALS, NEW, JSON)) == (409, "credential_label_taken")


def test_consent_needs_the_typed_slug_and_an_allowed_host(
    owner_client: Client, owner: Membership
) -> None:
    assert _problem(owner_client.post(CONSENTS, {"host": HOST, "slug": "acme-x"}, JSON)) == (
        422,
        "slug_mismatch",
    )
    off = owner_client.post(CONSENTS, {"host": "api.openai.com:443", "slug": "acme"}, JSON)
    assert _problem(off) == (422, "host_not_allowed")
    first = owner_client.post(CONSENTS, {"host": "LLM.example:443", "slug": "acme"}, JSON)
    again = owner_client.post(CONSENTS, {"host": HOST, "slug": "acme"}, JSON)
    assert first.json()["data"]["id"] == again.json()["data"]["id"]  # granted: nothing new
    revoked = owner_client.post(f"{CONSENTS}/revoke", {"host": HOST}, JSON)
    assert revoked.json()["data"]["action"] == "revoked"
    never = owner_client.post(f"{CONSENTS}/revoke", {"host": "llm-stub:8090"}, JSON)
    assert never.status_code == 200 and never.json()["data"] is None


def test_registering_a_scorer_needs_consent_and_an_active_credential(
    owner: Membership, owner_client: Client
) -> None:
    chosen = credential(owner)
    body = {"credential_id": str(chosen.pk), "name": "acme-llm", "version": "v1"}

    assert _problem(owner_client.post("/api/v1/models/llm", body, JSON)) == (409, "consent_missing")
    consent(owner)
    owner_client.delete(f"{CREDENTIALS}/{chosen.pk}")
    assert _problem(owner_client.post("/api/v1/models/llm", body, JSON)) == (
        409,
        "credential_revoked",
    )


def test_a_scorer_name_and_version_are_the_organizations_once(
    owner: Membership, owner_client: Client
) -> None:
    consent(owner)
    model = llm_model(owner, credential(owner))
    body = {"credential_id": str(model.credential_id), "name": "acme-llm", "version": "v1"}

    assert _problem(owner_client.post("/api/v1/models/llm", body, JSON)) == (
        409,
        "model_version_taken",
    )
    builtin = {**body, "name": "baseline"}
    assert _problem(owner_client.post("/api/v1/models/llm", builtin, JSON))[0] == 422


def test_the_test_call_reports_its_outcome_and_meets_the_cap(
    owner: Membership, owner_client: Client, provider: Provider
) -> None:
    """No consent needed: an invented sentence is all it sends. It is a call row of its
    own, counted against the cap."""
    chosen = credential(owner, cap=1)

    first = owner_client.post(f"{CREDENTIALS}/{chosen.pk}/test")
    second = owner_client.post(f"{CREDENTIALS}/{chosen.pk}/test")

    assert first.status_code == 200 and first.json()["data"]["outcome"] == "ok"
    assert first.json()["data"]["latency_ms"] >= 0
    assert _problem(second) == (409, "llm_daily_cap_reached")
    (row,) = LlmCall.objects.all()
    assert (row.purpose, row.communication_id, row.model_version_id) == ("test", None, None)
    sent = json.loads(provider.requests[0].content)
    assert "Aurora travel card" in sent["messages"][1]["content"]
    assert owner_client.get(CREDENTIALS).json()["data"][0]["calls_today"] == 1


def test_a_revoked_credential_takes_no_test(owner: Membership, owner_client: Client) -> None:
    chosen = credential(owner)
    revoked = owner_client.delete(f"{CREDENTIALS}/{chosen.pk}")
    again = owner_client.delete(f"{CREDENTIALS}/{chosen.pk}")

    assert revoked.json()["data"]["status"] == "revoked" and again.status_code == 200
    assert _problem(owner_client.post(f"{CREDENTIALS}/{chosen.pk}/test")) == (
        409,
        "credential_revoked",
    )
    assert ProviderCredential.objects.get().ciphertext == ""


def test_the_consent_statement_is_version_4_and_says_masking_is_best_effort() -> None:
    """Fix round 2: what an owner agrees to says plainly that masking reads the common
    written and spoken forms of phones, emails and codes and nothing else, and that names,
    addresses and any other identifier are sent as spoken. Slice 4.11 (version 4) adds what a
    provider keeps of a batch. The version is recorded on each consent, and a consent to an
    older one no longer stands."""
    assert CONSENT_STATEMENT_VERSION == 4
    for words in (
        "best-effort, not a guarantee",
        "Phone numbers, email addresses and codes",
        "common written and spoken forms",
        "Not detected, and sent as spoken: names, addresses and any other identifier",
        "gateway",
        "batch interface is held by the provider until its batch ends",
        "Anthropic keeps them for 29 days",
    ):
        assert words in CONSENT_STATEMENT, words
    default = EgressConsent._meta.get_field("statement_version").default
    assert default == CONSENT_STATEMENT_VERSION  # migration 0013 records it
