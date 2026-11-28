"""Reads of the datasets slice: labelled examples (ADR-0019), annotation tasks and their
items (ADR-0029), and the dataset registry (ADR-0028). Tenant rows are read with
`.for_org(org)`; the registry's with `.visible_to(org)`, or through their dataset.
The reads of case items (4.9) are `selectors.cases`, re-exported here."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db.models import (
    CharField,
    Count,
    Exists,
    Max,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Value,
)
from django.db.models.functions import MD5, Cast, Coalesce, Concat

from intentguard.communications.models import Communication
from intentguard.core.errors import NotFoundError
from intentguard.datasets.models import (
    Adjudication,
    Annotation,
    AnnotationItem,
    AnnotationTask,
    Dataset,
    DatasetItem,
    DatasetVersion,
    ExampleSource,
    LabeledExample,
    VersionSource,
)
from intentguard.datasets.records import DatasetRecord, ItemRecord, VersionRecord
from intentguard.datasets.selectors.cases import (
    CaseTexts,
    CaseView,
    case_candidate_count,
    case_items_holding,
    case_rank,
    case_ranks,
    case_texts,
    case_texts_of,
    case_view,
    labellable,
    reading_digests,
    text_examples,
)
from intentguard.domain.agreement import Confusion, Figure, Rating, agreement
from intentguard.domain.annotation import ExampleScope, ItemKind, ItemState, shown
from intentguard.domain.research import TEST_SPLIT
from intentguard.orgs.models import Membership, Organization
from intentguard.scoring.dataset_files import split_sha256

# What an example payload reads through a relation.
_PAYLOAD_RELATIONS = ("annotator", "model_version")


def examples_of(
    org: Organization,
    *,
    label: str | None = None,
    source: str | None = None,
    scope: str | None = None,
) -> QuerySet[LabeledExample]:
    qs = LabeledExample.objects.for_org(org).select_related(*_PAYLOAD_RELATIONS)
    if label:
        qs = qs.filter(label=label)
    if source:
        qs = qs.filter(source=source)
    if scope:
        qs = qs.filter(scope=scope)
    return qs


# ---- the dataset registry (ADR-0028) ----------------------------------------------------


def datasets_visible_to(org: Organization) -> QuerySet[Dataset]:
    """The project's datasets and the organization's own."""
    return Dataset.objects.visible_to(org)


def dataset_or_404(org: Organization, dataset_id: uuid.UUID) -> Dataset:
    dataset = datasets_visible_to(org).filter(pk=dataset_id).first()
    if dataset is None:
        raise NotFoundError("Dataset not found")
    return dataset


def _versions_visible_to(org: Organization) -> QuerySet[DatasetVersion]:
    """Versions are scoped through their dataset: the project's and the organization's."""
    return DatasetVersion.objects.filter(
        Q(dataset__org__isnull=True) | Q(dataset__org_id=org.pk)
    ).select_related("dataset")


def versions_of(org: Organization, dataset_id: uuid.UUID) -> QuerySet[DatasetVersion]:
    """The versions of one visible dataset; 404 when the dataset is not visible."""
    dataset = dataset_or_404(org, dataset_id)
    return _versions_visible_to(org).filter(dataset=dataset)


def version_or_404(org: Organization, version_id: uuid.UUID) -> DatasetVersion:
    version = _versions_visible_to(org).filter(pk=version_id).first()
    if version is None:
        raise NotFoundError("Dataset version not found")
    return version


def project_version(name: str, version: int) -> DatasetVersion | None:
    """The project's version `version` of dataset `name`, if registered."""
    return (
        DatasetVersion.objects.filter(
            dataset__org__isnull=True, dataset__name=name, version=version
        )
        .select_related("dataset")
        .first()
    )


def version_by_id(version_id: uuid.UUID) -> DatasetVersion | None:
    return DatasetVersion.objects.select_related("dataset").filter(pk=version_id).first()


def file_versions() -> QuerySet[DatasetVersion]:
    """Every version registered from a folder of the repository, oldest first."""
    return (
        DatasetVersion.objects.filter(source=VersionSource.FILES)
        .select_related("dataset")
        .order_by("created_at", "id")
    )


def file_version_at(source_path: str) -> DatasetVersion | None:
    """The version registered from the folder `source_path`, if any."""
    return file_versions().filter(source_path=source_path).first()


def items_of(version: DatasetVersion) -> QuerySet[DatasetItem]:
    return DatasetItem.objects.filter(version=version).order_by("key")


def split_items(version: DatasetVersion, split: str) -> list[DatasetItem]:
    return list(items_of(version).filter(split=split))


def split_sha256_of(version: DatasetVersion, split: str) -> str:
    """The hash of the items of one split of a version (`dataset_files.split_sha256`)."""
    return split_sha256(items_of(version).filter(split=split).values_list("text_sha256", "label"))


def project_version_with_content(content_sha256: str) -> DatasetVersion | None:
    """The project's version that holds exactly these items, if one is registered."""
    return (
        DatasetVersion.objects.filter(dataset__org__isnull=True, content_sha256=content_sha256)
        .select_related("dataset")
        .first()
    )


def version_record(version: DatasetVersion) -> VersionRecord:
    """The version's registry record, as a run's export carries it: hashes, no text."""
    dataset = version.dataset
    return VersionRecord(
        id=version.pk,
        created_at=version.created_at,
        dataset=DatasetRecord(
            id=dataset.pk,
            name=dataset.name,
            task=dataset.task,  # type: ignore[arg-type]  # the CHECK holds it to the literals
            label_rule=dataset.label_rule,
            case_label_rule=dataset.case_label_rule,
            description=dataset.description,
            created_at=dataset.created_at,
        ),
        version=version.version,
        source=version.source,  # type: ignore[arg-type]
        source_path=version.source_path,
        file_checksums=dict(version.file_checksums),
        manifest=dict(version.manifest),
        manifest_sha256=version.manifest_sha256,
        content_sha256=version.content_sha256,
        item_count=version.item_count,
        provisional=version.provisional,
        provenance=dict(version.provenance),
        leakage_report=dict(version.leakage_report),
        note=version.note,
        items=tuple(
            ItemRecord.model_validate(item, from_attributes=True) for item in items_of(version)
        ),
    )


def owned_dataset_or_404(org: Organization, dataset_id: uuid.UUID) -> Dataset:
    """A dataset the organization owns: the project's datasets take no API write."""
    dataset = Dataset.objects.owned_by(org).filter(pk=dataset_id).first()
    if dataset is None:
        raise NotFoundError("Dataset not found")
    return dataset


def owned_dataset_by_name(org: Organization, name: str) -> Dataset | None:
    return Dataset.objects.owned_by(org).filter(name=name).first()


def newest_version(dataset: Dataset) -> DatasetVersion | None:
    """The dataset's version with the highest number: a new version's parent."""
    return DatasetVersion.objects.filter(dataset=dataset).order_by("-version").first()


def next_version_number(dataset: Dataset) -> int:
    highest = DatasetVersion.objects.filter(dataset=dataset).aggregate(top=Max("version"))["top"]
    return 1 if highest is None else int(highest) + 1


def version_numbered(dataset: Dataset, version: int) -> DatasetVersion | None:
    return (
        DatasetVersion.objects.filter(dataset=dataset, version=version)
        .select_related("dataset")
        .first()
    )


def history_splits(dataset: Dataset) -> dict[str, str]:
    """Each key's split in the newest version of `dataset` that holds it: what a new
    version's items keep."""
    rows = (
        DatasetItem.objects.filter(version__dataset=dataset)
        .order_by("version__version", "key")
        .values_list("key", "split")
    )
    return dict(rows)  # oldest first, so each key keeps its newest split


def registered_test_hashes(org: Organization) -> set[str]:
    """The text hash of every test item of every version the organization may read:
    the project's, the frozen benchmark's included, and its own."""
    return set(
        DatasetItem.objects.filter(split=TEST_SPLIT)
        .filter(Q(version__dataset__org__isnull=True) | Q(version__dataset__org_id=org.pk))
        .values_list("text_sha256", flat=True)
        .distinct()
    )


def trained_elsewhere_hashes(org: Organization, dataset: Dataset) -> set[str]:
    """The text hash of every train or val item of every version of the organization's
    other datasets: a new version of `dataset` keeps those texts out of test, so the
    other dataset's next version can keep them where they are (ADR-0029). The project's
    versions are left out: no cut grows them."""
    return set(
        DatasetItem.objects.filter(version__dataset__org_id=org.pk)
        .exclude(split=TEST_SPLIT)
        .exclude(version__dataset_id=dataset.pk)
        .values_list("text_sha256", flat=True)
        .distinct()
    )


@dataclass(frozen=True, slots=True)
class ExportRow:
    """One item of a version as `manage.py dataset_export` writes it, with its text."""

    item: DatasetItem
    origin: str  # the communication's origin stamp: only `synthetic` items are exported
    text: str | None  # the communication's text; None once purged


def export_rows(version: DatasetVersion) -> list[ExportRow]:
    """Every item of `version` in key order, with its communication's origin stamp (set
    at ingest, never the organization's flag) and its text."""
    items = items_of(version).select_related("communication")
    return [
        ExportRow(
            item=item,
            origin=item.communication.origin if item.communication is not None else "",
            text=item.communication.text if item.communication is not None else None,
        )
        for item in items
    ]


# ---- annotation (ADR-0029) ----------------------------------------------------------------


def _second_readings(task: Any, *, state: str) -> QuerySet[Annotation]:
    """The annotations of `task`'s items in `state` that follow another annotation of
    the same item: one for each item holding two or more."""
    earlier = Annotation.objects.filter(item=OuterRef("item")).filter(
        Q(created_at__lt=OuterRef("created_at"))
        | Q(created_at=OuterRef("created_at"), pk__lt=OuterRef("pk"))
    )
    return Annotation.objects.filter(item__task=task, item__state=state).filter(Exists(earlier))


def _items_counted(readings: QuerySet[Annotation]) -> Coalesce:
    """How many items `readings` belong to, as a correlated subquery."""
    counted = readings.values("item__task").annotate(n=Count("item", distinct=True)).values("n")
    return Coalesce(Subquery(counted[:1]), 0)


def _unavailable_pairs(task: Any) -> dict[str, Coalesce]:
    """The unavailable items of `task` that hold two annotations, and those whose
    annotations agree: a purge after two people read an item keeps it in the agreement.
    Every other item's state says it (agreed: two equal labels; disputed and
    adjudicated: two different; open: fewer than two)."""
    second = _second_readings(task, state=ItemState.UNAVAILABLE.value)
    other_label = Annotation.objects.filter(item=OuterRef("item")).exclude(label=OuterRef("label"))
    return {
        "items_unavailable_paired": _items_counted(second),
        "items_unavailable_agreeing": _items_counted(second.filter(~Exists(other_label))),
    }


def _with_progress(queryset: QuerySet[AnnotationTask]) -> QuerySet[AnnotationTask]:
    """Each task with its items counted by state, and its unavailable items' pairs, as
    `AnnotationTask.progress` and `raw_agreement` read them; every count is the task's
    own, so a page costs what its tasks hold."""
    counts: dict[str, Any] = {
        f"items_{state.value}": Count("items", filter=Q(items__state=state.value))
        for state in ItemState
    }
    counts.update(_unavailable_pairs(OuterRef("pk")))
    return queryset.select_related("created_by").annotate(**counts)


def agreement_counts(task: AnnotationTask) -> dict[str, int]:
    """`_with_progress`'s counts for one task read without them."""
    row = (
        _with_progress(AnnotationTask.objects.filter(pk=task.pk))
        .values(
            *(f"items_{state.value}" for state in ItemState),
            "items_unavailable_paired",
            "items_unavailable_agreeing",
        )
        .get()
    )
    return {name: int(value) for name, value in row.items()}


def tasks_of(org: Organization, *, status: str | None = None) -> QuerySet[AnnotationTask]:
    queryset = AnnotationTask.objects.for_org(org)
    if status:
        queryset = queryset.filter(status=status)
    return _with_progress(queryset)


def task_or_404(org: Organization, task_id: uuid.UUID) -> AnnotationTask:
    task = tasks_of(org).filter(pk=task_id).first()
    if task is None:
        raise NotFoundError("Annotation task not found")
    return task


def tasks_by_ids(org: Organization, task_ids: Collection[uuid.UUID]) -> list[AnnotationTask]:
    """The organization's tasks with these ids; 404 when one is not the organization's."""
    tasks = list(AnnotationTask.objects.for_org(org).filter(pk__in=list(task_ids)))
    if len(tasks) != len(set(task_ids)):
        raise NotFoundError("Annotation task not found")
    return sorted(tasks, key=lambda task: task.created_at)


def selectable_communications(
    org: Organization,
    *,
    campaign_id: uuid.UUID | None,
    event_from: datetime | None,
    event_to: datetime | None,
    channel: str | None,
    not_in_other_task: bool,
) -> QuerySet[Communication]:
    """The communications a task's selection matches: text still stored, then the
    campaign, the period of their event time (`[from, to)`), the channel, and, when
    asked, none that is an item of another task."""
    queryset = Communication.objects.for_org(org).filter(text__isnull=False)
    if campaign_id is not None:
        queryset = queryset.filter(campaign_id=campaign_id)
    if event_from is not None:
        queryset = queryset.filter(event_time__gte=event_from)
    if event_to is not None:
        queryset = queryset.filter(event_time__lt=event_to)
    if channel:
        queryset = queryset.filter(channel=channel)
    if not_in_other_task:
        # A case item has no communication: SQL `NOT IN` over a list holding a null
        # matches nothing, so the subquery reads communications' items alone.
        queryset = queryset.exclude(
            pk__in=AnnotationItem.objects.for_org(org)
            .filter(communication_id__isnull=False)
            .values("communication_id")
        )
    return queryset


def drawn(queryset: QuerySet[Communication], *, seed: int, limit: int) -> list[uuid.UUID]:
    """The first `limit` communications in the seed's order: MD5 of `"<seed>:<id>"`,
    then the id. The same communications and seed always draw the same sample."""
    draw = MD5(Concat(Value(f"{seed}:"), Cast("id", output_field=CharField())))
    return list(
        queryset.annotate(draw=draw).order_by("draw", "id").values_list("pk", flat=True)[:limit]
    )


def items_of_task(task: AnnotationTask, *, state: str | None = None) -> QuerySet[AnnotationItem]:
    queryset = (
        AnnotationItem.objects.for_org(task.org_id).filter(task=task).select_related("added_by")
    )
    if state:
        queryset = queryset.filter(state=state)
    return queryset


def next_item(task: AnnotationTask, *, viewer: Membership) -> AnnotationItem | None:
    """The first open item, in the task's order, that the viewer has not annotated and
    can read whole: open items have fewer than two annotations. A case task's order is
    its items' secret order keys; a case the viewer added is never theirs to read
    (they read its decision), and one with a purged text or grown past its cap is
    skipped (no purge's receiver marks a text a merge brought in); its refused
    annotation makes it unavailable."""
    candidates = (
        items_of_task(task, state=ItemState.OPEN.value)
        .filter(Q(kind=ItemKind.CASE.value) | Q(communication__text__isnull=False))
        .exclude(annotations__annotator_id=viewer.user_id)
        .exclude(added_by_id=viewer.user_id)
        .select_related("communication")
        .order_by("order_key", "position", "id")
    )
    return next((item for item in candidates.iterator(chunk_size=50) if labellable(item)), None)


def _annotations_of(items: Sequence[AnnotationItem]) -> dict[uuid.UUID, list[Annotation]]:
    found: dict[uuid.UUID, list[Annotation]] = defaultdict(list)
    for annotation in (
        Annotation.objects.filter(item__in=list(items))
        .select_related("annotator")
        .order_by("created_at", "id")
    ):
        found[annotation.item_id].append(annotation)
    return found


def _adjudications_of(items: Sequence[AnnotationItem]) -> dict[uuid.UUID, Adjudication]:
    return {
        adjudication.item_id: adjudication
        for adjudication in Adjudication.objects.filter(item__in=list(items)).select_related(
            "adjudicator"
        )
    }


def _annotator(annotation: Annotation) -> str:
    return str(annotation.annotator_id)


@dataclass(frozen=True, slots=True)
class ItemRow:
    """An item as a task's item list shows it: both annotations once it has two
    (none before: the blind rule), and its adjudication."""

    item: AnnotationItem
    annotation_count: int
    annotations: tuple[Annotation, ...]
    adjudication: Adjudication | None
    rank: int | None = None  # a case's place in its task's served order

    @property
    def id(self) -> uuid.UUID:
        return self.item.pk

    @property
    def task_id(self) -> uuid.UUID:
        return self.item.task_id

    @property
    def kind(self) -> str:
        return self.item.kind

    @property
    def position(self) -> int:
        """A communication's place in the seed's draw; a case's rank in its task's
        secret order, never the order it was added in."""
        return self.rank if self.rank is not None else self.item.position

    @property
    def state(self) -> str:
        return self.item.state

    @property
    def added_by_display(self) -> str | None:
        """Who added a case (they may not annotate it); selectors load `added_by`."""
        return self.item.added_by.email if self.item.added_by is not None else None

    @property
    def window_id(self) -> str | None:
        return self.item.window_id or None

    @property
    def window_start(self) -> datetime | None:
        return self.item.window_start

    @property
    def window_end(self) -> datetime | None:
        return self.item.window_end

    @property
    def created_at(self) -> datetime | None:
        """Null for a case: its times would tell the order cases were added in."""
        return None if self.item.is_case else self.item.created_at

    @property
    def updated_at(self) -> datetime | None:
        return None if self.item.is_case else self.item.updated_at


def item_rows(items: Sequence[AnnotationItem]) -> list[ItemRow]:
    """The page's items with their annotations and adjudications, in two queries, and a
    case task's ranks in one more."""
    annotations = _annotations_of(items)
    adjudications = _adjudications_of(items)
    cases = [item for item in items if item.is_case]
    ranks = case_ranks(cases[0].task_id) if cases else {}
    return [
        ItemRow(
            item=item,
            annotation_count=len(annotations.get(item.pk, [])),
            annotations=tuple(
                shown(
                    annotations.get(item.pk, []),
                    annotator_of=_annotator,
                    viewer=None,
                    sees_complete=True,
                )
            ),
            adjudication=adjudications.get(item.pk),
            rank=ranks.get(item.pk),
        )
        for item in items
    ]


@dataclass(frozen=True, slots=True)
class ItemDetail:
    """An item as one person reads it: the communication's text, or the case's texts
    (never their metadata or any assessment), their own annotation, and, once the item
    has two and they may adjudicate, both annotations and the adjudication."""

    item: AnnotationItem
    communication: Communication | None
    case: CaseView | None  # a case's texts and their digest
    annotation_count: int
    mine: Annotation | None
    annotations: tuple[Annotation, ...]
    adjudication: Adjudication | None
    added_by_you: bool  # a case the viewer added: another person labels it
    rank: int | None = None  # a case's place in its task's served order

    @property
    def id(self) -> uuid.UUID:
        return self.item.pk

    @property
    def task_id(self) -> uuid.UUID:
        return self.item.task_id

    @property
    def kind(self) -> str:
        return self.item.kind

    @property
    def position(self) -> int:
        """As `ItemRow.position`: a case's rank in its task's secret order."""
        return self.rank if self.rank is not None else self.item.position

    @property
    def state(self) -> str:
        return self.item.state


def item_or_404(task: AnnotationTask, item_id: uuid.UUID) -> AnnotationItem:
    item = items_of_task(task).select_related("communication").filter(pk=item_id).first()
    if item is None:
        raise NotFoundError("Annotation item not found")
    return item


def item_detail(item: AnnotationItem, *, viewer: Membership, sees_complete: bool) -> ItemDetail:
    """`item` as `viewer` may read it (`domain.annotation.shown`)."""
    annotations = _annotations_of([item]).get(item.pk, [])
    mine = next((a for a in annotations if a.annotator_id == viewer.user_id), None)
    visible = shown(annotations, annotator_of=_annotator, viewer=None, sees_complete=sees_complete)
    return ItemDetail(
        item=item,
        communication=item.communication,
        case=case_view(item) if item.is_case else None,
        annotation_count=len(annotations),
        mine=mine,
        annotations=tuple(visible),
        adjudication=_adjudications_of([item]).get(item.pk) if visible else None,
        added_by_you=item.added_by_id is not None and item.added_by_id == viewer.user_id,
        rank=case_rank(item) if item.is_case else None,
    )


def readings_of(items: Collection[uuid.UUID] | QuerySet[AnnotationItem]) -> list[Rating]:
    """The annotations of these items, oldest first, as agreement ratings."""
    rows = (
        Annotation.objects.filter(item__in=items)
        .order_by("created_at", "id")
        .values_list("item_id", "annotator_id", "label")
    )
    return [Rating(str(item), str(annotator), label) for item, annotator, label in rows]


def task_ratings(task: AnnotationTask) -> list[Rating]:
    """The annotations of the task's items, whatever their state: agreement is computed
    over the items among them that hold two, so a purge never moves a figure."""
    return readings_of(items_of_task(task))


@dataclass(frozen=True, slots=True)
class PairView:
    """Cohen's kappa of two annotators, named by their user ids and emails."""

    annotator_a: uuid.UUID
    annotator_a_display: str
    annotator_b: uuid.UUID
    annotator_b_display: str
    value: float | None
    n: int
    observed: float | None
    expected: float | None


@dataclass(frozen=True, slots=True)
class AgreementView:
    task_id: uuid.UUID
    items: int
    annotators: int
    raw: Figure
    kappa: tuple[PairView, ...]
    alpha: Figure
    confusion: Confusion


def task_agreement(task: AnnotationTask) -> AgreementView:
    """Every agreement figure over the task's completed items (`domain.agreement`)."""
    result = agreement(task_ratings(task))
    emails = {
        str(user_id): email
        for user_id, email in Annotation.objects.filter(item__task=task)
        .values_list("annotator_id", "annotator__email")
        .distinct()
    }
    return AgreementView(
        task_id=task.pk,
        items=result.items,
        annotators=result.annotators,
        raw=result.raw,
        kappa=tuple(
            PairView(
                annotator_a=uuid.UUID(pair.annotators[0]),
                annotator_a_display=emails.get(pair.annotators[0], ""),
                annotator_b=uuid.UUID(pair.annotators[1]),
                annotator_b_display=emails.get(pair.annotators[1], ""),
                value=pair.value,
                n=pair.n,
                observed=pair.observed,
                expected=pair.expected,
            )
            for pair in result.kappa
        ),
        alpha=result.alpha,
        confusion=result.confusion,
    )


def annotation_examples(
    org: Organization,
    task_ids: Collection[uuid.UUID],
    *,
    scope: str = ExampleScope.COMMUNICATION,
) -> QuerySet[LabeledExample]:
    """The labelled examples of `scope` the items of these tasks wrote, newest first: a
    communication's, or a case's (4.9)."""
    return (
        LabeledExample.objects.for_org(org)
        .filter(
            source=ExampleSource.ANNOTATION,
            annotation_item__task_id__in=list(task_ids),
            scope=scope,
        )
        .select_related("communication", "annotation_item")
        .order_by("-created_at", "-id")
    )


def review_examples(
    org: Organization,
    *,
    start: datetime | None,
    end: datetime | None,
    scope: str = ExampleScope.COMMUNICATION,
) -> QuerySet[LabeledExample]:
    """The organization's review and override examples of `scope` written in
    `[start, end)`, newest first."""
    # A case-scoped example labels a fused decision's case, not its text (ADR-0035):
    # text-level readers take communication-scoped ones only.
    queryset = LabeledExample.objects.for_org(org).filter(
        source__in=[ExampleSource.REVIEW, ExampleSource.OVERRIDE],
        scope=scope,
    )
    if start is not None:
        queryset = queryset.filter(created_at__gte=start)
    if end is not None:
        queryset = queryset.filter(created_at__lt=end)
    return queryset.select_related("communication").order_by("-created_at", "-id")


def candidate_count(
    org: Organization,
    task_ids: Collection[uuid.UUID],
    *,
    reviews: bool,
    start: datetime | None,
    end: datetime | None,
) -> int:
    """How many communications a version of these tasks (and reviews) could hold: the
    distinct communications of their examples, counted without loading any."""
    chosen = Q(pk__in=annotation_examples(org, task_ids).values("communication_id"))
    if reviews:
        chosen |= Q(pk__in=review_examples(org, start=start, end=end).values("communication_id"))
    return Communication.objects.for_org(org).filter(chosen).count()


def adjudicator_count(item_ids: Collection[uuid.UUID]) -> int:
    return (
        Adjudication.objects.filter(item_id__in=list(item_ids))
        .values("adjudicator_id")
        .distinct()
        .count()
    )


# ---- what a comparison of models reads (ADR-0032) ------------------------------------------

# Where a person's label comes from, annotations first: two people labelled the text
# blind, while a reviewer saw the active model's score, on a call it had sent to review
# (its label there is UNCERTAIN by construction) or decided (an override).
PEOPLE_SOURCES: tuple[str, ...] = (
    ExampleSource.ANNOTATION.value,
    ExampleSource.REVIEW.value,
    ExampleSource.OVERRIDE.value,
)


def people_label(org: Organization, communication: OuterRef, source: str) -> Subquery:
    """The newest label a person of `source` (`annotation`, `review` or `override`) gave
    the communication; null when none did. A case-scoped example labels a fused
    decision's case, not this text (ADR-0035), so it is not read."""
    return Subquery(
        LabeledExample.objects.for_org(org)
        .filter(communication=communication, source=source, scope=ExampleScope.COMMUNICATION)
        .order_by("-created_at", "-id")
        .values("label")[:1],
        output_field=CharField(),
    )


def annotation_tag(org: Organization, communication: OuterRef, field: str) -> Subquery:
    """The newest annotation's `scenario` or `style` for the communication; null when no
    annotation tagged it."""
    return Subquery(
        LabeledExample.objects.for_org(org)
        .filter(
            communication=communication,
            source=ExampleSource.ANNOTATION,
            scope=ExampleScope.COMMUNICATION,  # a case's tags are the case's (4.9)
        )
        .exclude(**{field: ""})
        .order_by("-created_at", "-id")
        .values(field)[:1],
        output_field=CharField(),
    )


__all__ = [
    "CaseTexts",
    "CaseView",
    "case_candidate_count",
    "case_items_holding",
    "case_rank",
    "case_ranks",
    "case_texts",
    "case_texts_of",
    "case_view",
    "labellable",
    "reading_digests",
    "text_examples",
]
