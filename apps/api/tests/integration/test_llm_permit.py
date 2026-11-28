"""Who may call a provider (ADR-0036, fix round 2): nobody without a permit.

The permit (`remote_calls(allowed=True)`) is held by a job of the `llm` queue, which the
worker sets per job, and by the credential's test, which a person starts in the API and
which sets it for its own call. Anything else (a shell, a script, a test, a job of another
queue) is refused, `llm_wrong_queue`, before a row is read, a secret opened or a byte sent:
the default is no.

These tests ask for no `llm_calls_allowed`: the default is what they are about."""

from __future__ import annotations

import threading

import pytest

from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign, create_shadow_rule
from intentguard.communications.models import (
    Communication,
    CommunicationStatus,
    LlmCall,
    ShadowAssessment,
)
from intentguard.communications.services import (
    IngestRequest,
    ingest,
    remote_calls,
    score_shadow,
    try_credential,
)
from intentguard.communications.services import llm as call_path
from intentguard.decisions.services import process_communication
from intentguard.orgs import services as org_services
from intentguard.orgs.models import Membership
from intentguard.scoring.llm import errors, prompt
from support.llm import Provider, consent, credential, llm_model
from support.models import promoted

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("llm_enabled", "product")]

TEXT = "Agent: Shall I send the card details? Customer: Yes, send me the details."


def _judged(owner: Membership) -> Communication:
    """A communication an LLM version, with consent, must judge."""
    consent(owner)
    promoted(owner, llm_model(owner, credential(owner)))
    return ingest(
        actor=owner,
        request=IngestRequest(
            text=TEXT, product_code="gold-card", phone="+91 98765 40201", model="acme-llm"
        ),
    ).communication


def test_the_default_is_no_call() -> None:
    assert call_path._remote_allowed.get() is False


def test_a_scoring_job_without_a_permit_sends_nothing_and_writes_nothing(
    owner: Membership, provider: Provider
) -> None:
    communication = _judged(owner)

    with pytest.raises(errors.LlmWrongQueueError):
        process_communication(communication.pk)

    stored = Communication.objects.get(pk=communication.pk)
    assert stored.status == CommunicationStatus.PENDING and not stored.assessments.exists()
    assert provider.requests == [] and not LlmCall.objects.exists()
    # The permit is the only thing missing: with it, the same communication is scored.
    with remote_calls(allowed=True):
        assert process_communication(communication.pk).status == "scored"
    assert len(provider.requests) == 1


def test_a_shadow_job_without_a_permit_sends_nothing_and_writes_nothing(
    owner: Membership, product: Product, provider: Provider
) -> None:
    consent(owner)
    model = llm_model(owner, credential(owner))
    campaign = create_campaign(actor=owner, product=product, name="Shadowed")
    create_shadow_rule(actor=owner, campaign=campaign, model_version_id=model.pk)
    communication = ingest(
        actor=owner,
        request=IngestRequest(text=TEXT, campaign_id=campaign.pk, phone="+91 98765 40202"),
    ).communication
    process_communication(communication.pk)  # the baseline decides it: no remote call

    with pytest.raises(errors.LlmWrongQueueError):
        score_shadow(communication.pk, model.pk)

    assert not ShadowAssessment.objects.exists()
    assert provider.requests == [] and not LlmCall.objects.exists()


def test_the_way_out_checks_the_permit_again_before_it_opens_the_secret(
    owner: Membership, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`call` asks first; the function that opens the key and sends asks too, so no
    other caller reaches either without the permit."""
    chosen = credential(owner)

    def opened(*args: object, **kwargs: object) -> str:
        raise AssertionError("the secret was opened without a permit")

    monkeypatch.setattr(org_services, "credential_secret", opened)

    with pytest.raises(errors.LlmWrongQueueError):
        call_path._exchange(chosen, prompt.outgoing_text("Customer: yes", region="IN"))

    assert provider.requests == []


def test_a_credentials_test_holds_its_own_permit_and_leaves_none_open(
    owner: Membership, provider: Provider
) -> None:
    """The API's `/test` path: a person pressed Test, so it may call, for that call only."""
    chosen = credential(owner)
    assert call_path._remote_allowed.get() is False

    trial = try_credential(actor=owner, credential_id=chosen.pk)

    assert trial.outcome == "ok" and len(provider.requests) == 1
    assert call_path._remote_allowed.get() is False


def test_the_permit_ends_with_its_block_and_is_not_inherited_by_a_thread() -> None:
    seen: list[bool] = []

    with remote_calls(allowed=True):
        assert call_path._remote_allowed.get() is True
        thread = threading.Thread(target=lambda: seen.append(call_path._remote_allowed.get()))
        thread.start()
        thread.join(5)

    assert seen == [False]  # a thread starts with the default, not the block's permit
    assert call_path._remote_allowed.get() is False
