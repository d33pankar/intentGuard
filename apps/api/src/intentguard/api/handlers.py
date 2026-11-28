"""Map every exception to the response envelope. Nothing leaks internals."""

from __future__ import annotations

import traceback

import structlog
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from ninja import NinjaAPI
from ninja.errors import AuthenticationError, HttpError, Throttled, ValidationError

from intentguard.core.db import (
    database_error_fields,
    is_database_error,
    is_nul_refusal,
    row_security_refusal,
)
from intentguard.core.envelope import FieldErrorOut, fail
from intentguard.core.errors import DomainError
from intentguard.core.request_logging import logged_path

log = structlog.get_logger(__name__)


def log_unhandled(request: HttpRequest, exc: Exception) -> None:
    """Log an error no handler expected, with the path (and the bound request id).

    The path is shown as the request log lines show it, a secret path parameter by its
    name (`logged_path`). A database error's message repeats the values that failed:
    Postgres' DETAIL line quotes the conflicting phone or email. It is logged as what
    the database said about the error, and its frames without the message. Anything
    else keeps its whole traceback, the main debugging aid; the response never
    carries it.
    """
    path = logged_path(request)
    table = row_security_refusal(exc)
    if table is not None:
        # A row-security policy refused a write (ADR-0039): only a bug writes outside the
        # scope it runs in. Named for what it is, with the table, which is all Postgres's
        # message holds; a missing privilege, 42501 too, stays an `unhandled_api_error`.
        log.error(
            "tenancy_refused",
            path=path,
            table=table,
            stack="".join(traceback.format_tb(exc.__traceback__)),
        )
    elif is_database_error(exc):
        log.error(
            "unhandled_api_error",
            path=path,
            **database_error_fields(exc),
            stack="".join(traceback.format_tb(exc.__traceback__)),
        )
    else:
        log.exception("unhandled_api_error", path=path)


def register_exception_handlers(api: NinjaAPI) -> None:
    @api.exception_handler(DomainError)
    def on_domain_error(request: HttpRequest, exc: DomainError) -> HttpResponse:
        fields = [FieldErrorOut(field=f.field, message=f.message) for f in exc.fields]
        body = fail(exc.code, exc.title, exc.detail, fields, instance=exc.instance)
        return api.create_response(request, body.model_dump(), status=exc.status)

    @api.exception_handler(ValidationError)
    def on_validation_error(request: HttpRequest, exc: ValidationError) -> HttpResponse:
        fields = [
            FieldErrorOut(
                field=".".join(str(p) for p in e.get("loc", [])),
                message=str(e.get("msg", "")),
            )
            for e in exc.errors
        ]
        body = fail("validation_error", "Validation failed", None, fields)
        return api.create_response(request, body.model_dump(), status=422)

    @api.exception_handler(AuthenticationError)
    def on_auth_error(request: HttpRequest, exc: AuthenticationError) -> HttpResponse:
        body = fail("unauthorized", "Authentication required")
        return api.create_response(request, body.model_dump(), status=401)

    @api.exception_handler(PermissionDenied)
    def on_permission_denied(request: HttpRequest, exc: PermissionDenied) -> HttpResponse:
        body = fail("forbidden", "Forbidden")
        return api.create_response(request, body.model_dump(), status=403)

    @api.exception_handler(Http404)
    def on_404(request: HttpRequest, exc: Http404) -> HttpResponse:
        body = fail("not_found", "Not found")
        return api.create_response(request, body.model_dump(), status=404)

    @api.exception_handler(Throttled)
    def on_throttled(request: HttpRequest, exc: Throttled) -> HttpResponse:
        # Ninja's operation adds Retry-After to this response (core/throttling.py).
        body = fail("rate_limited", "Too many requests")
        return api.create_response(request, body.model_dump(), status=429)

    @api.exception_handler(HttpError)
    def on_http_error(request: HttpRequest, exc: HttpError) -> HttpResponse:
        body = fail("http_error", str(exc.message))
        return api.create_response(request, body.model_dump(), status=exc.status_code)

    @api.exception_handler(Exception)
    def on_unhandled(request: HttpRequest, exc: Exception) -> HttpResponse:
        if is_nul_refusal(exc):
            # The backstop for input no schema checked: the transaction rolled back.
            log.info("nul_refused", path=logged_path(request))
            body = fail("invalid_input", "Invalid input", "The request contains a NUL character")
            return api.create_response(request, body.model_dump(), status=422)
        log_unhandled(request, exc)
        body = fail("internal_error", "Internal server error")
        return api.create_response(request, body.model_dump(), status=500)
