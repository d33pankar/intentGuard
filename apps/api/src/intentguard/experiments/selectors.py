"""Reads of research runs (ADR-0028). Reads for a caller start with `visible_to(org)`:
the project's runs and the organization's own. Lookups that decide a write start
with `owned_by(owner)`, `None` being the project.

Every run a caller reads carries `test_looks`: how many times its owner has read the
test split of its dataset version (final and reproduction runs), the count a report
cites beside a test number.

The comparison of a shadowed model with the active one (ADR-0032, `compare`) is SQL
aggregates over the organization's rows of one campaign and period, never rows in
memory; its intervals are computed from the counts."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any

from django.db.models import (
    Case,
    Count,
    F,
    IntegerField,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    When,
)
from django.db.models.functions import Coalesce

from intentguard.catalog.services import SourceRun
from intentguard.communications import selectors as communication_selectors
from intentguard.core.errors import NotFoundError
from intentguard.datasets import selectors as dataset_selectors
from intentguard.datasets.models import DatasetVersion
from intentguard.decisions import selectors as decision_selectors
from intentguard.domain.labels import Label
from intentguard.domain.research import POLICY_SOURCE_KINDS, TEST_SPLIT, RunKind, RunPurpose
from intentguard.domain.shadow import TRANSITIONS
from intentguard.domain.windows import is_windowed
from intentguard.experiments import summaries
from intentguard.experiments.models import ExperimentRun
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import FittingRun
from intentguard.orgs.models import Organization
from intentguard.scoring.fusion_runs import FITTED
from intentguard.scoring.stats import mcnemar_exact, wilson_interval
from intentguard.scoring.thresholds import policy_choices

if TYPE_CHECKING:
    from intentguard.catalog.models import Campaign
    from intentguard.communications.models import Assessment, ShadowAssessment

# What a run payload reads through a relation.
_PAYLOAD_RELATIONS = ("data_version__dataset", "registered_model")
VAL_SPLIT = "val"
# The splits whose runs measure a model for its promotion (ADR-0030): never train.
EVIDENCE_SPLITS = (VAL_SPLIT, TEST_SPLIT)


def _test_looks() -> Coalesce:
    """The count of the owner's test-split reads of the run's dataset version. The
    project (org null) is an owner of its own: NULL never equals NULL, so it counts
    apart."""
    reads = (
        ExperimentRun.objects.filter(data_version=OuterRef("data_version"), split=TEST_SPLIT)
        .order_by()
        .values("data_version")
        .annotate(reads=Count("id"))
        .values("reads")
    )
    project = Subquery(reads.filter(org__isnull=True), output_field=IntegerField())
    tenant = Subquery(reads.filter(org=OuterRef("org")), output_field=IntegerField())
    return Coalesce(Case(When(org__isnull=True, then=project), default=tenant), 0)


def runs_visible_to(
    org: Organization,
    *,
    name: str | None = None,
    kind: str | None = None,
    split: str | None = None,
    purpose: str | None = None,
    model: str | None = None,
    model_version_id: uuid.UUID | None = None,
) -> QuerySet[ExperimentRun]:
    qs = (
        ExperimentRun.objects.visible_to(org)
        .select_related(*_PAYLOAD_RELATIONS)
        .annotate(test_looks=_test_looks())
    )
    if model_version_id is not None:
        qs = qs.filter(registered_model_id=model_version_id)
    if name:
        qs = qs.filter(name=name)
    if kind:
        qs = qs.filter(kind=kind)
    if split:
        qs = qs.filter(split=split)
    if purpose:
        qs = qs.filter(purpose=purpose)
    if model:
        qs = qs.filter(model_name=model)
    return qs


def evaluations_of(
    org: Organization, model: ModelVersion, run_ids: frozenset[uuid.UUID]
) -> frozenset[uuid.UUID]:
    """The ids among `run_ids` of runs `org` may read that evaluated `model` on val or
    test: the evidence a promotion names (ADR-0030), read for the registry. A bundle
    model's run must have scored these bytes: its `artifacts.bundle_sha256` is the
    version's checksum."""
    runs = ExperimentRun.objects.visible_to(org).filter(
        pk__in=run_ids,
        registered_model=model,
        kind=RunKind.EVAL,
        split__in=EVIDENCE_SPLITS,
    )
    if model.artifact_sha256:
        runs = runs.filter(artifacts__bundle_sha256=model.artifact_sha256)
    return frozenset(runs.values_list("pk", flat=True))


def run_or_404(org: Organization, run_id: uuid.UUID) -> ExperimentRun:
    run = runs_visible_to(org).filter(pk=run_id).first()
    if run is None:
        raise NotFoundError("Experiment run not found")
    return run


def final_run(
    owner: Organization | None, *, data_version: DatasetVersion, config_key: str
) -> ExperimentRun | None:
    """The configuration's one first look at the test split of `data_version`."""
    return (
        ExperimentRun.objects.owned_by(owner)
        .filter(purpose=RunPurpose.FINAL, data_version=data_version, config_key=config_key)
        .first()
    )


def final_for_items(
    owner: Organization | None, *, split_sha256: str, method_key: str
) -> ExperimentRun | None:
    """The method's one first look at these test items, under any dataset."""
    return (
        ExperimentRun.objects.owned_by(owner)
        .filter(purpose=RunPurpose.FINAL, split_sha256=split_sha256, method_key=method_key)
        .first()
    )


def selection_run(
    owner: Organization | None, *, data_version: DatasetVersion, config_key: str
) -> ExperimentRun | None:
    """The newest clean val run of the configuration that a config file recorded: the
    run a final run follows. A run `manage.py eval` saved has no config file and never
    is, nor is a run recorded with uncommitted changes."""
    return (
        ExperimentRun.objects.owned_by(owner)
        .filter(
            purpose=RunPurpose.SELECTION,
            split=VAL_SPLIT,
            data_version=data_version,
            config_key=config_key,
            dirty=False,
        )
        .exclude(config_sha256="")
        .order_by("-created_at", "-id")
        .first()
    )


def project_runs(ids: Sequence[uuid.UUID] = ()) -> QuerySet[ExperimentRun]:
    """The project's runs, oldest first: the given ones, or every one a config recorded."""
    qs = ExperimentRun.objects.owned_by(None).select_related(*_PAYLOAD_RELATIONS)
    qs = qs.filter(pk__in=ids) if ids else qs.exclude(config_path="")
    return qs.order_by("created_at", "id")


def project_final_ids(ids: Sequence[uuid.UUID]) -> frozenset[uuid.UUID]:
    """Those of `ids` that are final runs of the project in this database: what a
    reproduction repeats (slice 4.12)."""
    found = ExperimentRun.objects.owned_by(None).filter(pk__in=ids, purpose=RunPurpose.FINAL)
    return frozenset(found.values_list("pk", flat=True))


def readable_run(owner: Organization | None, run_id: uuid.UUID) -> ExperimentRun | None:
    """A run `owner` may read (None: the project, which reads its own only): the
    project's, or the organization's own. Another organization's is None, as none is."""
    runs = (
        ExperimentRun.objects.owned_by(None)
        if owner is None
        else ExperimentRun.objects.visible_to(owner)
    )
    return runs.select_related(*_PAYLOAD_RELATIONS).filter(pk=run_id).first()


def source_run(org: Organization, run_id: uuid.UUID) -> SourceRun | None:
    """A run a policy version of `org` may name (ADR-0033), as the catalogue reads it: a
    `threshold` or `fusion` run the organization may read, with the thresholds and bands
    it chose (never its analytic row), or for a fusion run (slice 4.9) the score kind it
    chose on, `weighted`'s weights, `learned`'s numbers when it fitted them, and the band
    and rules its methods decided with; None otherwise. Connected at start-up
    (`experiments.apps`)."""
    run = (
        ExperimentRun.objects.visible_to(org)
        .filter(pk=run_id, kind__in=POLICY_SOURCE_KINDS)
        .only("id", "kind", "registered_model_id", "prompt_style", "metrics")
        .first()
    )
    if run is None:
        return None
    metrics = run.metrics if isinstance(run.metrics, dict) else {}
    block = metrics.get("threshold")
    found = SourceRun(
        id=run.pk,
        kind=run.kind,
        model_version_id=run.registered_model_id,
        prompt_style=run.prompt_style,
        choices=tuple(policy_choices(block)) if isinstance(block, dict) else (),
    )
    fused = metrics.get("fusion")
    if run.kind != RunKind.FUSION or not isinstance(fused, dict):
        return found
    return replace(found, **_fusion_choices(fused))


def _object(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _band(band: dict[str, Any]) -> tuple[float, float, float] | None:
    """A fusion run's band as its settings record it, or None when they do not."""
    found: list[float] = []
    for name in ("threshold", "review_low", "review_high"):
        value = band.get(name)
        if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 1:
            return None
        found.append(float(value))
    return found[0], found[1], found[2]


def _fusion_choices(block: dict[str, Any]) -> dict[str, Any]:
    """What a fusion run's block lets a policy version carry (`catalog.services.SourceRun`)."""
    choices = _object(block.get("choices"))
    weighted, learned = _object(choices.get("weighted")), _object(choices.get("learned"))
    weights = weighted.get("weights")
    settings = _object(block.get("settings"))
    conflict = settings.get("review_on_conflict")
    return {
        "score_kind": str(block.get("score_kind") or ""),
        "weights": dict(weights) if isinstance(weights, dict) else None,
        "learned": learned.get("learned") if learned.get("status") == FITTED else None,
        "band": _band(_object(settings.get("band"))),
        "within_channel": str(settings.get("within_channel") or ""),
        "review_on_conflict": conflict if isinstance(conflict, bool) else None,
    }


def run_by_id(run_id: uuid.UUID) -> ExperimentRun | None:
    return ExperimentRun.objects.select_related(*_PAYLOAD_RELATIONS).filter(pk=run_id).first()


def fitting_run(run_id: uuid.UUID) -> FittingRun | None:
    """A run as the registry reads it before it records a calibration (ADR-0031): its
    owner, kind, model version, prompt style and split; None when there is no such run.
    Connected at start-up (`experiments.apps`)."""
    run = ExperimentRun.objects.filter(pk=run_id).first()
    if run is None:
        return None
    return FittingRun(
        id=run.pk,
        org_id=run.org_id,
        kind=run.kind,
        model_version_id=run.registered_model_id,
        prompt_style=run.prompt_style,
        split=run.split,
    )


# ---- the comparison of a shadowed model (ADR-0032) ---------------------------------------
# The rows it aggregates over are the owning slices' (`communications.selectors.
# shadow_pairs`, `scored_assessments`; `decisions.selectors.engine_outcome`,
# `replayed_outcome`; `datasets.selectors.people_label`, `annotation_tag`); this slice
# composes them into SQL aggregates and computes the intervals from the counts.

LABELS = tuple(label.value for label in Label)
PEOPLE_SOURCES = dataset_selectors.PEOPLE_SOURCES
ANNOTATION = PEOPLE_SOURCES[0]


@dataclass(frozen=True, slots=True)
class Proportion:
    """`count` of `n`, with its Wilson interval; no estimate when `n` is 0."""

    count: int
    n: int
    estimate: float | None
    low: float | None
    high: float | None


def proportion(count: int, n: int) -> Proportion:
    if n == 0:
        return Proportion(count, n, None, None, None)
    interval = wilson_interval(count, n)
    return Proportion(count, n, interval.estimate, interval.low, interval.high)


@dataclass(frozen=True, slots=True)
class ConfusionCell:
    active: str  # the active model's label
    candidate: str  # the shadowed model's label
    count: int


@dataclass(frozen=True, slots=True)
class DecisionChange:
    before: str  # the decision the active model's assessment made
    after: str  # the decision the shadowed model's would make, under the same policy
    count: int


@dataclass(frozen=True, slots=True)
class AgainstPeople:
    """Each model's accuracy where a person of `source` labelled a model-judged call, on
    the same `n` calls, and the exact McNemar test of the two (`b`: the active model
    right and the shadowed one wrong; `c`: the reverse)."""

    source: str
    n: int
    active: Proportion
    candidate: Proportion
    b: int
    c: int
    p_value: float


@dataclass(frozen=True, slots=True)
class Breakdown:
    """The calls an annotation tagged with one scenario or style: how many a guard
    decided, the agreement over the rest, and the annotators' labels against both."""

    key: str
    guard_decided: int
    agreement: Proportion
    people: AgainstPeople


@dataclass(frozen=True, slots=True)
class ActiveModel:
    """A model that decided some of the calls in scope, in one prompt style."""

    model: ModelVersion
    prompt_style: str
    scored: int
    shadowed: int


@dataclass(frozen=True, slots=True)
class Comparison:
    model: ModelVersion
    campaign: Campaign
    prompt_style: str
    active_model: ModelVersion | None  # the one active model compared against, or every one
    start: datetime
    end: datetime
    scored: int  # the campaign's calls decided in the period by another model or style
    self_scored: int  # those the shadowed model decided itself in that style: left out
    active_models: list[ActiveModel]  # who decided the scored calls
    coverage: Proportion  # of `scored`, those the model shadowed
    guard_decided: int  # shadowed calls a guard decided: they always agree, left out below
    agreement: Proportion  # equal labels, of the model-judged shadowed calls
    confusion: list[ConfusionCell]  # of the model-judged shadowed calls
    replayed: int  # shadowed calls whose one engine decision was replayed
    # A windowed campaign's fused decisions are never replayed (ADR-0035): `replayed`
    # and the changes count its per-communication ones alone.
    fused_not_replayed: bool
    unchanged: int
    changes: list[DecisionChange]  # every transition, continue to stop first
    against_people: list[AgainstPeople]  # per source, annotations first
    by_scenario: list[Breakdown]
    by_style: list[Breakdown]


@dataclass(frozen=True, slots=True)
class Scope:
    """What a comparison reads: the shadowed version in a style, the organization's
    campaign, a period, and optionally the one active model to compare against."""

    org: Organization
    model: ModelVersion
    campaign: Campaign
    prompt_style: str
    start: datetime
    end: datetime
    active_model: ModelVersion | None = None


def _pairs(scope: Scope) -> QuerySet[ShadowAssessment]:
    return communication_selectors.shadow_pairs(
        scope.org,
        model_version_id=scope.model.pk,
        prompt_style=scope.prompt_style,
        campaign_id=scope.campaign.pk,
        start=scope.start,
        end=scope.end,
        active_model_id=scope.active_model.pk if scope.active_model is not None else None,
    )


def _people_field(source: str) -> str:
    return f"people_{source}"


def _annotated(scope: Scope) -> QuerySet[ShadowAssessment]:
    communication = OuterRef("communication")
    people = {
        _people_field(source): dataset_selectors.people_label(scope.org, communication, source)
        for source in PEOPLE_SOURCES
    }
    return (
        _pairs(scope)
        .annotate(
            candidate_used=communication_selectors.shadow_score_used(),
            before=decision_selectors.engine_outcome(OuterRef("primary")),
            scenario_tag=dataset_selectors.annotation_tag(scope.org, communication, "scenario"),
            style_tag=dataset_selectors.annotation_tag(scope.org, communication, "style"),
            **people,
        )
        .annotate(
            after=decision_selectors.replayed_outcome(
                label=F("label"),
                score_used=F("candidate_used"),
                threshold=F("policy__threshold"),
                opt_out=F("opt_out_detected"),
                calibration_missing=F("calibration_missing"),
            )
        )
    )


_JUDGED = communication_selectors.MODEL_JUDGED
_AGREED = Q(label=F("primary__label"))
# The replayed decision's two annotations, grouped by (names, not literals: the ORM's
# type checker knows a model's fields, not a queryset's annotations).
_MOVE: tuple[str, ...] = ("before", "after")


def _people_counts(source: str) -> dict[str, Count]:
    """Over the model-judged calls a person of `source` labelled."""
    human = _people_field(source)
    active_right = Q(**{human: F("primary__label")})
    candidate_right = Q(**{human: F("label")})
    return {
        f"{source}_n": Count("id", filter=_JUDGED & Q(**{f"{human}__isnull": False})),
        f"{source}_active": Count("id", filter=_JUDGED & active_right),
        f"{source}_candidate": Count("id", filter=_JUDGED & candidate_right),
        f"{source}_b": Count("id", filter=_JUDGED & active_right & ~candidate_right),
        f"{source}_c": Count("id", filter=_JUDGED & candidate_right & ~active_right),
    }


def _against_people(source: str, row: dict[str, int]) -> AgainstPeople:
    n = row[f"{source}_n"]
    test = mcnemar_exact(row[f"{source}_b"], row[f"{source}_c"])
    return AgainstPeople(
        source=str(source),
        n=n,
        active=proportion(row[f"{source}_active"], n),
        candidate=proportion(row[f"{source}_candidate"], n),
        b=test.b,
        c=test.c,
        p_value=test.p_value,
    )


def _breakdown(annotated: QuerySet[ShadowAssessment], tag: str) -> list[Breakdown]:
    rows = (
        annotated.filter(Q(**{f"{tag}__isnull": False}))
        .values(tag)
        .annotate(
            guard_decided=Count("id", filter=~_JUDGED),
            judged=Count("id", filter=_JUDGED),
            agreed=Count("id", filter=_JUDGED & _AGREED),
            **_people_counts(ANNOTATION),
        )
        .order_by(tag)
    )
    return [
        Breakdown(
            key=str(row[tag]),
            guard_decided=row["guard_decided"],
            agreement=proportion(row["agreed"], row["judged"]),
            people=_against_people(ANNOTATION, row),
        )
        for row in rows
    ]


def _active_models(scope: Scope, scored: QuerySet[Assessment]) -> list[ActiveModel]:
    decided = {
        (row["model_version"], row["prompt_style"]): row["n"]
        for row in scored.values("model_version", "prompt_style")
        .annotate(n=Count("communication", distinct=True))
        .order_by()
    }
    shadowed = {
        (row["primary__model_version"], row["primary__prompt_style"]): row["n"]
        for row in _pairs(scope)
        .values("primary__model_version", "primary__prompt_style")
        .annotate(n=Count("id"))
        .order_by()
    }
    versions = model_selectors.visible_versions(scope.org, {pk for pk, _ in decided})
    found = [
        ActiveModel(versions[pk], style, count, shadowed.get((pk, style), 0))
        for (pk, style), count in decided.items()
        if pk in versions
    ]
    return sorted(found, key=lambda a: (-a.scored, a.model.name, a.model.version, a.prompt_style))


def compare(scope: Scope) -> Comparison:
    """How the shadowed model's labels and replayed decisions compare with the active
    models' over the campaign's calls decided in [start, end). The caller has found the
    model and the active model visible to the organization and the campaign its own."""
    decided = communication_selectors.scored_assessments(
        scope.org, campaign_id=scope.campaign.pk, start=scope.start, end=scope.end
    )
    itself = Q(model_version=scope.model, prompt_style=scope.prompt_style)
    scored = decided.exclude(itself)
    if scope.active_model is not None:
        scored = scored.filter(model_version=scope.active_model)
    calls = Count("communication", distinct=True)
    annotated = _annotated(scope)
    totals = annotated.aggregate(
        shadowed=Count("id"),
        guard_decided=Count("id", filter=~_JUDGED),
        judged=Count("id", filter=_JUDGED),
        agreed=Count("id", filter=_JUDGED & _AGREED),
        replayed=Count("id", filter=Q(before__isnull=False)),
        unchanged=Count("id", filter=Q(before__isnull=False, before=F("after"))),
        **{
            name: count
            for source in PEOPLE_SOURCES
            for name, count in _people_counts(source).items()
        },
    )
    cells = {
        (row["primary__label"], row["label"]): row["n"]
        for row in _pairs(scope)
        .filter(_JUDGED)
        .values("primary__label", "label")
        .annotate(n=Count("id"))
        .order_by()
    }
    moves = {
        (row["before"], row["after"]): row["n"]
        for row in annotated.filter(Q(before__isnull=False))
        .exclude(Q(before=F("after")))
        .values(*_MOVE)
        .annotate(n=Count("id"))
        .order_by()
    }
    scored_count = scored.aggregate(n=calls)["n"]
    return Comparison(
        model=scope.model,
        campaign=scope.campaign,
        prompt_style=scope.prompt_style,
        active_model=scope.active_model,
        start=scope.start,
        end=scope.end,
        scored=scored_count,
        self_scored=decided.filter(itself).aggregate(n=calls)["n"],
        active_models=_active_models(scope, scored),
        coverage=proportion(totals["shadowed"], scored_count),
        guard_decided=totals["guard_decided"],
        agreement=proportion(totals["agreed"], totals["judged"]),
        confusion=[
            ConfusionCell(active, candidate, cells.get((active, candidate), 0))
            for active in LABELS
            for candidate in LABELS
        ],
        replayed=totals["replayed"],
        fused_not_replayed=is_windowed(scope.campaign.window_policy),
        unchanged=totals["unchanged"],
        changes=[
            DecisionChange(before, after, moves.get((before, after), 0))
            for before, after in TRANSITIONS
        ],
        against_people=[_against_people(source, totals) for source in PEOPLE_SOURCES],
        by_scenario=_breakdown(annotated, "scenario_tag"),
        by_style=_breakdown(annotated, "style_tag"),
    )


def disagreements(
    scope: Scope, *, active_label: str | None = None, candidate_label: str | None = None
) -> QuerySet[ShadowAssessment]:
    """The calls the two models labelled apart (or one confusion cell's), each with the
    active model's label and scores beside the shadowed model's; ids, labels and scores
    only, never text. Paged by the shadow row's `created_at` and id."""
    rows = (
        _pairs(scope)
        .exclude(_AGREED)
        .annotate(
            active_label=F("primary__label"),
            active_score=F("primary__score"),
            active_score_used=Coalesce(
                decision_selectors.engine_score_used(OuterRef("primary")), F("primary__score")
            ),
            active_model_version_id=F("primary__model_version_id"),
            candidate_label=F("label"),
            candidate_score=F("score"),
            candidate_score_used=communication_selectors.shadow_score_used(),
            candidate_guard=F("guard"),
        )
    )
    if active_label:
        rows = rows.filter(primary__label=active_label)
    if candidate_label:
        rows = rows.filter(label=candidate_label)
    return rows


def hypotheses() -> tuple[summaries.HypothesisSummary, ...]:
    """Each hypothesis' verdicts, figures and runs (slice 4.12): the project's, the same
    for every organization, read from the committed summaries."""
    return summaries.load()
