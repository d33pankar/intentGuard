"""Base models: UUIDv7 primary keys, timestamps, organization scoping."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Self

from django.db import models
from django.db.models import Q

if TYPE_CHECKING:
    from intentguard.orgs.models import Organization


class UUIDv7Model(models.Model):
    """Time-ordered UUID primary key (RFC 9562 v7, `uuid.uuid7` in Python 3.14)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)

    class Meta:
        abstract = True


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class OrgScopedQuerySet[M: models.Model](models.QuerySet[M]):
    def for_org(self, org: Organization | uuid.UUID) -> Self:
        org_id = org if isinstance(org, uuid.UUID) else org.pk
        return self.filter(org_id=org_id)


OrgScopedManager = models.Manager.from_queryset(OrgScopedQuerySet)


class OrgScopedModel(UUIDv7Model, TimeStampedModel):
    """Every tenant table carries `org`; selectors always call `for_org`."""

    org = models.ForeignKey(
        "orgs.Organization", on_delete=models.PROTECT, related_name="%(class)s_set"
    )

    objects = OrgScopedManager()

    class Meta:
        abstract = True


def _org_id(org: Organization | uuid.UUID) -> uuid.UUID:
    return org if isinstance(org, uuid.UUID) else org.pk


class ProjectOrOrgQuerySet[M: models.Model](models.QuerySet[M]):
    def visible_to(self, org: Organization | uuid.UUID) -> Self:
        """What the organization's members may read: the project's rows and its own."""
        return self.filter(Q(org__isnull=True) | Q(org_id=_org_id(org)))

    def owned_by(self, org: Organization | uuid.UUID | None) -> Self:
        """The rows an owner writes: the organization's own, or the project's (`None`)."""
        return self.filter(org__isnull=True) if org is None else self.filter(org_id=_org_id(org))


ProjectOrOrgManager = models.Manager.from_queryset(ProjectOrOrgQuerySet)


class ProjectOrOrgModel(UUIDv7Model, TimeStampedModel):
    """A research registry row (ADR-0028). With `org` null it is the project's: every
    organization's researchers may read it and no API write changes it. With an
    `org` it is that tenant's alone. Selectors read with `visible_to(org)` and look up
    what they write with `owned_by(org)`."""

    org = models.ForeignKey(
        "orgs.Organization",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="%(class)s_set",
    )

    objects = ProjectOrOrgManager()

    class Meta:
        abstract = True

    @property
    def is_project(self) -> bool:
        return self.org_id is None
