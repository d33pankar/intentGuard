import json
from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.catalog.selectors import current_policy
from intentguard.communications.models import Assessment, Communication
from intentguard.communications.services import IngestRequest, ingest, purge_expired
from intentguard.decisions.models import Decision, DecisionInput
from intentguard.decisions.services import process_communication
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.signals import EVIDENCE_SCHEMA_VERSION
from intentguard.orgs.models import Membership, Organization
from intentguard.scoring import pipeline, registry
from intentguard.scoring.protocol import Scorer, ScorerError

pytestmark = pytest.mark.django_db


def _ingest(owner: Membership, text: str, **overrides: object) -> Communication:
    base: dict[str, object] = {
        "text": text,
        "product_code": "gold-card",
        "phone": "+91 98765 43210",
    }
    base.update(overrides)
    return ingest(actor=owner, request=IngestRequest(**base)).communication  # type: ignore[arg-type]


def test_processing_writes_assessment_and_decision(owner: Membership, product: Product) -> None:
    comm = _ingest(owner, "Customer: Yes, I'm very interested! Please sign me up today.")
    outcome = process_communication(comm.pk)
    assert outcome.status == "scored"
    a = outcome.assessment
    assert a is not None and a.label == "INTERESTED" and a.score >= 0.6
    assert a.model_version.name == "baseline" and a.scored_scope == "customer"
    assert a.evidence.schema_version == EVIDENCE_SCHEMA_VERSION and a.evidence.cues
    # Schema 2: the quotes live beside the communication, not on the append-only row.
    assert "quote" not in json.dumps(a.evidence_structure) and "excerpt" not in a.evidence_structure
    comm.refresh_from_db()
    assert comm.evidence_text[str(a.pk)]["quotes"] == [h.quote for h in a.evidence.cues]
    assert a.evidence.redacted is False
    assert a.policy_id == current_policy(comm.campaign).pk and a.guard == ""
    d = outcome.decision
    assert d is not None and d.version == 1 and d.status == "DECIDED"
    assert d.engine_resolution == "Interested" and d.to_stop is False
    assert d.aggregate_score == a.score and d.policy_id == a.policy_id
    assert DecisionInput.objects.filter(decision=d, assessment=a).count() == 1
    comm.refresh_from_db()
    assert comm.status == "scored" and comm.scored_at is not None
    # a retried job must not score twice
    assert process_communication(comm.pk).status == "already_scored"
    assert Assessment.objects.count() == 1 and Decision.objects.count() == 1


def test_each_communication_adds_a_decision_version(owner: Membership, product: Product) -> None:
    first = _ingest(owner, "Customer: Yes, I'm very interested! Please sign me up today.")
    second = _ingest(owner, "Customer: No thanks, I'm not interested. Stop calling me.")
    process_communication(first.pk)
    outcome = process_communication(second.pk)
    assert outcome.decision is not None and outcome.decision.version == 2
    assert outcome.decision.engine_resolution == "Not interested" and outcome.decision.to_stop
    versions = Decision.objects.filter(customer=first.customer).order_by("version")
    assert [d.version for d in versions] == [1, 2]


def test_opt_out_is_a_deterministic_rule(owner: Membership, product: Product) -> None:
    comm = _ingest(owner, "Agent: Hi! Customer: Please put me on your do not call list.")
    outcome = process_communication(comm.pk)
    assert outcome.assessment is not None and outcome.assessment.opt_out_detected
    assert outcome.assessment.guard == "opt_out" and outcome.assessment.label == "DISENGAGED"
    assert outcome.decision is not None and outcome.decision.to_stop is True
    assert "opt-out" in outcome.decision.reason


def test_bare_reply_goes_to_review(owner: Membership, product: Product) -> None:
    comm = _ingest(owner, "Agent: Can you hear me? Customer: Yes.")
    outcome = process_communication(comm.pk)
    assert outcome.assessment is not None and outcome.assessment.insufficient_signal
    d = outcome.decision
    assert d is not None and d.status == "REQUIRES_REVIEW"
    assert d.engine_resolution is None and d.to_stop is None


def test_purged_text_is_skipped_not_scored(
    owner: Membership, org: Organization, product: Product
) -> None:
    org.retention_days = 1
    org.save(update_fields=["retention_days"])
    comm = _ingest(owner, "Customer: send me the details")
    Communication.objects.filter(pk=comm.pk).update(created_at=timezone.now() - timedelta(days=2))
    assert purge_expired().communications == 1
    outcome = process_communication(comm.pk)
    assert outcome.status == "skipped"
    comm.refresh_from_db()
    assert comm.status == "skipped" and Assessment.objects.count() == 0


def test_text_purged_during_scoring_is_skipped(
    owner: Membership, org: Organization, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The nightly purge commits after the worker read the text and before it locks
    the row: nothing may be built from text that is gone."""
    org.retention_days = 1
    org.save(update_fields=["retention_days"])
    comm = _ingest(owner, "Customer: Yes, I'm very interested! Please sign me up today.")
    Communication.objects.filter(pk=comm.pk).update(created_at=timezone.now() - timedelta(days=2))
    real_assess = pipeline.assess

    def assess_while_the_purge_commits(
        prepared: pipeline.Prepared, scorer: Scorer, params: PolicyParams, **options: Any
    ) -> pipeline.AssessmentResult:
        result = real_assess(prepared, scorer, params, **options)
        assert purge_expired().communications == 1
        return result

    monkeypatch.setattr(pipeline, "assess", assess_while_the_purge_commits)
    outcome = process_communication(comm.pk)

    assert outcome.status == "skipped"
    assert outcome.assessment is None and outcome.decision is None
    comm.refresh_from_db()
    assert comm.status == "skipped" and comm.error == "text purged by retention"
    assert comm.text is None and comm.scored_at is None
    assert not Assessment.objects.filter(communication=comm).exists()
    assert not Decision.objects.filter(customer_id=comm.customer_id).exists()


def test_inference_failure_writes_nothing(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken:
        name, version, kind, prompt_style = "baseline", "baseline-tfidf-lr-v1", "sklearn", None
        remote = False

        def load(self) -> None:
            return None

        def score(self, text: str) -> object:
            raise ScorerError("model exploded")

    monkeypatch.setattr(registry, "get_scorer", lambda *a, **k: Broken())
    comm = _ingest(owner, "Customer: Yes, send me the details")
    with pytest.raises(ScorerError):
        process_communication(comm.pk)
    comm.refresh_from_db()
    assert comm.status == "pending"
    assert Assessment.objects.count() == 0 and Decision.objects.count() == 0
