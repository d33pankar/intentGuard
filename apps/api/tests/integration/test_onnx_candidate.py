"""An `onnx_classifier` version end to end in CI (ADR-0031), with the fixture bundle under
`tests/fixtures/onnx_classifier/`: registration checks its head and its graph, a
promoted version scores a communication in the worker from the bundle it fetched into
the cache, and the scores are the ones torch gave when the fixture was built."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from django.db.models.functions import Now
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version_for
from intentguard.communications.models import BatchStatus, Communication
from intentguard.communications.services import (
    BatchDefaults,
    IngestRequest,
    create_batch,
    ingest,
)
from intentguard.decisions.services import process_communication
from intentguard.domain.batch_files import RecordFields
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.modelregistry.services import BundleRefusedError, scorer_for
from intentguard.orgs.models import Membership
from intentguard.scoring import artifacts, bundles, onnx_classifier, registry
from intentguard.scoring.pipeline import OPT_OUT_SCORE_CAP
from support.batches import record
from support.models import candidate, promoted
from support.worker import clear_queue, retry_budget, run_worker_once

pytestmark = pytest.mark.django_db

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "onnx_classifier"
EXPECTED: dict[str, dict[str, float]] = json.loads((FIXTURE / "expected.json").read_text())


def _members(**changed: bytes) -> dict[str, bytes]:
    names = (bundles.MANIFEST, *onnx_classifier.MEMBERS)
    members = {name: (FIXTURE / name).read_bytes() for name in names}
    members.update({name.replace("_", "."): data for name, data in changed.items()})
    return members


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "model-cache")
    registry.forget_bundle_scorers()
    yield
    registry.forget_bundle_scorers()


def test_an_onnx_bundle_registers_as_a_candidate(owner: Membership, tmp_path: Path) -> None:
    model = candidate(owner, tmp_path, name="acme-onnx", members_=_members())

    assert (model.family, model.kind, model.status) == (
        "onnx_classifier",
        "onnx",
        ModelStatus.CANDIDATE,
    )
    assert model.base_model == "fixture/tiny-bert"
    scorer = scorer_for(model)  # fetched from the store into the cache, verified, loaded
    for text, expected in EXPECTED.items():
        assert scorer.score(text).score == pytest.approx(
            expected["INTERESTED"] + 0.5 * expected["UNCERTAIN"], abs=2e-4
        )


@pytest.mark.parametrize(
    ("changed", "match"),
    [
        ({"model_onnx": (FIXTURE / "model.onnx").read_bytes() + b"location"}, "external data"),
        ({"head_json": b'{"format": "intentguard.onnx-head/1"}'}, r"head\.json"),
    ],
)
def test_a_bundle_with_a_bad_graph_or_head_is_refused(
    owner: Membership, tmp_path: Path, changed: dict[str, bytes], match: str
) -> None:
    with pytest.raises(BundleRefusedError, match=match):
        candidate(owner, tmp_path, name="acme-onnx", members_=_members(**changed))
    assert not ModelVersion.objects.filter(org=owner.org).exists()


def test_a_promoted_onnx_version_scores_in_the_worker(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = promoted(owner, candidate(owner, tmp_path, name="acme-onnx", members_=_members()))
    campaign = Campaign.objects.get(product=product, is_default=True)
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    text = "Customer: yes please send the details"
    request = IngestRequest(
        text=f"Agent: Calling about the card. {text}", product_code="gold-card", phone="9000000021"
    )

    communication = ingest(actor=owner, request=request).communication
    assessment = process_communication(communication.pk).assessment

    assert assessment is not None and assessment.model_version_id == model.pk
    assert assessment.evidence.verdict.startswith("ONNX classifier P(interested)=")
    expected = EXPECTED[text]
    assert assessment.score == pytest.approx(
        expected["INTERESTED"] + 0.5 * expected["UNCERTAIN"], abs=2e-4
    )


def _tokenizer(**changes: object) -> bytes:
    document = json.loads((FIXTURE / onnx_classifier.TOKENIZER).read_bytes())
    document.update(changes)
    return json.dumps(document).encode()


EMPTY_CHARSMAP = _tokenizer(normalizer={"type": "Precompiled", "precompiled_charsmap": ""})
BACKTRACKING = _tokenizer(
    pre_tokenizer={
        "type": "Sequence",
        "pretokenizers": [
            {
                "type": "Split",
                "pattern": {"Regex": "(a+)+$"},
                "behavior": "Isolated",
                "invert": False,
            },
            {"type": "Whitespace"},
        ],
    }
)
RUN_OF_A = "a" * 30 + "b"


@pytest.mark.parametrize(
    ("changed", "match"),
    [
        ({"tokenizer_json": EMPTY_CHARSMAP}, r"tokenizer\.json is not a tokenizer"),
        (
            {
                "head_json": json.dumps(
                    {**json.loads((FIXTURE / "head.json").read_bytes()), "coef": [[1.0] * 4] * 3}
                ).encode()
            },
            r"gives 8 numbers per text; head\.json reads 4",
        ),
    ],
)
def test_a_bundle_the_worker_cannot_load_is_refused_at_registration(
    owner: Membership, tmp_path: Path, changed: dict[str, bytes], match: str
) -> None:
    with pytest.raises(BundleRefusedError, match=match):
        candidate(owner, tmp_path, name="acme-onnx", members_=_members(**changed))
    assert not ModelVersion.objects.filter(org=owner.org).exists()


def _drain() -> None:
    """The worker, run until no ingest or scoring job is left to do, retries made due."""
    tasks = ("ingest_batch_record", "score_communication")
    for _ in range(retry_budget() + 4):
        run_worker_once()
        pending = ProcrastinateJob.objects.filter(status="todo", task_name__in=tasks)
        if not pending.exists():
            return
        pending.update(scheduled_at=Now())
    raise AssertionError("jobs were still queued")


@pytest.mark.django_db(transaction=True)
def test_a_text_the_tokenizer_panics_on_fails_and_an_opt_out_is_still_decided(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    """Through the real worker: the panic is the model's failure on that text, so the
    call ends failed, an opt-out holding the same text is decided at the cap, and the
    batch completes."""
    clear_queue()
    members = _members(tokenizer_json=BACKTRACKING)
    model = promoted(owner, candidate(owner, tmp_path, name="acme-onnx", members_=members))
    campaign = Campaign.objects.get(product=product, is_default=True)
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    texts = {
        "judged": f"Agent: Calling about the card. Customer: {RUN_OF_A} please send me the details",
        "opt-out": f"Agent: Calling about the card. Customer: {RUN_OF_A}, do not call me again",
    }
    batch = create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[
            RecordFields.model_validate(record(n, text=text, interaction_ref=key))
            for n, (key, text) in enumerate(texts.items(), start=1)
        ],
        finalize=True,
    )

    _drain()

    calls = {c.interaction_ref: c for c in Communication.objects.filter(batch=batch)}
    judged, opted_out = calls["judged"], calls["opt-out"]
    assert (judged.status, judged.error) == (
        "failed",
        "ModelFailedOnTextError: The model failed to score",
    )
    assert opted_out.status == "scored"
    assessment = opted_out.assessments.get()
    assert assessment.opt_out_detected and assessment.score == OPT_OUT_SCORE_CAP
    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
