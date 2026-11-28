"""Helpers for the shadow-scoring tests (ADR-0032): rules through the service, the
shadow jobs the scoring transaction queued, and their runs in process."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from django.db import connection
from django.db.models import QuerySet
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.catalog.models import Campaign, ShadowRule
from intentguard.catalog.services import create_shadow_rule
from intentguard.communications.services import SHADOW_TASK, score_shadow
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership
from intentguard.scoring import artifacts, registry
from intentguard.scoring.protocol import ScoreResult
from support.models import candidate


def shadow(
    owner: Membership,
    campaign: Campaign,
    model: ModelVersion,
    *,
    percent: int = 100,
    style: str = "",
) -> ShadowRule:
    """A rule that shadows `model` on `campaign`, through the service."""
    return create_shadow_rule(
        actor=owner,
        campaign=campaign,
        model_version_id=model.pk,
        prompt_style=style,
        sample_percent=percent,
    )


def model_cache(monkeypatch: pytest.MonkeyPatch, folder: Path) -> Path:
    """A model cache of the test's own (a bundle fetched lands there, never in the
    developer's `var/models`), no bundle scorer left from another test, and the
    built-ins' rows (a transactional test's flush drops them)."""
    cache = folder / "model-cache"
    monkeypatch.setattr(artifacts, "_cache_dir", cache)
    registry.forget_bundle_scorers()
    sync_registry()
    return cache


def shadowed_candidate(
    owner: Membership,
    campaign: Campaign,
    folder: Path,
    *,
    name: str = "shadowed",
    percent: int = 100,
) -> tuple[ModelVersion, ShadowRule]:
    """A candidate of the owner's organization (never what decides) shadowing the
    campaign, through the services."""
    model = candidate(owner, folder, name=name)
    return model, shadow(owner, campaign, model, percent=percent)


def shadow_jobs(
    communication_ids: Iterable[uuid.UUID] | None = None,
) -> QuerySet[ProcrastinateJob]:
    """The shadow jobs waiting, oldest first, for the given communications or all."""
    jobs = ProcrastinateJob.objects.filter(task_name=SHADOW_TASK, status="todo")
    if communication_ids is not None:
        jobs = jobs.filter(args__communication_id__in=[str(pk) for pk in communication_ids])
    return jobs.order_by("id")


def run_shadow_jobs(communication_ids: Iterable[uuid.UUID] | None = None) -> list[str]:
    """What a worker would do with the waiting shadow jobs: each job's run in process, in
    queue order, then the job removed. The runs' outcomes, in order."""
    outcomes: list[str] = []
    for job in list(shadow_jobs(communication_ids)):
        outcomes.append(
            score_shadow(
                uuid.UUID(str(job.args["communication_id"])),
                uuid.UUID(str(job.args["model_version_id"])),
            )
        )
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [job.id])
    return outcomes


@dataclass
class FixedScorer:
    """A scorer whose score each text picks (`pick`), for the comparison's figures: what
    the shadowed model says is the test's to choose."""

    remote = False  # scores in this process (ADR-0036)

    pick: Callable[[str], float]
    name: str = "fixed"
    version: str = "1"
    kind: str = "linear"
    prompt_style: str | None = None
    calls: list[str] = field(default_factory=list)

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        self.calls.append(text)
        return ScoreResult(score=self.pick(text), verdict="fixed")


def scores_by_marker(scores: Mapping[str, float], default: float = 0.5) -> Callable[[str], float]:
    """A `pick` that gives the score of the first marker the text holds."""

    def pick(text: str) -> float:
        lowered = text.lower()
        return next((score for marker, score in scores.items() if marker in lowered), default)

    return pick
