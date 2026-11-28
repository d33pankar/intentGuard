"""Echo the request id bound by django-structlog as an `X-Request-Id` header."""

from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest, HttpResponse

from intentguard.core.envelope import current_request_id


class RequestIdHeaderMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        request_id = current_request_id()
        if request_id:
            response["X-Request-Id"] = request_id
        return response
