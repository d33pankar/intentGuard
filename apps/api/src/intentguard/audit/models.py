"""Audit events (ADR-0016): append-only, written in the transaction of the change they
record, and free of customer personal data."""

from __future__ import annotations

from django.db import models

from intentguard.core.models import OrgScopedModel
from intentguard.domain.audit import ActorKind


class AuditEvent(OrgScopedModel):
    """One state change made through a service.

    The actor is a snapshot taken at write time (its display and role as they were),
    with ids but no foreign keys, so deleting a user or an API key never touches the
    trail. `changes` holds `domain.audit.changes_between`'s output; `context` holds
    counts, related ids and reason codes. Neither ever holds a customer's personal data.
    `org` is PROTECT, like every foreign key from an append-only table (ADR-0014).
    """

    action = models.CharField(max_length=64)
    subject_type = models.CharField(max_length=32)
    subject_id = models.UUIDField(null=True, blank=True)
    subject_label = models.CharField(max_length=120, blank=True, default="")
    actor_kind = models.CharField(max_length=16, choices=[(k.value, k.value) for k in ActorKind])
    actor_user_id = models.UUIDField(null=True, blank=True)
    actor_api_key_id = models.UUIDField(null=True, blank=True)
    actor_display = models.CharField(max_length=200, blank=True, default="")
    actor_role = models.CharField(max_length=16, blank=True, default="")
    request_id = models.CharField(max_length=64, blank=True, default="")
    job_id = models.CharField(max_length=64, blank=True, default="")
    changes = models.JSONField(default=dict, blank=True)
    context = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        actor_kind=ActorKind.MEMBER.value,
                        actor_user_id__isnull=False,
                        actor_api_key_id__isnull=True,
                    )
                    | models.Q(
                        actor_kind=ActorKind.API_KEY.value,
                        actor_user_id__isnull=True,
                        actor_api_key_id__isnull=False,
                    )
                    | models.Q(
                        actor_kind=ActorKind.SYSTEM.value,
                        actor_user_id__isnull=True,
                        actor_api_key_id__isnull=True,
                    )
                ),
                name="ck_auditevent_actor_shape",
            ),
        ]
        indexes = [
            models.Index(fields=["org", "-created_at"], name="ix_auditevent_org_created"),
            models.Index(
                fields=["org", "subject_type", "subject_id"], name="ix_auditevent_org_subject"
            ),
            models.Index(fields=["org", "action", "-created_at"], name="ix_auditevent_org_action"),
        ]

    def __str__(self) -> str:
        return f"{self.action} {self.subject_type} {self.subject_label}".strip()
