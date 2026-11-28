"""Reads of the audit trail. Callers check `audit.view` first (orgs.services)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db.models import QuerySet

from intentguard.audit.models import AuditEvent

if TYPE_CHECKING:
    from intentguard.orgs.models import Organization


@dataclass(frozen=True, slots=True)
class AuditFilters:
    action: str | None = None
    subject_type: str | None = None
    subject_id: uuid.UUID | None = None
    actor_kind: str | None = None
    actor_user_id: uuid.UUID | None = None


def audit_events_of(org: Organization, filters: AuditFilters | None = None) -> QuerySet[AuditEvent]:
    """The organization's events matching every filter given, newest first once paged
    (`core.pagination.paginate` orders by `-created_at, -id`)."""
    chosen = filters or AuditFilters()
    lookups = {
        "action": chosen.action,
        "subject_type": chosen.subject_type,
        "subject_id": chosen.subject_id,
        "actor_kind": chosen.actor_kind,
        "actor_user_id": chosen.actor_user_id,
    }
    return AuditEvent.objects.for_org(org).filter(
        **{field: value for field, value in lookups.items() if value is not None}
    )
