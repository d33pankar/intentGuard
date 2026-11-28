"""The response envelope every endpoint returns: {success, data, error, meta}."""

from __future__ import annotations

import structlog
from pydantic import BaseModel, Field


class FieldErrorOut(BaseModel):
    field: str
    message: str


class ProblemOut(BaseModel):
    """RFC 9457 style error body carried inside the envelope."""

    code: str
    title: str
    detail: str | None = None
    fields: list[FieldErrorOut] = Field(default_factory=list)
    # The path of the record the problem is about (RFC 9457 `instance`), when one exists.
    instance: str | None = None


class MetaOut(BaseModel):
    request_id: str | None = None
    next_cursor: str | None = None


class Envelope[T](BaseModel):
    success: bool = True
    data: T | None = None
    error: ProblemOut | None = None
    meta: MetaOut = Field(default_factory=MetaOut)


def current_request_id() -> str | None:
    value = structlog.contextvars.get_contextvars().get("request_id")
    return str(value) if value is not None else None


def ok[T](data: T, *, next_cursor: str | None = None) -> Envelope[T]:
    return Envelope[T](
        success=True,
        data=data,
        meta=MetaOut(request_id=current_request_id(), next_cursor=next_cursor),
    )


def fail(
    code: str,
    title: str,
    detail: str | None = None,
    fields: list[FieldErrorOut] | None = None,
    *,
    instance: str | None = None,
) -> Envelope[None]:
    return Envelope[None](
        success=False,
        data=None,
        error=ProblemOut(
            code=code, title=title, detail=detail, fields=fields or [], instance=instance
        ),
        meta=MetaOut(request_id=current_request_id()),
    )
