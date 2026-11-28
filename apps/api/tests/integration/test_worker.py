"""The real Procrastinate worker against the real queue table."""

import itertools
import uuid
from typing import TYPE_CHECKING

import pytest
from django.db import DatabaseError, IntegrityError
from django.db.models.functions import Now
from procrastinate.contrib.django.models import ProcrastinateJob
from psycopg import errors

from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import SCORING_TASK, IngestRequest, ingest, mark_failed
from intentguard.customers.models import CustomerIdentifier
from intentguard.decisions.models import Decision
from intentguard.decisions.services import ProcessOutcome, process_communication
from intentguard.orgs.models import Membership
from intentguard.scoring import registry
from intentguard.scoring.protocol import Scorer, ScorerError, ScoreResult
from intentguard.worker import tasks
from intentguard.worker.tasks import safe_error
from support.worker import clear_queue, retry_budget, run_until_settled, run_worker_once

if TYPE_CHECKING:
    from conftest import RenderedLogs

# An identifier value: Postgres repeats it in a unique violation's DETAIL line, and
# it must reach neither the logs nor the call's error field (the API returns it).
CANARY_PHONE = "+14155550199"
CANARY_DIGITS = CANARY_PHONE.removeprefix("+")
# Put together here, so that no source line holds it: a log line can only get it from
# the transcript, never from a traceback quoting this file. One lower-case word, so it
# stays whole through the text's normalization, lower-casing and tokenizing.
TRANSCRIPT_MARKER = "zebra" + "giraffe" + "7781"
MARKED_TRANSCRIPT = f"Customer: Yes, I'm very interested! Tell me about {TRANSCRIPT_MARKER}."
# What the failing scorer says: like every scorer error, it quotes no text.
SCORER_FAILURE = "the model returned no score"


def job_ended(job_id: int, communication_id: uuid.UUID, status: str) -> str:
    """How the line Procrastinate logs at the end of a run of the scoring job starts;
    `status` is Success, "Error, to retry" or Error."""
    call = f"{SCORING_TASK}[{job_id}](communication_id='{communication_id}')"
    return f"Job {call} ended with status: {status}, lasted"


def queue_marked_call(owner: Membership) -> tuple[uuid.UUID, int]:
    """A call whose transcript holds TRANSCRIPT_MARKER, ingested: its id and its job's."""
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text=MARKED_TRANSCRIPT, product_code="gold-card", phone="+91 98765 43210"
        ),
    ).communication
    assert communication.text is not None and TRANSCRIPT_MARKER in communication.text
    job = ProcrastinateJob.objects.get(args={"communication_id": str(communication.pk)})
    return communication.pk, job.pk


class FailingScorer:
    """A model whose inference fails."""

    name = "baseline"
    version = "baseline-tfidf-lr-v1"
    kind = "sklearn"
    prompt_style: str | None = None
    remote = False

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        raise ScorerError(SCORER_FAILURE)


def failing_scorer(name: object, prompt_style: str | None = None, *, pool: object = None) -> Scorer:
    """Stands in for `registry.get_scorer` (a reference or a name, a style, a bundle
    pool): every model it hands out fails."""
    return FailingScorer()


@pytest.mark.django_db(transaction=True)
def test_worker_scores_a_queued_communication(owner: Membership, product: Product) -> None:
    clear_queue()
    result = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, I'm very interested! Please sign me up today.",
            product_code="gold-card",
            phone="+91 98765 43210",
        ),
    )
    run_worker_once()
    job = ProcrastinateJob.objects.get(args={"communication_id": str(result.communication.pk)})
    assert job.status == "succeeded"
    communication = Communication.objects.get(pk=result.communication.pk)
    assert communication.status == "scored"
    decision = Decision.objects.get(customer=communication.customer)
    assert decision.engine_resolution == "Interested" and decision.version == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("recovers", "settled"),
    [
        (False, ("failed", "failed", "RuntimeError: scorer unavailable")),
        (True, ("succeeded", "scored", "")),
    ],
    ids=["keeps-failing", "recovers-on-the-last-run"],
)
def test_a_failing_call_stays_pending_until_its_last_run(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    recovers: bool,
    settled: tuple[str, str, str],
) -> None:
    """Procrastinate's max_attempts counts retries (job.attempts is 0 on the first
    run), so a scoring job runs retry_budget() + 1 times. Only the run that no retry
    follows may mark the call failed: an earlier mark reports a failure that the
    next run can still turn into a score."""
    clear_queue()
    communication_id = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, I'm very interested! Please sign me up today.",
            product_code="gold-card",
            phone="+91 98765 43210",
        ),
    ).communication.pk
    job_id = ProcrastinateJob.objects.get(args={"communication_id": str(communication_id)}).pk
    retries = retry_budget()
    runs = itertools.count(1)

    def flaky(pk: uuid.UUID) -> ProcessOutcome:
        if recovers and next(runs) > retries:
            return process_communication(pk)
        raise RuntimeError("scorer unavailable")

    monkeypatch.setattr(tasks, "process_communication", flaky)

    trace: list[tuple[str, str, str]] = []
    for _ in range(retries + 2):  # one run more than the budget, so a stray retry shows
        run_worker_once()
        job = ProcrastinateJob.objects.get(pk=job_id)
        call = Communication.objects.get(pk=communication_id)
        trace.append((job.status, call.status, call.error))
        if job.status != "todo":
            break
        # The retry waits out its backoff (seconds); make it due for the next run.
        ProcrastinateJob.objects.filter(pk=job_id).update(scheduled_at=Now())
    assert trace == [("todo", "pending", "")] * retries + [settled]


@pytest.mark.django_db
def test_mark_failed_keeps_the_error_short_and_transcript_free(
    owner: Membership, product: Product
) -> None:
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: send me the details about SECRET-TOKEN",
            product_code="gold-card",
            phone="+91 98765 43210",
        ),
    ).communication
    error = safe_error(RuntimeError("x" * 500))
    assert error.startswith("RuntimeError: ") and len(error) <= 220
    mark_failed(communication.pk, error)
    communication.refresh_from_db()
    assert communication.status == "failed" and communication.error == error[:500]


@pytest.mark.django_db(transaction=True)
def test_a_scored_call_leaves_no_transcript_text_in_the_logs(
    owner: Membership, product: Product, rendered_logs: RenderedLogs
) -> None:
    """Every line the worker writes while it scores a call, at every level and as the
    configured formatter renders it: scoring_done and Procrastinate's lines about the
    job. The check reads those lines, so it first makes sure that they were captured."""
    clear_queue()
    communication_id, job_id = queue_marked_call(owner)

    run_worker_once()

    done = [
        event["status"]
        for event in rendered_logs.named("scoring_done")
        if event.get("communication_id") == str(communication_id)
    ]
    assert done == ["scored"]
    assert job_ended(job_id, communication_id, "Success") in rendered_logs.text
    call = Communication.objects.get(pk=communication_id)
    assert TRANSCRIPT_MARKER not in rendered_logs.text
    assert TRANSCRIPT_MARKER not in repr(rendered_logs.events)
    assert TRANSCRIPT_MARKER not in call.error


@pytest.mark.django_db(transaction=True)
def test_a_call_whose_scorer_fails_leaves_no_transcript_text_in_the_logs_or_the_call(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    rendered_logs: RenderedLogs,
) -> None:
    """Each failed run logs scoring_failed with its traceback, Procrastinate logs the
    traceback again, and the last run stores the error, which the API returns. The
    scorer's message quotes no text, so none of them may hold any: a traceback shows
    the source of each frame, never its local variables."""
    clear_queue()
    communication_id, job_id = queue_marked_call(owner)
    monkeypatch.setattr(registry, "get_scorer", failing_scorer)

    assert run_until_settled(job_id) == "failed"

    attempts = [
        event["attempt"]
        for event in rendered_logs.named("scoring_failed")
        if event.get("communication_id") == str(communication_id)
    ]
    assert attempts == list(range(1, retry_budget() + 2))  # one line per run
    failed_lines = [line for line in rendered_logs.lines if "scoring_failed" in line]
    assert len(failed_lines) == retry_budget() + 1
    # The model's failure on the text is logged by type alone: a runtime's message may
    # quote the text, so it is neither logged nor chained (ADR-0031).
    assert all("ModelFailedOnTextError: The model failed to score" in line for line in failed_lines)
    assert SCORER_FAILURE not in rendered_logs.text
    logs = rendered_logs.text
    assert logs.count(job_ended(job_id, communication_id, "Error, to retry")) == retry_budget()
    assert logs.count(job_ended(job_id, communication_id, "Error")) == 1
    call = Communication.objects.get(pk=communication_id)
    assert TRANSCRIPT_MARKER not in logs
    assert TRANSCRIPT_MARKER not in repr(rendered_logs.events)
    assert TRANSCRIPT_MARKER not in call.error
    # The stored error names the failure's type and its fixed text, never its message:
    # in the worker a model's failure on a text is `ModelFailedOnTextError` (ADR-0031),
    # which the guards read as unavailability (an opt-out is still decided at the cap).
    assert (call.status, call.error) == (
        "failed",
        "ModelFailedOnTextError: The model failed to score",
    )


@pytest.mark.django_db(transaction=True)
def test_a_database_error_in_scoring_leaves_no_values_in_the_logs_or_the_call(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    rendered_logs: RenderedLogs,
) -> None:
    """A database error's message repeats the values that failed (DETAIL: Key ...=(...)),
    and the call's error field is returned by the API: both get what the database said
    about the error instead, and so does Procrastinate's own log of the failed runs."""
    clear_queue()
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, I'm very interested! Please sign me up today.",
            product_code="gold-card",
            phone="+91 98765 43210",
        ),
    ).communication
    customer = communication.customer
    canary = {"org": customer.org, "customer": customer, "kind": "phone"}
    canary |= {"value_normalized": CANARY_PHONE, "value_raw": CANARY_PHONE}
    CustomerIdentifier.objects.create(**canary, position=2)
    job_id = ProcrastinateJob.objects.get(args={"communication_id": str(communication.pk)}).pk

    def give_the_canary_phone_again(pk: uuid.UUID) -> ProcessOutcome:
        CustomerIdentifier.objects.create(**canary, position=3)
        raise AssertionError("the duplicate phone was accepted")

    monkeypatch.setattr(tasks, "process_communication", give_the_canary_phone_again)

    assert run_until_settled(job_id) == "failed"
    # The lines the check reads were captured: scoring_failed once per run, with what
    # the database said and the frames, and Procrastinate's line about each failed run,
    # with its traceback.
    failures = rendered_logs.named("scoring_failed")
    assert len(failures) == retry_budget() + 1  # one line per run
    assert {(e["error_type"], e["sqlstate"], e["constraint"]) for e in failures} == {
        ("IntegrityError", "23505", "uniq_identifier_org_kind_value")
    }
    logs = rendered_logs.text
    assert "IntegrityError" in logs
    assert "23505" in logs and "uniq_identifier_org_kind_value" in logs
    assert "give_the_canary_phone_again" in logs  # the frames stay
    assert logs.count(job_ended(job_id, communication.pk, "Error, to retry")) == retry_budget()
    assert logs.count(job_ended(job_id, communication.pk, "Error")) == 1
    call = Communication.objects.get(pk=communication.pk)
    assert CANARY_DIGITS not in logs
    assert CANARY_DIGITS not in call.error
    assert call.status == "failed"
    assert call.error == "IntegrityError: SQLSTATE 23505, constraint uniq_identifier_org_kind_value"


def test_safe_error_gives_only_what_the_database_said() -> None:
    """A not-null violation's DETAIL repeats the whole failing row. A driver error
    built here has a SQLSTATE but no constraint, so the description is the type and
    SQLSTATE; an error that never reached the driver is described by its type alone."""

    def raised_from_driver(driver_error: Exception) -> IntegrityError:
        """How Django raises a driver error: its own class, from the driver's."""
        try:
            try:
                raise driver_error
            except Exception as exc:
                raise IntegrityError(*exc.args) from exc
        except IntegrityError as wrapped:
            return wrapped

    detail = f"null value in column\nDETAIL:  Failing row contains ({CANARY_PHONE})."
    assert safe_error(raised_from_driver(errors.NotNullViolation(detail))) == (
        "IntegrityError: SQLSTATE 23502"
    )
    assert safe_error(DatabaseError(detail)) == "DatabaseError"
