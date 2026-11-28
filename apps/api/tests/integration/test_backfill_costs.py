"""What a backfill's API request and its jobs cost, and what keys its work (ADR-0036, slice
4.11, fix round 1):

- **The estimate and the start do no work linear in the text.** They read stored lengths in
  SQL: no transcript is read, scoped or masked inside an API request, and the queries they run
  do not grow with the backfill.
- **Identifiers are read a chunk at a time**, not a customer at a time, when requests are built.
- **A job's key names its prompt style**: a live rule waiting in one style never hides a
  backfill's job in another, and one in the same style is never queued twice.
- **The items are fixed at the start**: communications that arrive later in range change
  nothing about its progress.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from intentguard.catalog.models import Product
from intentguard.communications.models import BackfillItem, BackfillItemStatus, BackfillStatus
from intentguard.communications.services import estimate_backfill
from intentguard.customers import selectors as customer_selectors
from intentguard.domain.shadow import job_key
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership
from intentguard.scoring import pipeline
from intentguard.scoring.llm import prompt
from support.backfills import (
    INTERESTED,
    OPT_OUT,
    asked,
    begin,
    default_campaign,
    scored_past,
    waiting_jobs,
)
from support.llm import Provider, consent, credential, llm_model
from support.provider_batches import FakeBatches, batch, run_submit
from support.shadow import model_cache, shadow

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("llm_enabled", "clean_queue")]

TEXTS = [INTERESTED] * 6


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return model_cache(monkeypatch, tmp_path)


# ---- no work linear in the text inside an API request ---------------------------------------


def test_the_estimate_reads_no_transcript_and_runs_as_many_queries_for_a_large_range(
    owner: Membership, product: Product, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    consent(owner)
    model = llm_model(owner, credential(owner))
    past = scored_past(owner, product, TEXTS)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("an API request scoped or masked a transcript")

    monkeypatch.setattr(prompt, "outgoing_text", forbidden)
    monkeypatch.setattr(pipeline, "prepare", forbidden)
    with CaptureQueriesContext(connection) as small:
        few = estimate_backfill(actor=owner, asked=asked(model, past, limit=2))
    with CaptureQueriesContext(connection) as large:
        many = estimate_backfill(actor=owner, asked=asked(model, past, limit=6))

    assert (few.count, many.count) == (2, 6)
    assert many.characters > few.characters > 0 and many.sampled is True  # an upper bound
    assert len(large) == len(small)  # the queries do not grow with the range
    assert provider.requests == []


def test_starting_reads_no_transcript_either(
    owner: Membership, product: Product, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    consent(owner)
    model = llm_model(owner, credential(owner))
    past = scored_past(owner, product, TEXTS)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("an API request scoped or masked a transcript")

    monkeypatch.setattr(prompt, "outgoing_text", forbidden)
    monkeypatch.setattr(pipeline, "prepare", forbidden)

    backfill = begin(owner, model, past)

    assert backfill.total == 6 and provider.requests == []


# ---- identifiers, a chunk at a time ---------------------------------------------------------


def test_the_customers_identifiers_are_read_once_for_a_chunk_of_requests(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backfill, _, _ = batch(owner, product, TEXTS)
    real = customer_selectors.identifier_values_many
    asks: list[int] = []

    def counting(org_id: object, customer_ids: object) -> object:
        asks.append(1)
        return real(org_id, customer_ids)  # type: ignore[arg-type]

    monkeypatch.setattr(customer_selectors, "identifier_values_many", counting)

    run_submit(backfill)

    assert len(provider_batches.keys) == 6 and len(asks) == 1  # not one per customer


# ---- a job's key names its style ------------------------------------------------------------


def _zeroshot() -> ModelVersion:
    model = ModelVersion.objects.filter(org__isnull=True, family="zeroshot").first()
    assert model is not None and len(model.prompt_styles) >= 2
    return model


def test_a_live_rule_in_one_style_never_hides_a_backfill_in_another(
    owner: Membership, product: Product
) -> None:
    model = _zeroshot()
    live, other = "direct", "literal"
    shadow(owner, default_campaign(product), model, style=live)
    past = scored_past(owner, product, TEXTS[:3])
    assert {j.lock for j in waiting_jobs()} == {job_key(c.pk, model.pk, live) for c in past.calls}

    backfill = begin(owner, model, past, prompt_style=other)

    keys = {j.lock for j in waiting_jobs()}
    assert keys == {job_key(c.pk, model.pk, style) for c in past.calls for style in (live, other)}
    assert len(waiting_jobs()) == 6  # the backfill queued its own three
    backfill.refresh_from_db()
    assert (backfill.status, backfill.done, backfill.total) == (BackfillStatus.RUNNING, 0, 3)
    assert {i.status for i in BackfillItem.objects.filter(backfill=backfill)} == {
        BackfillItemStatus.PENDING
    }


def test_a_model_sampled_in_two_styles_queues_one_job_per_style_each_under_its_own_key(
    owner: Membership, product: Product
) -> None:
    model = _zeroshot()
    shadow(owner, default_campaign(product), model, style="direct")
    shadow(owner, default_campaign(product), model, style="literal")

    past = scored_past(owner, product, TEXTS[:1])

    jobs = waiting_jobs()
    call = past.calls[0].pk
    assert {j.lock for j in jobs} == {
        job_key(call, model.pk, "direct"),
        job_key(call, model.pk, "literal"),
    }
    assert {j.args["prompt_style"] for j in jobs} == {"direct", "literal"}


def test_a_live_rule_in_the_same_style_holds_the_key_and_the_backfill_queues_none(
    owner: Membership, product: Product
) -> None:
    model = _zeroshot()
    shadow(owner, default_campaign(product), model, style="direct")
    past = scored_past(owner, product, TEXTS[:3])

    backfill = begin(owner, model, past, prompt_style="direct")

    assert len(waiting_jobs()) == 3  # the live jobs alone
    backfill.refresh_from_db()
    assert (backfill.status, backfill.done) == (BackfillStatus.COMPLETED, 3)  # theirs to score
    assert {i.status for i in BackfillItem.objects.filter(backfill=backfill)} == {
        BackfillItemStatus.SKIPPED
    }


def test_the_default_style_keeps_the_key_it_always_had() -> None:
    call, model = uuid.uuid4(), uuid.uuid4()
    assert job_key(call, model, "") == job_key(call, model)  # no suffix: a queued job still holds
    assert job_key(call, model, "direct") != job_key(call, model, "literal")


# ---- the items are fixed at the start -------------------------------------------------------


def test_candidates_that_arrive_after_the_start_change_nothing_of_a_provider_batch(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    """A guard-decided text that came into range after the start made the progress count pass
    the total (`ck_backfill_progress`, 23514) when it was counted from the live candidates."""
    backfill, _, model = batch(owner, product, TEXTS[:2])
    scored_past(owner, product, [OPT_OUT, OPT_OUT], phone_base=48000)  # two more, guard-decided

    run_submit(backfill)

    backfill.refresh_from_db()
    assert provider_batches.keys and len(provider_batches.keys) == 2
    assert (backfill.total, backfill.done, backfill.failed) == (2, 0, 0)
    assert BackfillItem.objects.filter(backfill=backfill).count() == 2
    assert model.status == "candidate"
