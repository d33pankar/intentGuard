"""Labelled examples, annotation (ADR-0029) and the dataset registry (ADR-0028), for
researchers and annotators. Session only: annotation is a person's work, never an
integration's, and no API key holds `research.manage` or `datasets.annotate`.

The annotate view is blind: an item's payload carries its text, or a case's texts
(slice 4.9: each with its channel and event time alone), and the caller's own
annotation, never another person's label before the item has two, nor the model's
label, score or evidence, a decision, an id that leads to them, nor a seeded `expected`.
"""

from __future__ import annotations

import uuid
from typing import Literal

from django.http import HttpRequest
from ninja import Query, Router, Status
from ninja.throttling import BaseThrottle

from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.pagination import paginate
from intentguard.core.throttling import ActorRateThrottle
from intentguard.datasets import selectors, services
from intentguard.datasets.schemas import (
    AdjudicationOut,
    AgreementOut,
    AnnotationIn,
    AnnotationItemDetailOut,
    AnnotationItemOut,
    AnnotationItemPage,
    AnnotationOut,
    AnnotationTaskIn,
    AnnotationTaskOut,
    AnnotationTaskPage,
    CaseItemIn,
    DatasetIn,
    DatasetOut,
    DatasetPage,
    DatasetVersionDetailOut,
    DatasetVersionIn,
    DatasetVersionPage,
    DatasetVersionPreviewOut,
    LabeledExamplePage,
)
from intentguard.domain.annotation import TaskStatus
from intentguard.domain.auth import Permission, can
from intentguard.orgs.context import current_membership
from intentguard.orgs.models import Membership
from intentguard.orgs.services import require

router = Router(tags=["datasets"], auth=session_auth)
datasets_router = Router(tags=["datasets"], auth=session_auth)
tasks_router = Router(tags=["annotation"], auth=session_auth)
READ: list[BaseThrottle] = [ActorRateThrottle("read")]
WRITE: list[BaseThrottle] = [ActorRateThrottle("write")]


def _researcher(request: HttpRequest) -> Membership:
    return require(current_membership(request), Permission.RESEARCH_MANAGE)


def _annotator(request: HttpRequest) -> Membership:
    return require(current_membership(request), Permission.DATASETS_ANNOTATE)


@router.get(
    "",
    response=Envelope[LabeledExamplePage],
    throttle=READ,
    operation_id="labeled_examples_list",
    summary="Labelled examples with their provenance (research.manage)",
)
def list_examples(
    request: HttpRequest,
    label: str | None = Query(default=None, max_length=16),
    source: str | None = Query(default=None, max_length=16),
    scope: Literal["communication", "case"] | None = Query(
        default=None, description="`communication`, or `case` (a fused decision's verdict)"
    ),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[LabeledExamplePage]:
    membership = _researcher(request)
    queryset = selectors.examples_of(membership.org, label=label, source=source, scope=scope)
    page = paginate(queryset, cursor=cursor, limit=limit)
    return ok(LabeledExamplePage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


# ---- datasets and their versions --------------------------------------------------------


@datasets_router.get(
    "",
    response=Envelope[DatasetPage],
    throttle=READ,
    operation_id="datasets_list",
    summary="Datasets: the project's and the organization's own, newest first (research.manage)",
)
def list_datasets(
    request: HttpRequest,
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[DatasetPage]:
    membership = _researcher(request)
    page = paginate(selectors.datasets_visible_to(membership.org), cursor=cursor, limit=limit)
    return ok(DatasetPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@datasets_router.post(
    "",
    response={201: Envelope[DatasetOut]},
    throttle=WRITE,
    operation_id="datasets_create",
    summary="Create a dataset of the organization, to cut versions from annotations",
    description=(
        "`research.manage`. The name is lowercase letters and digits joined by hyphens, "
        "unique in the organization (409 `dataset_name_taken`). An `intent` dataset's "
        "versions are cut from communication tasks; a `multichannel` one's from case "
        "tasks labelled under its `case_label_rule` (default `wts-case-rule-1`)."
    ),
)
def create_dataset(request: HttpRequest, payload: DatasetIn) -> Status[Envelope[DatasetOut]]:
    dataset = services.create_dataset(
        actor=_researcher(request),
        name=payload.name,
        task=payload.task,
        label_rule=payload.label_rule,
        case_label_rule=payload.case_label_rule,
        description=payload.description,
    )
    return Status(201, ok(DatasetOut.from_orm(dataset)))


@datasets_router.get(
    "/{dataset_id}/versions",
    response=Envelope[DatasetVersionPage],
    throttle=READ,
    operation_id="dataset_versions_list",
    summary="A dataset's versions, newest first (research.manage)",
)
def list_versions(
    request: HttpRequest,
    dataset_id: uuid.UUID,
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[DatasetVersionPage]:
    membership = _researcher(request)
    queryset = selectors.versions_of(membership.org, dataset_id)
    page = paginate(queryset, cursor=cursor, limit=limit)
    return ok(DatasetVersionPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@datasets_router.post(
    "/{dataset_id}/versions",
    response={201: Envelope[DatasetVersionDetailOut]},
    throttle=WRITE,
    operation_id="dataset_versions_create",
    summary="Cut a version of the dataset from closed annotation tasks (research.manage)",
    description=(
        "The items are the labelled examples of the closed tasks named, and the review "
        "examples written in the period when one is given; an example enters only with "
        "training consent or a synthetic origin, and only while its text is stored. A "
        "parent version's items keep their split; new items are dealt by the seed. 409 "
        "`task_not_closed`; 422 `dataset_empty` when no example can enter, "
        "`dataset_leakage` when a leakage check fails (the fields name the checks and "
        "the item keys, never a text), `dataset_split_empty` when a split would hold no "
        "item, and `dataset_stranded` when more than a quarter of the items would be "
        "stranded by registered test splits (`provenance.stranded` reports them below "
        "that). `dataset_versions_preview` shows all of it first. The project's datasets "
        "take no API write (404)."
    ),
)
def create_version(
    request: HttpRequest, dataset_id: uuid.UUID, payload: DatasetVersionIn
) -> Status[Envelope[DatasetVersionDetailOut]]:
    version = services.cut_version(
        actor=_researcher(request), dataset_id=dataset_id, request=_version_request(payload)
    )
    return Status(201, ok(DatasetVersionDetailOut.from_orm(version)))


@datasets_router.post(
    "/{dataset_id}/versions/preview",
    response=Envelope[DatasetVersionPreviewOut],
    throttle=WRITE,
    operation_id="dataset_versions_preview",
    summary="What a cut would do, written nowhere (research.manage)",
    description=(
        "A dry run of `dataset_versions_create` with the same body: the counts of the version "
        "it would write, what it would leave out per reason and strand (texts in a registered "
        "test split that an earlier version trained or validated on), its leakage report, and "
        "the refusal it would meet (`dataset_leakage`, `dataset_split_empty`, "
        "`dataset_stranded`; null when it would be written). Nothing is written, so a dry run "
        "never fixes the organization's test set. A request that cannot be cut at all is "
        "refused as the cut is (409 `task_not_closed`, 422 `dataset_empty`)."
    ),
)
def preview_version(
    request: HttpRequest, dataset_id: uuid.UUID, payload: DatasetVersionIn
) -> Envelope[DatasetVersionPreviewOut]:
    preview = services.preview_version(
        actor=_researcher(request),
        dataset_id=dataset_id,
        request=_version_request(payload),
    )
    return ok(DatasetVersionPreviewOut.from_orm(preview))


def _version_request(payload: DatasetVersionIn) -> services.VersionRequest:
    return services.VersionRequest(
        task_ids=tuple(payload.task_ids),
        reviews_from=payload.reviews_from,
        reviews_to=payload.reviews_to,
        seed=payload.seed,
        note=payload.note,
    )


@datasets_router.get(
    "/versions/{version_id}",
    response=Envelope[DatasetVersionDetailOut],
    throttle=READ,
    operation_id="dataset_versions_get",
    summary="A dataset version: its manifest, counts and checksums (research.manage)",
)
def get_version(request: HttpRequest, version_id: uuid.UUID) -> Envelope[DatasetVersionDetailOut]:
    membership = _researcher(request)
    version = selectors.version_or_404(membership.org, version_id)
    return ok(DatasetVersionDetailOut.from_orm(version))


# ---- annotation tasks -------------------------------------------------------------------


@tasks_router.get(
    "",
    response=Envelope[AnnotationTaskPage],
    throttle=READ,
    operation_id="annotation_tasks_list",
    summary="Annotation tasks with their progress and raw agreement, newest first",
    description="`datasets.annotate`.",
)
def list_tasks(
    request: HttpRequest,
    status: str | None = Query(default=None, pattern=r"^(open|closed)$"),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[AnnotationTaskPage]:
    membership = _annotator(request)
    page = paginate(selectors.tasks_of(membership.org, status=status), cursor=cursor, limit=limit)
    return ok(AnnotationTaskPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@tasks_router.post(
    "",
    response={201: Envelope[AnnotationTaskOut]},
    throttle=WRITE,
    operation_id="annotation_tasks_create",
    summary="Create an annotation task over a seeded sample of communications",
    description=(
        "`research.manage`. A `communication` task's selection filters the "
        "organization's communications that still hold their text (campaign, event time "
        "in `[event_from, event_to)`, channel, none that another task holds) and draws "
        "`sample_size` of them, at most 5,000, in the seed's order. 422 `task_empty` "
        "when none matches. A `case` task takes no selection: it is created empty, gets "
        "its cases from `annotation_items_create` and serves them in a secret order of "
        "its own. `label_rule` defaults to the kind's (`wts-label-rule-1` for texts, "
        "`wts-case-rule-1` for cases); the other kind's is refused (422)."
    ),
)
def create_task(
    request: HttpRequest, payload: AnnotationTaskIn
) -> Status[Envelope[AnnotationTaskOut]]:
    selection = payload.selection
    task = services.create_task(
        actor=_researcher(request),
        name=payload.name,
        instructions=payload.instructions,
        label_rule=payload.label_rule or "",
        kind=payload.kind,
        selection=None
        if selection is None
        else services.TaskSelection(
            sample_size=selection.sample_size,
            seed=selection.seed,
            campaign_id=selection.campaign_id,
            event_from=selection.event_from,
            event_to=selection.event_to,
            channel=selection.channel,
            not_in_other_task=selection.not_in_other_task,
        ),
    )
    return Status(201, ok(AnnotationTaskOut.from_orm(task)))


@tasks_router.get(
    "/{task_id}",
    response=Envelope[AnnotationTaskOut],
    throttle=READ,
    operation_id="annotation_tasks_get",
    summary="An annotation task, with its items counted by state",
    description="`datasets.annotate`.",
)
def get_task(request: HttpRequest, task_id: uuid.UUID) -> Envelope[AnnotationTaskOut]:
    membership = _annotator(request)
    return ok(AnnotationTaskOut.from_orm(selectors.task_or_404(membership.org, task_id)))


@tasks_router.post(
    "/{task_id}/close",
    response=Envelope[AnnotationTaskOut],
    throttle=WRITE,
    operation_id="annotation_tasks_close",
    summary="Close an annotation task",
    description=(
        "`research.manage`. 409 `task_has_disputes` while a disputed item waits for an "
        "adjudication, `task_closed` when the task is closed already."
    ),
)
def close_task(request: HttpRequest, task_id: uuid.UUID) -> Envelope[AnnotationTaskOut]:
    task = services.close_task(actor=_researcher(request), task_id=task_id)
    return ok(AnnotationTaskOut.from_orm(task))


@tasks_router.get(
    "/{task_id}/agreement",
    response=Envelope[AgreementOut],
    throttle=READ,
    operation_id="annotation_tasks_agreement",
    summary="How often the annotators agree: raw agreement, kappa per pair, alpha, confusion",
    description=(
        "`research.manage`. Over the task's items that hold two annotations, whatever "
        "their state. Each figure carries its `n`; a value is null where undefined."
    ),
)
def task_agreement(request: HttpRequest, task_id: uuid.UUID) -> Envelope[AgreementOut]:
    membership = _researcher(request)
    task = selectors.task_or_404(membership.org, task_id)
    return ok(AgreementOut.from_orm(selectors.task_agreement(task)))


# ---- items, annotations and adjudications -----------------------------------------------


def _detail(
    membership: Membership, item_id: uuid.UUID, task_id: uuid.UUID
) -> AnnotationItemDetailOut:
    task = selectors.task_or_404(membership.org, task_id)
    item = selectors.item_or_404(task, item_id)
    detail = selectors.item_detail(
        item,
        viewer=membership,
        sees_complete=can(membership.role, Permission.RESEARCH_MANAGE),
    )
    return AnnotationItemDetailOut.from_orm(detail)


@tasks_router.get(
    "/{task_id}/next",
    response={200: Envelope[AnnotationItemDetailOut], 204: None},
    throttle=READ,
    operation_id="annotation_items_next",
    summary="The next item you have not annotated that still needs an annotation",
    description=(
        "`datasets.annotate`. The item's text and nothing that could steer the reading: "
        "no other person's label, no model output. 204 when no item is left for you."
    ),
)
def next_item(
    request: HttpRequest, task_id: uuid.UUID
) -> Status[Envelope[AnnotationItemDetailOut]] | Status[None]:
    membership = _annotator(request)
    task = selectors.task_or_404(membership.org, task_id)
    if (
        task.status != TaskStatus.OPEN
        or (item := selectors.next_item(task, viewer=membership)) is None
    ):
        return Status(204, None)
    return Status(200, ok(_detail(membership, item.pk, task.pk)))


@tasks_router.get(
    "/{task_id}/items",
    response=Envelope[AnnotationItemPage],
    throttle=READ,
    operation_id="annotation_items_list",
    summary="A task's items in order, with both annotations once an item has two",
    description="`research.manage`. Filter by `state`.",
)
def list_items(
    request: HttpRequest,
    task_id: uuid.UUID,
    state: str | None = Query(
        default=None, pattern=r"^(open|agreed|disputed|adjudicated|unavailable)$"
    ),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[AnnotationItemPage]:
    membership = _researcher(request)
    task = selectors.task_or_404(membership.org, task_id)
    queryset = selectors.items_of_task(task, state=state)
    page = paginate(queryset, cursor=cursor, limit=limit, descending=False)
    rows = selectors.item_rows(page.items)
    return ok(AnnotationItemPage(items=rows, next_cursor=page.next_cursor))  # type: ignore[arg-type]


@tasks_router.post(
    "/{task_id}/items",
    response={201: Envelope[AnnotationItemOut]},
    throttle=WRITE,
    operation_id="annotation_items_create",
    summary="Add a case to a case task: one customer and campaign in one window",
    description=(
        "`research.manage`. The customer (its effective customer is kept) and the "
        "campaign are the organization's (404); the campaign decides by windows and the "
        "window is one of its: a month for a monthly campaign, `rolling_30d` with its "
        "`window_end` for a rolling one (422 `case_not_windowed`). The case is the "
        "window's communications of the customer's merge group: 422 `case_empty` when it "
        "holds none, 409 `case_too_large` above 50, `item_unavailable` when a text was "
        "purged, `case_in_task` when the task holds the case, `task_full` at 2,000 "
        "cases, `task_closed`; 422 `task_kind_mismatch` for a communication task."
    ),
)
def create_case_item(
    request: HttpRequest, task_id: uuid.UUID, payload: CaseItemIn
) -> Status[Envelope[AnnotationItemOut]]:
    membership = _researcher(request)
    item = services.add_case(
        actor=membership,
        task_id=task_id,
        case=services.CaseRequest(
            customer_id=payload.customer_id,
            campaign_id=payload.campaign_id,
            window_id=payload.window_id,
            window_end=payload.window_end,
        ),
    )
    return Status(201, ok(AnnotationItemOut.from_orm(selectors.item_rows([item])[0])))


@tasks_router.get(
    "/{task_id}/items/{item_id}",
    response=Envelope[AnnotationItemDetailOut],
    throttle=READ,
    operation_id="annotation_items_get",
    summary="An item: its text, or its case's texts, and your own annotation",
    description=(
        "`datasets.annotate`. A case's texts are its window's communications of the "
        "customer's merge group in time order: channel, event time and text alone (null "
        "once purged). Once the item has two annotations, a `research.manage` holder "
        "also gets both, and the adjudication when there is one."
    ),
)
def get_item(
    request: HttpRequest, task_id: uuid.UUID, item_id: uuid.UUID
) -> Envelope[AnnotationItemDetailOut]:
    return ok(_detail(_annotator(request), item_id, task_id))


@tasks_router.post(
    "/{task_id}/items/{item_id}/annotations",
    response={201: Envelope[AnnotationOut]},
    throttle=WRITE,
    operation_id="annotations_create",
    summary="Record your reading of an item: a label, and a scenario, a style and a note",
    description=(
        "`datasets.annotate`. Two people annotate each item. 409 `already_annotated` "
        "when you did, `item_complete` when it has two, `task_closed` when the task is "
        "closed, `item_unavailable` when its text was purged (a case's: any of its "
        "texts; the case is then unavailable, as it is on `case_too_large` when it grew "
        "past 50). A case's annotation sends the `texts_digest` it was shown (422 without "
        "it); 409 `case_changed` when the case's texts changed since: read it again; "
        "`adder_not_blind` for the member who added the case from its decision."
    ),
)
def create_annotation(
    request: HttpRequest, task_id: uuid.UUID, item_id: uuid.UUID, payload: AnnotationIn
) -> Status[Envelope[AnnotationOut]]:
    annotation = services.record_annotation(
        actor=_annotator(request),
        task_id=task_id,
        item_id=item_id,
        label=payload.label,
        scenario=payload.scenario,
        style=payload.style,
        note=payload.note,
        texts_digest=payload.texts_digest,
    )
    return Status(201, ok(AnnotationOut.from_orm(annotation)))


@tasks_router.post(
    "/{task_id}/items/{item_id}/adjudication",
    response={201: Envelope[AdjudicationOut]},
    throttle=WRITE,
    operation_id="adjudications_create",
    summary="Settle a disputed item: the final label, and the scenario and style",
    description=(
        "`research.manage`, the two annotators included, and a case's adder (who reads "
        "both readings anyway). 409 `not_disputed` for an item that is not disputed; a "
        "case's sends its `texts_digest`, as an annotation does."
    ),
)
def create_adjudication(
    request: HttpRequest, task_id: uuid.UUID, item_id: uuid.UUID, payload: AnnotationIn
) -> Status[Envelope[AdjudicationOut]]:
    adjudication = services.record_adjudication(
        actor=_researcher(request),
        task_id=task_id,
        item_id=item_id,
        label=payload.label,
        scenario=payload.scenario,
        style=payload.style,
        note=payload.note,
        texts_digest=payload.texts_digest,
    )
    return Status(201, ok(AdjudicationOut.from_orm(adjudication)))
