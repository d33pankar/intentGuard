"""Shadow scoring (ADR-0032): a candidate scores a sample of a campaign's live calls
beside the model that decides, and nothing it writes decides.

A scored call queues its shadow jobs in its scoring transaction (committed with it,
rolled back with it, never through Procrastinate's app); each job writes one row per
sampled style and no decision, a second run changes nothing, sampling is stable, a
purged text is skipped (also when the purge lands while the model scores), a disabled
model or a stopped rule scores nothing, a failing candidate leaves the call as its
scoring left it and is logged by type, and a shadow job takes none of the decision
path's locks and holds up nothing that holds them."""

from __future__ import annotations

import math
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from django.db import connection, transaction
from django.utils import timezone
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader, NumberDataPoint
from procrastinate import exceptions as queue_errors
from procrastinate.contrib.django import app
from procrastinate.jobs import Job

from intentguard.accounts.models import User
from intentguard.audit import services as audit_services
from intentguard.catalog import services as catalog_services
from intentguard.catalog.models import Campaign, Product, ShadowRule
from intentguard.catalog.services import add_policy_version, create_campaign, stop_shadow_rule
from intentguard.communications import selectors as communication_selectors
from intentguard.communications import services as communication_services
from intentguard.communications.models import Assessment, Communication, ShadowAssessment
from intentguard.communications.services import (
    IngestRequest,
    ShadowDeferral,
    ingest,
    purge_expired,
    score_shadow,
)
from intentguard.communications.services import shadow as shadow_module
from intentguard.core.db import is_database_error
from intentguard.customers.models import Customer
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import Decision, DecisionInput
from intentguard.decisions.services import process_communication
from intentguard.domain.shadow import evidence_key, job_key, samples_in
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import artifacts as artifact_service
from intentguard.modelregistry.services import queue_for_version, serving, set_status
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_organization
from intentguard.scoring import pipeline, registry
from intentguard.scoring.protocol import NonFiniteScoreError, ScorerError, ScoreResult
from intentguard.worker import tasks
from intentguard.worker.metrics import WorkerMetrics
from support.calibration import calibrate
from support.db import db_fingerprint
from support.models import candidate, promoted
from support.shadow import model_cache, run_shadow_jobs, shadow, shadow_jobs, shadowed_candidate

if TYPE_CHECKING:
    from conftest import Race, RenderedLogs

pytestmark = pytest.mark.django_db

INTERESTED = (
    "Agent: Calling about the card. Customer: Yes please, I'm interested, send the details."
)
OPT_OUT = "Agent: Calling about the card. Customer: Stop calling me. Do not contact me again."
DECISION_TABLES = (
    "decisions_decision",
    "decisions_decisioninput",
    "communications_assessment",
    "decisions_current",
    "customer_campaign_status",
)
LOCK_TIMEOUT = "SET lock_timeout = '3s'"  # a shadow that waited would fail, not hang


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return model_cache(monkeypatch, tmp_path)


def _campaign(product: Product) -> Campaign:
    return Campaign.objects.select_related("org").get(product=product, is_default=True)


def _ingest(owner: Membership, phone: str, text: str = INTERESTED) -> Communication:
    request = IngestRequest(text=text, product_code="gold-card", phone=phone)
    return ingest(actor=owner, request=request).communication


def _scored(owner: Membership, phone: str, text: str = INTERESTED) -> Communication:
    call = _ingest(owner, phone, text)
    assert process_communication(call.pk).status == "scored"
    return Communication.objects.get(pk=call.pk)


class _RefusingConnector:
    """Procrastinate's app connector, as a worker swaps it: any use means a job went
    around the scoring transaction."""

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"the app's connector was used ({name})")


# ---- a shadow row, and no decision ---------------------------------------------------------


def test_a_shadow_row_and_no_decision(owner: Membership, product: Product, tmp_path: Path) -> None:
    model = candidate(owner, tmp_path)  # a candidate: it never decides
    shadow(owner, _campaign(product), model)
    call = _ingest(owner, "+91 98765 47001")

    with app.replace_connector(_RefusingConnector()):  # type: ignore[arg-type]
        outcome = process_communication(call.pk)

    assert outcome.status == "scored" and outcome.shadow == ShadowDeferral(jobs=1)
    [job] = shadow_jobs([call.pk])
    key = job_key(call.pk, model.pk)
    assert (job.queue_name, job.priority, job.lock, job.queueing_lock) == ("shadow", 5, key, key)
    assert job.args == {
        "communication_id": str(call.pk),
        "model_version_id": str(model.pk),
        "prompt_style": "",  # the key names the style a shadow row is unique by (slice 4.11)
    }
    decided = db_fingerprint(*DECISION_TABLES)

    assert run_shadow_jobs([call.pk]) == ["scored"]

    [row] = ShadowAssessment.objects.filter(communication=call)
    assert outcome.assessment is not None and outcome.decision is not None
    assert (row.model_version_id, row.primary_id, row.policy_id, row.org_id) == (
        model.pk,
        outcome.assessment.pk,
        outcome.assessment.policy_id,
        owner.org_id,
    )
    assert (row.prompt_style, row.score_kind, row.calibration_missing) == ("", "raw", False)
    assert db_fingerprint(*DECISION_TABLES) == decided  # nothing a decision reads moved
    assert set(DecisionInput.objects.values_list("assessment_id", flat=True)) == {
        outcome.assessment.pk
    }
    stored = Communication.objects.get(pk=call.pk)
    assert stored.status == "scored" and stored.error == ""
    # Its evidence text sits beside the assessment's, under its own key.
    assert set(stored.evidence_text) == {str(outcome.assessment.pk), evidence_key(row.pk)}
    shown = ShadowAssessment.objects.select_related("communication").get(pk=row.pk).evidence
    assert not shown.redacted and shown.excerpt
    assert [cue.quote for cue in shown.cues] == stored.evidence_text[evidence_key(row.pk)]["quotes"]


def test_a_second_run_changes_nothing(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = candidate(owner, tmp_path)
    shadow(owner, _campaign(product), model)
    call = _scored(owner, "+91 98765 47002")
    assert score_shadow(call.pk, model.pk) == "scored"
    written = db_fingerprint("communications_shadowassessment", "communications_communication")

    assert score_shadow(call.pk, model.pk) == "already_scored"
    # A run that overlapped the first (a worker taken for dead) scores again, and the
    # unique constraint makes its row a no-op: nothing is written, the text included.
    monkeypatch.setattr(communication_selectors, "shadowed_styles", lambda *_: frozenset())
    assert score_shadow(call.pk, model.pk) == "already_scored"

    assert db_fingerprint("communications_shadowassessment", "communications_communication") == (
        written
    )


def test_sampling_is_stable_and_the_job_answers_as_the_deferral_did(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model, rule = shadowed_candidate(owner, _campaign(product), tmp_path, percent=40)
    calls = [_scored(owner, f"+91 98765 48{n:03d}") for n in range(30)]

    expected = {c.pk for c in calls if samples_in(c.pk, rule.pk, 40)}
    queued = {uuid.UUID(str(job.args["communication_id"])) for job in shadow_jobs()}

    assert queued == expected and 0 < len(expected) < len(calls)
    # A scoring job run again finds its call scored and queues nothing more.
    assert process_communication(calls[0].pk).status == "already_scored"
    assert {uuid.UUID(str(job.args["communication_id"])) for job in shadow_jobs()} == expected
    left_out = next(c for c in calls if c.pk not in expected)
    assert score_shadow(left_out.pk, model.pk) == "rule_stopped"  # no rule takes it
    assert set(run_shadow_jobs()) == {"scored"}
    assert set(ShadowAssessment.objects.values_list("communication_id", flat=True)) == expected


def test_only_the_campaigns_own_rules_shadow_it(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    other = create_campaign(actor=owner, product=product, name="Winback")
    shadowed_candidate(owner, other, tmp_path)
    call = _ingest(owner, "+91 98765 47003")

    assert process_communication(call.pk).shadow == ShadowDeferral(jobs=0)
    assert not shadow_jobs().exists()


# ---- what a shadow job skips ---------------------------------------------------------------


def test_purged_text_is_skipped_also_when_the_purge_lands_while_the_model_scores(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    baseline, _ = shadowed_candidate(owner, _campaign(product), tmp_path)
    gone, racing = _scored(owner, "+91 98765 47004"), _scored(owner, "+91 98765 47005")
    Communication.objects.filter(pk=gone.pk).update(text=None, evidence_text={})
    assert score_shadow(gone.pk, baseline.pk) == "text_purged"

    real = pipeline.assess

    def purged_meanwhile(*args: Any, **kwargs: Any) -> pipeline.AssessmentResult:
        result = real(*args, **kwargs)
        Communication.objects.filter(pk=racing.pk).update(
            text=None, evidence_text={}, text_purged_at=timezone.now()
        )
        return result

    monkeypatch.setattr(pipeline, "assess", purged_meanwhile)
    assert score_shadow(racing.pk, baseline.pk) == "text_purged"

    assert not ShadowAssessment.objects.exists()
    assert Communication.objects.get(pk=racing.pk).evidence_text == {}


def test_a_disabled_model_or_a_stopped_rule_scores_nothing(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    disabled, stopped = candidate(owner, tmp_path, name="off"), candidate(owner, tmp_path)
    campaign = _campaign(product)
    shadow(owner, campaign, disabled)
    rule = shadow(owner, campaign, stopped)
    call = _scored(owner, "+91 98765 47006")
    assert shadow_jobs([call.pk]).count() == 2

    set_status(model=disabled, enable=False, reason="Disabled while it is shadowed")
    stop_shadow_rule(actor=owner, campaign=campaign, rule_id=rule.pk)

    assert sorted(run_shadow_jobs([call.pk])) == ["model_disabled", "rule_stopped"]
    assert not ShadowAssessment.objects.exists()


def test_another_organizations_model_is_never_scored(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    """Only a rule writes the job's model, and a rule names a model the organization may
    read; a job naming another's model (written around the services) scores nothing."""
    outsider = User.objects.create_user(email="outsider@example.com", password="x" * 12)
    elsewhere = create_organization(name="Elsewhere", slug="elsewhere", owner=outsider)
    theirs = candidate(Membership.objects.get(org=elsewhere), tmp_path, name="theirs")
    call = _scored(owner, "+91 98765 47007")

    assert score_shadow(call.pk, theirs.pk) == "not_visible"
    assert not ShadowAssessment.objects.exists()


# ---- the policy's score kind ---------------------------------------------------------------


def test_the_label_reads_the_score_the_policy_names_and_says_which(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    baseline = ModelVersion.objects.get(is_default=True)
    calibrate(baseline)
    campaign = _campaign(product)
    add_policy_version(
        campaign=campaign,
        created_by=owner.user,
        score_kind="calibrated",
        model_version_id=baseline.pk,
    )
    uncalibrated, calibrated = candidate(owner, tmp_path, name="raw"), candidate(owner, tmp_path)
    calibrate(calibrated, {"x": [0.0, 1.0], "y": [0.05, 0.15]})
    shadow(owner, campaign, uncalibrated)
    shadow(owner, campaign, calibrated)
    call = _scored(owner, "+91 98765 47008")

    assert sorted(run_shadow_jobs([call.pk])) == ["scored", "scored"]

    missing = ShadowAssessment.objects.get(model_version=uncalibrated)
    assert (missing.score_kind, missing.calibration_missing, missing.calibrated_score) == (
        "raw",
        True,
        None,
    )
    read = ShadowAssessment.objects.get(model_version=calibrated)
    assert (read.score_kind, read.calibration_missing) == ("calibrated", False)
    assert read.calibrated_score is not None and read.score_used == read.calibrated_score
    assert read.label == "DISENGAGED"  # its band read the calibrated score, below 0.4


# ---- failures are the shadow's alone -------------------------------------------------------


# What a Rust tokenizer raises (`pyo3_runtime.PanicException`), message and all.
_Panic: type[BaseException] = type("PanicException", (BaseException,), {})
_Panic.__module__ = "pyo3_runtime"


class _HostileScorer:
    remote = False  # scores in this process (ADR-0036)
    name, version, kind, prompt_style = "hostile", "1", "linear", None

    def __init__(self, failure: BaseException | None = None, score: float = 0.9) -> None:
        self._failure, self._score = failure, score

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        if self._failure is not None:
            raise self._failure
        return ScoreResult(score=self._score, verdict="hostile")


def _context(attempts: int) -> Any:
    return SimpleNamespace(job=SimpleNamespace(id=7, attempts=attempts, queue="shadow"))


def test_a_failing_candidate_leaves_the_call_scored_and_is_logged_by_type(
    owner: Membership,
    product: Product,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rendered_logs: RenderedLogs,
) -> None:
    model = candidate(owner, tmp_path)
    shadow(owner, _campaign(product), model)
    call = _scored(owner, "+91 98765 47009")
    before = db_fingerprint(*DECISION_TABLES, "communications_communication")
    secret = "interested, send the details"
    panicking = _HostileScorer(_Panic(f"Oniguruma gave up on {secret!r}"))
    monkeypatch.setattr(serving, "scorer_for", lambda *_, **__: panicking)

    for attempts, final in ((0, False), (tasks.MAX_RETRIES, True)):
        with pytest.raises(tasks.ShadowScoringFailedError) as failed:
            tasks.shadow_score(_context(attempts), str(call.pk), str(model.pk))
        assert str(failed.value) == "ModelFailedOnTextError" and failed.value.__cause__ is None
        [logged] = rendered_logs.named("shadow_failed")[-1:]
        assert (logged["communication_id"], logged["model_version_id"]) == (
            str(call.pk),
            str(model.pk),
        )
        assert (logged["error_type"], logged["final"]) == ("ModelFailedOnTextError", final)

    assert (
        rendered_logs.lines
        and secret not in rendered_logs.text
        and "Oniguruma" not in (rendered_logs.text)
    )
    assert db_fingerprint(*DECISION_TABLES, "communications_communication") == before
    assert not ShadowAssessment.objects.exists()


def test_a_score_that_is_not_a_number_never_lands_but_an_opt_out_takes_the_cap(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = candidate(owner, tmp_path)
    shadow(owner, _campaign(product), model)
    judged = _scored(owner, "+91 98765 47010")
    opted_out = _scored(owner, "+91 98765 47011", OPT_OUT)
    monkeypatch.setattr(serving, "scorer_for", lambda *_, **__: _HostileScorer(score=math.nan))

    with pytest.raises(NonFiniteScoreError):
        score_shadow(judged.pk, model.pk)
    assert score_shadow(opted_out.pk, model.pk) == "scored"

    [row] = ShadowAssessment.objects.all()
    assert (row.communication_id, row.guard, row.score) == (opted_out.pk, "opt_out", 0.15)
    assert (row.label, row.opt_out_detected) == ("DISENGAGED", True)


REFUSE_SHADOW_JOBS = """
CREATE FUNCTION test_refuse_shadow_jobs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.task_name = 'shadow_score' THEN
    RAISE EXCEPTION 'canceling statement due to statement timeout' USING ERRCODE = '57014';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER test_refuse_shadow_jobs BEFORE INSERT ON procrastinate_jobs
  FOR EACH ROW EXECUTE FUNCTION test_refuse_shadow_jobs();
"""
DROP_REFUSAL = """
DROP TRIGGER IF EXISTS test_refuse_shadow_jobs ON procrastinate_jobs;
DROP FUNCTION IF EXISTS test_refuse_shadow_jobs();
"""


def test_a_database_error_queueing_shadows_never_fails_the_decision(
    owner: Membership, product: Product, tmp_path: Path, rendered_logs: RenderedLogs
) -> None:
    """The database refuses the shadow job's insert (a statement timeout, SQLSTATE 57014):
    Procrastinate's connector raises it wrapped, its savepoint rolls back, and the
    decision commits; the failure is logged by type, SQLSTATE and constraint alone."""
    shadowed_candidate(owner, _campaign(product), tmp_path)
    call = _ingest(owner, "+91 98765 47012")
    with connection.cursor() as cursor:
        cursor.execute(REFUSE_SHADOW_JOBS)  # rolled back with the test's transaction

    outcome = process_communication(call.pk)

    assert outcome.status == "scored" and outcome.shadow == ShadowDeferral(failed=True)
    assert Decision.objects.filter(customer=call.customer).count() == 1
    assert Communication.objects.get(pk=call.pk).status == "scored"
    assert not shadow_jobs([call.pk]).exists()
    [logged] = rendered_logs.named("shadow_defer_failed")
    assert (logged["communication_id"], logged["sqlstate"]) == (str(call.pk), "57014")
    assert logged["error_type"] == "QueryCanceled"
    assert "statement timeout" not in rendered_logs.text


KILL_ON_SHADOW_JOBS = """
CREATE FUNCTION test_kill_on_shadow_jobs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.task_name = 'shadow_score' THEN
    PERFORM pg_terminate_backend(pg_backend_pid());
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER test_kill_on_shadow_jobs BEFORE INSERT ON procrastinate_jobs
  FOR EACH ROW EXECUTE FUNCTION test_kill_on_shadow_jobs();
"""
DROP_KILL = """
DROP TRIGGER IF EXISTS test_kill_on_shadow_jobs ON procrastinate_jobs;
DROP FUNCTION IF EXISTS test_kill_on_shadow_jobs();
"""


@pytest.mark.django_db(transaction=True)
def test_a_connection_lost_while_queueing_fails_the_scoring_job_and_commits_nothing(
    owner: Membership, product: Product, tmp_path: Path, clean_queue: None
) -> None:
    """When the connection dies inside the deferral, the savepoint cannot be rolled back:
    the error goes up, so the scoring job fails and is retried, and nothing of the
    decision is committed (a swallowed error there would make the commit a silent
    rollback, the job a success, and the call pending for good)."""
    shadowed_candidate(owner, _campaign(product), tmp_path)
    call = _ingest(owner, "+91 98765 47022")
    with connection.cursor() as cursor:
        cursor.execute(KILL_ON_SHADOW_JOBS)
    try:
        with pytest.raises(Exception) as failed:
            process_communication(call.pk)
    finally:
        connection.close()
        with connection.cursor() as cursor:
            cursor.execute(DROP_KILL)
    assert is_database_error(failed.value) or isinstance(
        failed.value, queue_errors.ConnectorException
    )
    assert Communication.objects.get(pk=call.pk).status == "pending"
    assert not Decision.objects.filter(customer=call.customer).exists()


def test_a_given_up_shadow_job_settles_nothing(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    """The stalled-job recovery settles what a poison job was for; a shadow job was for
    nothing anyone waits on, so the call stays as its scoring left it."""
    baseline, _ = shadowed_candidate(owner, _campaign(product), tmp_path)
    call = _scored(owner, "+91 98765 47013")
    before = db_fingerprint("communications_communication", *DECISION_TABLES)
    job = Job(
        id=1,
        queue="shadow",
        task_name="shadow_score",
        lock=job_key(call.pk, baseline.pk),
        queueing_lock=job_key(call.pk, baseline.pk),
        task_kwargs={"communication_id": str(call.pk), "model_version_id": str(baseline.pk)},
        attempts=tasks.MAX_RETRIES,
    )

    tasks.settle_abandoned(job)

    assert db_fingerprint("communications_communication", *DECISION_TABLES) == before


def test_shadow_work_is_counted_by_task_queue_status_and_outcome_only(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = InMemoryMetricReader()
    instruments = WorkerMetrics(MeterProvider(metric_readers=[reader]).get_meter("test"))
    monkeypatch.setattr(tasks, "worker_metrics", instruments)
    baseline, _ = shadowed_candidate(owner, _campaign(product), tmp_path)
    call = _ingest(owner, "+91 98765 47014")

    tasks.score_communication(_context(0), str(call.pk))
    [job] = shadow_jobs([call.pk])
    tasks.shadow_score(_context(0), str(call.pk), str(baseline.pk))

    data = reader.get_metrics_data()
    assert data is not None
    points = [
        (dict(point.attributes or {}), point.value)
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == "intentguard.shadow.outcomes"
        for point in metric.data.data_points
        if isinstance(point, NumberDataPoint)
    ]
    assert sorted(points, key=str) == sorted(
        [
            (
                {
                    "task": "score_communication",
                    "queue": "shadow",
                    "status": "succeeded",
                    "outcome": "deferred",
                },
                1,
            ),
            (
                {
                    "task": "shadow_score",
                    "queue": "shadow",
                    "status": "succeeded",
                    "outcome": "scored",
                },
                1,
            ),
        ],
        key=str,
    )
    assert job.priority == 5


# ---- the scoring transaction, and the locks ---------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_the_shadow_job_commits_with_the_scoring_transaction(
    owner: Membership,
    product: Product,
    tmp_path: Path,
    clean_queue: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Held open after it queued its shadow job, the scoring transaction shows the job to
    no other connection; it commits with the decision, and rolls back with it."""
    shadowed_candidate(owner, _campaign(product), tmp_path)
    held, rolled_back = _ingest(owner, "+91 98765 47015"), _ingest(owner, "+91 98765 47016")
    queued, go = threading.Event(), threading.Event()
    real = communication_services.defer_shadow_jobs

    def hold_after_queueing(communication: Communication, assessment: Any) -> ShadowDeferral:
        deferred = real(communication, assessment)
        if communication.pk == rolled_back.pk:
            raise RuntimeError("the decision's write failed after the defer")
        queued.set()
        assert go.wait(10)
        return deferred

    monkeypatch.setattr(communication_services, "defer_shadow_jobs", hold_after_queueing)
    worker = threading.Thread(target=_close_after(lambda: process_communication(held.pk)))
    worker.start()
    try:
        assert queued.wait(10)
        assert not shadow_jobs([held.pk]).exists()  # not committed: no one sees it
    finally:
        go.set()
        worker.join(10)
    assert shadow_jobs([held.pk]).count() == 1
    with pytest.raises(RuntimeError):
        process_communication(rolled_back.pk)
    assert not shadow_jobs([rolled_back.pk]).exists()
    assert Communication.objects.get(pk=rolled_back.pk).status == "pending"


def _close_after(call: Any) -> Any:
    def run() -> None:
        try:
            call()
        finally:
            connection.close()

    return run


@pytest.mark.django_db(transaction=True)
def test_a_shadow_job_takes_none_of_the_decision_paths_locks(
    owner: Membership, product: Product, tmp_path: Path, clean_queue: None
) -> None:
    """Another transaction holds every lock a decision or a demotion takes: both models'
    turns exclusive, their rows, the effective customer, the campaign and its policy. The
    shadow job still writes its row at once (it would fail on the lock timeout if it
    waited for any of them)."""
    model = candidate(owner, tmp_path)
    baseline = ModelVersion.objects.get(is_default=True)
    campaign = _campaign(product)
    shadow(owner, campaign, model)
    call = _scored(owner, "+91 98765 47017")
    holding, done = threading.Event(), threading.Event()

    def hold_everything() -> None:
        try:
            with transaction.atomic():
                for version in (model, baseline):
                    queue_for_version(version.pk, exclusive=True)
                    ModelVersion.objects.select_for_update(no_key=True).get(pk=version.pk)
                decision_services.lock_effective_customer(call.org_id, call.customer_id)
                Campaign.objects.select_for_update().get(pk=campaign.pk)
                holding.set()
                assert done.wait(10)
        finally:
            connection.close()

    holder = threading.Thread(target=hold_everything)
    holder.start()
    try:
        assert holding.wait(10)
        with connection.cursor() as cursor:
            cursor.execute(LOCK_TIMEOUT)
        assert run_shadow_jobs([call.pk]) == ["scored"]
    finally:
        done.set()
        holder.join(10)
    assert ShadowAssessment.objects.filter(communication=call).count() == 1


def _expired(owner: Membership, call: Communication) -> None:
    """The call past a one-day window, so the next purge empties it."""
    org = owner.org
    org.retention_days = 1
    org.save(update_fields=["retention_days"])
    Communication.objects.filter(pk=call.pk).update(created_at=timezone.now().replace(year=2020))


def _held_job(
    monkeypatch: pytest.MonkeyPatch, call: Communication, model: ModelVersion, *, before: bool
) -> tuple[threading.Thread, threading.Event, threading.Event, list[str]]:
    """A shadow job held inside its write transaction, its row inserted, just before
    (`before`) or just after its evidence text is filed; the thread, the events that it
    is held and that it may go on, and where its outcome lands."""
    inside, release, outcome = threading.Event(), threading.Event(), []
    real = shadow_module.file_evidence

    def held(communication_id: uuid.UUID, shadow_id: uuid.UUID, text: object) -> bool:
        if before:
            inside.set()
            assert release.wait(10)
        filed = real(communication_id, shadow_id, text)
        if not before:
            inside.set()
            assert release.wait(10)
        return filed

    monkeypatch.setattr(shadow_module, "file_evidence", held)
    job = threading.Thread(
        target=_close_after(lambda: outcome.append(score_shadow(call.pk, model.pk)))
    )
    job.start()
    assert inside.wait(10)
    with connection.cursor() as cursor:
        cursor.execute(LOCK_TIMEOUT)
    return job, inside, release, outcome


@pytest.mark.django_db(transaction=True)
def test_nothing_waits_for_a_shadow_job_in_its_write(
    owner: Membership,
    product: Product,
    tmp_path: Path,
    clean_queue: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Held in its write transaction with its evidence filed (the communication's row is
    its for that moment), a shadow job holds up no decision of the same customer and
    model, no status change of the shadowed model, and no purge, which passes the call
    by; the disable lets this one row through, and the next purge empties the call."""
    model = candidate(owner, tmp_path)
    shadow(owner, _campaign(product), model)
    call = _scored(owner, "+91 98765 47018")
    _expired(owner, call)
    job, _, release, outcome = _held_job(monkeypatch, call, model, before=False)
    try:
        second = _ingest(owner, "+91 98765 47018", "Customer: Yes, sign me up for the card.")
        assert process_communication(second.pk).status == "scored"  # same customer and model
        set_status(model=model, enable=False, reason="Disabled while a shadow job writes")
        assert purge_expired().communications == 0  # passed by, not waited for
    finally:
        release.set()
        job.join(10)
    assert outcome == ["scored"]  # the status change let this one row through
    assert ShadowAssessment.objects.filter(communication=call).count() == 1
    assert purge_expired().communications == 1  # the next run empties it, shadow text too
    assert Communication.objects.get(pk=call.pk).evidence_text == {}


@pytest.mark.django_db(transaction=True)
def test_a_purge_that_lands_inside_the_write_leaves_nothing_written(
    owner: Membership,
    product: Product,
    tmp_path: Path,
    clean_queue: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Held after its row's insert, before its text is filed: the row's foreign keys are
    checked at commit, so the purge empties the call without waiting, and the filing then
    finds no text, so the whole write rolls back."""
    model = candidate(owner, tmp_path)
    shadow(owner, _campaign(product), model)
    call = _scored(owner, "+91 98765 47021")
    _expired(owner, call)
    job, _, release, outcome = _held_job(monkeypatch, call, model, before=True)
    try:
        assert purge_expired().communications == 1
    finally:
        release.set()
        job.join(10)
    assert outcome == ["text_purged"]
    assert not ShadowAssessment.objects.exists()
    assert Communication.objects.get(pk=call.pk).evidence_text == {}
    assert Customer.objects.filter(pk=call.customer_id).exists()


def test_a_stopped_rule_scores_nothing_more_and_scoring_ignores_it(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    campaign = _campaign(product)
    _, rule = shadowed_candidate(owner, campaign, tmp_path)
    stop_shadow_rule(actor=owner, campaign=campaign, rule_id=rule.pk)
    call = _ingest(owner, "+91 98765 47019")

    assert process_communication(call.pk).shadow == ShadowDeferral(jobs=0)
    assert not shadow_jobs().exists()


def test_the_task_raises_errors_named_by_type_only(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scorer's own error (its message may hold the text) reaches the queue as the
    type's name; the stored error of the call is untouched."""
    baseline, _ = shadowed_candidate(owner, _campaign(product), tmp_path)
    call = _scored(owner, "+91 98765 47020")
    monkeypatch.setattr(
        serving,
        "scorer_for",
        lambda *_, **__: _HostileScorer(ScorerError("quoting the transcript")),
    )
    registry.forget_bundle_scorers()

    with pytest.raises(tasks.ShadowScoringFailedError, match=r"^ModelFailedOnTextError$"):
        tasks.shadow_score(_context(0), str(call.pk), str(baseline.pk))
    assert Communication.objects.get(pk=call.pk).error == ""


# ---- a model is never compared with itself; a disabled one queues nothing ------------------


def test_a_call_its_own_model_decided_is_never_shadowed_by_it(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    """After a cutover the shadowed model decides some calls itself: those are no
    comparison. A rule of the version and style that decided a call queues nothing for
    it, and a job that meets one (queued before the cutover) scores nothing."""
    model = promoted(owner, candidate(owner, tmp_path, name="cutover"))
    shadow(owner, _campaign(product), model)
    by_default = _ingest(owner, "+91 98765 47030")
    by_itself = ingest(
        actor=owner,
        request=IngestRequest(
            text=INTERESTED, product_code="gold-card", phone="+91 98765 47031", model="cutover"
        ),
    ).communication

    assert process_communication(by_default.pk).shadow == ShadowDeferral(jobs=1)
    assert process_communication(by_itself.pk).shadow == ShadowDeferral(jobs=0)
    assert score_shadow(by_itself.pk, model.pk) == "rule_stopped"
    assert run_shadow_jobs() == ["scored"]
    assert list(ShadowAssessment.objects.values_list("communication_id", flat=True)) == [
        by_default.pk
    ]


def test_a_rule_of_a_disabled_model_queues_nothing(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model, _ = shadowed_candidate(owner, _campaign(product), tmp_path)
    set_status(model=model, enable=False, reason="Disabled while it is shadowed")

    assert process_communication(_ingest(owner, "+91 98765 47032").pk).shadow == ShadowDeferral(
        jobs=0
    )
    assert not shadow_jobs().exists()


# ---- shadow loads never take what decides ------------------------------------------------


def test_shadowed_candidates_never_evict_the_deciding_models_scorer(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    """Five shadowed bundles, more than a pool holds, load into the shadows' own pool: the
    scorer the decision path loaded stays loaded (they shared one pool of four before)."""
    deciding = candidate(owner, tmp_path, name="deciding")
    artifact_service.scorer_for(deciding)  # the decision path loaded it
    ref = artifact_service.scorer_ref(deciding, None)
    campaign, other = _campaign(product), create_campaign(actor=owner, product=product, name="B")
    for n in range(5):
        shadowed_candidate(owner, campaign if n < 3 else other, tmp_path, name=f"shadowed-{n}")
    for target, phone in ((campaign, "+91 98765 47040"), (other, "+91 98765 47041")):
        request = IngestRequest(text=INTERESTED, campaign_id=target.pk, phone=phone)
        process_communication(ingest(actor=owner, request=request).communication.pk)

    assert run_shadow_jobs() == ["scored"] * 5

    assert registry.is_loaded(ref)  # the decision path's pool
    assert not registry.is_loaded(ref, pool=registry.SHADOWS)
    assert (
        sum(
            registry.is_loaded(artifact_service.scorer_ref(m, None), pool=registry.SHADOWS)
            for m in ModelVersion.objects.filter(name__startswith="shadowed-")
        )
        == registry.MAX_BUNDLE_SCORERS
    )


# ---- races ---------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
def test_two_requests_never_make_a_fourth_rule(
    owner: Membership, product: Product, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two creations at once, each held after its count: the campaign's lock makes the
    second wait for the first's commit and count again, so one gets 409 `shadow_limit`."""
    campaign = _campaign(product)
    models = [candidate(owner, tmp_path, name=f"limit-{n}") for n in range(4)]
    for model in models[:2]:
        shadow(owner, campaign, model)
    real = audit_services.record

    def hold_then_record(**kwargs: Any) -> Any:
        race.hold()
        return real(**kwargs)

    monkeypatch.setattr(catalog_services, "record", hold_then_record)

    def start(model: ModelVersion) -> Any:
        return lambda: catalog_services.create_shadow_rule(
            actor=owner, campaign=campaign, model_version_id=model.pk
        )

    outcomes = race.run(start(models[2]), start(models[3]))

    assert race.lock_waits == 1  # the second waited for the campaign's lock
    assert sum(isinstance(o, catalog_services.ShadowLimitError) for o in outcomes) == 1
    assert ShadowRule.objects.filter(campaign=campaign, enabled=True).count() == 3


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
def test_two_shadow_jobs_of_one_call_lose_no_evidence_text(
    owner: Membership, product: Product, tmp_path: Path, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two models' jobs file their evidence text on one call at once: jsonb `||` in one
    UPDATE, read again after the other's lock, so neither overwrites the other."""
    campaign = _campaign(product)
    first, _ = shadowed_candidate(owner, campaign, tmp_path, name="one")
    second, _ = shadowed_candidate(owner, campaign, tmp_path, name="two")
    call = _ingest(owner, "+91 98765 47050")
    assert process_communication(call.pk).shadow.jobs == 2
    real = shadow_module.file_evidence

    def held(*args: Any) -> bool:
        race.hold()
        return real(*args)

    monkeypatch.setattr(shadow_module, "file_evidence", held)

    outcomes = race.run(
        lambda: score_shadow(call.pk, first.pk), lambda: score_shadow(call.pk, second.pk)
    )

    assert outcomes == ["scored", "scored"] and race.held == 2
    stored = Communication.objects.get(pk=call.pk).evidence_text
    rows = ShadowAssessment.objects.filter(communication=call)
    assert rows.count() == 2
    assert {evidence_key(row.pk) for row in rows} <= set(stored)
    assert str(Assessment.objects.get(communication=call).pk) in stored
