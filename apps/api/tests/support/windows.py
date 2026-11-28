"""Windowed campaigns for the fusion tests (ADR-0035): a scorer whose score is written in
the text, and communications on any channel, ingested and scored through the worker's
job function.

The scripted scorer stands in for a model: a text says `score 0.85` and the model gives
0.85. The guards still run first, on the real text, so an opt-out and a bare reply
are decided as they always are."""

from __future__ import annotations

import contextlib
import itertools
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version, create_campaign
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, form_submission, ingest
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import Decision, PendingWindow
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership
from intentguard.scoring.protocol import ScorerError, ScoreResult
from intentguard.worker import tasks

SCORE = re.compile(r"score (\d\.\d+)")
# A text the scripted model fails on (slice 4.8: a window of failed communications).
BREAKS = "Customer: this one breaks the model, whatever it says."
# The clock the window tests run on: what is received "now" lands in a known month.
CLOCK_START = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
OPT_OUT = "Customer: Please put me on your do not call list."
PHONE = "+91 98765 47001"  # `receive`'s pair, unless a test names another
BARE = "Agent: Can you hear me? Customer: Yes."
_runs = itertools.count()


class Scripted:
    """Scores what the text says (`score 0.85`), under the version's name."""

    remote = False  # scores in this process (ADR-0036)

    kind = "test"

    def __init__(self, model: ModelVersion, style: str | None) -> None:
        self.name, self.version, self.prompt_style = model.name, model.version, style

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        if "breaks the model" in text:
            raise ScorerError("scripted failure")
        found = SCORE.search(text)
        # A guard's text says none: the opt-out guard asks for a score it caps anyway.
        score = float(found.group(1)) if found is not None else 0.1
        return ScoreResult(score=score, verdict=f"scripted {score:.2f}")


def ticking_clock(monkeypatch: pytest.MonkeyPatch, start: datetime = CLOCK_START) -> None:
    """`timezone.now()` from `start`, a millisecond later at every read: receipts and
    decision times fall in a known month whatever the day the suite runs, and stay
    ordered."""
    ticks = itertools.count()
    monkeypatch.setattr(timezone, "now", lambda: start + timedelta(milliseconds=next(ticks)))


def script_scores(monkeypatch: pytest.MonkeyPatch) -> None:
    def scripted(model: ModelVersion, style: str | None, **_: object) -> Scripted:
        return Scripted(model, style)

    monkeypatch.setattr(model_services, "job_scorer", scripted)


def windowed_campaign(
    owner: Membership, product: Product, policy: str = "monthly", **fusion: object
) -> Campaign:
    """A campaign deciding over windows, with a second policy version saying how it
    fuses when `fusion` names anything."""
    campaign = create_campaign(
        actor=owner, product=product, name=f"{policy} {next(_runs)}", window_policy=policy
    )
    if fusion:
        add_policy_version(campaign=campaign, created_by=owner.user, **fusion)  # type: ignore[arg-type]
    return campaign


def said(score: float) -> str:
    """A customer's words a scripted model scores at `score`."""
    return f"Customer: I have read your offer and my answer is score {score:.2f} for now."


def receive(
    owner: Membership,
    campaign: Campaign,
    *,
    channel: str = "call",
    text: str | None = None,
    score: float | None = None,
    at: datetime,
    phone: str = PHONE,
    key: str | None = None,
    received: datetime | None = None,
) -> Communication:
    """A communication of the pair (`phone`, `campaign`) at `at`, ingested and pending;
    received now, or at `received` (its `created_at`: an opt-out is effective on
    receipt, ADR-0035)."""
    words = text if text is not None else said(score if score is not None else 0.5)
    fields: dict[str, object] = {
        "channel": channel,
        "campaign_id": campaign.pk,
        "event_time": at,
        "phone": phone,
        "idempotency_key": key or f"w-{next(_runs)}",
    }
    if channel == "form":
        fields["form"] = form_submission(
            rating=4, max_rating=5, answers=[("How was the call?", words)], comment=""
        )
    else:
        fields["text"] = words
    communication = ingest(actor=owner, request=IngestRequest(**fields)).communication  # type: ignore[arg-type]
    if received is not None:
        Communication.objects.filter(pk=communication.pk).update(created_at=received)
        communication.refresh_from_db()
    return communication


@contextmanager
def deciding_per_communication(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Score as the engine did before 4.7, whatever the campaign's window policy: a
    version per communication in window `default` (a campaign created windowed before
    the slice). The policy itself never changes (a trigger refuses it)."""
    with monkeypatch.context() as patched:
        patched.setattr(decision_services, "is_windowed", lambda policy: False)
        yield


def run_job(communication: Communication, *, queue: str = "scoring") -> None:
    """The worker's scoring job function, as Procrastinate calls it (an LLM version's on
    the `llm` queue, ADR-0036)."""
    context = SimpleNamespace(job=SimpleNamespace(id=1, attempts=0, queue=queue))
    tasks.score_communication(context, str(communication.pk))  # type: ignore[arg-type]


def run_last_job(communication: Communication) -> None:
    """The job's last run (no retry follows it): one that fails settles the
    communication `failed` (slice 4.8: its window waits all the same)."""
    context = SimpleNamespace(
        job=SimpleNamespace(id=1, attempts=tasks.MAX_RETRIES, queue="scoring")
    )
    with contextlib.suppress(ScorerError):
        tasks.score_communication(context, str(communication.pk))  # type: ignore[arg-type]
    communication.refresh_from_db()


def waiting(campaign: Campaign) -> list[PendingWindow]:
    """The campaign's waiting windows, soonest cutoff first (slice 4.8)."""
    return list(PendingWindow.objects.filter(campaign=campaign).order_by("cutoff_at", "id"))


def decide(owner: Membership, campaign: Campaign, **fields: object) -> Communication:
    """Receive a communication and run its scoring job."""
    communication = receive(owner, campaign, **fields)  # type: ignore[arg-type]
    run_job(communication)
    return communication


def versions(campaign: Campaign) -> list[Decision]:
    """The campaign's decision versions, oldest first, with their inputs."""
    return list(
        Decision.objects.filter(campaign=campaign)
        .prefetch_related("inputs__assessment__communication")
        .order_by("created_at", "id")
    )


def day(month: int, d: int, hour: int = 9) -> datetime:
    return datetime(2026, month, d, hour, tzinfo=UTC)
