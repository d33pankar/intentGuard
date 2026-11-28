"""Reviews (ADR-0019): a reviewer's verdict on a decision (slice 2.3) or on an
identity conflict (slice 2.6), append-only; and the assignments that coordinate
the queue, the only mutable review state.

The queue itself is derived from current state (`decisions_current` rows in
review); there is no queue table. A review of a decision points down to the
version it reviewed, the version it produced and the labelled example it made.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Length

from intentguard.core.models import OrgScopedModel
from intentguard.domain.reviews import NOTE_MAX_CHARS, REASON_MIN_CHARS, ReviewKind

# `note__length` in the override check below.
models.CharField.register_lookup(Length)

DECISION_KINDS = [ReviewKind.DECIDE.value, ReviewKind.OVERRIDE.value]


class Review(OrgScopedModel):
    kind = models.CharField(max_length=16)
    decision = models.ForeignKey(
        "decisions.Decision",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviews",
    )
    resulting_decision = models.OneToOneField(
        "decisions.Decision",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="review",
    )
    conflict = models.ForeignKey(
        "customers.IdentityConflict",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviews",
    )
    labeled_example = models.OneToOneField(
        "datasets.LabeledExample",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="review",
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    reviewer_role = models.CharField(max_length=16)
    verdict = models.CharField(max_length=24)
    label = models.CharField(max_length=16, blank=True)
    # A decide's optional note, or an override's reason. Free text, kept for the life of
    # the organization: the form warns against contact details (slice 2.8 masks it).
    note = models.CharField(max_length=NOTE_MAX_CHARS, blank=True)
    survivor = models.ForeignKey(
        "customers.Customer", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=[k.value for k in ReviewKind]),
                name="ck_review_kind",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        kind__in=DECISION_KINDS,
                        decision__isnull=False,
                        resulting_decision__isnull=False,
                        conflict__isnull=True,
                    )
                    | models.Q(
                        kind=ReviewKind.CONFLICT.value,
                        conflict__isnull=False,
                        decision__isnull=True,
                        resulting_decision__isnull=True,
                    )
                ),
                name="ck_review_shape",
            ),
            models.CheckConstraint(
                condition=~models.Q(kind=ReviewKind.DECIDE.value) | ~models.Q(label=""),
                name="ck_review_decide_has_label",
            ),
            models.CheckConstraint(
                condition=~models.Q(kind=ReviewKind.OVERRIDE.value)
                | models.Q(note__length__gte=REASON_MIN_CHARS),
                name="ck_review_override_has_reason",
            ),
        ]
        indexes = [
            models.Index(fields=["org", "-created_at"], name="ix_review_org_created"),
            models.Index(fields=["org", "decision"], name="ix_review_org_decision"),
            models.Index(fields=["org", "conflict"], name="ix_review_org_conflict"),
        ]
        ordering = ["-created_at"]

    @property
    def survivor_mid(self) -> str | None:
        survivor = self.survivor if self.survivor_id else None
        return survivor.mid if survivor is not None else None

    @property
    def reviewer_display(self) -> str:
        """The reviewer's email (an organization member); selectors load `reviewer`."""
        return self.reviewer.email

    def __str__(self) -> str:
        return f"{self.kind} {self.verdict} ({self.pk})"


class AssignmentSubject(models.TextChoices):
    DECISION = "decision", "A decision in review"
    CONFLICT = "conflict", "An identity conflict"


class ReviewAssignment(OrgScopedModel):
    """Who is working an item. Keyed by the pair (effective customer, campaign, window)
    for decisions, so it survives new versions; removed when the item is reviewed.
    Any `reviews.decide` holder may still decide any item."""

    subject_kind = models.CharField(max_length=16, choices=AssignmentSubject.choices)
    customer = models.ForeignKey(
        "customers.Customer", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    campaign = models.ForeignKey(
        "catalog.Campaign", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    window_id = models.CharField(max_length=32, blank=True, default="")
    conflict = models.ForeignKey(
        "customers.IdentityConflict",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # Removing a member removes their assignments.
    assignee = models.ForeignKey(
        "orgs.Membership", on_delete=models.CASCADE, related_name="review_assignments"
    )
    assigned_by = models.ForeignKey(
        "orgs.Membership", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "customer", "campaign", "window_id"],
                condition=models.Q(subject_kind="decision"),
                name="uniq_assignment_decision_pair",
            ),
            models.UniqueConstraint(
                fields=["org", "conflict"],
                condition=models.Q(subject_kind="conflict"),
                name="uniq_assignment_conflict",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        subject_kind="decision",
                        customer__isnull=False,
                        campaign__isnull=False,
                        conflict__isnull=True,
                    )
                    | models.Q(subject_kind="conflict", conflict__isnull=False)
                ),
                name="ck_assignment_shape",
            ),
        ]
        ordering = ["-created_at"]

    @property
    def assignee_display(self) -> str:
        """The assignee's email; selectors load `assignee__user`."""
        return self.assignee.user.email

    def __str__(self) -> str:
        return f"{self.subject_kind} assigned to {self.assignee_id}"
