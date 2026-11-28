"""The `customer_campaign_status` view (ADR-0021), read through an unmanaged model."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import models

from intentguard.core.models import OrgScopedModel

if TYPE_CHECKING:
    from intentguard.decisions.models import PendingWindow


class CustomerCampaignStatus(OrgScopedModel):
    """One row per customer-campaign pair seen in contact history or communications
    (`dashboard/0001_customer_campaign_status_view`), read-only.

    `customer` is the effective customer (a merged customer's rows count on its
    survivor). The contact columns summarize the pair's attempts, the communication
    columns its transcripts, the decision columns its current decision version (its
    newest window's), and `status` and `resolution` are `domain.status.derive_status`
    computed in SQL (a window that waits above the current decision makes the pair
    `awaiting_decision`, slice 4.8; `waiting` lists the pair's waiting windows).
    `created_at` is the pair's first activity and `updated_at` its latest, which the
    list is keyed on. The autodetector ignores field changes on an
    unmanaged model, so `tests/integration/test_view_models_match_views.py` keeps
    this model and the view in step.
    """

    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.DO_NOTHING, related_name="campaign_statuses"
    )
    campaign = models.ForeignKey(
        "catalog.Campaign", on_delete=models.DO_NOTHING, related_name="customer_statuses"
    )
    product = models.ForeignKey("catalog.Product", on_delete=models.DO_NOTHING, related_name="+")
    attempts_total = models.BigIntegerField()
    attempts_successful = models.BigIntegerField()
    attempts_failed = models.BigIntegerField()
    first_contacted_at = models.DateTimeField(null=True, blank=True)
    last_contacted_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_outcome = models.CharField(max_length=16, null=True, blank=True)  # noqa: DJ001
    communications_total = models.BigIntegerField()
    last_communication_at = models.DateTimeField(null=True, blank=True)
    last_communication_status = models.CharField(max_length=16, null=True, blank=True)  # noqa: DJ001
    decision = models.ForeignKey(
        "decisions.Decision", null=True, blank=True, on_delete=models.DO_NOTHING, related_name="+"
    )
    decision_version = models.PositiveIntegerField(null=True, blank=True)
    decision_status = models.CharField(max_length=20, null=True, blank=True)  # noqa: DJ001
    decision_source = models.CharField(max_length=16, null=True, blank=True)  # noqa: DJ001
    engine_resolution = models.CharField(max_length=20, null=True, blank=True)  # noqa: DJ001
    to_stop = models.BooleanField(null=True, blank=True)
    aggregate_score = models.FloatField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=24)
    resolution = models.CharField(max_length=20, null=True, blank=True)  # noqa: DJ001

    class Meta:
        managed = False
        db_table = "customer_campaign_status"
        ordering = ["-updated_at"]

    @property
    def waiting(self) -> list[PendingWindow]:
        """The pair's windows that wait for more channels (slice 4.8), soonest cutoff
        first: rows keyed by the effective customer, which this row's `customer` is.
        Selectors prefetch them (`customer__pending_windows`)."""
        found = [
            w for w in self.customer.pending_windows.all() if w.campaign_id == self.campaign_id
        ]
        return sorted(found, key=lambda w: (w.cutoff_at, w.pk))

    def __str__(self) -> str:
        return f"{self.customer_id}/{self.campaign_id} {self.status}"
