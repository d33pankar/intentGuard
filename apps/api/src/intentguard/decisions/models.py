"""Versioned When-To-Stop decisions per (customer, campaign, window) and the
assessments that fed each one. Append-only (ADR-0008); every version says who
wrote it (ADR-0018), current state follows customer merges (ADR-0017), and a windowed
campaign's versions fuse every channel of their window (ADR-0035). A windowed campaign's
window that waits for more channels (slice 4.8) is a mutable `PendingWindow` row until
it is decided."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models

from intentguard.core.models import OrgScopedModel, UUIDv7Model
from intentguard.domain.fusion import (
    AVAILABILITIES,
    DECISION_REVIEW_REASONS,
    FUSION_METHODS,
    REVIEW_REASONS,
)
from intentguard.domain.labels import DecisionSource, DecisionStatus, EngineResolution
from intentguard.domain.windows import DEFAULT_WINDOW

ENGINE_AUTHOR = "Engine"
STORED_RESOLUTIONS = [EngineResolution.INTERESTED.value, EngineResolution.NOT_INTERESTED.value]


def author_display_of(created_by_email: str | None, source: str) -> str:
    """How a version's author is shown: the engine by name, a person by email."""
    if created_by_email:
        return created_by_email
    return ENGINE_AUTHOR if source == DecisionSource.ENGINE else ""


class Decision(OrgScopedModel):
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="decisions"
    )
    campaign = models.ForeignKey(
        "catalog.Campaign", on_delete=models.PROTECT, related_name="decisions"
    )
    window_id = models.CharField(max_length=32, default=DEFAULT_WINDOW)
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=20)
    # null is the honest value for REQUIRES_REVIEW: there is no resolution yet.
    engine_resolution = models.CharField(max_length=20, null=True, blank=True)  # noqa: DJ001
    to_stop = models.BooleanField(null=True, blank=True)
    aggregate_score = models.FloatField()
    policy = models.ForeignKey("catalog.Policy", on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=300, blank=True)
    # Provenance (ADR-0018). The engine writes `engine` with no author; a human verdict
    # (slice 2.3) is a new version with `review` or `override`, its author and the
    # version it supersedes. The database holds the shape (`ck_decision_provenance`).
    source = models.CharField(
        max_length=16, default=DecisionSource.ENGINE.value, db_default=DecisionSource.ENGINE.value
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # A windowed version's bounds (ADR-0035): a month from its first instant to the
    # next month's (exclusive), or a rolling window from 30 days before the pair's
    # newest event to that event (inclusive). Null for window `default`.
    window_start = models.DateTimeField(null=True, blank=True)
    window_end = models.DateTimeField(null=True, blank=True)
    # The communication whose scoring job wrote the version (`decisions/0008`), set from
    # the job's locked row, so the version names it whatever its inputs' timestamps say;
    # a human version copies its reviewed version's. Null for a merge's re-fusion, which
    # no communication's job wrote, and for rows from before `0008`: readers then name
    # the newest input (`decisions.selectors.producing_communication`). A plain id:
    # `decisions` sits above `communications`, but a migration-level foreign key would
    # tie this app's migrations to that one's.
    scored_communication_id = models.UUIDField(null=True, blank=True)
    # The fusion a windowed version applied (`average`, `weighted` or, from `0012`,
    # `learned`), never the policy's word for it (a `learned` version stored before 4.9
    # with no numbers fuses as `average`); blank in window `default` and on windowed rows
    # from before `0008`.
    fusion_method = models.CharField(max_length=16, blank=True, default="", db_default="")
    # Why the version is in review when no input can say (`decisions/0011`, slice 4.8): a
    # code, never text. `no_valid_input`: a window decided at its cutoff with no
    # assessment at all (every communication failed or was skipped), so it has no input
    # row to carry a code. Blank otherwise; the inputs carry their own codes.
    review_reason = models.CharField(max_length=32, blank=True, default="", db_default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["customer", "campaign", "window_id", "version"],
                name="uniq_decision_customer_campaign_window_version",
            ),
            models.CheckConstraint(
                condition=models.Q(source__in=[s.value for s in DecisionSource]),
                name="ck_decision_source",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=[s.value for s in DecisionStatus]),
                name="ck_decision_status",
            ),
            models.CheckConstraint(
                condition=models.Q(source=DecisionSource.ENGINE.value, created_by__isnull=True)
                | (
                    ~models.Q(source=DecisionSource.ENGINE.value)
                    & models.Q(supersedes__isnull=False)
                ),
                name="ck_decision_provenance",
            ),
            # `Not contacted` is derived from contact history and is never stored (EC3).
            models.CheckConstraint(
                condition=models.Q(engine_resolution__isnull=True)
                | models.Q(engine_resolution__in=STORED_RESOLUTIONS),
                name="ck_decision_resolution_vocabulary",
            ),
            # The window `default` has no bounds; every other window has both, in order.
            models.CheckConstraint(
                condition=models.Q(
                    window_id=DEFAULT_WINDOW, window_start__isnull=True, window_end__isnull=True
                )
                | (
                    ~models.Q(window_id=DEFAULT_WINDOW)
                    & models.Q(window_start__isnull=False, window_end__isnull=False)
                    & models.Q(window_start__lte=models.F("window_end"))
                ),
                name="ck_decision_window_bounds",
            ),
            models.CheckConstraint(
                condition=models.Q(fusion_method__in=["", *FUSION_METHODS]),
                name="ck_decision_fusion_method",
            ),
            models.CheckConstraint(
                condition=models.Q(review_reason__in=list(DECISION_REVIEW_REASONS)),
                name="ck_decision_review_reason",
            ),
        ]
        indexes = [
            models.Index(fields=["org", "campaign", "-created_at"]),
            # `decision_for_communication`'s lookup by the job's communication (`0009`).
            models.Index(
                fields=["scored_communication_id"],
                name="ix_decision_scored_comm",
                condition=models.Q(scored_communication_id__isnull=False),
            ),
        ]
        ordering = ["-created_at"]

    @property
    def is_windowed(self) -> bool:
        """Whether the version fused a window's channels (ADR-0035)."""
        return self.window_id != DEFAULT_WINDOW

    @property
    def fusion(self) -> str | None:
        """How a windowed version fused its channels, as it applied it (`average`,
        `weighted` or `learned`); None for window `default` and for a windowed row from before
        `decisions/0008`, which did not record it."""
        return self.fusion_method or None

    @property
    def missing_channels(self) -> list[str]:
        """The policy's expected channels the version had no input from, in the policy's
        order; none for window `default`. Selectors load `policy` and the inputs."""
        if not self.is_windowed:
            return []
        present = {given.channel for given in self.inputs.all()}
        return [channel for channel in self.policy.expected_channels if channel not in present]

    @property
    def author_display(self) -> str:
        """The engine by name, or the author's email; selectors load `created_by` with
        the row."""
        author = self.created_by if self.created_by_id else None
        return author_display_of(author.email if author is not None else None, self.source)

    @property
    def policy_version(self) -> int:
        """The applied policy's version number; selectors load `policy` with the row."""
        return self.policy.version

    def __str__(self) -> str:
        return f"{self.customer_id}/{self.campaign_id} v{self.version} {self.status}"


class DecisionInput(UUIDv7Model):
    decision = models.ForeignKey(Decision, on_delete=models.PROTECT, related_name="inputs")
    assessment = models.ForeignKey(
        "communications.Assessment", on_delete=models.PROTECT, related_name="decision_inputs"
    )
    channel = models.CharField(max_length=16)
    score_used = models.FloatField()
    # Which score `score_used` is (ADR-0031): the assessment's raw `score`, or its
    # `calibrated_score` when the policy read calibrated scores. A guard's is raw.
    score_kind = models.CharField(max_length=16, default="raw", db_default="raw")
    # Why this input sent its decision to review when the band could not read it: a code,
    # never text. The policy reads calibrated scores and the scoring version has no
    # calibration for its prompt style, so the raw score is kept and the call reviewed:
    # `calibration_missing` (the version that scored is not the policy's model: one
    # queued across a rollout, or one a request named) or `calibration_missing_for_style`
    # (the policy's own model, calibrated, but not for the style the request named); or
    # `verdict_contested` (ADR-0035: a person decided the window, and this input, which
    # the verdict had not read, fuses to another outcome).
    review_reason = models.CharField(max_length=32, blank=True, default="", db_default="")
    weight_used = models.FloatField(default=1.0)
    # What the input was to a fused score (ADR-0035): `present` (it counts, by
    # `weight_used`), `no_signal` (a bare reply), `unweighted` (its channel weighs 0),
    # `model_inactive` (its model version is no longer active: ADR-0030) or `opt_out`
    # (the window's opt-out witness). `domain.fusion.AVAILABILITIES`, held by a check.
    availability = models.CharField(max_length=16, default="present")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(score_kind__in=["raw", "calibrated"]),
                name="ck_decisioninput_score_kind",
            ),
            models.CheckConstraint(
                condition=models.Q(review_reason__in=list(REVIEW_REASONS)),
                name="ck_decisioninput_review_reason",
            ),
            models.CheckConstraint(
                condition=models.Q(availability__in=list(AVAILABILITIES)),
                name="ck_decisioninput_availability",
            ),
        ]
        ordering = ["channel"]

    def __str__(self) -> str:
        return f"{self.channel} {self.score_used:.2f} x {self.weight_used}"

    @property
    def communication_id(self) -> uuid.UUID:
        """The communication of the input's assessment; selectors load the assessment."""
        return self.assessment.communication_id


class PendingWindow(OrgScopedModel):
    """A windowed campaign's window that waits (ADR-0035, slice 4.8): it has no version
    and is not ready (its assessments cover fewer channels than the policy's
    `min_channels`, and none is an opt-out), or its communications all failed or were
    skipped. One row per effective customer, campaign and window, written and deleted
    only under the effective customer's lock (`decisions.services.pending`), which every
    writer of the pair's decisions takes; so no writer updates another communication's
    row, and the lock order stays the scoring job's. The window is decided when it is
    ready, or at `cutoff_at` by the `close_windows` sweep, and the row is deleted in the
    transaction that writes its first version. Mutable state, not history: the row
    holds ids and times only.

    `cutoff_at` is `cutoff_hours` after the window's first communication was received; it
    is fixed when the window first waits and never moves later (a merge keeps the earlier
    of two). `window_start` and `window_end` are the bounds of its last evaluation (a
    rolling window's move with the pair's newest event)."""

    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="pending_windows"
    )
    campaign = models.ForeignKey(
        "catalog.Campaign", on_delete=models.PROTECT, related_name="pending_windows"
    )
    window_id = models.CharField(max_length=32)
    window_start = models.DateTimeField()
    window_end = models.DateTimeField()
    cutoff_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["customer", "campaign", "window_id"],
                name="uniq_pendingwindow_customer_campaign_window",
            ),
            models.CheckConstraint(
                condition=~models.Q(window_id=DEFAULT_WINDOW)
                & models.Q(window_start__lte=models.F("window_end")),
                name="ck_pendingwindow_window",
            ),
        ]
        indexes = [
            # The sweep reads what is due, oldest cutoff first, in batches.
            models.Index(fields=["cutoff_at", "id"], name="ix_pendingwindow_cutoff"),
        ]
        ordering = ["cutoff_at"]

    def __str__(self) -> str:
        return f"{self.customer_id}/{self.campaign_id} {self.window_id} until {self.cutoff_at}"


class CurrentDecision(OrgScopedModel):
    """Current state: the `decisions_current` view (v4, `decisions/0008`), read-only.

    One row per effective customer and campaign, the pair: the current version of its
    newest window (ADR-0035). Inside a window the newest decision across the
    customer's merge group; across windows the latest `COALESCE(window_end,
    created_at)` (a `default` version ranks by when it was decided). `customer` is the
    effective customer (the survivor, after a merge) and `decided_customer` the row's
    own. The dashboard and
    `current_decision_for` query it. The autodetector ignores field changes on an
    unmanaged model, so `tests/integration/test_view_models_match_views.py` keeps
    this model and the view in step.
    """

    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.DO_NOTHING, related_name="current_decisions"
    )
    decided_customer = models.ForeignKey(
        "customers.Customer", on_delete=models.DO_NOTHING, related_name="+"
    )
    campaign = models.ForeignKey(
        "catalog.Campaign", on_delete=models.DO_NOTHING, related_name="current_decisions"
    )
    window_id = models.CharField(max_length=32)
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=20)
    engine_resolution = models.CharField(max_length=20, null=True, blank=True)  # noqa: DJ001
    to_stop = models.BooleanField(null=True, blank=True)
    aggregate_score = models.FloatField()
    policy = models.ForeignKey("catalog.Policy", on_delete=models.DO_NOTHING, related_name="+")
    reason = models.CharField(max_length=300, blank=True)
    source = models.CharField(max_length=16)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.DO_NOTHING,
        related_name="+",
    )
    supersedes = models.ForeignKey(
        Decision, null=True, blank=True, on_delete=models.DO_NOTHING, related_name="+"
    )
    window_start = models.DateTimeField(null=True, blank=True)
    window_end = models.DateTimeField(null=True, blank=True)
    scored_communication_id = models.UUIDField(null=True, blank=True)
    fusion_method = models.CharField(max_length=16, blank=True)

    class Meta:
        managed = False
        db_table = "decisions_current"
        ordering = ["-created_at"]

    @property
    def author_display(self) -> str:
        author = self.created_by if self.created_by_id else None
        return author_display_of(author.email if author is not None else None, self.source)

    @property
    def policy_version(self) -> int:
        return self.policy.version

    def __str__(self) -> str:
        return f"{self.customer_id}/{self.campaign_id} current v{self.version}"
