import pytest

from intentguard.domain.auth import (
    KEY_ALLOWED_PERMISSIONS,
    ROLE_PERMISSIONS,
    Permission,
    Role,
    can,
    key_can,
)


def test_owner_has_every_permission() -> None:
    assert ROLE_PERMISSIONS[Role.OWNER] == frozenset(Permission)


@pytest.mark.parametrize(
    ("role", "permission", "expected"),
    [
        ("admin", Permission.MEMBERS_MANAGE, True),
        ("analyst", Permission.MEMBERS_MANAGE, False),
        ("analyst", Permission.COMMUNICATIONS_INGEST, True),
        ("reviewer", Permission.REVIEWS_DECIDE, True),
        ("reviewer", Permission.COMMUNICATIONS_INGEST, False),
        ("researcher", Permission.RESEARCH_MANAGE, True),
        ("nobody", Permission.ORG_VIEW, False),
        ("admin", Permission.CUSTOMERS_MERGE, True),
        ("reviewer", Permission.CUSTOMERS_MERGE, False),
        ("analyst", Permission.CUSTOMERS_MERGE, False),
        ("analyst", Permission.DATA_EXPORT, True),
        ("admin", Permission.DATA_EXPORT, True),
        ("reviewer", Permission.DATA_EXPORT, False),
        ("researcher", Permission.DATA_EXPORT, False),
    ],
)
def test_role_matrix(role: str, permission: Permission, expected: bool) -> None:
    assert can(role, permission) is expected


def test_no_api_key_merges_customers() -> None:
    assert Permission.CUSTOMERS_MERGE not in KEY_ALLOWED_PERMISSIONS
    assert not key_can([Permission.CUSTOMERS_MERGE.value], Permission.CUSTOMERS_MERGE)


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("owner", True),
        ("admin", True),
        ("analyst", False),
        ("reviewer", False),
        ("researcher", False),
    ],
)
def test_only_owners_and_admins_view_the_audit_log(role: str, expected: bool) -> None:
    assert can(role, Permission.AUDIT_VIEW) is expected


def test_no_api_key_views_the_audit_log() -> None:
    """Not a key scope: a key that lists it is still refused."""
    assert Permission.AUDIT_VIEW not in KEY_ALLOWED_PERMISSIONS
    assert not key_can([Permission.AUDIT_VIEW.value], Permission.AUDIT_VIEW)


def test_an_api_key_exports_only_by_explicit_scope() -> None:
    """`data.export` is a scope a key may hold (ADR-0023), never one it has by default."""
    assert Permission.DATA_EXPORT in KEY_ALLOWED_PERMISSIONS
    assert key_can([Permission.DATA_EXPORT.value], Permission.DATA_EXPORT)
    assert not key_can([], Permission.DATA_EXPORT)
    assert not key_can([Permission.COMMUNICATIONS_INGEST.value], Permission.DATA_EXPORT)


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("owner", True),
        ("admin", True),
        ("analyst", False),
        ("reviewer", True),
        ("researcher", True),
    ],
)
def test_who_annotates(role: str, expected: bool) -> None:
    """Annotators label; only `research.manage` holders create tasks, adjudicate and cut
    versions (ADR-0029)."""
    assert can(role, Permission.DATASETS_ANNOTATE) is expected


def test_no_api_key_annotates_or_researches() -> None:
    for permission in (Permission.DATASETS_ANNOTATE, Permission.RESEARCH_MANAGE):
        assert permission not in KEY_ALLOWED_PERMISSIONS
        assert not key_can([permission.value], permission)


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("owner", True),
        ("admin", True),
        ("analyst", False),
        ("reviewer", False),
        ("researcher", False),
    ],
)
def test_only_owners_and_admins_promote_models(role: str, expected: bool) -> None:
    """Researchers register, evaluate and shadow; owners and admins decide what decides
    (question 6, ADR-0030)."""
    assert can(role, Permission.MODELS_PROMOTE) is expected


def test_no_api_key_promotes_a_model() -> None:
    assert Permission.MODELS_PROMOTE not in KEY_ALLOWED_PERMISSIONS
    assert not key_can([Permission.MODELS_PROMOTE.value], Permission.MODELS_PROMOTE)
