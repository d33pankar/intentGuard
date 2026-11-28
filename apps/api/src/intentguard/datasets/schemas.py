from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from ninja import Schema
from pydantic import Field

from intentguard.domain.annotation import (
    INSTRUCTIONS_MAX_CHARS,
    NOTE_MAX_CHARS,
    TASK_MAX_ITEMS,
    TASK_NAME_MAX_CHARS,
)
from intentguard.modelregistry.schemas import ModelVersionBriefOut
from intentguard.scoring.dataset_files import FROZEN_LABEL_RULE


class LabeledExampleOut(Schema):
    id: uuid.UUID
    communication_id: uuid.UUID
    assessment_id: uuid.UUID | None
    label: str
    source: str
    annotator_display: str
    annotator_role: str
    origin: str
    consent: str
    text_sha256: str
    model_version: ModelVersionBriefOut | None
    model_label: str
    model_score: float | None
    policy_id: uuid.UUID | None
    # `communication`, or `case` for a verdict on a fused decision, which labels the case
    # (`case_key`: the effective customer, the campaign and the window, ADR-0035), not
    # its newest text; `case_key` is blank for a communication's example.
    scope: str
    case_key: str
    created_at: datetime


class LabeledExamplePage(Schema):
    items: list[LabeledExampleOut]
    next_cursor: str | None


class DatasetOut(Schema):
    id: uuid.UUID
    name: str
    task: str  # `intent` (one text, one label) or `multichannel` (cases of texts)
    label_rule: str  # the texts' label rule
    case_label_rule: str  # a multichannel dataset's case label rule; blank for intent
    description: str
    is_project: bool  # the project's (read from the repository), not the organization's
    created_at: datetime


class DatasetPage(Schema):
    items: list[DatasetOut]
    next_cursor: str | None


class DatasetVersionOut(Schema):
    id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_name: str
    version: int
    source: str
    source_path: str
    item_count: int
    provisional: bool
    manifest_sha256: str
    content_sha256: str
    parent_id: uuid.UUID | None
    note: str
    created_at: datetime


class DatasetVersionPage(Schema):
    items: list[DatasetVersionOut]
    next_cursor: str | None


class DatasetVersionDetailOut(DatasetVersionOut):
    """A version with its manifest, its counts and its files' checksums. Hashes and
    counts only: no item's text."""

    manifest: dict[str, Any]
    counts: dict[str, Any]
    file_checksums: dict[str, str]
    provenance: dict[str, Any]
    leakage_report: dict[str, Any]


# ---- writes to the registry (ADR-0029) ----------------------------------------------------


class DatasetIn(Schema):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    # `intent`: versions cut from single communications; `multichannel`: from cases (4.9).
    task: Literal["intent", "multichannel"] = "intent"
    label_rule: str = Field(default=FROZEN_LABEL_RULE, min_length=1, max_length=64)
    # A multichannel dataset's case label rule (its case tasks label under it); blank,
    # the default, for an intent dataset, and `wts-case-rule-1` when a multichannel one
    # leaves it out.
    case_label_rule: str = Field(default="", max_length=64)
    description: str = Field(default="", max_length=2000)


class DatasetVersionIn(Schema):
    task_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    # Review and override examples written in [reviews_from, reviews_to); none when both
    # are left out.
    reviews_from: datetime | None = None
    reviews_to: datetime | None = None
    seed: int = Field(default=0, ge=0, le=2**31 - 1)
    note: str = Field(default="", max_length=2000)


class RefusalOut(Schema):
    """The refusal a cut would meet: its problem code, title and detail, and the fields
    at fault (the checks, the splits; item keys only, never a text)."""

    code: str
    title: str
    detail: str
    fields: dict[str, str]


class DatasetVersionPreviewOut(Schema):
    """What a cut would do, written nowhere: the counts of the version it would write
    (as `counts` of a version), what it would leave out per reason and strand, its
    leakage report, and the refusal it would meet (null: it would be written)."""

    item_count: int
    counts: dict[str, Any]
    excluded: dict[str, Any]
    # Items left out because their text is in a registered test split while an earlier
    # version trained or validated on them: `count`, `share` of the items considered,
    # and the first `keys`. More than a quarter refuses the cut (`dataset_stranded`).
    stranded: dict[str, Any]
    leakage_report: dict[str, Any]
    refusal: RefusalOut | None


# ---- annotation (ADR-0029) ----------------------------------------------------------------


class TaskSelectionIn(Schema):
    """What chooses a task's items: the filter, then a seeded sample of what matches."""

    campaign_id: uuid.UUID | None = None
    # The communications' event time in [event_from, event_to).
    event_from: datetime | None = None
    event_to: datetime | None = None
    channel: str | None = Field(default=None, pattern=r"^(call|email|chat|form)$")
    not_in_other_task: bool = False  # leave out communications another task holds
    sample_size: int = Field(ge=1, le=TASK_MAX_ITEMS)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)


class AnnotationTaskIn(Schema):
    name: str = Field(min_length=1, max_length=TASK_NAME_MAX_CHARS)
    # `communication` draws its items from `selection`; `case` (4.9) is created empty,
    # takes no selection, and gets its cases from `annotation_items_create`.
    kind: Literal["communication", "case"] = "communication"
    # Left out: the kind's own rule (`wts-label-rule-1` for texts, `wts-case-rule-1` for
    # cases); the other kind's rule is refused (422).
    label_rule: str | None = Field(default=None, min_length=1, max_length=64)
    instructions: str = Field(default="", max_length=INSTRUCTIONS_MAX_CHARS)
    selection: TaskSelectionIn | None = None


class TaskProgressOut(Schema):
    total: int
    open: int
    agreed: int
    disputed: int
    adjudicated: int
    unavailable: int


class FigureOut(Schema):
    """A figure and the items it is computed over; `value` is null where undefined."""

    value: float | None
    n: int


class AnnotationTaskOut(Schema):
    id: uuid.UUID
    name: str
    kind: str  # `communication` or `case`
    label_rule: str
    instructions: str
    status: str
    selection: dict[str, Any]
    created_by_display: str
    progress: TaskProgressOut
    # The share of the items holding two annotations whose labels agree, whatever their
    # state: `annotation_tasks_agreement`'s raw agreement.
    raw_agreement: FigureOut
    created_at: datetime
    closed_at: datetime | None


class AnnotationTaskPage(Schema):
    items: list[AnnotationTaskOut]
    next_cursor: str | None


class AnnotationIn(Schema):
    label: str = Field(pattern=r"^(INTERESTED|UNCERTAIN|DISENGAGED)$")
    scenario: str = Field(default="", max_length=32)
    style: str = Field(default="", max_length=32)
    note: str = Field(default="", max_length=NOTE_MAX_CHARS)
    # A case's reading: the `case.texts_digest` of the item as it was read (required;
    # 409 `case_changed` when the case's texts changed since). Ignored for a
    # communication's.
    texts_digest: str = Field(default="", pattern=r"^([0-9a-f]{64})?$")


class AnnotationOut(Schema):
    id: uuid.UUID
    item_id: uuid.UUID
    label: str
    scenario: str
    style: str
    note: str
    annotator_display: str
    annotator_role: str
    created_at: datetime


class AdjudicationOut(Schema):
    id: uuid.UUID
    item_id: uuid.UUID
    label: str
    scenario: str
    style: str
    note: str
    adjudicator_display: str
    adjudicator_role: str
    created_at: datetime


class CaseItemIn(Schema):
    """A case to add to a case task (4.9): one customer and one windowed campaign in one
    window. `window_id` is a month (`2026-10`) for a monthly campaign, with no end or the
    month's; `rolling_30d` with the window's `window_end` (the 30 days up to it) for a
    rolling one. A decision's `customer.id`, `campaign_id`, `window_id` and `window_end`
    name its case."""

    kind: Literal["case"] = "case"
    customer_id: uuid.UUID
    campaign_id: uuid.UUID
    window_id: str = Field(min_length=1, max_length=32)
    window_end: datetime | None = None


class AnnotationItemOut(Schema):
    """An item of a task's list: both annotations once it has two, never before. No
    communication, customer or campaign id: nothing in the annotation views leads to a
    model's output. A case item shows its window; a communication's shows none."""

    id: uuid.UUID
    task_id: uuid.UUID
    kind: str
    # A communication's place in the seed's draw; a case's rank (1 and up) in its task's
    # secret order, never the order it was added in.
    position: int
    state: str
    window_id: str | None
    window_start: datetime | None
    window_end: datetime | None
    # Who added a case from its decision (they may adjudicate it, never annotate it);
    # null for a communication's item.
    added_by_display: str | None
    annotation_count: int
    annotations: list[AnnotationOut]
    adjudication: AdjudicationOut | None
    # Null for a case: its times would tell the order cases were added in.
    created_at: datetime | None
    updated_at: datetime | None


class AnnotationItemPage(Schema):
    items: list[AnnotationItemOut]
    next_cursor: str | None


class AnnotatedTextOut(Schema):
    """The communication as an annotator reads it: the text alone, never its id (which
    leads to the model's output), its metadata, a model's label, score or evidence, or a
    seeded `expected`."""

    channel: str
    event_time: datetime
    text: str | None  # null once purged
    has_text: bool
    masked: bool


class AnnotatedCaseOut(Schema):
    """A case as an annotator reads it: its window, and the communications of the
    customer's merge group whose event time is in it or that were received in it, in
    event-time order, each with its channel, event time and text alone (null once
    purged). Never an id, a model's label, score or evidence, a decision, the
    communications' metadata, or why a text is in the case."""

    window_id: str
    window_start: datetime
    window_end: datetime
    texts: list[AnnotatedTextOut]
    # The SHA-256 of the texts as shown, opaque; an annotation or adjudication sends it
    # back, so it is bound to what was read.
    texts_digest: str


class AnnotationItemDetailOut(Schema):
    """An item to annotate: its text, or its case's texts, and the caller's own
    annotation. Once the item has two annotations, a `research.manage` holder also gets
    both, and the adjudication. `communication` is set for a communication's item,
    `case` for a case's."""

    id: uuid.UUID
    task_id: uuid.UUID
    kind: str
    position: int
    state: str
    annotation_count: int
    communication: AnnotatedTextOut | None
    case: AnnotatedCaseOut | None
    # A case the caller added from its decision: another person labels it (409
    # `adder_not_blind`); `next` never serves it to them.
    added_by_you: bool
    mine: AnnotationOut | None
    annotations: list[AnnotationOut]
    adjudication: AdjudicationOut | None


class PairKappaOut(Schema):
    annotator_a: uuid.UUID
    annotator_a_display: str
    annotator_b: uuid.UUID
    annotator_b_display: str
    value: float | None
    n: int
    observed: float | None
    expected: float | None


class ConfusionOut(Schema):
    """Rows: the first annotation's label; columns: the second's, in `labels`' order."""

    labels: list[str]
    matrix: list[list[int]]
    n: int


class AgreementOut(Schema):
    """Agreement over the task's items that hold two annotations, whatever their state:
    an item whose text was purged after two people read it still counts."""

    task_id: uuid.UUID
    items: int
    annotators: int
    raw: FigureOut
    kappa: list[PairKappaOut]
    alpha: FigureOut
    confusion: ConfusionOut
