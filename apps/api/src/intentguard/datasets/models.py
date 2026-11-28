"""Labelled examples (ADR-0019), annotation (ADR-0029) and the dataset registry
(ADR-0028).

An example is a person's reading of one communication, with the provenance Phase 4
training needs. An annotation task asks two people to label the same communications,
blind; their annotations and the adjudication of a disagreement are history. A
dataset version is a frozen set of labelled items with its manifest and checksums,
read from a folder of the repository or cut from annotations. None of them copies a
text: they keep text hashes and point at the communication.

The Django app `datasets` has nothing to do with the repository folder
`datasets/`, the frozen benchmark, which is never written."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from intentguard.core.models import (
    OrgScopedModel,
    ProjectOrOrgModel,
    TimeStampedModel,
    UUIDv7Model,
)
from intentguard.domain.annotation import (
    INSTRUCTIONS_MAX_CHARS,
    NOTE_MAX_CHARS,
    SCENARIOS,
    STYLES,
    TASK_NAME_MAX_CHARS,
    ExampleAgreement,
    ExampleScope,
    ItemKind,
    ItemState,
    TaskStatus,
)
from intentguard.domain.cases import CASE_SCENARIOS
from intentguard.domain.labels import Label
from intentguard.domain.research import SPLITS
from intentguard.domain.windows import DEFAULT_WINDOW
from intentguard.scoring.dataset_files import (
    CHANNEL_MAX_LENGTH,
    FROZEN_LABEL_RULE,
    KEY_MAX_LENGTH,
    TAG_MAX_LENGTH,
)

_LABELS = [label.value for label in Label]
# A communication's scenario is the benchmark's, a case's `wts-multichannel`'s (4.9); the
# rule per kind is `domain.annotation.reading_problems`, the check the backstop.
_SCENARIO_OR_BLANK = ["", *SCENARIOS, *CASE_SCENARIOS]
_KINDS = [kind.value for kind in ItemKind]
DIGEST = r"^[0-9a-f]{64}$"
_STYLE_OR_BLANK = ["", *STYLES]
_AGREEMENTS = [agreement.value for agreement in ExampleAgreement]
_SCOPES = [scope.value for scope in ExampleScope]


class ExampleSource(models.TextChoices):
    REVIEW = "review", "A reviewer's decision"
    OVERRIDE = "override", "A reviewer's override"
    ANNOTATION = "annotation", "An annotation (Phase 4)"
    SYNTHETIC = "synthetic", "Generated (Phase 4)"


class Consent(models.TextChoices):
    GRANTED = "granted", "Training consent granted"
    NOT_GRANTED = "not_granted", "No training consent"


class LabeledExample(OrgScopedModel):
    communication = models.ForeignKey(
        "communications.Communication", on_delete=models.PROTECT, related_name="labeled_examples"
    )
    assessment = models.ForeignKey(
        "communications.Assessment",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    label = models.CharField(max_length=16)
    source = models.CharField(max_length=16)
    annotator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    annotator_role = models.CharField(max_length=16)
    # Snapshots of the organization's `data_origin` and `training_consent` at write time.
    origin = models.CharField(max_length=16)
    consent = models.CharField(max_length=16)
    text_sha256 = models.CharField(max_length=64)
    # What the model said about the same communication, for agreement studies.
    model_version = models.ForeignKey(
        "modelregistry.ModelVersion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    model_label = models.CharField(max_length=16, blank=True)
    model_score = models.FloatField(null=True, blank=True)
    policy = models.ForeignKey(
        "catalog.Policy", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Annotation (ADR-0029): the item whose two annotations, or adjudication, wrote the
    # example; null for a review's. Added in 4.1 with defaults, so no older row changed.
    annotation_item = models.ForeignKey(
        "AnnotationItem",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="examples",
    )
    scenario = models.CharField(max_length=TAG_MAX_LENGTH, blank=True, default="")
    style = models.CharField(max_length=TAG_MAX_LENGTH, blank=True, default="")
    # `unanimous` or `adjudicated` for an annotation's example; blank for a review's.
    agreement = models.CharField(max_length=16, blank=True, default="")
    scope = models.CharField(max_length=16, default=ExampleScope.COMMUNICATION.value)
    case_key = models.CharField(max_length=KEY_MAX_LENGTH, blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(label__in=_LABELS),
                name="ck_labeledexample_label",
            ),
            models.CheckConstraint(
                condition=models.Q(source__in=ExampleSource.values),
                name="ck_labeledexample_source",
            ),
            models.CheckConstraint(
                condition=models.Q(origin__in=["real", "synthetic"]),
                name="ck_labeledexample_origin",
            ),
            models.CheckConstraint(
                condition=models.Q(consent__in=Consent.values),
                name="ck_labeledexample_consent",
            ),
            models.CheckConstraint(
                condition=models.Q(agreement__in=["", *_AGREEMENTS]),
                name="ck_labeledexample_agreement",
            ),
            models.CheckConstraint(
                condition=models.Q(scope__in=_SCOPES),
                name="ck_labeledexample_scope",
            ),
            # A case's example names its case, and only a case's does (`datasets/0006`).
            models.CheckConstraint(
                condition=models.Q(scope=ExampleScope.CASE.value) & ~models.Q(case_key="")
                | ~models.Q(scope=ExampleScope.CASE.value) & models.Q(case_key=""),
                name="ck_labeledexample_case_key",
            ),
            # An annotation's example names its item and how its label was reached;
            # no other example does.
            models.CheckConstraint(
                condition=(
                    models.Q(
                        source=ExampleSource.ANNOTATION,
                        annotation_item__isnull=False,
                        agreement__in=_AGREEMENTS,
                    )
                    | (
                        ~models.Q(source=ExampleSource.ANNOTATION)
                        & models.Q(annotation_item__isnull=True, agreement="")
                    )
                ),
                name="ck_labeledexample_annotation_shape",
            ),
            # One example per annotation item: its agreement, or its adjudication.
            models.UniqueConstraint(
                fields=["annotation_item"],
                condition=models.Q(annotation_item__isnull=False),
                name="uniq_labeledexample_annotation_item",
            ),
        ]
        indexes = [models.Index(fields=["org", "label", "-created_at"])]
        ordering = ["-created_at"]

    @property
    def annotator_display(self) -> str:
        """The annotator's email (an organization member); selectors load `annotator`."""
        return self.annotator.email

    def __str__(self) -> str:
        return f"{self.label} ({self.source}) for {self.communication_id}"


# ---- annotation (ADR-0029) ----------------------------------------------------------------


class AnnotationTask(OrgScopedModel):
    """A set of communications two people label, blind (ADR-0029). Mutable: it opens,
    collects annotations and closes; its items and their annotations are the record."""

    name = models.CharField(max_length=TASK_NAME_MAX_CHARS)
    # What its items are: communications drawn by the selection, or cases added one by
    # one (4.9). Set at creation.
    kind = models.CharField(max_length=16, default=ItemKind.COMMUNICATION.value)
    label_rule = models.CharField(max_length=64, default=FROZEN_LABEL_RULE)
    instructions = models.CharField(max_length=INSTRUCTIONS_MAX_CHARS, blank=True, default="")
    status = models.CharField(max_length=16, default=TaskStatus.OPEN.value)
    # The filter and the seed that chose the items, and how many communications matched.
    selection = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=[status.value for status in TaskStatus]),
                name="ck_annotationtask_status",
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=_KINDS), name="ck_annotationtask_kind"
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status=TaskStatus.OPEN.value, closed_at__isnull=True)
                    | models.Q(status=TaskStatus.CLOSED.value, closed_at__isnull=False)
                ),
                name="ck_annotationtask_closed_at",
            ),
        ]
        indexes = [
            models.Index(fields=["org", "-created_at"], name="ix_annotationtask_org_created")
        ]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.name

    @property
    def created_by_display(self) -> str:
        """The creator's email (an organization member); selectors load `created_by`."""
        return self.created_by.email

    def _counts(self) -> dict[str, int]:
        """The task selectors' counts (`datasets.selectors.tasks_of`); a task read
        without them counts here."""
        if hasattr(self, "items_open"):
            names = [f"items_{state.value}" for state in ItemState]
            names += ["items_unavailable_paired", "items_unavailable_agreeing"]
            return {name: int(getattr(self, name)) for name in names}
        from intentguard.datasets import selectors

        return selectors.agreement_counts(self)

    @property
    def progress(self) -> dict[str, int]:
        """The items in each state, and in all."""
        counts = self._counts()
        by_state = {state.value: counts[f"items_{state.value}"] for state in ItemState}
        return {"total": sum(by_state.values()), **by_state}

    @property
    def raw_agreement(self) -> dict[str, float | int | None]:
        """The share of the items holding two annotations whose labels agree, with its
        `n`, whatever the items' states: the same figure as `annotation_tasks_agreement`'s.
        An agreed item holds two equal labels, a disputed or adjudicated one two different
        labels; an unavailable one is counted from its annotations."""
        counts = self._counts()
        paired = (
            counts["items_agreed"]
            + counts["items_disputed"]
            + counts["items_adjudicated"]
            + counts["items_unavailable_paired"]
        )
        agreeing = counts["items_agreed"] + counts["items_unavailable_agreeing"]
        return {"value": agreeing / paired if paired else None, "n": paired}


class AnnotationItem(OrgScopedModel):
    """One communication of a task, or one case (4.9), in its place in the task's order,
    and its state (`domain.annotation`). Mutable: the services move it along; a purge of
    its communication's text, or of any text of its case, makes an open or disputed item
    unavailable.

    A case names its customer (the effective one when the item was added), its campaign
    and its window (`window_id` with its bounds), and no communication: its texts are
    the window's communications of the customer's merge group, read when they are shown,
    annotated and cut (`datasets.selectors.case_texts`)."""

    task = models.ForeignKey(AnnotationTask, on_delete=models.PROTECT, related_name="items")
    communication = models.ForeignKey(
        "communications.Communication",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    kind = models.CharField(max_length=16, default=ItemKind.COMMUNICATION.value)
    customer = models.ForeignKey(
        "customers.Customer", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    campaign = models.ForeignKey(
        "catalog.Campaign", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    window_id = models.CharField(max_length=32, blank=True, default="")
    window_start = models.DateTimeField(null=True, blank=True)
    window_end = models.DateTimeField(null=True, blank=True)
    # A case's: who added it (from a decision's page: they are not blind, so they never
    # annotate it), and its place in the served order, an HMAC keyed by a key derived from
    # `SECRET_KEY` over the task and the case (`services.cases.order_key`), which nobody
    # outside the server can compute (`datasets/0009`).
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    order_key = models.CharField(max_length=64, blank=True, default="")
    # A communication's place in the served order (the seed's MD5 order); a case's, the
    # order it was added in, never shown (a case is served and shown by `order_key`).
    position = models.PositiveIntegerField()
    state = models.CharField(max_length=16, default=ItemState.OPEN.value)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["task", "communication"], name="uniq_annotationitem_task_communication"
            ),
            models.UniqueConstraint(
                fields=["task", "position"], name="uniq_annotationitem_task_position"
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=_KINDS), name="ck_annotationitem_kind"
            ),
            # A communication's item names its communication alone; a case's its
            # customer, campaign and window with its bounds, never `default`, and no
            # communication (`datasets/0007`).
            models.CheckConstraint(
                condition=(
                    models.Q(
                        kind=ItemKind.COMMUNICATION.value,
                        communication__isnull=False,
                        customer__isnull=True,
                        campaign__isnull=True,
                        window_id="",
                        window_start__isnull=True,
                        window_end__isnull=True,
                    )
                    | (
                        models.Q(
                            kind=ItemKind.CASE.value,
                            communication__isnull=True,
                            customer__isnull=False,
                            campaign__isnull=False,
                            window_start__isnull=False,
                            window_end__isnull=False,
                            window_start__lte=models.F("window_end"),
                        )
                        & ~models.Q(window_id__in=["", DEFAULT_WINDOW])
                    )
                ),
                name="ck_annotationitem_kind_shape",
            ),
            # A case names who added it and its order key; a communication's item neither.
            models.CheckConstraint(
                condition=(
                    models.Q(kind=ItemKind.COMMUNICATION.value, added_by__isnull=True, order_key="")
                    | models.Q(
                        kind=ItemKind.CASE.value,
                        added_by__isnull=False,
                        order_key__regex=DIGEST,
                    )
                ),
                name="ck_annotationitem_case_order",
            ),
            # One case once per task.
            models.UniqueConstraint(
                fields=["task", "customer", "campaign", "window_id", "window_end"],
                condition=models.Q(kind=ItemKind.CASE.value),
                name="uniq_annotationitem_task_case",
            ),
            models.CheckConstraint(
                condition=models.Q(state__in=[state.value for state in ItemState]),
                name="ck_annotationitem_state",
            ),
        ]
        indexes = [
            models.Index(fields=["task", "state", "position"], name="ix_annotationitem_task_state"),
            # A case task's served order.
            models.Index(
                fields=["task", "order_key"],
                condition=models.Q(kind=ItemKind.CASE.value),
                name="ix_annotationitem_case_order",
            ),
            # The purge's receiver finds the case items a purged communication is in.
            models.Index(
                fields=["campaign", "customer"],
                condition=models.Q(kind=ItemKind.CASE.value),
                name="ix_annotationitem_case",
            ),
        ]
        ordering = ["task", "position"]

    def __str__(self) -> str:
        return f"{self.task_id} #{self.position} ({self.state})"

    @property
    def is_case(self) -> bool:
        return self.kind == ItemKind.CASE


class Annotation(OrgScopedModel):
    """One person's reading of an item. Append-only; the note is free text, masked
    while the organization masks, never purged, never in a log or an audit payload."""

    item = models.ForeignKey(AnnotationItem, on_delete=models.PROTECT, related_name="annotations")
    annotator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    annotator_role = models.CharField(max_length=16)
    label = models.CharField(max_length=16)
    scenario = models.CharField(max_length=TAG_MAX_LENGTH, blank=True, default="")
    style = models.CharField(max_length=TAG_MAX_LENGTH, blank=True, default="")
    note = models.CharField(max_length=NOTE_MAX_CHARS, blank=True, default="")
    # A case's texts as this person was shown them (`domain.cases.texts_digest`, 4.9);
    # blank for a communication's annotation.
    texts_digest = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["item", "annotator"], name="uniq_annotation_item_annotator"
            ),
            models.CheckConstraint(
                condition=models.Q(texts_digest="") | models.Q(texts_digest__regex=DIGEST),
                name="ck_annotation_texts_digest",
            ),
            models.CheckConstraint(
                condition=models.Q(label__in=_LABELS), name="ck_annotation_label"
            ),
            models.CheckConstraint(
                condition=models.Q(scenario__in=_SCENARIO_OR_BLANK), name="ck_annotation_scenario"
            ),
            models.CheckConstraint(
                condition=models.Q(style__in=_STYLE_OR_BLANK), name="ck_annotation_style"
            ),
        ]
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.label} by {self.annotator_id} on {self.item_id}"

    @property
    def annotator_display(self) -> str:
        """The annotator's email (an organization member); selectors load `annotator`."""
        return self.annotator.email


class Adjudication(OrgScopedModel):
    """The reading that settles a disputed item: the adjudicator's label, and the
    scenario and style they set. Append-only, one per item."""

    item = models.OneToOneField(
        AnnotationItem, on_delete=models.PROTECT, related_name="adjudication"
    )
    adjudicator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    adjudicator_role = models.CharField(max_length=16)
    label = models.CharField(max_length=16)
    scenario = models.CharField(max_length=TAG_MAX_LENGTH, blank=True, default="")
    style = models.CharField(max_length=TAG_MAX_LENGTH, blank=True, default="")
    note = models.CharField(max_length=NOTE_MAX_CHARS, blank=True, default="")
    texts_digest = models.CharField(max_length=64, blank=True, default="")  # as an annotation's

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(label__in=_LABELS), name="ck_adjudication_label"
            ),
            models.CheckConstraint(
                condition=models.Q(texts_digest="") | models.Q(texts_digest__regex=DIGEST),
                name="ck_adjudication_texts_digest",
            ),
            models.CheckConstraint(
                condition=models.Q(scenario__in=_SCENARIO_OR_BLANK),
                name="ck_adjudication_scenario",
            ),
            models.CheckConstraint(
                condition=models.Q(style__in=_STYLE_OR_BLANK), name="ck_adjudication_style"
            ),
        ]
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.label} by {self.adjudicator_id} on {self.item_id}"

    @property
    def adjudicator_display(self) -> str:
        """The adjudicator's email (an organization member); selectors load `adjudicator`."""
        return self.adjudicator.email


# ---- the dataset registry (ADR-0028) ----------------------------------------------------


class DatasetTask(models.TextChoices):
    INTENT = "intent", "One text, one label"
    MULTICHANNEL = "multichannel", "A case of several texts, one label"


class VersionSource(models.TextChoices):
    FILES = "files", "A folder of the repository"
    ANNOTATION = "annotation", "Cut from annotations (4.1)"


class Dataset(ProjectOrOrgModel):
    """A named dataset. With `org` null it is the project's, read from files in the
    repository; its versions are append-only, the dataset row itself is not."""

    name = models.SlugField(max_length=64)
    task = models.CharField(max_length=16, choices=DatasetTask.choices)
    # The annotation contract's id: `wts-label-rule-1` is datasets/README.md's.
    label_rule = models.CharField(max_length=64, blank=True)
    # A `multichannel` dataset's rule for a case's label (`wts-case-rule-1`); a text's
    # label follows `label_rule`. Blank for an `intent` dataset (4.9).
    case_label_rule = models.CharField(max_length=64, blank=True, default="")
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        constraints = [
            # One name per owner; the project (org null) counts as one owner.
            models.UniqueConstraint(
                fields=["org", "name"], name="uniq_dataset_owner_name", nulls_distinct=False
            ),
            models.CheckConstraint(
                condition=models.Q(task__in=DatasetTask.values), name="ck_dataset_task"
            ),
            models.CheckConstraint(
                condition=models.Q(task=DatasetTask.MULTICHANNEL) | models.Q(case_label_rule=""),
                name="ck_dataset_case_label_rule",
            ),
        ]
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class DatasetVersion(UUIDv7Model, TimeStampedModel):
    """One frozen version of a dataset: the manifest, both checksums and the counts.
    Append-only; scoped through its dataset."""

    dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT, related_name="versions")
    version = models.PositiveIntegerField()
    source = models.CharField(max_length=16, choices=VersionSource.choices)
    # For `files`: the folder relative to the repository, and each file's SHA-256.
    source_path = models.CharField(max_length=255, blank=True)
    file_checksums = models.JSONField(default=dict, blank=True)
    manifest = models.JSONField(default=dict)
    manifest_sha256 = models.CharField(max_length=64)
    content_sha256 = models.CharField(max_length=64)
    item_count = models.PositiveIntegerField()
    provisional = models.BooleanField(default=False)  # a model wrote or labelled an item
    provenance = models.JSONField(default=dict, blank=True)
    leakage_report = models.JSONField(default=dict, blank=True)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    note = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["dataset", "version"], name="uniq_datasetversion_dataset_version"
            ),
            models.CheckConstraint(
                condition=models.Q(source__in=VersionSource.values),
                name="ck_datasetversion_source",
            ),
            models.CheckConstraint(
                condition=~models.Q(source=VersionSource.FILES) | ~models.Q(source_path=""),
                name="ck_datasetversion_files_path",
            ),
        ]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.dataset_name} v{self.version}"

    @property
    def dataset_name(self) -> str:
        """The dataset's name; selectors load `dataset`."""
        return self.dataset.name

    @property
    def counts(self) -> dict[str, object]:
        counts = self.manifest.get("counts", {})
        return counts if isinstance(counts, dict) else {}


class DatasetItem(UUIDv7Model, TimeStampedModel):
    """One labelled item of a version: its key in the source, its split and label, and
    the hash of its text. Append-only; never the text."""

    version = models.ForeignKey(DatasetVersion, on_delete=models.PROTECT, related_name="items")
    key = models.CharField(max_length=KEY_MAX_LENGTH)
    split = models.CharField(max_length=8)
    label = models.CharField(max_length=16)
    scenario = models.CharField(max_length=TAG_MAX_LENGTH, blank=True)
    style = models.CharField(max_length=TAG_MAX_LENGTH, blank=True)
    channel = models.CharField(max_length=CHANNEL_MAX_LENGTH, blank=True)
    case_key = models.CharField(max_length=KEY_MAX_LENGTH, blank=True)
    # A `multichannel` version's text (4.9): its case's label, and its place in the
    # case's time order from 1. A text whose own label nobody gave has `label` blank.
    case_label = models.CharField(max_length=16, blank=True, default="")
    order = models.PositiveSmallIntegerField(default=0)
    # What must not straddle two splits: a customer, or a case. Blank: the item alone.
    group_key = models.CharField(max_length=KEY_MAX_LENGTH, blank=True)
    text_sha256 = models.CharField(max_length=64)
    # Set for annotated versions (4.1); null for a folder's items.
    communication = models.ForeignKey(
        "communications.Communication",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    example = models.ForeignKey(
        LabeledExample, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["version", "key"], name="uniq_datasetitem_version_key"),
            models.CheckConstraint(
                condition=models.Q(split__in=list(SPLITS)), name="ck_datasetitem_split"
            ),
            # A text of a case may have no label of its own; every other item has one.
            models.CheckConstraint(
                condition=models.Q(label__in=_LABELS) | models.Q(label="") & ~models.Q(case_key=""),
                name="ck_datasetitem_label",
            ),
            models.CheckConstraint(
                condition=models.Q(case_label="")
                | models.Q(case_label__in=_LABELS) & ~models.Q(case_key=""),
                name="ck_datasetitem_case_label",
            ),
        ]
        indexes = [models.Index(fields=["version", "split"], name="datasets_item_version_split")]
        ordering = ["key"]

    def __str__(self) -> str:
        return f"{self.key} ({self.split})"
