"""Who the communications slice's own work acts as when no member or key stands behind
it: inbox discovery and its batches' jobs (ADR-0027)."""

from __future__ import annotations

from intentguard.domain.auth import Permission
from intentguard.orgs.context import SystemActor
from intentguard.orgs.models import Organization

DISCOVERY_ACTOR = "discovery"
DISCOVERY_PERMISSIONS = frozenset({Permission.ORG_VIEW, Permission.COMMUNICATIONS_INGEST})


def discovery_actor(org: Organization) -> SystemActor:
    """Inbox discovery, which may submit communications for the organization and do
    nothing else; the audit trail names it `discovery`."""
    return SystemActor(org=org, name=DISCOVERY_ACTOR, permissions=DISCOVERY_PERMISSIONS)
