import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from intentguard.domain.identity import (
    MatchOutcome,
    decide_match,
    format_mid,
    is_supported_region,
    normalize_email,
    normalize_phone,
    phone_digits,
)

E164 = re.compile(r"^\+[1-9]\d{1,14}$")


@pytest.mark.parametrize(
    ("raw", "region", "expected"),
    [
        ("+91 98765 43210", "IN", "+919876543210"),
        ("98765-43210", "IN", "+919876543210"),
        ("09876543210", "IN", "+919876543210"),
        ("+91 98765 43210", "US", "+919876543210"),  # an explicit country code wins
        ("0044 20 7946 0958", "IN", "+442079460958"),  # international prefix understood
        ("(555) 010-9999", "US", "+15550109999"),
        ("(555) 010-9999", "IN", "+915550109999"),  # possible length, so accepted
        ("12345", "IN", None),
        ("", "IN", None),
        (None, "IN", None),
        ("abc", "IN", None),
    ],
)
def test_normalize_phone(raw: str | None, region: str, expected: str | None) -> None:
    assert normalize_phone(raw, region=region) == expected


def test_phone_digits_and_regions() -> None:
    assert phone_digits("+91 (98765) 43-210") == "919876543210"
    assert is_supported_region("IN") and is_supported_region("US")
    assert not is_supported_region("XX") and not is_supported_region("in")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Someone@Example.COM ", "someone@example.com"),
        ("not-an-email", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_email(raw: str | None, expected: str | None) -> None:
    assert normalize_email(raw) == expected


@given(st.text(max_size=40))
def test_normalize_phone_is_e164_or_none_and_idempotent(raw: str) -> None:
    out = normalize_phone(raw, region="IN")
    if out is not None:
        assert E164.match(out)
        # E.164 carries its country code, so any region reads it back unchanged.
        assert normalize_phone(out, region="US") == out


@given(st.emails())
def test_normalize_email_is_idempotent_and_lowercase(email: str) -> None:
    once = normalize_email(email)
    assert once is not None
    assert once == once.lower()
    assert normalize_email(once) == once


def test_match_decisions() -> None:
    assert (
        decide_match(phone=None, email=None, phone_owner=None, email_owner=None).outcome
        == MatchOutcome.NO_IDENTIFIER
    )
    assert (
        decide_match(phone="+911234567", email=None, phone_owner=None, email_owner=None).outcome
        == MatchOutcome.NEW
    )
    matched = decide_match(phone="+911234567", email="a@b.co", phone_owner="A", email_owner=None)
    assert matched.outcome == MatchOutcome.MATCHED and matched.customer_key == "A"
    same = decide_match(phone="+911234567", email="a@b.co", phone_owner="A", email_owner="A")
    assert same.outcome == MatchOutcome.MATCHED
    conflict = decide_match(phone="+911234567", email="a@b.co", phone_owner="A", email_owner="B")
    assert conflict.outcome == MatchOutcome.CONFLICT and conflict.conflicting_keys == ("A", "B")


def test_format_mid() -> None:
    assert format_mid(1) == "MID-000001"
    assert format_mid(1234567) == "MID-1234567"


def test_an_email_longer_than_the_column_is_not_an_email() -> None:
    from intentguard.domain.identity import MAX_EMAIL_CHARS, normalize_email

    local = "a" * (MAX_EMAIL_CHARS - len("@example.com"))
    assert normalize_email(f"{local}@example.com") is not None
    assert normalize_email(f"{local}x@example.com") is None
