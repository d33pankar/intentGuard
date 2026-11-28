"""Roles and permissions per organization. Pure data; checked by services."""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum


class Role(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    RESEARCHER = "researcher"


class Permission(StrEnum):
    ORG_VIEW = "org.view"
    ORG_UPDATE = "org.update"
    MEMBERS_MANAGE = "members.manage"
    API_KEYS_MANAGE = "api_keys.manage"
    COMMUNICATIONS_INGEST = "communications.ingest"
    REVIEWS_DECIDE = "reviews.decide"
    RESEARCH_MANAGE = "research.manage"
    CATALOG_MANAGE = "catalog.manage"
    AUDIT_VIEW = "audit.view"
    CUSTOMERS_MERGE = "customers.merge"  # merge two customers after a resolved conflict
    DATA_EXPORT = "data.export"  # download decisions, status and attempts as files
    DATASETS_ANNOTATE = "datasets.annotate"  # label communications in annotation tasks
    MODELS_PROMOTE = "models.promote"  # promote a candidate model version, or demote one
    CREDENTIALS_MANAGE = "credentials.manage"  # LLM provider credentials (ADR-0036)
    EGRESS_CONSENT = "egress.consent"  # consent to send text to a host: owners only


_EVERYONE = frozenset({Permission.ORG_VIEW})
ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.OWNER: frozenset(Permission),
    Role.ADMIN: frozenset(
        {
            Permission.ORG_VIEW,
            Permission.ORG_UPDATE,
            Permission.MEMBERS_MANAGE,
            Permission.API_KEYS_MANAGE,
            Permission.COMMUNICATIONS_INGEST,
            Permission.REVIEWS_DECIDE,
            Permission.RESEARCH_MANAGE,
            Permission.CATALOG_MANAGE,
            Permission.AUDIT_VIEW,
            Permission.CUSTOMERS_MERGE,
            Permission.DATA_EXPORT,
            Permission.DATASETS_ANNOTATE,
            Permission.MODELS_PROMOTE,
            Permission.CREDENTIALS_MANAGE,
        }
    ),
    Role.ANALYST: _EVERYONE | {Permission.COMMUNICATIONS_INGEST, Permission.DATA_EXPORT},
    Role.REVIEWER: _EVERYONE | {Permission.REVIEWS_DECIDE, Permission.DATASETS_ANNOTATE},
    Role.RESEARCHER: _EVERYONE | {Permission.RESEARCH_MANAGE, Permission.DATASETS_ANNOTATE},
}


# Integrations hold a subset of the permissions; a key with no scopes is an ingest key.
KEY_ALLOWED_PERMISSIONS: frozenset[Permission] = frozenset(
    {
        Permission.ORG_VIEW,
        Permission.COMMUNICATIONS_INGEST,
        Permission.CATALOG_MANAGE,
        Permission.DATA_EXPORT,  # by explicit scope only: not a default
    }
)
KEY_DEFAULT_PERMISSIONS: frozenset[Permission] = frozenset(
    {Permission.ORG_VIEW, Permission.COMMUNICATIONS_INGEST}
)


def key_can(scopes: Sequence[str], permission: Permission) -> bool:
    granted = set(scopes) if scopes else {p.value for p in KEY_DEFAULT_PERMISSIONS}
    return permission in KEY_ALLOWED_PERMISSIONS and permission.value in granted


def can(role: str, permission: Permission) -> bool:
    try:
        return permission in ROLE_PERMISSIONS[Role(role)]
    except ValueError:
        return False
