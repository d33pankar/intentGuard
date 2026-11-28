"""Keyset pagination on a timestamp column and the id, for every list endpoint.

The default page order is `created_at` descending; a list may key on another
timestamp column, or walk ascending (the review queue reads oldest first). The
cursor records its key and direction, so a cursor handed to a list with another
ordering is refused instead of skipping or repeating rows; cursors from before the
key existed decode as `created_at` descending.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from dataclasses import dataclass
from datetime import datetime

from django.db.models import Model, Q, QuerySet

from intentguard.core.errors import InvalidInputError

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
DEFAULT_KEY = "created_at"


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class Cursor:
    """Where a page ended: the key column's value and the id of its last row, and the
    ordering the page was read in."""

    value: datetime
    pk: uuid.UUID
    key: str = DEFAULT_KEY
    descending: bool = True


def encode_cursor(
    value: datetime, pk: uuid.UUID, *, key: str = DEFAULT_KEY, descending: bool = True
) -> str:
    raw = json.dumps(
        {"t": value.isoformat(), "id": str(pk), "k": key, "d": "desc" if descending else "asc"}
    ).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> Cursor:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded))
        direction = data.get("d", "desc")
        if direction not in ("asc", "desc"):
            raise ValueError(direction)
        return Cursor(
            value=datetime.fromisoformat(data["t"]),
            pk=uuid.UUID(data["id"]),
            key=str(data.get("k", DEFAULT_KEY)),
            descending=direction == "desc",
        )
    except (ValueError, KeyError, TypeError, AttributeError, binascii.Error) as exc:
        raise InvalidInputError("Invalid cursor") from exc


def clamp_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    if limit < 1:
        raise InvalidInputError("limit must be at least 1")
    return min(limit, MAX_LIMIT)


def paginate[M: Model](
    queryset: QuerySet[M],
    *,
    cursor: str | None,
    limit: int | None,
    key: str = DEFAULT_KEY,
    descending: bool = True,
) -> Page[M]:
    """One page of `queryset` ordered by `key` and the id, after `cursor` if given."""
    size = clamp_limit(limit)
    qs = queryset.order_by(f"-{key}", "-id") if descending else queryset.order_by(key, "id")
    if cursor:
        position = decode_cursor(cursor)
        if (position.key, position.descending) != (key, descending):
            raise InvalidInputError("Invalid cursor: it belongs to another ordering")
        side = "lt" if descending else "gt"
        qs = qs.filter(
            Q(**{f"{key}__{side}": position.value})
            | Q(**{key: position.value, f"id__{side}": position.pk})
        )
    rows = list(qs[: size + 1])
    has_more = len(rows) > size
    items = rows[:size]
    next_cursor = None
    if has_more and items:
        last = items[-1]
        next_cursor = encode_cursor(getattr(last, key), last.pk, key=key, descending=descending)
    return Page(items=items, next_cursor=next_cursor)
