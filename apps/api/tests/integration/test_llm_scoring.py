"""LLM scoring through the one call path (ADR-0036), its provider played by
`httpx.MockTransport`: no request leaves the test process.

- Consent is checked in three places: registering an LLM scorer, naming one in a policy
  version or a shadow rule, and the worker before each call. Ingest never refuses for
  it, so an opt-out is always stored and its guard decides it; and an answer received
  after a revocation is discarded.
- What is sent is the customer's turns masked whatever `mask_pii` says: a phone and an
  email canary never reach the transport. Opt-outs and bare replies make no request.
- A revoked credential, a host off the allowlist and the day's cap refuse the call before
  anything is sent, with fixed codes, and write no call row; every call that was made
  writes one, whatever its outcome.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import httpx
import pytest
from django.test import override_settings
from django.utils import timezone
from procrastinate.jobs import Job

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version, create_campaign, create_shadow_rule
from intentguard.communications.models import (
    Communication,
    CommunicationStatus,
    LlmCall,
    ShadowAssessment,
)
from intentguard.communications.selectors import calls_today, utc_day_start
from intentguard.communications.services import LLM_QUEUE, IngestRequest, ingest, score_shadow
from intentguard.core.errors import InvalidInputError
from intentguard.decisions.models import Decision
from intentguard.decisions.services import fail_scoring, process_communication
from intentguard.domain.egress import parse_allowlist
from intentguard.experiments.configs import RunSpec
from intentguard.experiments.services.entry_models import entry_model
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import ModelVersionInactiveError, demote
from intentguard.orgs.models import (
    CONSENT_STATEMENT_VERSION,
    EgressConsent,
    Membership,
    Organization,
    ProviderCredential,
)
from intentguard.orgs.selectors import consent_granted
from intentguard.orgs.services import ConsentMissingError, revoke_consent, revoke_credential
from intentguard.scoring.llm import errors
from intentguard.scoring.llm.prompt import PROMPT_VERSION
from intentguard.worker.tasks import SCORING_RETRY, SHADOW_RETRY, safe_error
from support.llm import (
    HOST,
    SECRET,
    Provider,
    answering_with,
    completion,
    consent,
    credential,
    llm_model,
)
from support.models import promoted
from support.windows import day, run_job, versions, waiting, windowed_campaign

# `llm_calls_allowed`: these tests call the service directly, outside any job, so each asks
# for the permit a worker's `llm` job holds (ADR-0036); the default is no call.
pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("llm_enabled", "llm_calls_allowed"),
]

INTERESTED = "Agent: Shall I send the card details? Customer: Yes, send me the details."
# Put together here, so no source line holds them whole.
PHONE_CANARY = "+91 " + "99887" + " 66554"
EMAIL_CANARY = "zorro." + "canary" + "@example.com"


def _deciding_llm(owner: Membership) -> ModelVersion:
    """An LLM scorer with consent, promoted: requests that name it are decided by it."""
    consent(owner)
    return promoted(owner, llm_model(owner, credential(owner)))


def _call(owner: Membership, text: str = INTERESTED, **fields: object) -> Communication:
    return ingest(
        actor=owner,
        request=IngestRequest(
            text=text,
            product_code="gold-card",
            phone=str(fields.pop("phone", "+91 98765 40001")),
            model="acme-llm",
            **fields,  # type: ignore[arg-type]
        ),
    ).communication


# ---- the four consent checks --------------------------------------------------------------


def test_registering_an_llm_scorer_needs_consent(owner: Membership) -> None:
    chosen = credential(owner)

    with pytest.raises(ConsentMissingError):
        llm_model(owner, chosen)
    consent(owner)
    model = llm_model(owner, chosen)

    assert (model.family, model.kind, model.status) == ("llm", "llm", "candidate")
    assert model.credential_id == chosen.pk and model.config["prompt_version"] == PROMPT_VERSION
    assert model.llm == {
        "provider": "openai_compatible",
        "host": HOST,
        "model": "gpt-test",
        "prompt_version": PROMPT_VERSION,
        "credential_id": str(chosen.pk),
    }


def test_a_policy_version_and_a_shadow_rule_naming_one_need_consent(
    owner: Membership, product: Product
) -> None:
    model = _deciding_llm(owner)
    campaign = create_campaign(actor=owner, product=product, name="LLM trial")
    revoke_consent(actor=owner, host=HOST)

    with pytest.raises(ConsentMissingError):
        add_policy_version(campaign=campaign, created_by=owner.user, model_version_id=model.pk)
    with pytest.raises(ConsentMissingError):
        create_shadow_rule(actor=owner, campaign=campaign, model_version_id=model.pk)
    consent(owner)
    assert (
        add_policy_version(
            campaign=campaign, created_by=owner.user, model_version_id=model.pk
        ).model_version_id
        == model.pk
    )


def test_ingest_stores_whatever_consent_says_and_the_guard_decides_an_opt_out(
    owner: Membership, product: Product, provider: Provider
) -> None:
    """Consent revoked, a campaign whose policy names the LLM scorer still takes a
    customer's opt-out: it is stored, and its guard decides it (`to_stop`) without any
    call. A text the model must judge is stored too, and its job refuses the call."""
    model = _deciding_llm(owner)
    campaign = create_campaign(actor=owner, product=product, name="LLM campaign")
    add_policy_version(campaign=campaign, created_by=owner.user, model_version_id=model.pk)
    revoke_consent(actor=owner, host=HOST)
    opt_out = ingest(
        actor=owner,
        request=IngestRequest(
            text="Agent: May I tell you more? Customer: No. Stop calling me, do not contact me.",
            campaign_id=campaign.pk,
            phone="+91 98765 40031",
        ),
    ).communication
    judged = ingest(
        actor=owner,
        request=IngestRequest(text=INTERESTED, campaign_id=campaign.pk, phone="+91 98765 40032"),
    ).communication

    stopped = process_communication(opt_out.pk)
    with pytest.raises(errors.LlmConsentMissingError):
        process_communication(judged.pk)

    assert stopped.assessment is not None and stopped.assessment.guard == "opt_out"
    assert stopped.decision is not None and stopped.decision.to_stop is True
    assert opt_out.requested_model_version_id == judged.requested_model_version_id == model.pk
    assert provider.requests == [] and not LlmCall.objects.exists()


def test_the_worker_checks_consent_before_each_call(
    owner: Membership, product: Product, provider: Provider
) -> None:
    """Consent stood at ingest and was revoked before the job ran: nothing is sent, no
    call row is written, and the call settles failed with the fixed code, not retried."""
    _deciding_llm(owner)
    communication = _call(owner)
    revoke_consent(actor=owner, host=HOST)

    with pytest.raises(errors.LlmConsentMissingError) as refused:
        process_communication(communication.pk)
    fail_scoring(communication.pk, safe_error(refused.value))

    assert provider.requests == [] and not LlmCall.objects.exists()
    communication.refresh_from_db()
    assert communication.status == CommunicationStatus.FAILED
    assert communication.error == "llm_consent_missing"
    assert SCORING_RETRY.get_retry_decision(exception=refused.value, job=_job(0)) is None


# ---- what is sent --------------------------------------------------------------------------


def test_an_llm_decides_from_its_probabilities_with_grounded_evidence(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _deciding_llm(owner)
    communication = _call(owner)

    outcome = process_communication(communication.pk)

    assert outcome.status == "scored" and outcome.assessment is not None
    assessment = outcome.assessment
    assert assessment.model_version_id == model.pk
    assert assessment.score == pytest.approx(0.8 + 0.5 * 0.1)
    assert assessment.evidence_structure["schema_version"] == 3
    llm = assessment.evidence_structure["llm"]
    assert llm["grounded"] is True and llm["quote_count"] == 1 and llm["dropped_quotes"] == 1
    assert llm["provider_model"] == "gpt-test" and llm["truncated"] is False
    shown = Communication.objects.get(pk=communication.pk).assessments.get().evidence
    assert shown.llm is not None and shown.llm.quotes == ["send me the details"]
    assert shown.llm.rationale == "The customer asked for the details."
    assert Decision.objects.filter(scored_communication_id=communication.pk).exists()
    (row,) = LlmCall.objects.all()
    assert (row.purpose, row.outcome, row.status_code) == ("scoring", "ok", 200)
    assert (row.communication_id, row.model_version_id) == (communication.pk, model.pk)
    assert (row.input_tokens, row.output_tokens) == (50, 20)
    used = ProviderCredential.objects.get()
    assert used.last_used_at is not None and used.last_error_code == ""
    (request,) = provider.requests
    assert request.headers["Authorization"] == f"Bearer {SECRET}"
    assert provider.transcripts() == ["Customer: Yes, send me the details."]


def test_phones_and_emails_never_reach_the_transport(
    owner: Membership, product: Product, provider: Provider
) -> None:
    """The organization does not mask (`mask_pii` off): the call masks all the same,
    the stored identifiers included, written as the matcher would not read them."""
    assert Organization.objects.get(pk=owner.org_id).mask_pii is False
    _deciding_llm(owner)
    spaced = " ".join(PHONE_CANARY.replace(" ", "").removeprefix("+91"))
    text = (
        f"Agent: How can we reach you? Customer: Call me on {PHONE_CANARY}, or {spaced}, "
        f"or write to {EMAIL_CANARY}. Yes, send me the details."
    )
    communication = _call(owner, text, phone=PHONE_CANARY, email=EMAIL_CANARY)
    assert communication.text is not None and EMAIL_CANARY in communication.text

    process_communication(communication.pk)

    sent = provider.sent_text()
    digits = PHONE_CANARY.replace(" ", "")
    assert provider.requests
    for canary in (PHONE_CANARY, digits, digits.removeprefix("+91"), spaced, EMAIL_CANARY):
        assert canary not in sent, canary
    assert "[phone]" in sent and "[email]" in sent


def test_the_provider_is_sent_the_stricter_masking_whatever_is_stored(
    owner: Membership, product: Product, provider: Provider
) -> None:
    """`mask_pii` on stores the conservative profile: what a phone matcher or a keyword
    finds, nothing else, so a reviewer still reads a rate list and number words as said.
    The call masks the egress profile on top, so the same words reach no provider
    (ADR-0036)."""
    Organization.objects.filter(pk=owner.org_id).update(mask_pii=True)
    owner.org.refresh_from_db()
    _deciding_llm(owner)
    text = (
        "Agent: Anything else? Customer: Yes, send me the details. Our FD rates are "
        "7.5, 7.75, 8.0, 8.25 percent; reach me at nine eight seven six five four three "
        "two one zero, or jane dot doe at the rate gmail dot com."
    )
    communication = _call(owner, text)
    assert communication.masked and communication.text is not None
    assert "7.75" in communication.text and "nine eight seven six" in communication.text

    process_communication(communication.pk)

    sent = provider.transcripts()[0]
    assert sent == (
        "Customer: Yes, send me the details. Our FD rates are [number] percent; "
        "reach me at [code], or [email]."
    )


@pytest.mark.parametrize(
    "text",
    [
        "Agent: Any interest? Customer: Please stop calling me, take me off your list.",
        "Agent: Can you hear me? Customer: Yes.",
    ],
)
def test_opt_outs_and_bare_replies_make_no_request(
    owner: Membership, product: Product, provider: Provider, text: str
) -> None:
    _deciding_llm(owner)

    outcome = process_communication(_call(owner, text).pk)

    assert outcome.status == "scored" and outcome.assessment is not None
    assert outcome.assessment.guard in {"opt_out", "bare_reply"}
    assert provider.requests == [] and not LlmCall.objects.exists()
    if outcome.assessment.guard == "opt_out":
        assert outcome.assessment.score == 0.15


def test_a_long_transcript_is_cut_and_says_so(
    owner: Membership, product: Product, provider: Provider
) -> None:
    _deciding_llm(owner)
    text = "Agent: Hello. Customer: Yes, send me the details. " + "really " * 3000

    outcome = process_communication(_call(owner, text).pk)

    assert outcome.assessment is not None
    assert outcome.assessment.evidence_structure["llm"]["truncated"] is True
    sent = provider.transcripts()[0]
    assert "characters left out" in sent and len(sent) <= 12_000 + 60
    assert sent.startswith("Customer: Yes, send me the details.")


# ---- refusals before the call --------------------------------------------------------------


def test_a_revoked_credential_sends_nothing(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _deciding_llm(owner)
    communication = _call(owner)
    assert model.credential_id is not None
    revoke_credential(actor=owner, credential_id=model.credential_id)

    with pytest.raises(errors.LlmCredentialRevokedError) as refused:
        process_communication(communication.pk)

    assert safe_error(refused.value) == "llm_credential_revoked"
    assert provider.requests == [] and not LlmCall.objects.exists()
    revoked = ProviderCredential.objects.get()
    assert revoked.status == "revoked" and revoked.ciphertext == "" and revoked.key_id == ""


def test_a_host_the_operator_removed_sends_nothing(
    owner: Membership, product: Product, provider: Provider
) -> None:
    _deciding_llm(owner)
    communication = _call(owner)

    with (
        override_settings(LLM_ALLOWED_HOSTS=parse_allowlist(["api.openai.com:443"])),
        pytest.raises(errors.LlmHostNotAllowedError),
    ):
        process_communication(communication.pk)

    assert provider.requests == []


def test_without_keys_nothing_is_sent_even_to_a_keyless_endpoint(
    owner: Membership, product: Product, provider: Provider
) -> None:
    consent(owner)
    promoted(owner, llm_model(owner, credential(owner, secret="")))
    communication = _call(owner)

    with override_settings(CREDENTIALS_KEYS=[]), pytest.raises(errors.LlmUnavailableError) as off:
        process_communication(communication.pk)

    assert safe_error(off.value) == "llm_unavailable"
    assert provider.requests == [] and not LlmCall.objects.exists()


def test_the_daily_cap_counts_calls_per_credential_and_utc_day(
    owner: Membership, product: Product, provider: Provider
) -> None:
    consent(owner)
    model = promoted(owner, llm_model(owner, credential(owner, cap=1)))
    first, second = _call(owner), _call(owner, phone="+91 98765 40002")

    process_communication(first.pk)
    with pytest.raises(errors.LlmDailyCapReachedError) as refused:
        process_communication(second.pk)

    assert len(provider.requests) == 1 and LlmCall.objects.count() == 1
    assert SCORING_RETRY.get_retry_decision(exception=refused.value, job=_job(0)) is None
    # The count starts again at midnight UTC.
    assert model.credential_id is not None
    tomorrow = utc_day_start(timezone.now()) + timedelta(days=1)
    assert calls_today(model.credential_id, timezone.now()) == 1
    assert calls_today(model.credential_id, tomorrow) == 0


# ---- every outcome writes its row ----------------------------------------------------------


def _timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("timed out", request=request)


OUTCOMES = {
    "invalid_output": (
        lambda request: httpx.Response(200, json=completion("{not json")),
        errors.LlmInvalidOutputError,
    ),
    "refused": (
        lambda request: httpx.Response(200, json=completion("", refusal="I cannot.")),
        errors.LlmProviderRefusalError,
    ),
    "rate_limited": (
        lambda request: httpx.Response(429, headers={"Retry-After": "30"}),
        errors.LlmRateLimitedError,
    ),
    "auth": (lambda request: httpx.Response(401), errors.LlmAuthError),
    "timeout": (_timeout, errors.LlmTimeoutError),
    "error": (lambda request: httpx.Response(502), errors.LlmProviderError),
}


@pytest.mark.parametrize("outcome", sorted(OUTCOMES))
def test_a_call_row_for_every_outcome(
    owner: Membership, product: Product, provider: Provider, outcome: str
) -> None:
    handler, error = OUTCOMES[outcome]
    _deciding_llm(owner)
    communication = _call(owner)

    with answering_with(provider, handler), pytest.raises(error) as failed:
        process_communication(communication.pk)

    (row,) = LlmCall.objects.all()
    assert row.outcome == outcome and row.purpose == "scoring"
    assert safe_error(failed.value) == f"llm_{outcome}"
    assert ProviderCredential.objects.get().last_error_code == f"llm_{outcome}"
    assert not Decision.objects.exists()
    decision = SCORING_RETRY.get_retry_decision(exception=failed.value, job=_job(0))
    if outcome in {"auth", "refused"}:
        assert decision is None  # running again cannot fix it
    else:
        assert decision is not None
    if outcome == "invalid_output":  # once, and no more
        assert SCORING_RETRY.get_retry_decision(exception=failed.value, job=_job(1)) is None
    if outcome == "rate_limited":
        assert decision is not None and decision.retry_at is not None
        wait = (decision.retry_at - timezone.now()).total_seconds()
        assert 25 <= wait <= 30


@pytest.mark.parametrize("older", [1, CONSENT_STATEMENT_VERSION - 1])
def test_a_consent_counts_only_for_the_current_statement(
    owner: Membership, product: Product, provider: Provider, older: int
) -> None:
    """A consent granted under an older statement (version 1, and version 2 before the
    statement said plainly that masking is best-effort) no longer stands: calls to the
    host are refused until an owner consents to the current one."""
    model = _deciding_llm(owner)
    communication = _call(owner)
    EgressConsent.objects.create(
        org=owner.org,
        host=HOST,
        provider="openai_compatible",
        action="granted",
        statement_version=older,
        actor=owner.user,
    )

    assert not consent_granted(owner.org_id, HOST)
    with pytest.raises(errors.LlmConsentMissingError):
        process_communication(communication.pk)
    with pytest.raises(ConsentMissingError):
        llm_model(owner, credential(owner, label="second"), name="other-llm")
    consent(owner)
    assert consent_granted(owner.org_id, HOST)
    assert process_communication(communication.pk).assessment is not None
    assert model.pk == LlmCall.objects.get().model_version_id


def test_the_last_run_gives_up_whatever_the_provider_says(owner: Membership) -> None:
    exc = errors.LlmRateLimitedError(retry_after=5.0)

    assert SCORING_RETRY.get_retry_decision(exception=exc, job=_job(3)) is None


def test_a_version_demoted_since_ingest_sends_nothing(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _deciding_llm(owner)
    communication = _call(owner)
    demote(actor=owner, model_version_id=model.pk, reason="Taken back to shadow it more.")

    with pytest.raises(ModelVersionInactiveError):
        process_communication(communication.pk)

    assert provider.requests == []


# ---- shadow --------------------------------------------------------------------------------


def _shadowed(owner: Membership, product: Product) -> tuple[Campaign, ModelVersion]:
    consent(owner)
    model = llm_model(owner, credential(owner))  # a candidate: it never decides
    campaign = create_campaign(actor=owner, product=product, name="Shadowed")
    create_shadow_rule(actor=owner, campaign=campaign, model_version_id=model.pk)
    return campaign, model


def _shadow_call(owner: Membership, campaign: Campaign) -> Communication:
    return ingest(
        actor=owner,
        request=IngestRequest(text=INTERESTED, campaign_id=campaign.pk, phone="+91 98765 40003"),
    ).communication


def test_a_shadowed_llm_scores_beside_the_model_that_decides(
    owner: Membership, product: Product, provider: Provider
) -> None:
    campaign, model = _shadowed(owner, product)
    communication = _shadow_call(owner, campaign)
    process_communication(communication.pk)  # the baseline decides; no request
    assert provider.requests == []

    assert score_shadow(communication.pk, model.pk) == "scored"

    shadow = ShadowAssessment.objects.get(model_version=model)
    assert shadow.evidence_structure["schema_version"] == 3
    assert shadow.evidence.llm is not None and shadow.evidence.llm.grounded
    (row,) = LlmCall.objects.all()
    assert (row.purpose, row.outcome, row.communication_id) == ("shadow", "ok", communication.pk)


def test_a_revoked_consent_refuses_the_next_shadow_call(
    owner: Membership, product: Product, provider: Provider
) -> None:
    campaign, model = _shadowed(owner, product)
    communication = _shadow_call(owner, campaign)
    process_communication(communication.pk)
    revoke_consent(actor=owner, host=HOST)

    with pytest.raises(errors.LlmConsentMissingError) as refused:
        score_shadow(communication.pk, model.pk)

    assert provider.requests == [] and not ShadowAssessment.objects.exists()
    assert SHADOW_RETRY.get_retry_decision(exception=refused.value, job=_job(0)) is None


def _job(attempts: int) -> Job:
    return Job(
        id=1,
        queue="scoring",
        lock=None,
        queueing_lock=None,
        task_name="score_communication",
        task_kwargs={"communication_id": str(uuid.uuid4())},
        attempts=attempts,
    )


def test_run_experiment_refuses_an_llm_scorer_with_a_clear_message(owner: Membership) -> None:
    consent(owner)
    llm_model(owner, credential(owner))

    with pytest.raises(InvalidInputError, match="LLM scorers are not run by run_experiment yet"):
        entry_model(RunSpec(model="acme-llm", version="v1", split="val"), owner.org, source="c")


# ---- a windowed campaign ----------------------------------------------------------------------


def _windowed_call(
    owner: Membership, campaign: Campaign, text: str, *, channel: str, key: str
) -> Communication:
    return ingest(
        actor=owner,
        request=IngestRequest(
            text=text,
            campaign_id=campaign.pk,
            channel=channel,
            event_time=day(11, 3 if channel == "call" else 4),
            phone="+91 98765 47001",
            idempotency_key=key,
            model="acme-llm",
        ),
    ).communication


def test_llm_inputs_fuse_in_a_monthly_window(
    owner: Membership, product: Product, provider: Provider
) -> None:
    _deciding_llm(owner)
    campaign = windowed_campaign(owner, product, "monthly")
    call = _windowed_call(
        owner, campaign, "Customer: Yes, send me the details.", channel="call", key="a"
    )
    email = _windowed_call(
        owner,
        campaign,
        "Customer: I read it, sounds good, send me the details.",
        channel="email",
        key="b",
    )

    run_job(call, queue=LLM_QUEUE)
    run_job(email, queue=LLM_QUEUE)

    newest = versions(campaign)[-1]
    assert {i.channel for i in newest.inputs.all()} == {"call", "email"}
    assert LlmCall.objects.count() == 2


def test_a_refusal_in_a_window_fails_at_once_and_the_window_waits(
    owner: Membership, product: Product, provider: Provider
) -> None:
    _deciding_llm(owner)
    campaign = windowed_campaign(owner, product, "monthly")
    refused = _windowed_call(
        owner, campaign, "Customer: Yes, send me the details.", channel="call", key="c"
    )
    revoke_consent(actor=owner, host=HOST)

    with pytest.raises(errors.LlmConsentMissingError):
        run_job(refused, queue=LLM_QUEUE)  # the first run: no retry follows a refusal

    refused.refresh_from_db()
    assert refused.status == CommunicationStatus.FAILED and refused.error == "llm_consent_missing"
    assert waiting(campaign) and provider.requests == []
