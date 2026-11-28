"""A sent batch whose credential can no longer be used is settled, not waited on for ever
(ADR-0036, slice 4.11, fix round 2), on a fake batch client.

A host taken off the operator's allowlist, like a revoked credential or a withdrawn consent, is
a decision that is final: the next poll settles the backfill `failed` with its code (a
cancelled one stays `cancelled` and settles), its items stay unscored, nothing is read from the
provider, and the model version is free to be backfilled again. Before, such a batch was asked
about at every tick for ever and held `uniq_backfill_unsettled` for its model. A worker with no
key to open the credential still gives a batch up after 48 hours.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from django.test import override_settings
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.communications.models import (
    Backfill,
    BackfillItem,
    BackfillItemStatus,
    BackfillStatus,
)
from intentguard.communications.services import cancel_backfill, estimate_backfill, start_backfill
from intentguard.communications.services import llm as call_path
from intentguard.domain.egress import parse_allowlist
from intentguard.orgs.models import Membership
from intentguard.scoring.llm import batch as batch_api
from support.backfills import INTERESTED, asked
from support.provider_batches import (
    FakeBatches,
    answered,
    run_poll,
    shadow_rows,
    submitted,
)
from support.shadow import model_cache

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("llm_enabled", "clean_queue"),
]


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return model_cache(monkeypatch, tmp_path)


def _states(backfill: Backfill) -> set[str]:
    return {i.status for i in BackfillItem.objects.filter(backfill=backfill)}


def test_a_host_taken_off_the_allowlist_settles_the_sent_batch_at_once(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = submitted(owner, product, [INTERESTED, INTERESTED], provider_batches)
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [answered(call.pk) for call in past.calls]
    calls_before = list(provider_batches.calls)

    with override_settings(LLM_ALLOWED_HOSTS=parse_allowlist([])):
        run_poll()

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (BackfillStatus.FAILED, "llm_host_not_allowed")
    assert backfill.completed_at is not None and backfill.failed == backfill.total == 2
    assert _states(backfill) == {BackfillItemStatus.FAILED}  # unscored
    assert provider_batches.calls == calls_before and shadow_rows(model) == {}  # nothing read


def test_the_model_can_be_backfilled_again_once_the_host_is_listed_again(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = submitted(owner, product, [INTERESTED], provider_batches)
    with override_settings(LLM_ALLOWED_HOSTS=parse_allowlist([])):
        run_poll()
    backfill.refresh_from_db()
    assert backfill.completed_at is not None

    wanted = asked(model, past, mode="provider_batch")
    token = estimate_backfill(actor=owner, asked=wanted).count_token
    again = start_backfill(actor=owner, asked=wanted, token=token)  # not `backfill_in_progress`

    assert again.status == BackfillStatus.RUNNING and again.pk != backfill.pk


def test_a_cancelled_batch_whose_results_can_no_longer_be_read_is_settled_too(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = submitted(owner, product, [INTERESTED], provider_batches)
    cancel_backfill(actor=owner, backfill_id=backfill.pk)
    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.CANCELLED and backfill.completed_at is None
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [answered(past.calls[0].pk)]

    with override_settings(LLM_ALLOWED_HOSTS=parse_allowlist([])):
        run_poll()

    settled = Backfill.objects.get(pk=backfill.pk)
    assert settled.status == BackfillStatus.CANCELLED  # still what the person asked for
    assert settled.completed_at is not None and settled.error_code == "llm_host_not_allowed"
    assert _states(settled) == {BackfillItemStatus.FAILED} and shadow_rows(model) == {}


def test_a_batch_older_than_48_hours_is_given_up_by_a_worker_with_no_key(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backfill, _, _ = submitted(owner, product, [INTERESTED], provider_batches)
    monkeypatch.setattr(call_path, "BATCH_CLIENT", None)  # the real client needs a key

    with override_settings(CREDENTIALS_KEYS=[]):
        run_poll()  # no key to open the credential with: the next tick looks again
        backfill.refresh_from_db()
        assert backfill.status == BackfillStatus.RUNNING and backfill.completed_at is None
        Backfill.objects.filter(pk=backfill.pk).update(
            submitted_at=timezone.now() - timedelta(hours=49)
        )
        run_poll()

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (
        BackfillStatus.FAILED,
        "provider_batch_timeout",
    )
    assert provider_batches.cancelled == []  # no key, so no cancel: the operator's to make
