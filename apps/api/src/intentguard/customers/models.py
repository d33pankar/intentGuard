"""Customers keyed by a system-assigned MID, their identifiers, and open identity conflicts."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models

from intentguard.core.models import OrgScopedModel
from intentguard.domain.identity import MAX_IDENTIFIERS_PER_KIND


class Customer(OrgScopedModel):
    """A person the organization talks to, keyed by a system-assigned MID.

    A merge (slice 2.6, ADR-0017) sets `merged_into`: the customer's identifiers then
    name the survivor, its history stays on its own rows, and current state gathers
    the group under the survivor. Merges stay flat (a survivor is never itself merged),
    so the effective customer is always `merged_into` or the customer itself.
    """

    mid = models.CharField(max_length=32)
    full_name = models.CharField(max_length=240, blank=True)
    address = models.TextField(blank=True)
    attributes = models.JSONField(default=dict, blank=True)
    merged_into = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="merged_customers",
    )
    merged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "mid"], name="uniq_customer_org_mid"),
            models.CheckConstraint(
                condition=models.Q(merged_into__isnull=True)
                | ~models.Q(merged_into=models.F("id")),
                name="ck_customer_not_merged_into_self",
            ),
            models.CheckConstraint(
                condition=models.Q(merged_into__isnull=True, merged_at__isnull=True)
                | models.Q(merged_into__isnull=False, merged_at__isnull=False),
                name="ck_customer_merged_at_with_merged_into",
            ),
        ]
        ordering = ["-created_at"]

    @property
    def merged_mids(self) -> list[str]:
        """The MIDs merged into this customer; selectors that return survivors prefetch
        `merged_customers` with the row."""
        return sorted(customer.mid for customer in self.merged_customers.all())

    @property
    def merged_into_mid(self) -> str | None:
        """The MID this customer's identity resolves to, when it was merged. Selectors
        that may return merged customers load `merged_into` with the row."""
        survivor = self.merged_into if self.merged_into_id else None
        return survivor.mid if survivor is not None else None

    def __str__(self) -> str:
        return f"{self.mid} {self.full_name}".strip()


class IdentifierKind(models.TextChoices):
    PHONE = "phone", "Phone"
    EMAIL = "email", "Email"


class CustomerIdentifier(OrgScopedModel):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="identifiers")
    kind = models.CharField(max_length=8, choices=IdentifierKind.choices)
    value_normalized = models.CharField(max_length=320)
    value_raw = models.CharField(max_length=320)
    position = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "kind", "value_normalized"], name="uniq_identifier_org_kind_value"
            ),
            models.UniqueConstraint(
                fields=["customer", "kind", "position"],
                name="uniq_identifier_customer_kind_position",
            ),
            models.CheckConstraint(
                condition=models.Q(position__gte=1)
                & models.Q(position__lte=MAX_IDENTIFIERS_PER_KIND),
                name="ck_identifier_position_range",
            ),
        ]
        ordering = ["kind", "position"]

    @property
    def value(self) -> str:
        return self.value_raw

    @property
    def normalized(self) -> str:
        return self.value_normalized

    def __str__(self) -> str:
        return f"{self.kind}:{self.value_normalized}"


class ConflictStatus(models.TextChoices):
    OPEN = "open", "Open"
    RESOLVED = "resolved", "Resolved"


class IdentityConflict(OrgScopedModel):
    """Phone and email pointed at different customers; a human decides (Phase 2 review queue).

    The same disagreement submitted again names the conflict already open: the
    fingerprint (ADR-0020) is one value per organization, normalized phone and email
    and effective candidates, and at most one open conflict holds it. `source` says
    where the first sighting came from.
    """

    submitted = models.JSONField(default=dict)
    # Set when retention replaced `submitted` with {"redacted": true} (ADR-0024).
    submitted_redacted_at = models.DateTimeField(null=True, blank=True)
    candidate_customers = models.ManyToManyField(Customer, related_name="conflicts")
    status = models.CharField(
        max_length=16, choices=ConflictStatus.choices, default=ConflictStatus.OPEN
    )
    resolution = models.CharField(max_length=500, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    fingerprint = models.CharField(max_length=64, null=True, blank=True)  # noqa: DJ001
    source = models.CharField(max_length=24, blank=True, default="")
    # How it was resolved (ADR-0022): `same_customer` (with the survivor), `different_customers`
    # (remembered: the same disagreement is refused without a new conflict) or `not_actionable`.
    verdict = models.CharField(max_length=24, blank=True, default="")
    survivor = models.ForeignKey(
        Customer, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "fingerprint"],
                condition=models.Q(status="open"),
                name="uniq_identityconflict_open_fingerprint",
            )
        ]
        # The remembered-verdict lookup reads resolved conflicts by fingerprint.
        indexes = [models.Index(fields=["org", "fingerprint"], name="ix_identityconflict_fprint")]
        ordering = ["-created_at"]

    @property
    def survivor_mid(self) -> str | None:
        survivor = self.survivor if self.survivor_id else None
        return survivor.mid if survivor is not None else None

    @property
    def candidates(self) -> list[Customer]:
        """The candidate customers, for the detail; selectors prefetch them with their
        identifiers and `merged_into`."""
        return list(self.candidate_customers.all())

    @property
    def effective_candidates(self) -> list[Customer]:
        """The candidates as they are today: a candidate merged since names its survivor,
        so a verdict and a merge judge the customers that exist, not the stale pair."""
        seen: dict[uuid.UUID, Customer] = {}
        for candidate in self.candidates:
            survivor = candidate.merged_into if candidate.merged_into_id else None
            effective = survivor if survivor is not None else candidate
            seen.setdefault(effective.pk, effective)
        return list(seen.values())

    @property
    def effective_candidate_mids(self) -> list[str]:
        return sorted(customer.mid for customer in self.effective_candidates)

    @property
    def candidate_mids(self) -> list[str]:
        """MIDs of the candidates; cheap when the selector prefetched them."""
        return [c.mid for c in self.candidate_customers.all()]

    def __str__(self) -> str:
        return f"conflict {self.pk} ({self.status})"


class CustomerMerge(OrgScopedModel):
    """One customer merged into another by redirection (ADR-0017, ADR-0022): the
    record of who merged what, on the strength of which resolved conflict. Append-only;
    the redirection itself is `Customer.merged_into`."""

    survivor = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="merges_in")
    merged = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="merge")
    conflict = models.ForeignKey(IdentityConflict, on_delete=models.PROTECT, related_name="merges")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    note = models.CharField(max_length=1000, blank=True)
    # Customers that were merged into `merged` and now point at `survivor` (flat merges).
    flattened_ids = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "merged"], name="uniq_customermerge_org_merged")
        ]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.merged_id} -> {self.survivor_id}"
