"""A decision computed again on request (ADR-0035, slice 4.8): `decisions.services.
recompute` and `POST /decisions/{decision_id}/recompute`. The window is decided again
with the campaign's current policy and the stored scores (nothing is scored); a new
engine version is written only when something differs (409 `no_change`), only on the
window's current version (409 `decision_superseded`), never over a person's verdict
that holds the window (409 `human_verdict_current`), with a `decision.recomputed` event
of ids and version numbers."""

from __future__ import annotations

import uuid
from typing import get_args

import pytest
from django.test import Client

from intentguard.api.v1 import api
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version
from intentguard.core.errors import ForbiddenError
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import CurrentDecision, Decision
from intentguard.decisions.schemas import RecomputeRefusal
from intentguard.decisions.services import (
    DecisionSupersededError,
    HumanVerdictCurrentError,
    LegacyDecisionError,
    NoChangeError,
    PolicyModelInactiveError,
    WindowWaitingError,
    recompute,
)
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_api_key
from intentguard.reviews.services import record_review
from support.windows import (
    OPT_OUT,
    day,
    decide,
    deciding_per_communication,
    script_scores,
    ticking_clock,
    versions,
    waiting,
    windowed_campaign,
)

pytestmark = pytest.mark.django_db

# 0.65 decides Interested under the default band (0.4-0.6, threshold 0.5) and is in the
# band of the stricter policy (0.4-0.8, threshold 0.7).
STRICTER = {"threshold": 0.7, "review_high": 0.8}


@pytest.fixture(autouse=True)
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)


def _loaded(decision: Decision) -> Decision:
    return Decision.objects.select_related("customer", "campaign").get(pk=decision.pk)


def _verdict(owner: Membership, decision: Decision, verdict: str = "interested") -> Decision:
    review = record_review(
        actor=owner,
        kind="decide",
        decision_id=decision.pk,
        verdict=verdict,
        label="INTERESTED" if verdict == "interested" else "DISENGAGED",
        note="",
    )
    assert review.resulting_decision is not None
    return review.resulting_decision


def test_a_new_policy_version_and_a_recompute_give_a_version_under_it(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    call = decide(owner, campaign, score=0.65, at=day(11, 5))
    (v1,) = versions(campaign)
    stricter = add_policy_version(campaign=campaign, created_by=owner.user, **STRICTER)  # type: ignore[arg-type]

    written = recompute(owner, _loaded(v1))

    assert (v1.status, v1.to_stop) == ("DECIDED", False)
    assert (written.version, written.supersedes_id, written.policy_id) == (2, v1.pk, stricter.pk)
    assert (written.status, written.to_stop, written.source) == ("REQUIRES_REVIEW", None, "engine")
    assert written.scored_communication_id is None  # no job wrote it
    assert [i.assessment.communication_id for i in written.inputs.all()] == [call.pk]
    assert (written.window_id, written.window_start) == (v1.window_id, v1.window_start)
    [event] = AuditEvent.objects.filter(action="decision.recomputed")
    assert (event.subject_type, event.subject_id, event.subject_label) == (
        "decision",
        written.pk,
        v1.customer.mid,
    )
    assert event.context == {
        "decision_id": str(v1.pk),
        "resulting_decision_id": str(written.pk),
        "version": 1,
        "resulting_version": 2,
        "window_id": "2026-11",
        "window_start": "2026-11-01T00:00:00+00:00",
        "window_end": "2026-12-01T00:00:00+00:00",
        "campaign_id": str(campaign.pk),
        "policy_id": str(stricter.pk),
    }
    assert event.changes["status"] == {"before": "DECIDED", "after": "REQUIRES_REVIEW"}
    assert set(event.changes) <= {"status", "engine_resolution", "to_stop", "aggregate_score"}


def test_no_change_answers_409(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.65, at=day(11, 5))
    (v1,) = versions(campaign)

    with pytest.raises(NoChangeError):
        recompute(owner, _loaded(v1))
    # A new policy version that decides the same: still nothing new, but the policy is
    # the engine's own version's, so a version under it is written.
    add_policy_version(campaign=campaign, created_by=owner.user, threshold=0.55)
    v2 = recompute(owner, _loaded(v1))
    with pytest.raises(NoChangeError):
        recompute(owner, _loaded(v2))
    assert len(versions(campaign)) == 2
    assert AuditEvent.objects.filter(action="decision.recomputed").count() == 1


def test_only_the_windows_current_version_is_recomputed(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.65, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.9, at=day(11, 6))
    v1, _ = versions(campaign)
    add_policy_version(campaign=campaign, created_by=owner.user, **STRICTER)  # type: ignore[arg-type]

    with pytest.raises(DecisionSupersededError):
        recompute(owner, _loaded(v1))


def test_a_human_verdict_is_not_recomputed_away(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.5, at=day(11, 5))  # in the band: review
    (reviewed,) = versions(campaign)
    human = _verdict(owner, reviewed)
    add_policy_version(campaign=campaign, created_by=owner.user, threshold=0.45, review_low=0.3)

    with pytest.raises(HumanVerdictCurrentError):
        recompute(owner, _loaded(human))
    with pytest.raises(DecisionSupersededError):
        recompute(owner, _loaded(reviewed))
    assert len(versions(campaign)) == 2


def test_a_contested_review_is_not_recomputed_either(owner: Membership, product: Product) -> None:
    """A person decided the window and evidence since disagrees: the review it went back
    to is the person's to settle, not a recompute's."""
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.5, at=day(11, 5))
    (reviewed,) = versions(campaign)
    _verdict(owner, reviewed, "interested")
    decide(owner, campaign, channel="email", score=0.1, at=day(11, 6))
    contested = versions(campaign)[-1]
    assert (contested.source, contested.status) == ("engine", "REQUIRES_REVIEW")
    add_policy_version(campaign=campaign, created_by=owner.user, threshold=0.55)

    with pytest.raises(HumanVerdictCurrentError):
        recompute(owner, _loaded(contested))


def test_a_per_communication_decision_is_recomputed_from_its_one_input(
    owner: Membership, product: Product
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    call = decide(owner, campaign, score=0.65, at=day(11, 5))
    (v1,) = versions(campaign)
    with pytest.raises(NoChangeError):
        recompute(owner, _loaded(v1))
    add_policy_version(campaign=campaign, created_by=owner.user, **STRICTER)  # type: ignore[arg-type]

    written = recompute(owner, _loaded(v1))

    assert (written.window_id, written.window_start, written.fusion) == ("default", None, None)
    assert (written.status, written.supersedes_id) == ("REQUIRES_REVIEW", v1.pk)
    (given,) = written.inputs.all()
    assert (given.assessment.communication_id, given.availability, given.weight_used) == (
        call.pk,
        "present",
        1.0,
    )
    assert written.aggregate_score == v1.aggregate_score
    assert written.reason == "UNCERTAIN at 0.65, threshold 0.70, band 0.40-0.80: review"


def test_an_opt_out_stays_stopped_whatever_the_policy(owner: Membership, product: Product) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    decide(owner, campaign, text="Customer: Please put me on your do not call list.", at=day(11, 5))
    (v1,) = versions(campaign)
    add_policy_version(campaign=campaign, created_by=owner.user, **STRICTER)  # type: ignore[arg-type]

    written = recompute(owner, _loaded(v1))

    assert (written.to_stop, written.engine_resolution) == (True, "Not interested")


def test_a_recompute_needs_catalog_manage(
    owner: Membership, analyst: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.65, at=day(11, 5))
    (v1,) = versions(campaign)

    with pytest.raises(ForbiddenError):
        recompute(analyst, _loaded(v1))


def test_a_recompute_holds_the_policys_model_before_the_customer(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scoring job's order: the version's fair queue and row, then the customer."""
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.65, at=day(11, 5))
    (v1,) = versions(campaign)
    add_policy_version(campaign=campaign, created_by=owner.user, **STRICTER)  # type: ignore[arg-type]
    taken: list[str] = []
    real_hold, real_lock = (
        decision_services.hold_policy_model,
        decision_services.lock_effective_customer,
    )

    def hold(policy: object) -> None:
        taken.append("model")
        real_hold(policy)  # type: ignore[arg-type]

    def lock(org_id: uuid.UUID, customer_id: uuid.UUID) -> object:
        taken.append("customer")
        return real_lock(org_id, customer_id)

    monkeypatch.setattr(decision_services, "hold_policy_model", hold)
    monkeypatch.setattr(decision_services, "lock_effective_customer", lock)

    recompute(owner, _loaded(v1))

    assert taken == ["model", "customer"]


# ---- the endpoint ---------------------------------------------------------------------


def _post(client: Client, decision_id: uuid.UUID) -> object:
    return client.post(f"/api/v1/decisions/{decision_id}/recompute")


def test_the_endpoint_answers_201_with_the_new_version(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.65, at=day(11, 5))
    (v1,) = versions(campaign)
    add_policy_version(campaign=campaign, created_by=owner.user, **STRICTER)  # type: ignore[arg-type]

    response = _post(owner_client, v1.pk)

    assert response.status_code == 201, response.content  # type: ignore[attr-defined]
    data = response.json()["data"]  # type: ignore[attr-defined]
    assert (data["version"], data["supersedes_id"], data["status"]) == (
        2,
        str(v1.pk),
        "REQUIRES_REVIEW",
    )
    assert (data["review_reason"], data["window_id"], len(data["inputs"])) == ("", "2026-11", 1)
    again = _post(owner_client, v1.pk)
    assert again.status_code == 409  # type: ignore[attr-defined]
    assert again.json()["error"]["code"] == "decision_superseded"  # type: ignore[attr-defined]
    same = _post(owner_client, uuid.UUID(data["id"]))
    assert same.json()["error"]["code"] == "no_change"  # type: ignore[attr-defined]


def test_the_endpoint_refuses_over_a_verdict(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.5, at=day(11, 5))
    (reviewed,) = versions(campaign)
    human = _verdict(owner, reviewed)

    response = _post(owner_client, human.pk)

    assert response.status_code == 409  # type: ignore[attr-defined]
    assert response.json()["error"]["code"] == "human_verdict_current"  # type: ignore[attr-defined]


def test_the_endpoint_is_for_catalog_managers_in_a_session(
    owner: Membership, analyst_client: Client, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.65, at=day(11, 5))
    (v1,) = versions(campaign)
    secret = create_api_key(actor=owner, name="crm", scopes=["catalog.manage"]).secret

    assert _post(analyst_client, v1.pk).status_code == 403  # type: ignore[attr-defined]
    assert _post(Client(HTTP_AUTHORIZATION=f"Bearer {secret}"), v1.pk).status_code == 401  # type: ignore[attr-defined]
    assert _post(analyst_client, uuid.uuid4()).status_code == 403  # type: ignore[attr-defined]
    assert len(versions(campaign)) == 1


# ---- refusals that keep a window's order (fix round 1) ------------------------------------


def test_a_legacy_default_version_of_a_windowed_campaign_is_not_recomputed(
    owner: Membership, owner_client: Client, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Written again, a version from before the campaign decided by windows would rank by
    when it was written and hide the October stop."""
    campaign = windowed_campaign(owner, product)
    with deciding_per_communication(monkeypatch):
        decide(owner, campaign, score=0.8, at=day(9, 5))
    (legacy,) = versions(campaign)
    decide(owner, campaign, text=OPT_OUT, at=day(10, 15))
    add_policy_version(campaign=campaign, created_by=owner.user, threshold=0.55)

    with pytest.raises(LegacyDecisionError):
        recompute(owner, _loaded(legacy))
    response = _post(owner_client, legacy.pk)

    assert response.status_code == 409  # type: ignore[attr-defined]
    assert response.json()["error"]["code"] == "legacy_decision"  # type: ignore[attr-defined]
    (row,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert row.window_id != "default" and row.to_stop is True  # the stop stays current
    assert [d.window_id == "default" for d in versions(campaign)] == [True, False, False]


def test_a_waiting_window_is_not_recomputed_early(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    """The rolling series went silent and began again: its new window waits for a
    second channel, and a recompute of the old version would decide it before its
    cutoff. It decides at its cutoff, or when the next channel arrives."""
    campaign = windowed_campaign(owner, product, "rolling_30d", min_channels=2)
    decide(owner, campaign, score=0.8, at=day(9, 1))
    decide(owner, campaign, channel="email", score=0.7, at=day(9, 2))
    (v1,) = versions(campaign)
    decide(owner, campaign, score=0.2, at=day(11, 20))
    add_policy_version(campaign=campaign, created_by=owner.user, threshold=0.55, min_channels=2)

    with pytest.raises(WindowWaitingError):
        recompute(owner, _loaded(v1))
    response = _post(owner_client, v1.pk)

    assert response.json()["error"]["code"] == "window_waiting"  # type: ignore[attr-defined]
    assert len(versions(campaign)) == 1 and len(waiting(campaign)) == 1


def test_the_openapi_document_lists_every_refusal_the_service_raises() -> None:
    """The 409's error schema names each code the recompute raises, so the generated
    client and the web know them, and the description says each one."""
    raised = {
        error.code
        for error in (
            NoChangeError,
            DecisionSupersededError,
            HumanVerdictCurrentError,
            WindowWaitingError,
            LegacyDecisionError,
            PolicyModelInactiveError,
        )
    }
    schema = api.get_openapi_schema()
    operation = schema["paths"]["/api/v1/decisions/{decision_id}/recompute"]["post"]
    refused = operation["responses"][409]["content"]["application/json"]["schema"]["$ref"]
    envelope = schema["components"]["schemas"][refused.rsplit("/", 1)[-1]]
    problem = envelope["properties"]["error"]["$ref"].rsplit("/", 1)[-1]
    codes = set(schema["components"]["schemas"][problem]["properties"]["code"]["enum"])

    assert codes == raised == set(get_args(RecomputeRefusal))
    assert all(f"`{code}`" in operation["description"] for code in raised)
