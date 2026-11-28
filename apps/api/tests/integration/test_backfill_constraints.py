"""What the database holds of backfills, providers and the consent statement (slice 4.11,
`communications/0013_backfills`, `orgs/0012` and `0013`): a backfill's checks and its one
unsettled run per model, style and campaign; the call purpose of a provider batch; the two new
providers on a credential and a consent; and a consent that stands only under statement 4."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from intentguard.catalog.models import Campaign, Product
from intentguard.communications.models import Backfill, LlmCall, LlmCallPurpose
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import (
    CONSENT_STATEMENT_VERSION,
    ConsentAction,
    EgressConsent,
    Membership,
    ProviderCredential,
)
from intentguard.orgs.selectors import consent_granted
from support.backfills import INTERESTED, scored_past
from support.llm import ANTHROPIC_HOST, credential
from support.models import candidate
from support.shadow import model_cache

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("llm_enabled")]


@pytest.fixture
def parts(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Membership, Campaign, ModelVersion]:
    model_cache(monkeypatch, tmp_path)
    campaign = Campaign.objects.get(product=product, is_default=True)
    return owner, campaign, candidate(owner, tmp_path)


def _row(parts: tuple[Membership, Campaign, ModelVersion], **fields: object) -> Backfill:
    owner, campaign, model = parts
    now = timezone.now()
    values: dict[str, object] = {
        "org": owner.org,
        "campaign": campaign,
        "model_version": model,
        "range_from": now - timedelta(days=3),
        "range_to": now,
        "limit": 10,
        "mode": "jobs",
        "total": 5,
        **fields,
    }
    return Backfill.objects.create(**values)


def _refused(parts: tuple[Membership, Campaign, ModelVersion], **fields: object) -> str:
    with pytest.raises(IntegrityError) as raised, transaction.atomic():
        _row(parts, **fields)
    return str(raised.value.__cause__)


@pytest.mark.parametrize(
    ("fields", "constraint"),
    [
        ({"mode": "everything"}, "ck_backfill_mode"),
        ({"status": "paused"}, "ck_backfill_status"),
        ({"limit": 0}, "ck_backfill_limit"),
        ({"limit": 10_001}, "ck_backfill_limit"),
        ({"done": 4, "failed": 2}, "ck_backfill_progress"),  # 6 of 5 settled
        ({"failed": 6}, "ck_backfill_progress"),
        ({"provider_batch_id": "batch-1"}, "ck_backfill_batch_mode"),  # a jobs backfill's
        ({"status": "completed"}, "ck_backfill_completed_at"),
        ({"status": "failed"}, "ck_backfill_completed_at"),
    ],
)
def test_a_backfill_holds_its_checks(
    parts: tuple[Membership, Campaign, ModelVersion], fields: dict[str, object], constraint: str
) -> None:
    assert constraint in _refused(parts, **fields)


def test_the_range_ends_after_it_starts(parts: tuple[Membership, Campaign, ModelVersion]) -> None:
    now = timezone.now()

    assert "ck_backfill_range" in _refused(parts, range_from=now, range_to=now)


def test_one_run_per_model_style_and_campaign_is_unsettled_at_a_time(
    parts: tuple[Membership, Campaign, ModelVersion],
) -> None:
    first = _row(parts)

    assert "uniq_backfill_unsettled" in _refused(parts)
    assert _row(parts, prompt_style="literal")  # another style is another run
    Backfill.objects.filter(pk=first.pk).update(status="completed", completed_at=timezone.now())
    assert _row(parts).pk != first.pk  # settled: the next may start


def test_a_provider_batch_backfill_may_hold_its_batch(
    parts: tuple[Membership, Campaign, ModelVersion],
) -> None:
    row = _row(parts, mode="provider_batch", provider_batch_id="msgbatch_1")

    assert row.submitted and not row.is_settled


def test_a_provider_batchs_calls_have_their_own_purpose(
    owner: Membership, product: Product, parts: tuple[Membership, Campaign, ModelVersion]
) -> None:
    _, _, model = parts
    chosen = credential(owner)
    call = scored_past(owner, product, [INTERESTED]).calls[0]

    row = LlmCall.objects.create(
        org=owner.org,
        credential=chosen,
        model_version=model,
        communication=call,
        purpose=LlmCallPurpose.BACKFILL_BATCH,
        outcome="ok",
    )
    with pytest.raises(IntegrityError), transaction.atomic():  # a request has its communication
        LlmCall.objects.create(
            org=owner.org, credential=chosen, purpose="backfill_batch", outcome="ok"
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        LlmCall.objects.create(
            org=owner.org,
            credential=chosen,
            model_version=model,
            communication=call,
            purpose="whatever",
            outcome="ok",
        )
    assert row.purpose == "backfill_batch" and LlmCallPurpose.BACKFILL_BATCH in LlmCallPurpose


@pytest.mark.parametrize("provider", ["openai_compatible", "anthropic", "google"])
def test_a_credential_and_a_consent_may_name_each_provider(
    owner: Membership, provider: str
) -> None:
    row = ProviderCredential.objects.create(
        org=owner.org,
        provider=provider,
        label=f"{provider}-key",
        base_url=f"https://{provider}.example:443",
        host=f"{provider}.example:443",
        model="m",
    )
    consent = EgressConsent.objects.create(
        org=owner.org,
        host=row.host,
        provider=provider,
        action=ConsentAction.GRANTED,
        actor=owner.user,
    )

    assert row.provider == provider and consent.provider == provider
    assert consent.statement_version == CONSENT_STATEMENT_VERSION == 4


def test_any_other_provider_is_refused_by_the_database(owner: Membership) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        ProviderCredential.objects.create(
            org=owner.org,
            provider="mistral",
            label="x",
            base_url="https://x.example:443",
            host="x.example:443",
            model="m",
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        EgressConsent.objects.create(
            org=owner.org,
            host="x.example:443",
            provider="mistral",
            action=ConsentAction.GRANTED,
            actor=owner.user,
        )


@pytest.mark.parametrize("older", [1, 2, 3])
def test_a_consent_under_an_older_statement_no_longer_stands(owner: Membership, older: int) -> None:
    for version, expected in ((older, False), (CONSENT_STATEMENT_VERSION, True)):
        EgressConsent.objects.create(
            org=owner.org,
            host=ANTHROPIC_HOST,
            provider="anthropic",
            action=ConsentAction.GRANTED,
            statement_version=version,
            actor=owner.user,
        )
        assert consent_granted(owner.org_id, ANTHROPIC_HOST) is expected
    assert uuid.UUID(str(owner.org_id))
