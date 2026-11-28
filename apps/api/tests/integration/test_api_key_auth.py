from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.test import RequestFactory

from intentguard.accounts.models import User
from intentguard.core import tenancy
from intentguard.orgs.auth import ApiKeyAuth
from intentguard.orgs.models import ApiKey, Organization
from intentguard.orgs.services import issue_api_key
from support import tenancy as scopes

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

MISSING = "tenancy_request_boundary_missing"


def test_bearer_api_key_authenticates_and_binds_the_org(org: Organization, user: User) -> None:
    issued = issue_api_key(org=org, name="sdk", scopes=[], created_by=user)
    request = RequestFactory().get("/api/v1/health")
    key = ApiKeyAuth().authenticate(request, f"Bearer {issued.secret}")
    assert key is not None
    assert key.pk == issued.api_key.pk
    assert request.org == org  # type: ignore[attr-defined]


@pytest.mark.parametrize("header", [None, "", "Basic abc", "Bearer ig_bad_key"])
def test_other_headers_are_rejected(header: str | None) -> None:
    request = RequestFactory().get("/api/v1/health")
    assert ApiKeyAuth().authenticate(request, header) is None


def test_inside_a_requests_boundary_the_key_enters_its_organizations_scope(
    org: Organization, user: User, rendered_logs: RenderedLogs
) -> None:
    """The scope is the request's from the key on, and the boundary leaves it (ADR-0039)."""
    issued = issue_api_key(org=org, name="sdk", scopes=[], created_by=user)
    request = RequestFactory().get("/api/v1/products")
    with tenancy.no_scope():
        with tenancy.request_boundary():
            assert ApiKeyAuth().authenticate(request, f"Bearer {issued.secret}") is not None
            assert scopes.in_org(tenancy.current_scope(), org.pk)
        assert tenancy.current_scope() == tenancy.NO_SCOPE
    assert rendered_logs.named(MISSING) == []


def test_outside_a_boundary_the_key_leaves_no_scope_behind(
    org: Organization, user: User, rendered_logs: RenderedLogs
) -> None:
    """Nothing would leave a scope entered here, so none is: the key's use is recorded in
    its organization's scope, the caller stays in the scope it was in (none: it sees no
    tenant row), and the gap is logged with the path alone."""
    issued = issue_api_key(org=org, name="sdk", scopes=[], created_by=user)
    assert issued.api_key.last_used_at is None
    request = RequestFactory().get("/api/v1/products?search=a-customers-name")
    with tenancy.no_scope():
        key = ApiKeyAuth().authenticate(request, f"Bearer {issued.secret}")
        assert tenancy.current_scope() == tenancy.NO_SCOPE
        assert scopes.session_scope() == ("", "")
    assert key is not None and request.org == org  # type: ignore[attr-defined]
    assert ApiKey.objects.get(pk=issued.api_key.pk).last_used_at is not None
    [gap] = rendered_logs.named(MISSING)
    assert gap["path"] == "/api/v1/products"
    assert "a-customers-name" not in rendered_logs.text and issued.secret not in rendered_logs.text
