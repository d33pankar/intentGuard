"""Model versions and their promotions (ADR-0030).

A model version is the project's (`org` null: the built-ins this build ships, mirrored
from `intentguard.scoring.registry` by `sync_models`) or one organization's (a trained
model registered from a checksummed bundle). An organization's version starts as a
`candidate`, which never decides; promoting it to `active`, and taking that back, are
rows of `ModelPromotion`, append-only. Two facts are the database's own, as deferred
constraint triggers (`modelregistry/0005`, `catalog/0004`): a version's status is the
`to_status` of its newest promotion, and a campaign's newest policy version names no
model, or one that is active and visible to the campaign's organization.

A version has at most one calibration per prompt style (`Calibration`, ADR-0031),
append-only and never replaced: to calibrate again, register a new version.
"""

from __future__ import annotations

import functools
import operator

from django.conf import settings
from django.db import models
from django.db.models.functions import Length, Now
from django.db.models.lookups import GreaterThanOrEqual, LessThanOrEqual

from intentguard.core.models import ProjectOrOrgModel, UUIDv7Model


class ModelKind(models.TextChoices):
    SKLEARN = "sklearn", "scikit-learn"
    ONNX = "onnx", "ONNX Runtime"
    HF = "hf", "Hugging Face"
    LLM = "llm", "LLM (bring your own key)"
    LINEAR = "linear", "Linear model (JSON weights)"


class ModelFamily(models.TextChoices):
    """Which code builds the version's scorer (`scoring.registry`)."""

    BASELINE = "baseline", "Baseline (built in)"
    ZEROSHOT = "zeroshot", "Zero-shot NLI (built in)"
    TFIDF = "tfidf", "TF-IDF + logistic regression"
    ONNX_CLASSIFIER = "onnx_classifier", "ONNX classifier"
    LLM = "llm", "LLM"


class ModelStatus(models.TextChoices):
    CANDIDATE = "candidate", "Candidate"
    ACTIVE = "active", "Active"
    DISABLED = "disabled", "Disabled"


class PromotionAction(models.TextChoices):
    PROMOTE = "promote", "Promote"  # candidate -> active, by an owner or an admin
    DEMOTE = "demote", "Demote"  # active -> candidate, by an owner or an admin
    DISABLE = "disable", "Disable"  # candidate or active -> disabled, by an operator
    ENABLE = "enable", "Enable"  # disabled -> candidate (a built-in: active), by an operator


# Plain strings, so the migrations hold the vocabulary as it was when they were written.
FAMILIES = [family.value for family in ModelFamily]
BUILTIN_FAMILIES = [ModelFamily.BASELINE.value, ModelFamily.ZEROSHOT.value]
BUNDLE_FAMILIES = [ModelFamily.TFIDF.value, ModelFamily.ONNX_CLASSIFIER.value]
LLM_FAMILY = ModelFamily.LLM.value
STATUSES = [status.value for status in ModelStatus]
ACTIONS = [action.value for action in PromotionAction]
# Each action's moves: (action, from_status, to_status).
TRANSITIONS: list[tuple[str, str, str]] = [
    ("promote", "candidate", "active"),
    ("demote", "active", "candidate"),
    ("disable", "candidate", "disabled"),
    ("disable", "active", "disabled"),
    ("enable", "disabled", "candidate"),
    ("enable", "disabled", "active"),
]
SHA256_PATTERN = r"^[0-9a-f]{64}$"
# A promotion's reason, in characters, and its evidence runs, at most (the schemas, the
# services and `ck_modelpromotion_evidence`, which a test holds to `MAX_EVIDENCE`).
REASON_MIN = 10
REASON_MAX = 500
MAX_EVIDENCE = 20


def _transitions() -> models.Q:
    return functools.reduce(
        operator.or_,
        (
            models.Q(action=action, from_status=before, to_status=after)
            for action, before, after in TRANSITIONS
        ),
    )


class ModelVersion(ProjectOrOrgModel):
    name = models.SlugField(max_length=64)
    version = models.CharField(max_length=100)
    kind = models.CharField(max_length=16, choices=ModelKind.choices)
    family = models.CharField(max_length=32, choices=ModelFamily.choices)
    label = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    prompt_styles = models.JSONField(default=list, blank=True)
    default_prompt_style = models.CharField(max_length=32, blank=True)
    # The bundle in the object store (`models/<org id>/<model version id>/bundle.zip`),
    # its SHA-256 and its size; blank for the built-ins, which are this build's code.
    artifact_uri = models.CharField(max_length=512, blank=True)
    artifact_sha256 = models.CharField(max_length=64, blank=True, default="")
    artifact_size = models.PositiveBigIntegerField(null=True, blank=True)
    # A pinned base model's repository and commit, or blank.
    base_model = models.CharField(max_length=255, blank=True, default="")
    # The training configuration and data version, and the headline val metrics.
    config = models.JSONField(default=dict, blank=True)
    metrics = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=16, choices=ModelStatus.choices, default=ModelStatus.CANDIDATE
    )
    is_default = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # An `llm` version's provider credential (ADR-0036): the endpoint, the provider's
    # model id and the key it scores with. Every `llm` version has one, nothing else does.
    credential = models.ForeignKey(
        "orgs.ProviderCredential",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="model_versions",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "name", "version"],
                nulls_distinct=False,
                name="uniq_modelversion_org_name_version",
            ),
            models.UniqueConstraint(
                fields=["is_default"],
                condition=models.Q(is_default=True),
                name="uniq_modelversion_single_default",
            ),
            # An organization has one active version of a name: what `resolve_model`
            # answers for the name, and what a policy that names the name scores with.
            models.UniqueConstraint(
                fields=["org", "name"],
                condition=models.Q(status="active", org__isnull=False),
                name="uniq_modelversion_active_name",
            ),
            models.CheckConstraint(
                condition=models.Q(family__in=FAMILIES), name="ck_modelversion_family"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=STATUSES), name="ck_modelversion_status"
            ),
            # The default model and the built-ins are the project's.
            models.CheckConstraint(
                condition=models.Q(is_default=False) | models.Q(org__isnull=True),
                name="ck_modelversion_default_is_project",
            ),
            models.CheckConstraint(
                condition=~models.Q(family__in=BUILTIN_FAMILIES) | models.Q(org__isnull=True),
                name="ck_modelversion_builtin_is_project",
            ),
            # A bundle family has its bundle, and nothing else has one.
            models.CheckConstraint(
                condition=(
                    models.Q(
                        family__in=BUNDLE_FAMILIES,
                        artifact_sha256__regex=SHA256_PATTERN,
                        artifact_size__gt=0,
                    )
                    & ~models.Q(artifact_uri="")
                )
                | (
                    ~models.Q(family__in=BUNDLE_FAMILIES)
                    & models.Q(artifact_sha256="", artifact_uri="", artifact_size__isnull=True)
                ),
                name="ck_modelversion_artifact",
            ),
            # An LLM scorer is an organization's, with its credential; nothing else has one.
            models.CheckConstraint(
                condition=models.Q(family=LLM_FAMILY, credential__isnull=False, org__isnull=False)
                | (~models.Q(family=LLM_FAMILY) & models.Q(credential__isnull=True)),
                name="ck_modelversion_llm_credential",
            ),
        ]
        ordering = ["name", "-created_at"]

    def __str__(self) -> str:
        return self.version

    @property
    def llm(self) -> dict[str, str] | None:
        """An LLM version's provider, host and provider's model id, and the prompt version
        it was registered with (ADR-0036); None for any other family. Reads the
        credential, which `modelregistry.selectors` loads with the version."""
        credential = self.credential if self.credential_id is not None else None
        if credential is None:
            return None
        return {
            "provider": credential.provider,
            "host": credential.host,
            "model": credential.model,
            "prompt_version": str(self.config.get("prompt_version", "")),
            "credential_id": str(credential.pk),
        }

    @property
    def calibrated(self) -> bool:
        """Whether the version has a calibration for its default prompt style (ADR-0031),
        the one it scores with when a request names none: a zero-shot model calibrated
        only for another style is not. `modelregistry.selectors.models_visible_to`
        annotates it as `has_calibration`."""
        try:
            return bool(self.has_calibration)  # type: ignore[attr-defined]
        except AttributeError:
            msg = "ModelVersion.calibrated is annotated by modelregistry.selectors"
            raise AttributeError(msg) from None


class ModelPromotion(UUIDv7Model):
    """One change of a model version's status, append-only (trigger).

    `created_at` is the database's statement time: the newest promotion, whose
    `to_status` the version's status must equal, is the last one written under the
    version's row lock, whichever process wrote it. `actor` is null for the system (an
    operator's `model_status`, a migration). `evidence_run_ids` are plain ids of the
    experiment runs that measured the version: `experiments` sits above this slice. A
    CHECK of `modelregistry/0005` holds them to a JSON array of at most 20, and a
    promotion to at least one (`ck_modelpromotion_evidence`)."""

    created_at = models.DateTimeField(db_default=Now(), db_index=True)
    org = models.ForeignKey(
        "orgs.Organization",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    model_version = models.ForeignKey(
        ModelVersion, on_delete=models.PROTECT, related_name="promotions"
    )
    action = models.CharField(max_length=16, choices=PromotionAction.choices)
    from_status = models.CharField(max_length=16, choices=ModelStatus.choices)
    to_status = models.CharField(max_length=16, choices=ModelStatus.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    reason = models.CharField(max_length=REASON_MAX)
    evidence_run_ids = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=_transitions(), name="ck_modelpromotion_transition"),
            models.CheckConstraint(
                condition=models.Q(GreaterThanOrEqual(Length("reason"), REASON_MIN))
                & models.Q(LessThanOrEqual(Length("reason"), REASON_MAX)),
                name="ck_modelpromotion_reason",
            ),
            # People promote and demote; an operator's command disables and enables.
            models.CheckConstraint(
                condition=~models.Q(action__in=["promote", "demote"])
                | models.Q(actor__isnull=False),
                name="ck_modelpromotion_actor",
            ),
        ]
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.action} {self.model_version_id}: {self.from_status} -> {self.to_status}"

    @property
    def shown_reason(self) -> str:
        """The reason as the API shows it: to the organization that owns the version,
        whose staff wrote it; withheld (empty) on a built-in's rows, whose reasons are an
        operator's and every organization reads the rows."""
        return self.reason if self.org_id is not None else ""


class CalibrationMethod(models.TextChoices):
    ISOTONIC = "isotonic", "Isotonic regression"
    PLATT = "platt", "Platt scaling"


CALIBRATION_METHODS = [method.value for method in CalibrationMethod]


class Calibration(ProjectOrOrgModel):
    """A model version's one calibration for a prompt style (ADR-0031), fitted by a
    `calibrate` run on data the model did not train on and that is never test.
    Append-only (trigger), unique per version and prompt style: never replaced.

    Its owner is its model version's (a trigger of `modelregistry/0007` holds it): a
    built-in's calibration is the project's, fitted on the project's data by a project
    run; an organization's model's is that organization's. Only the command line writes
    one, as the system. `params` are the numbers `scoring.calibration` applies (the
    knots, or the two coefficients); `fit` names the data as plain values (dataset,
    version, checksum, split, `n`); `metrics` holds the Brier score and the expected
    calibration error before and after, with intervals, and the reliability tables.
    `run_id` is the run that fitted it, a plain id: `experiments` sits above."""

    model_version = models.ForeignKey(
        ModelVersion, on_delete=models.PROTECT, related_name="calibrations"
    )
    prompt_style = models.CharField(max_length=32, blank=True, default="")
    method = models.CharField(max_length=16, choices=CalibrationMethod.choices)
    params = models.JSONField()
    fit = models.JSONField(default=dict)
    metrics = models.JSONField(default=dict)
    run_id = models.UUIDField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["model_version", "prompt_style"], name="uniq_calibration_version_style"
            ),
            models.CheckConstraint(
                condition=models.Q(method__in=CALIBRATION_METHODS), name="ck_calibration_method"
            ),
        ]
        ordering = ["model_version", "prompt_style"]

    def __str__(self) -> str:
        return f"{self.method} {self.model_version_id}/{self.prompt_style or '-'}"
