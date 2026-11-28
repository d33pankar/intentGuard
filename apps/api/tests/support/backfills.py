"""Helpers for the backfill tests (ADR-0036, slice 4.11): a campaign with scored past calls,
the request a client would send, and a worker's run over the jobs a backfill queued."""

from __future__ import annotations

import contextlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace

from django.db import connection
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.catalog.models import Campaign, Product
from intentguard.communications.models import Backfill, Communication
from intentguard.communications.services import (
    SHADOW_TASK,
    BackfillRange,
    IngestRequest,
    estimate_backfill,
    ingest,
    start_backfill,
)
from intentguard.decisions.services import process_communication
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership
from intentguard.worker import tasks

INTERESTED = "Agent: Shall I send the card details? Customer: Yes, send me the details."
OPT_OUT = "Agent: Calling about the card. Customer: Stop calling me. Do not contact me again."
BARE = "Agent: Calling about the card. Customer: Okay."


def default_campaign(product: Product) -> Campaign:
    return Campaign.objects.select_related("org").get(product=product, is_default=True)


@dataclass(frozen=True)
class Past:
    """A campaign's scored past: its calls, oldest first, and a range that holds them all."""

    campaign: Campaign
    calls: list[Communication]
    start: datetime
    end: datetime


def scored_past(
    owner: Membership,
    product: Product,
    texts: list[str],
    *,
    campaign: Campaign | None = None,
    phone_base: int = 47000,
    model: str | None = None,
    step: timedelta = timedelta(days=1),
) -> Past:
    """`texts` ingested as calls `step` apart (a day), ten days back, and scored by the model
    that decides (the default unless `model` names one)."""
    chosen = campaign or default_campaign(product)
    now = timezone.now()
    calls = []
    for index, text in enumerate(texts):
        call = ingest(
            actor=owner,
            request=IngestRequest(
                text=text,
                campaign_id=chosen.pk,
                phone=f"+91 98765 {phone_base + index}",
                event_time=now - timedelta(days=10) + step * index,
                model=model,
            ),
        ).communication
        assert process_communication(call.pk).status == "scored"
        calls.append(Communication.objects.get(pk=call.pk))
    return Past(chosen, calls, now - timedelta(days=30), now)


def asked(
    model: ModelVersion,
    past: Past,
    *,
    limit: int = 100,
    mode: str = "jobs",
    prompt_style: str | None = None,
) -> BackfillRange:
    return BackfillRange(
        model_version_id=model.pk,
        campaign_id=past.campaign.pk,
        range_from=past.start,
        range_to=past.end,
        limit=limit,
        mode=mode,
        prompt_style=prompt_style,
    )


def begin(owner: Membership, model: ModelVersion, past: Past, **fields: object) -> Backfill:
    """The estimate, then the start with the token it handed out: what a client does."""
    wanted = asked(model, past, **fields)  # type: ignore[arg-type]
    return start_backfill(
        actor=owner, asked=wanted, token=estimate_backfill(actor=owner, asked=wanted).count_token
    )


def waiting_jobs(task: str = SHADOW_TASK) -> list[ProcrastinateJob]:
    return list(ProcrastinateJob.objects.filter(task_name=task, status="todo").order_by("id"))


def run_backfill_jobs(*, queue: str | None = None) -> list[str]:
    """A worker's run over the waiting shadow jobs (of `queue`, or any): each job's task
    function as Procrastinate calls it, in priority then queue order, then the job
    removed. The tasks' own outcomes are logged, not returned: read the rows."""
    ran: list[str] = []
    jobs = [j for j in waiting_jobs() if queue is None or j.queue_name == queue]
    for job in sorted(jobs, key=lambda j: (-j.priority, j.id)):
        context = SimpleNamespace(
            job=SimpleNamespace(id=job.id, attempts=job.attempts, queue=job.queue_name)
        )
        with contextlib.suppress(tasks.ShadowScoringFailedError):  # a failure the job re-raises
            tasks.shadow_score(context, **job.args)  # type: ignore[arg-type]
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [job.id])
        ran.append(str(job.args["communication_id"]))
    return ran


def communication_ids(*calls: Communication) -> list[uuid.UUID]:
    return [call.pk for call in calls]
