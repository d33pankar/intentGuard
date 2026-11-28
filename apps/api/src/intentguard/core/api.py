"""System endpoints."""

from __future__ import annotations

from typing import Literal

from django.http import HttpRequest
from django.middleware.csrf import get_token
from django.views.decorators.csrf import ensure_csrf_cookie
from ninja import Router, Schema, Status
from ninja.decorators import decorate_view

from intentguard import __version__
from intentguard.core.envelope import Envelope, fail, ok
from intentguard.core.health import readiness

router = Router(tags=["system"])


class HealthOut(Schema):
    status: Literal["ok"]
    service: str
    version: str


class ReadyOut(Schema):
    ready: bool
    checks: dict[str, str]


class CsrfOut(Schema):
    csrf_token: str


@router.get(
    "/health",
    response=Envelope[HealthOut],
    auth=None,
    summary="Liveness",
    operation_id="system_health",
)
def health(request: HttpRequest) -> Envelope[HealthOut]:
    return ok(HealthOut(status="ok", service="intentguard-api", version=__version__))


@router.get(
    "/ready",
    response={200: Envelope[ReadyOut], 503: Envelope[None]},
    auth=None,
    summary="Readiness",
    operation_id="system_ready",
)
def ready(request: HttpRequest) -> Status[Envelope[ReadyOut] | Envelope[None]]:
    is_ready, checks = readiness()
    if not is_ready:
        detail = ", ".join(f"{k}={v}" for k, v in checks.items())
        return Status(503, fail("not_ready", "Service not ready", detail=detail))
    return Status(200, ok(ReadyOut(ready=True, checks=checks)))


@router.get(
    "/csrf",
    response=Envelope[CsrfOut],
    auth=None,
    summary="CSRF token",
    operation_id="system_csrf",
    description=(
        "Sets the CSRF cookie and returns the token. Browser clients call this once "
        "before their first mutating request."
    ),
)
@decorate_view(ensure_csrf_cookie)
def csrf(request: HttpRequest) -> Envelope[CsrfOut]:
    return ok(CsrfOut(csrf_token=get_token(request)))
