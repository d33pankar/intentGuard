"""Contact attempts (ADR-0020): one row per outreach event, append-only. The event
id the source gave is the identity, unique per organization; only a `connected`
outcome counts as contact, the rest are tries. The vocabularies are the domain's
(`domain.contacts`), enforced here by CHECK constraints."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from enum import StrEnum

from django.db import models

from intentguard.core.models import OrgScopedModel
from intentguard.domain.contacts import ContactChannel, ContactOutcome, is_successful


def _choices(members: Iterable[StrEnum]) -> list[tuple[str, str]]:
    return [(member.value, member.value.replace("_", " ").capitalize()) for member in members]


class AttemptSource(models.TextChoices):
    API = "api", "API"
    IMPORT = "import", "File import"


class ContactAttempt(OrgScopedModel):
    """One attempt to reach a customer about a campaign, as the dialer or CRM
    reported it. Rows are never updated or deleted (a trigger refuses both); a
    correction is a new event."""

    event_id = models.CharField(max_length=128)
    # The effective customer when the attempt was recorded (ADR-0017): a later merge
    # redirects it, as it does every other row.
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="contact_attempts"
    )
    campaign = models.ForeignKey(
        "catalog.Campaign", on_delete=models.PROTECT, related_name="contact_attempts"
    )
    channel = models.CharField(max_length=16, choices=_choices(ContactChannel))
    outcome = models.CharField(max_length=16, choices=_choices(ContactOutcome))
    occurred_at = models.DateTimeField()
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    agent_ref = models.CharField(max_length=64, blank=True)
    source = models.CharField(max_length=16, choices=AttemptSource.choices)
    # The request or file import that recorded it; one audit event per import.
    import_id = models.UUIDField(db_index=True, default=uuid.uuid7)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "event_id"], name="uniq_contactattempt_org_event"
            ),
            models.CheckConstraint(
                condition=models.Q(channel__in=[c.value for c in ContactChannel]),
                name="ck_contactattempt_channel",
            ),
            models.CheckConstraint(
                condition=models.Q(outcome__in=[o.value for o in ContactOutcome]),
                name="ck_contactattempt_outcome",
            ),
        ]
        indexes = [
            models.Index(
                fields=["org", "customer", "campaign", "occurred_at"],
                name="ix_attempt_cust_camp_time",
            ),
            models.Index(
                fields=["org", "campaign", "occurred_at"], name="ix_attempt_campaign_time"
            ),
            models.Index(fields=["org", "-occurred_at", "-id"], name="ix_attempt_org_recent"),
        ]
        ordering = ["-occurred_at", "-id"]

    def __str__(self) -> str:
        return f"{self.event_id} ({self.outcome})"

    @property
    def successful(self) -> bool:
        """Whether the attempt reached the customer (a two-way exchange)."""
        return is_successful(self.outcome)
