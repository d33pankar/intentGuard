"""The catalogue slice: products, the campaigns that sell them, and each
campaign's append-only decision-policy versions. Adding any of these is a row."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models
from django.db.models import F, JSONField, Value
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Cast, Coalesce
from django.db.models.lookups import Exact

from intentguard.core.db import JsonbPathExists, JsonbTypeof
from intentguard.core.models import OrgScopedModel
from intentguard.domain.fusion import learned_from_config

if TYPE_CHECKING:
    from intentguard.modelregistry.models import ModelVersion


class Product(OrgScopedModel):
    code = models.SlugField(max_length=64)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    is_archived = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "code"], name="uniq_product_org_code")
        ]
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.code})"


class CampaignStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    PAUSED = "paused", "Paused"
    ARCHIVED = "archived", "Archived"


class WindowPolicy(models.TextChoices):
    PER_COMMUNICATION = "per_communication", "Per communication"
    MONTHLY = "monthly", "Monthly"
    ROLLING_30D = "rolling_30d", "Rolling 30 days"


class Fusion(models.TextChoices):
    AVERAGE = "average", "Average"
    WEIGHTED = "weighted", "Weighted"
    LEARNED = "learned", "Learned"


class Campaign(OrgScopedModel):
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="campaigns")
    name = models.CharField(max_length=200)
    status = models.CharField(
        max_length=16, choices=CampaignStatus.choices, default=CampaignStatus.ACTIVE
    )
    # Set at creation and never changed (ADR-0035): a trigger refuses an UPDATE that
    # changes it (`catalog/0010`), and the admin shows it read-only.
    window_policy = models.CharField(
        max_length=32, choices=WindowPolicy.choices, default=WindowPolicy.PER_COMMUNICATION
    )
    is_default = models.BooleanField(default=False)
    # Set by `catalog.selectors.with_current_models`; read through `model_version`.
    current_model: ModelVersion | None

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "product", "name"], name="uniq_campaign_org_product_name"
            )
        ]
        ordering = ["-is_default", "name"]

    def __str__(self) -> str:
        return f"{self.name} [{self.product}]"

    @property
    def product_name(self) -> str:
        """Every product has a "Default" campaign: the product's name tells them
        apart. Querysets that read it select_related("product")."""
        return self.product.name

    @property
    def model_version(self) -> ModelVersion | None:
        """The model the current policy version names; None: the default model
        (ADR-0030). `catalog.selectors.with_current_models` sets it, for many campaigns
        in one query; it is never read here (only selectors read the ORM)."""
        try:
            return self.current_model
        except AttributeError:
            msg = "Campaign.model_version is set by catalog.selectors.with_current_models"
            raise AttributeError(msg) from None


# A channel weight that is not 0 or a number from `domain.fusion.WEIGHT_MIN` (1e-6) to
# `WEIGHT_MAX` (1e6). `strict`: a lax path unwraps arrays, so `{"call": [5]}` passed.
WEIGHTS_OUT_OF_BOUNDS = (
    'strict $.* ? (@.type() != "number" || @ < 0 || @ > 1000000 || (@ > 0 && @ < 0.000001))'
)

# Infinity as PostgreSQL spells it, for the costs' finite checks.
INFINITY = Cast(models.Value("Infinity"), output_field=models.FloatField())


class WithinChannel(models.TextChoices):
    """Which score of a channel a fused window reads (ADR-0035)."""

    LATEST = "latest", "The channel's newest communication"
    MEAN = "mean", "The mean of the channel's communications"


class ScoreKind(models.TextChoices):
    """Which score a policy version's band and threshold read (ADR-0031)."""

    RAW = "raw", "Raw model score"
    CALIBRATED = "calibrated", "Calibrated score"


class Policy(OrgScopedModel):
    """One immutable version of a campaign's decision policy (ADR-0008).

    Every foreign key is PROTECT (ADR-0014): the append-only trigger rejects the
    UPDATE or DELETE that SET_NULL or CASCADE would issue. Campaigns are archived
    and users deactivated instead of deleted."""

    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name="policies")
    version = models.PositiveIntegerField()
    threshold = models.FloatField(default=0.5)
    review_low = models.FloatField(default=0.4)
    review_high = models.FloatField(default=0.6)
    cost_false_stop = models.FloatField(default=1.0)
    cost_false_continue = models.FloatField(default=1.0)
    fusion = models.CharField(max_length=16, choices=Fusion.choices, default=Fusion.AVERAGE)
    config = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # The model that scores the campaign's communications ingested under this version;
    # null: the default model (ADR-0030). A campaign's newest version names an active
    # model its organization may use, which a deferred trigger holds (`catalog/0004`).
    model_version = models.ForeignKey(
        "modelregistry.ModelVersion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # The score the band and the threshold read (ADR-0031): the model's raw score, or its
    # calibration's value, which needs a calibration of the policy's model (the default
    # model when it names none) for that model's prompt style.
    score_kind = models.CharField(
        max_length=16, choices=ScoreKind.choices, default=ScoreKind.RAW, db_default="raw"
    )
    # What sending a communication to review costs, beside a false stop and a false
    # continue (ADR-0033); 0 by default. The engine does not read the costs: they act
    # through the threshold and band a run chose for them.
    cost_review = models.FloatField(default=0.0, db_default=0.0)
    # The `threshold` (or `fusion`) run whose choice this version's threshold, band,
    # costs, score kind and model are; null: stated by hand. A plain id: `experiments`
    # sits above this slice.
    source_run_id = models.UUIDField(null=True, blank=True)
    # Fusion (ADR-0035), read only where the campaign decides over windows: each
    # channel's weight under `weighted` (a channel it does not name weighs 1, so `{}` is
    # equal weights), the channels a decision reports missing when absent, which score
    # of a channel a window reads, and whether an INTERESTED and a DISENGAGED channel
    # send the window to review. Not part of a threshold run's match (ADR-0033).
    channel_weights = models.JSONField(default=dict, blank=True, db_default=Value({}, JSONField()))
    expected_channels = models.JSONField(
        default=list, blank=True, db_default=Value([], JSONField())
    )
    within_channel = models.CharField(
        max_length=16,
        choices=WithinChannel.choices,
        default=WithinChannel.LATEST,
        db_default=WithinChannel.LATEST.value,
    )
    review_on_conflict = models.BooleanField(default=True, db_default=True)
    # Readiness (ADR-0035, slice 4.8), read only where the campaign decides over windows:
    # a window with no version waits until `min_channels` channels count (an input with
    # a usable score and a weight above 0; an opt-out never waits), and is decided with
    # what it has `cutoff_hours` after its first communication was received. The
    # defaults (1, 72) make every window ready at its first assessment. Not part of a
    # threshold run's match (ADR-0033).
    min_channels = models.PositiveSmallIntegerField(default=1, db_default=1)
    cutoff_hours = models.PositiveSmallIntegerField(default=72, db_default=72)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["campaign", "version"], name="uniq_policy_campaign_version"
            ),
            models.CheckConstraint(
                condition=models.Q(within_channel__in=["latest", "mean"]),
                name="ck_policy_within_channel",
            ),
            models.CheckConstraint(
                condition=Exact(JsonbTypeof(F("channel_weights")), Value("object")),
                name="ck_policy_channel_weights_object",
            ),
            models.CheckConstraint(
                condition=Exact(JsonbTypeof(F("expected_channels")), Value("array")),
                name="ck_policy_expected_channels_array",
            ),
            # Each weight 0 or from 1e-6 to 1e6 (`catalog/0011`; `0010` was lax).
            models.CheckConstraint(
                condition=Exact(
                    JsonbPathExists(F("channel_weights"), Value(WEIGHTS_OUT_OF_BOUNDS)),
                    Value(False),
                ),
                name="ck_policy_channel_weights_bounded",
            ),
            models.CheckConstraint(
                condition=models.Q(score_kind__in=["raw", "calibrated"]),
                name="ck_policy_score_kind",
            ),
            # A learned fusion's numbers, when given, are an object of schema 1
            # (`catalog/0013`; from `0014` the schema a JSON number, never the string "1");
            # the service checks the rest (`domain.fusion.learned_problem`).
            # `->>` reads a missing key as null, so no row raises; `COALESCE` makes a missing
            # schema a refusal, not a null the check would let through.
            models.CheckConstraint(
                condition=~models.Q(config__has_key="learned")
                | models.Q(
                    Exact(JsonbTypeof(KeyTransform("learned", "config")), Value("object")),
                    Exact(
                        Coalesce(
                            JsonbTypeof(KeyTransform("schema", KeyTransform("learned", "config"))),
                            Value(""),
                            output_field=models.TextField(),
                        ),
                        Value("number"),
                    ),
                    Exact(
                        Coalesce(
                            KeyTextTransform("schema", KeyTransform("learned", "config")),
                            Value(""),
                            output_field=models.TextField(),
                        ),
                        Value("1"),
                    ),
                ),
                name="ck_policy_learned_shape",
            ),
            # `domain.windows.MIN_CHANNELS_MAX` and `CUTOFF_HOURS_MAX` (`catalog/0012`).
            models.CheckConstraint(
                condition=models.Q(min_channels__gte=1) & models.Q(min_channels__lte=4),
                name="ck_policy_min_channels",
            ),
            models.CheckConstraint(
                condition=models.Q(cutoff_hours__gte=1) & models.Q(cutoff_hours__lte=720),
                name="ck_policy_cutoff_hours",
            ),
            models.CheckConstraint(
                condition=models.Q(cost_review__gte=0.0), name="ck_policy_cost_review"
            ),
            # Finite costs (`catalog/0008`): in PostgreSQL NaN sorts above every number,
            # Infinity included, so `< 'Infinity'` refuses both.
            models.CheckConstraint(
                condition=models.Q(cost_false_stop__gte=0.0)
                & models.Q(cost_false_stop__lt=INFINITY),
                name="ck_policy_cost_false_stop",
            ),
            models.CheckConstraint(
                condition=models.Q(cost_false_continue__gte=0.0)
                & models.Q(cost_false_continue__lt=INFINITY),
                name="ck_policy_cost_false_continue",
            ),
            models.CheckConstraint(
                condition=models.Q(cost_review__lt=INFINITY), name="ck_policy_cost_review_finite"
            ),
            models.CheckConstraint(
                condition=models.Q(review_low__gte=0.0)
                & models.Q(review_low__lte=models.F("threshold"))
                & models.Q(threshold__lte=models.F("review_high"))
                & models.Q(review_high__lte=1.0),
                name="ck_policy_band_order",
            ),
        ]
        ordering = ["-version"]

    def __str__(self) -> str:
        return f"{self.campaign} v{self.version}"

    @property
    def learned(self) -> dict[str, object] | None:
        """A learned fusion's numbers (`config["learned"]`, slice 4.9) when they validate
        (`domain.fusion.learned_problem`); None otherwise. A version stored with
        `learned` before 4.9 has none, and fuses as `average`."""
        block = self.config.get("learned") if isinstance(self.config, dict) else None
        numbers = learned_from_config(block)
        return None if numbers is None else numbers.as_config()


class ShadowRule(OrgScopedModel):
    """A model version that scores a sample of a campaign's live communications beside
    the one that decides (ADR-0032). Its scores are `communications.ShadowAssessment`
    rows, which no decision reads. Mutable: stopping a rule keeps its row (`enabled`
    false, `stopped_at` set), and the same model may be shadowed again by a new rule.
    A campaign has at most `domain.shadow.SHADOW_LIMIT` enabled rules, which the service
    counts under the campaign's lock."""

    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name="shadow_rules")
    model_version = models.ForeignKey(
        "modelregistry.ModelVersion", on_delete=models.PROTECT, related_name="+"
    )
    # The style the model scores with: its own default when the rule was given none, and
    # '' for a model that takes none (`modelregistry.services.check_prompt_style`).
    prompt_style = models.CharField(max_length=32, blank=True)
    sample_percent = models.PositiveSmallIntegerField()
    enabled = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    stopped_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(sample_percent__gte=1, sample_percent__lte=100),
                name="ck_shadowrule_sample_percent",
            ),
            # Enabled exactly while it has not been stopped.
            models.CheckConstraint(
                condition=models.Q(enabled=True, stopped_at__isnull=True)
                | models.Q(enabled=False, stopped_at__isnull=False),
                name="ck_shadowrule_stopped",
            ),
            # One enabled rule per model and style on a campaign; stopped ones are kept.
            models.UniqueConstraint(
                fields=["campaign", "model_version", "prompt_style"],
                condition=models.Q(enabled=True),
                name="uniq_shadowrule_enabled",
            ),
        ]
        indexes = [
            # The scoring transaction's read: a campaign's enabled rules.
            models.Index(
                fields=["campaign"], name="ix_shadowrule_enabled", condition=models.Q(enabled=True)
            )
        ]
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"shadow {self.model_version_id} on {self.campaign_id} ({self.sample_percent}%)"

    @property
    def model_status(self) -> str:
        """The shadowed version's status (the selectors load `model_version`): a disabled
        one is skipped by its jobs."""
        return str(self.model_version.status)
