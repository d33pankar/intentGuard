"""The model version ingest settles is the one that scores (ADR-0030).

Ingest stores the version it resolved (`requested_model_version`: the request's model,
else the campaign's current policy's, else the default), and the job scores with
exactly that version: once it is no longer active the job fails with a fixed message,
and never falls back to another version of the name. The guards decide an opt-out and
a bare reply without the model (ADR-0012); a model-judged decision holds its version
active (`FOR SHARE`) until it commits, so a demotion waits for it or fails it."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from botocore.exceptions import EndpointConnectionError
from django.db import connection
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.accounts.models import User
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version_for
from intentguard.communications.models import Assessment, Communication
from intentguard.communications.services import (
    BatchDefaults,
    IngestRequest,
    create_batch,
    ingest,
)
from intentguard.core.errors import InvalidInputError
from intentguard.core.objects import delete_object, get_object
from intentguard.decisions.models import Decision
from intentguard.decisions.services import ProcessOutcome, process_communication
from intentguard.domain.batch_files import RecordFields
from intentguard.domain.labels import Label
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import (
    ModelUnavailableError,
    ModelVersionInactiveError,
    ModelVersionNotVisibleError,
    artifact_key,
    demote,
    fetch_bundle,
    serving,
    sync_registry,
)
from intentguard.modelregistry.services import artifacts as artifact_service
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_organization
from intentguard.scoring import artifacts, registry
from intentguard.scoring.pipeline import BARE_REPLY_SCORE, OPT_OUT_SCORE_CAP
from intentguard.worker.tasks import safe_error
from support.batches import drain, record
from support.models import candidate, promoted
from support.worker import run_until_settled

if TYPE_CHECKING:
    from conftest import Race, RenderedLogs

pytestmark = pytest.mark.django_db

CALL = "Agent: Calling about the card. Customer: Yes please, send me the details."
OPT_OUT = "Agent: Calling about the card. Customer: Stop calling me. Do not contact me again."
BARE = "Agent: Can you hear me? Customer: Yes."
DEMOTION = "Rolled back while a newer version is measured."
INACTIVE = "ModelVersionInactiveError: The model version chosen at ingest is no longer active"
UNAVAILABLE = "ModelUnavailableError: The model's bundle could not be loaded"


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A model cache of the test's own, no bundle scorer left from another test, and the
    built-ins' rows (a transactional test's flush drops them)."""
    folder = tmp_path / "model-cache"
    monkeypatch.setattr(artifacts, "_cache_dir", folder)
    registry.forget_bundle_scorers()
    sync_registry()
    return folder


def _member(owner: Membership) -> Membership:
    """The owner read again: each racing thread gets objects of its own."""
    return Membership.objects.select_related("org", "user").get(pk=owner.pk)


def _ingest(
    owner: Membership, phone: str, *, text: str = CALL, model: str | None = None
) -> Communication:
    request = IngestRequest(text=text, product_code="gold-card", phone=phone, model=model)
    return ingest(actor=owner, request=request).communication


def _loads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The versions whose scorers the jobs load from here on."""
    loaded: list[str] = []
    real = artifact_service.scorer_for

    def counting(model: ModelVersion, prompt_style: str | None = None) -> object:
        loaded.append(model.version)
        return real(model, prompt_style)

    monkeypatch.setattr(serving, "scorer_for", counting)
    return loaded


# ---- what ingest settles -----------------------------------------------------------------


def test_ingest_settles_the_requested_version_else_the_policys_else_the_default(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = promoted(owner, candidate(owner, tmp_path))
    default = ModelVersion.objects.get(is_default=True)
    campaign = Campaign.objects.get(product=product, is_default=True)

    by_default = _ingest(owner, "9100000001")
    named = _ingest(owner, "9100000002", model="acme-tfidf")
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    by_policy = _ingest(owner, "9100000003")
    overridden = _ingest(owner, "9100000004", model="baseline")

    assert [
        (call.requested_model, call.requested_model_version_id)
        for call in (by_default, named, by_policy, overridden)
    ] == [
        ("baseline", default.pk),
        ("acme-tfidf", model.pk),
        ("acme-tfidf", model.pk),
        ("baseline", default.pk),
    ]
    for call in (named, by_policy):
        outcome = process_communication(call.pk)
        assert outcome.assessment is not None and outcome.assessment.model_version_id == model.pk


def test_a_batch_record_settles_its_version_as_a_single_upload_does(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = promoted(owner, candidate(owner, tmp_path))
    default = ModelVersion.objects.get(is_default=True)
    batch = create_batch(
        actor=owner,
        defaults=BatchDefaults(model="acme-tfidf"),
        records=[RecordFields.model_validate(r) for r in (record(1), record(2, model="baseline"))],
        finalize=True,
    )

    drain(batch)

    settled = set(
        Communication.objects.filter(batch=batch).values_list(
            "requested_model", "requested_model_version_id"
        )
    )
    assert settled == {("acme-tfidf", model.pk), ("baseline", default.pk)}


# ---- the settled version scores, or the job fails ----------------------------------------


@pytest.mark.parametrize("chosen_by", ["request", "policy"])
def test_a_new_version_of_the_name_never_scores_a_call_settled_on_the_old_one(
    owner: Membership,
    product: Product,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    chosen_by: str,
) -> None:
    """The upgrade ADR-0030 describes, between ingest and scoring: the campaign moves to
    the default, v1 is demoted and v2 of the same name promoted. The call settled on v1
    fails; v2, which no one chose for it, is never loaded."""
    campaign = Campaign.objects.get(product=product, is_default=True)
    v1 = promoted(owner, candidate(owner, tmp_path, version="v1"))
    if chosen_by == "policy":
        add_policy_version_for(actor=owner, campaign=campaign, model_version_id=v1.pk)
    queued = _ingest(owner, "9100000011", model="acme-tfidf" if chosen_by == "request" else None)
    assert queued.requested_model_version_id == v1.pk

    add_policy_version_for(actor=owner, campaign=campaign)
    demote(actor=owner, model_version_id=v1.pk, reason=DEMOTION)
    v2 = promoted(owner, candidate(owner, tmp_path, version="v2"))
    loaded = _loads(monkeypatch)

    with pytest.raises(ModelVersionInactiveError) as failed:
        process_communication(queued.pk)

    assert safe_error(failed.value) == INACTIVE
    assert loaded == []
    assert not Assessment.objects.filter(communication_id=queued.pk).exists()
    after = _ingest(owner, "9100000012", model="acme-tfidf")  # a new call settles on v2
    assert after.requested_model_version_id == v2.pk


def test_a_call_from_before_the_pin_resolves_its_models_name(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = promoted(owner, candidate(owner, tmp_path))
    call = _ingest(owner, "9100000021", model="acme-tfidf")
    Communication.objects.filter(pk=call.pk).update(requested_model_version=None)

    outcome = process_communication(call.pk)

    assert outcome.assessment is not None and outcome.assessment.model_version_id == model.pk


@pytest.mark.django_db(transaction=True)
def test_a_demoted_versions_queued_call_fails_after_its_retries(
    owner: Membership, product: Product, tmp_path: Path, clean_queue: None
) -> None:
    """Every run fails the same way, and the last stores the fixed message: the type
    and its title, never a path, a bucket or an id."""
    model = promoted(owner, candidate(owner, tmp_path))
    call = _ingest(owner, "9100000031", model="acme-tfidf")
    demote(actor=owner, model_version_id=model.pk, reason=DEMOTION)
    job_id = ProcrastinateJob.objects.get(args={"communication_id": str(call.pk)}).pk

    assert run_until_settled(job_id) == "failed"

    failed = Communication.objects.get(pk=call.pk)
    assert (failed.status, failed.error) == ("failed", INACTIVE)
    assert not Decision.objects.filter(customer_id=call.customer_id).exists()


# ---- guards before models (ADR-0012) -----------------------------------------------------


def test_an_opt_out_is_decided_when_its_settled_version_was_demoted(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = promoted(owner, candidate(owner, tmp_path))
    call = _ingest(owner, "9100000041", text=OPT_OUT, model="acme-tfidf")
    demote(actor=owner, model_version_id=model.pk, reason=DEMOTION)

    outcome = process_communication(call.pk)

    assert outcome.assessment is not None and outcome.decision is not None
    assert (outcome.assessment.guard, outcome.assessment.score) == ("opt_out", OPT_OUT_SCORE_CAP)
    assert outcome.decision.engine_resolution == "Not interested"


def test_the_guards_decide_when_the_bundle_cannot_be_loaded(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    """The store lost the bundle: an opt-out and a bare reply are decided all the same,
    and only the text the model must judge fails, with a fixed message."""
    model = promoted(owner, candidate(owner, tmp_path))
    opt_out = _ingest(owner, "9100000051", text=OPT_OUT, model="acme-tfidf")
    bare = _ingest(owner, "9100000052", text=BARE, model="acme-tfidf")
    judged = _ingest(owner, "9100000053", model="acme-tfidf")
    delete_object(artifact_key(model))

    decided = process_communication(opt_out.pk).assessment
    assert decided is not None and decided.score == OPT_OUT_SCORE_CAP
    assert decided.label == Label.DISENGAGED
    reviewed = process_communication(bare.pk).assessment
    assert reviewed is not None and reviewed.score == BARE_REPLY_SCORE
    with pytest.raises(ModelUnavailableError) as failed:
        process_communication(judged.pk)
    assert safe_error(failed.value) == UNAVAILABLE


def test_the_guards_decide_when_a_built_in_cannot_be_loaded(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    rendered_logs: RenderedLogs,
) -> None:
    """A built-in whose files cannot be fetched or opened (the zero-shot model's
    download failing, say) is a model that cannot be loaded, like a missing bundle."""
    opt_out = _ingest(owner, "9100000056", text=OPT_OUT)
    judged = _ingest(owner, "9100000057")

    def unavailable(model: ModelVersion, prompt_style: str | None = None) -> object:
        raise ConnectionRefusedError("https://huggingface.co/... refused")

    monkeypatch.setattr(serving, "scorer_for", unavailable)

    decided = process_communication(opt_out.pk).assessment
    assert decided is not None and decided.score == OPT_OUT_SCORE_CAP
    with pytest.raises(ModelUnavailableError) as failed:
        process_communication(judged.pk)
    assert safe_error(failed.value) == UNAVAILABLE
    logged = rendered_logs.named("model_load_failed")
    assert {event["error_type"] for event in logged} == {"ConnectionRefusedError"}
    assert "huggingface" not in rendered_logs.text


# ---- a demotion while a job scores (the in-flight fence) ----------------------------------


@pytest.mark.parametrize("settled", [True, False])
def test_a_version_demoted_while_its_job_scores_fails_the_job(
    owner: Membership,
    product: Product,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    settled: bool,
) -> None:
    """The scorer is loaded, then the version is demoted before the decision is written:
    the write transaction reads the version under its share lock and refuses. A call
    from before the pin (`settled` false) is fenced the same way."""
    model = promoted(owner, candidate(owner, tmp_path))
    call = _ingest(owner, "9100000061", model="acme-tfidf")
    if not settled:
        Communication.objects.filter(pk=call.pk).update(requested_model_version=None)
    real = artifact_service.scorer_for

    def demoted_after_loading(found: ModelVersion, prompt_style: str | None = None) -> object:
        loaded = real(found, prompt_style)
        demote(actor=owner, model_version_id=model.pk, reason=DEMOTION)
        return loaded

    monkeypatch.setattr(serving, "scorer_for", demoted_after_loading)

    with pytest.raises(ModelVersionInactiveError):
        process_communication(call.pk)

    assert ModelVersion.objects.get(pk=model.pk).status == "candidate"
    assert not Assessment.objects.filter(communication_id=call.pk).exists()
    assert Communication.objects.get(pk=call.pk).status == "pending"


@pytest.mark.django_db(transaction=True)
def test_a_demotion_waits_for_the_job_that_holds_the_version(
    owner: Membership,
    product: Product,
    tmp_path: Path,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
    *,
    clean_queue: None,
) -> None:
    """The job holds the version (its shared turn and its row) while it writes its
    decision; the demotion waits for the job to commit, then demotes: the decision was
    made by an active version."""
    model = promoted(owner, candidate(owner, tmp_path))
    call = _ingest(owner, "9100000071", model="acme-tfidf")
    real_hold = model_services.hold_active

    def hold_then_write(found: ModelVersion) -> None:
        real_hold(found)
        race.hold()

    monkeypatch.setattr(model_services, "hold_active", hold_then_write)

    outcomes = race.run(
        lambda: process_communication(call.pk),
        lambda: demote(actor=_member(owner), model_version_id=model.pk, reason=DEMOTION),
        in_turn=True,
    )

    assert race.lock_waits == 1
    scored, demoted = outcomes
    assert isinstance(scored, ProcessOutcome) and scored.status == "scored"
    assert scored.assessment is not None and scored.assessment.model_version_id == model.pk
    assert isinstance(demoted, ModelVersion) and demoted.status == "candidate"


@pytest.mark.django_db(transaction=True)
def test_a_job_that_comes_after_a_waiting_demotion_waits_behind_it(
    owner: Membership,
    product: Product,
    tmp_path: Path,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
    *,
    clean_queue: None,
) -> None:
    """The version's queue is fair: one job holds the version, a demotion waits for it,
    and a second job that arrives after the demotion waits behind the demotion instead
    of sharing the version with the first. So a stream of jobs never starves a
    demotion, and the second job, scored by then, finds its version demoted and fails.
    (With row locks alone the second job would share at once and decide.)"""
    model = promoted(owner, candidate(owner, tmp_path))
    first = _ingest(owner, "9100000072", model="acme-tfidf")
    late = _ingest(owner, "9100000073", model="acme-tfidf")
    real_hold = model_services.hold_active
    holders: list[str] = []

    def first_one_holds(found: ModelVersion) -> None:
        real_hold(found)
        if not holders:
            holders.append("first")
            race.hold()

    monkeypatch.setattr(model_services, "hold_active", first_one_holds)

    outcomes = race.run(
        lambda: process_communication(first.pk),
        lambda: demote(actor=_member(owner), model_version_id=model.pk, reason=DEMOTION),
        lambda: process_communication(late.pk),
        in_turn=True,
    )

    assert (race.held, race.lock_waits) == (1, 2)  # the demotion and the late job waited
    scored, demoted, refused = outcomes
    assert isinstance(scored, ProcessOutcome) and scored.status == "scored"
    assert isinstance(demoted, ModelVersion) and demoted.status == "candidate"
    assert isinstance(refused, ModelVersionInactiveError)
    assert not Assessment.objects.filter(communication_id=late.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_a_decision_a_demotion_and_a_policy_version_never_wait_in_a_circle(
    owner: Membership,
    product: Product,
    tmp_path: Path,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
    *,
    clean_queue: None,
) -> None:
    """A decision holds the version's turn, then reaches the campaign (its row's foreign
    key); a demotion queues for the turn; a policy version of that campaign arrives
    after it. Were the policy to lock the campaign before queueing for the version, it
    would wait behind the demotion, the demotion for the decision and the decision for
    the policy's campaign: a circle PostgreSQL breaks only after `deadlock_timeout`.
    The policy takes the version first, so the three settle at once."""
    model = promoted(owner, candidate(owner, tmp_path))
    campaign = Campaign.objects.get(product=product, is_default=True)
    warm = _ingest(owner, "9100000090", model="acme-tfidf")
    process_communication(warm.pk)  # the bundle loaded once, so the race times locks only
    call = _ingest(owner, "9100000091", model="acme-tfidf")
    real_hold = model_services.hold_active

    def hold_then_decide(found: ModelVersion) -> None:
        real_hold(found)
        race.hold()  # the job holds the version's turn, before its decision row

    monkeypatch.setattr(model_services, "hold_active", hold_then_decide)
    started = time.monotonic()

    outcomes = race.run(
        lambda: process_communication(call.pk),
        lambda: demote(actor=_member(owner), model_version_id=model.pk, reason=DEMOTION),
        lambda: add_policy_version_for(
            actor=_member(owner), campaign=campaign, model_version_id=model.pk
        ),
        in_turn=True,
    )

    elapsed = time.monotonic() - started
    assert elapsed < 0.5, f"the three took {elapsed:.2f} s: a lock wait went in a circle"
    assert race.lock_waits == 2  # the demotion, then the policy behind it
    scored, demoted, refused = outcomes
    assert isinstance(scored, ProcessOutcome) and scored.status == "scored"
    assert isinstance(demoted, ModelVersion) and demoted.status == "candidate"
    assert isinstance(refused, InvalidInputError)  # it saw the demotion: not active


def test_a_pin_to_another_organizations_version_fails_the_job_before_any_guard(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    """Only ingest writes the pin, with a version the organization may use. A pin
    written otherwise to another organization's version fails the job at once, an
    opt-out too, so no row of this organization ever names that version."""
    user = User.objects.create_user(email="beta-owner@example.com", password=None)
    beta = create_organization(name="Beta", slug="beta", owner=user)
    beta_owner = Membership.objects.select_related("org", "user").get(org=beta, user=user)
    theirs = promoted(beta_owner, candidate(beta_owner, tmp_path, name="beta-tfidf"))
    calls = [
        _ingest(owner, "9100000081"),
        _ingest(owner, "9100000082", text=OPT_OUT),
    ]
    Communication.objects.filter(pk__in=[c.pk for c in calls]).update(
        requested_model_version=theirs
    )

    for call in calls:
        with pytest.raises(ModelVersionNotVisibleError) as failed:
            process_communication(call.pk)
        assert safe_error(failed.value) == (
            "ModelVersionNotVisibleError: The model version chosen at ingest is not one the"
            " organization may use"
        )
    assert not Assessment.objects.filter(model_version=theirs).exists()


@pytest.mark.django_db(transaction=True)
def test_holding_a_version_outside_a_transaction_is_refused(
    owner: Membership, tmp_path: Path
) -> None:
    """Outside a transaction both locks would end with their statements, holding
    nothing: the helpers refuse instead of pretending."""
    model = promoted(owner, candidate(owner, tmp_path))
    assert not connection.in_atomic_block
    with pytest.raises(RuntimeError, match="until the transaction ends"):
        model_services.hold_active(model)
    with pytest.raises(RuntimeError, match="until the transaction ends"):
        model_services.share_lock_status(model.pk)


# ---- what a fetch that cannot complete tells the API -------------------------------------


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only folder")
def test_an_unwritable_cache_fails_with_a_fixed_message(
    owner: Membership, tmp_path: Path, _cache: Path, rendered_logs: RenderedLogs
) -> None:
    model = candidate(owner, tmp_path)
    _cache.mkdir(parents=True)
    _cache.chmod(0o500)  # the worker cannot make the bundle's folder
    try:
        with pytest.raises(ModelUnavailableError) as failed:
            fetch_bundle(model)
    finally:
        _cache.chmod(0o700)

    assert safe_error(failed.value) == UNAVAILABLE
    [logged] = rendered_logs.named("model_bundle_unavailable")
    assert logged["error_type"] == "PermissionError"
    assert str(_cache) not in rendered_logs.text


def test_an_unreachable_store_fails_with_a_fixed_message(
    owner: Membership, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rendered_logs: RenderedLogs
) -> None:
    model = candidate(owner, tmp_path)
    url = f"http://localstack:4566/bucket/{artifact_key(model)}"

    def unreachable(*args: object, **kwargs: object) -> int:
        raise EndpointConnectionError(endpoint_url=url)

    monkeypatch.setattr(artifact_service, "download_object", unreachable)

    with pytest.raises(ModelUnavailableError) as failed:
        fetch_bundle(model)

    assert safe_error(failed.value) == UNAVAILABLE
    [logged] = rendered_logs.named("model_bundle_unavailable")
    assert logged["error_type"] == "EndpointConnectionError"
    assert "localstack" not in rendered_logs.text and str(model.pk) not in safe_error(failed.value)


def test_a_pipe_in_the_cache_is_replaced_without_blocking(
    owner: Membership, tmp_path: Path, _cache: Path
) -> None:
    """A pipe under the bundle's name would block a reader until a writer came: it is
    opened without blocking, refused as not a regular file, and replaced."""
    model = candidate(owner, tmp_path)
    folder = _cache / "bundles" / model.artifact_sha256
    folder.mkdir(parents=True)
    os.mkfifo(folder / registry.BUNDLE_FILE)
    fetched: list[Path] = []
    thread = threading.Thread(target=lambda: fetched.append(fetch_bundle(model)), daemon=True)

    thread.start()
    thread.join(10)

    assert not thread.is_alive(), "fetching the bundle blocked on the pipe"
    [path] = fetched
    assert path.is_file() and not path.is_fifo()
    assert path.read_bytes() == get_object(artifact_key(model))
