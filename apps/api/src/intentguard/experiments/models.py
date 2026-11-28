"""Research runs (ADR-0028): what was scored, on which dataset version, with which
model, policy, config and commit, and the metrics with each item's row. A run is
evidence, so the table is append-only. With `org` null a run is the project's (the
benchmark is synthetic and its numbers belong to the project); with an `org` it is
that tenant's alone."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.db import models

from intentguard.core.models import ProjectOrOrgModel
from intentguard.domain.research import TEST_PURPOSES, TEST_SPLIT, RunKind, RunPurpose

# Plain strings, so the migrations hold the vocabulary as it was when they were written.
KINDS = [kind.value for kind in RunKind]
PURPOSES = [purpose.value for purpose in RunPurpose]
TEST_READERS = sorted(str(purpose) for purpose in TEST_PURPOSES)
SELECTION = RunPurpose.SELECTION.value
FINAL = RunPurpose.FINAL.value
REPRODUCTION = RunPurpose.REPRODUCTION.value


class ExperimentRun(ProjectOrOrgModel):
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=16, default=RunKind.EVAL.value)
    purpose = models.CharField(max_length=16, default=RunPurpose.SELECTION.value)
    # Readable labels, kept from Phase 1; `data_version` and `registered_model` are the keys.
    model_name = models.CharField(max_length=64)
    model_version = models.CharField(max_length=100)
    prompt_style = models.CharField(max_length=32, blank=True)
    dataset = models.CharField(max_length=64, default="synthetic")
    dataset_version = models.CharField(max_length=32)
    split = models.CharField(max_length=16)
    params = models.JSONField(default=dict, blank=True)
    metrics = models.JSONField(default=dict, blank=True)
    rows = models.JSONField(default=list, blank=True)
    # The config file under experiments/ (relative to the repository), its bytes'
    # SHA-256, and the config as parsed. Blank for a run `manage.py eval` saved.
    config_path = models.CharField(max_length=255, blank=True)
    config_sha256 = models.CharField(max_length=64, blank=True)
    config = models.JSONField(default=dict, blank=True)
    # SHA-256 of what defines the scores: the model's identity and behaviour (weights,
    # training data, prompt), the pipeline's guards, the policy, and (config_key only)
    # the dataset version. A configuration's val run and its test run share both.
    config_key = models.CharField(max_length=64, blank=True)
    method_key = models.CharField(max_length=64, blank=True)
    # SHA-256 of the items of the split the run read: each one's text hash and label.
    split_sha256 = models.CharField(max_length=64, blank=True)
    commit = models.CharField(max_length=40, blank=True)
    dirty = models.BooleanField(null=True, blank=True)  # null: not recorded
    data_version = models.ForeignKey(
        "datasets.DatasetVersion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # The version's content_sha256 as verified when the run read the data.
    data_sha256 = models.CharField(max_length=64, blank=True)
    registered_model = models.ForeignKey(
        "modelregistry.ModelVersion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # The val run a final run follows; a reproduction names the same one.
    selected_by = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    seed = models.BigIntegerField(null=True, blank=True)
    environment = models.JSONField(default=dict, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    artifacts = models.JSONField(default=dict, blank=True)
    reproduced = models.BooleanField(null=True, blank=True)  # a reproduction: did it match?
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=KINDS), name="ck_experimentrun_kind"
            ),
            models.CheckConstraint(
                condition=models.Q(purpose__in=PURPOSES), name="ck_experimentrun_purpose"
            ),
            # The test split is read only by a final run and its reproductions, and they
            # read nothing else.
            models.CheckConstraint(
                condition=~models.Q(split=TEST_SPLIT) | models.Q(purpose__in=TEST_READERS),
                name="ck_experimentrun_test_split",
            ),
            models.CheckConstraint(
                condition=models.Q(purpose=SELECTION) | models.Q(split=TEST_SPLIT),
                name="ck_experimentrun_split_purpose",
            ),
            # A final run comes from a config file at a clean commit, and names its data,
            # its items and the val run it follows: a run `eval` saved can never be one.
            models.CheckConstraint(
                condition=~models.Q(purpose=FINAL)
                | (
                    models.Q(data_version__isnull=False, selected_by__isnull=False)
                    & models.Q(dirty=False, dirty__isnull=False)
                    & ~models.Q(config_sha256="")
                    & ~models.Q(config_key="")
                    & ~models.Q(method_key="")
                    & ~models.Q(split_sha256="")
                    & ~models.Q(commit="")
                ),
                name="ck_experimentrun_final",
            ),
            models.CheckConstraint(
                condition=models.Q(reproduced__isnull=True) | models.Q(purpose=REPRODUCTION),
                name="ck_experimentrun_reproduced",
            ),
            # One first look per owner at the test split of a dataset version per
            # configuration, and at the same test items per method under any dataset.
            # The project (org null) counts as one owner.
            models.UniqueConstraint(
                fields=["org", "data_version", "config_key"],
                condition=models.Q(purpose=FINAL),
                nulls_distinct=False,
                name="uniq_experimentrun_final",
            ),
            models.UniqueConstraint(
                fields=["org", "split_sha256", "method_key"],
                condition=models.Q(purpose=FINAL),
                nulls_distinct=False,
                name="uniq_experimentrun_final_items",
            ),
        ]
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["model_name", "split", "-created_at"])]

    def __str__(self) -> str:
        return f"{self.name}: {self.model_version}/{self.prompt_style or '-'} on {self.split}"

    @property
    def accuracy(self) -> float | None:
        return self._figure("accuracy")

    @property
    def macro_f1(self) -> float | None:
        return self._figure("macro_f1")

    @property
    def n(self) -> int | None:
        value = self.metrics.get("n")
        return value if isinstance(value, int) else None

    @property
    def calibration(self) -> dict[str, object] | None:
        """A `calibrate` run's calibration block (ADR-0031): the method and settings, the
        numbers fitted, and the figures before and after with the reliability tables."""
        block = self.metrics.get("calibration") if self.kind == RunKind.CALIBRATE else None
        return block if isinstance(block, dict) else None

    @property
    def threshold(self) -> dict[str, Any] | None:
        """A `threshold` run's block (ADR-0033): on val, the threshold and band each cost
        ratio and objective chose, with their figures; on test, what those frozen choices
        did, and the paired comparisons with the accuracy-chosen policies."""
        block = self.metrics.get("threshold") if self.kind == RunKind.THRESHOLD else None
        return block if isinstance(block, dict) else None

    @property
    def fusion(self) -> dict[str, Any] | None:
        """A `fusion` run's block (slice 4.9): its texts' scores, the weights and learned
        numbers its selection chose on val (or on test, what those frozen choices did),
        the figures per method and pattern, the rows per case, pattern and method, and on
        test the paired comparisons with `average`."""
        block = self.metrics.get("fusion") if self.kind == RunKind.FUSION else None
        return block if isinstance(block, dict) else None

    def _figure(self, name: str) -> float | None:
        value = self.metrics.get(name)
        return float(value) if isinstance(value, (int, float)) else None
