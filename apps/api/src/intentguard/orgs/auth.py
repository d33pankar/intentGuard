"""Ninja auth class for organization API keys (`Authorization: Bearer ig_...`)."""

from __future__ import annotations

import structlog
from django.http import HttpRequest
from ninja.security import APIKeyHeader

from intentguard.core.request_logging import logged_path
from intentguard.core.tenancy import enter_request_org, org_scope
from intentguard.orgs.models import ApiKey
from intentguard.orgs.services import find_api_key, record_api_key_use

log = structlog.get_logger(__name__)


class ApiKeyAuth(APIKeyHeader):
    """The key says whose request this is. It is looked up in `auth` scope; then the
    request runs in its organization's scope, the `last_used_at` update first (ADR-0039).
    The scope is entered here, not in a block around the view, so `OrgContextMiddleware`'s
    boundary leaves it when the request ends. Without that boundary nothing would leave it,
    so only the update runs in the organization's scope and the request goes on with none:
    it sees no tenant row, and the gap is logged."""

    param_name = "Authorization"

    def authenticate(self, request: HttpRequest, key: str | None) -> ApiKey | None:
        if not key or not key.startswith("Bearer "):
            return None
        api_key = find_api_key(key.removeprefix("Bearer ").strip())
        if api_key is None:
            return None
        if enter_request_org(api_key.org_id):
            record_api_key_use(api_key)
        else:
            log.warning("tenancy_request_boundary_missing", path=logged_path(request))
            with org_scope(api_key.org_id):
                record_api_key_use(api_key)
        request.org = api_key.org  # type: ignore[attr-defined]
        request.api_key = api_key  # type: ignore[attr-defined]
        return api_key


api_key_auth = ApiKeyAuth()
