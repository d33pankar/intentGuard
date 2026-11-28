import pytest

from intentguard.catalog.models import Product
from intentguard.core.errors import InvalidInputError
from intentguard.core.pagination import (
    Cursor,
    clamp_limit,
    decode_cursor,
    encode_cursor,
    paginate,
)
from intentguard.orgs.models import Organization

pytestmark = pytest.mark.django_db


def test_cursor_roundtrip(org: Organization) -> None:
    product = Product.objects.create(org=org, code="p", name="P")
    cursor = encode_cursor(product.created_at, product.pk)
    assert decode_cursor(cursor) == Cursor(product.created_at, product.pk)
    keyed = encode_cursor(product.updated_at, product.pk, key="updated_at", descending=False)
    assert decode_cursor(keyed) == Cursor(product.updated_at, product.pk, "updated_at", False)
    with pytest.raises(InvalidInputError):
        decode_cursor("garbage")


def test_cursors_from_before_the_key_existed_decode_as_created_at_descending(
    org: Organization,
) -> None:
    import base64
    import json

    product = Product.objects.create(org=org, code="p", name="P")
    legacy = json.dumps({"t": product.created_at.isoformat(), "id": str(product.pk)}).encode()
    cursor = base64.urlsafe_b64encode(legacy).decode().rstrip("=")

    assert decode_cursor(cursor) == Cursor(product.created_at, product.pk, "created_at", True)
    page = paginate(Product.objects.for_org(org), cursor=cursor, limit=3)
    assert page.items == []  # the only row is at the cursor, not after it


def test_limit_clamping() -> None:
    assert clamp_limit(None) == 50
    assert clamp_limit(1000) == 200
    with pytest.raises(InvalidInputError):
        clamp_limit(0)


def test_pages_walk_every_row_once_in_order(org: Organization) -> None:
    for i in range(7):
        Product.objects.create(org=org, code=f"p{i}", name=f"P{i}")
    seen: list[str] = []
    cursor: str | None = None
    while True:
        page = paginate(Product.objects.for_org(org), cursor=cursor, limit=3)
        seen.extend(p.code for p in page.items)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    assert seen == [f"p{i}" for i in range(6, -1, -1)]


def test_keyed_ascending_pages_walk_oldest_first(org: Organization) -> None:
    for i in range(7):
        Product.objects.create(org=org, code=f"p{i}", name=f"P{i}")
    seen: list[str] = []
    cursor: str | None = None
    while True:
        page = paginate(
            Product.objects.for_org(org), cursor=cursor, limit=3, key="created_at", descending=False
        )
        seen.extend(p.code for p in page.items)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    assert seen == [f"p{i}" for i in range(7)]


def test_a_cursor_from_another_ordering_is_refused(org: Organization) -> None:
    for i in range(3):
        Product.objects.create(org=org, code=f"p{i}", name=f"P{i}")
    oldest_first = paginate(
        Product.objects.for_org(org), cursor=None, limit=2, key="created_at", descending=False
    )
    assert oldest_first.next_cursor is not None

    with pytest.raises(InvalidInputError, match="another ordering"):
        paginate(Product.objects.for_org(org), cursor=oldest_first.next_cursor, limit=2)
    with pytest.raises(InvalidInputError, match="another ordering"):
        paginate(
            Product.objects.for_org(org),
            cursor=oldest_first.next_cursor,
            limit=2,
            key="updated_at",
            descending=False,
        )
