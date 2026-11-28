"""Typed errors raised by services and mapped to problem details by the API."""

from __future__ import annotations

from dataclasses import dataclass

# The path prefix a problem's `instance` is written under (`api/v1.py` mounts there).
API_ROOT = "/api/v1"


@dataclass(frozen=True, slots=True)
class FieldError:
    field: str
    message: str


class DomainError(Exception):
    """Base class. `code` is stable and documented; `status` is the HTTP mapping."""

    code = "domain_error"
    title = "Domain error"
    status = 400

    def __init__(
        self,
        detail: str | None = None,
        *,
        fields: list[FieldError] | None = None,
        instance: str | None = None,
    ):
        super().__init__(detail or self.title)
        self.detail = detail
        self.fields = fields or []
        # The RFC 9457 `instance`: the path of the record the problem is about, such as
        # the identity conflict a refused submission was recorded as.
        self.instance = instance


class NotFoundError(DomainError):
    code = "not_found"
    title = "Not found"
    status = 404


class ConflictError(DomainError):
    code = "conflict"
    title = "Conflict"
    status = 409


class ForbiddenError(DomainError):
    code = "forbidden"
    title = "Forbidden"
    status = 403


class InvalidInputError(DomainError):
    code = "invalid_input"
    title = "Invalid input"
    status = 422
