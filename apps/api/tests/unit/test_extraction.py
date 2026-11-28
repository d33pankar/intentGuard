from datetime import date

from hypothesis import given
from hypothesis import strategies as st

from intentguard.domain.extraction import (
    FIELDS,
    extract_fields,
    missing_fields,
    parse_date,
    strip_leading_header,
)

PRODUCTS = [("product_a", "Product A"), ("product_b", "Product B")]

HEADER_TX = """Product ID: product_b
Product Name: Product B
Date of Call: 2026-10-17
Customer Name: Aarav Sharma
Customer Phone: +91 98765 43210
Customer Email: aarav@example.com
Customer Address: 12 MG Road, Patna
---
Yes, I'm interested! Please sign me up today."""


def test_header_block_fully_extracted() -> None:
    s = extract_fields(HEADER_TX, PRODUCTS)
    assert missing_fields(s) == []
    assert s["product_id"].value == "product_b"
    assert s["date_of_call"].value == "2026-10-17"
    assert s["customer_phone"].value == "+91 98765 43210"


def test_header_dates_are_normalized_to_iso() -> None:
    s = extract_fields("Date of Call: 17-10-2026\nAgent: hi", PRODUCTS)
    assert s["date_of_call"].value == "2026-10-17"
    s = extract_fields("Date of Call: someday\nAgent: hi", PRODUCTS)
    assert s["date_of_call"].value == "someday" and s["date_of_call"].found


def test_bare_transcript_reports_all_missing() -> None:
    s = extract_fields("Yes, this sounds good, tell me more.", PRODUCTS)
    assert set(missing_fields(s)) == set(FIELDS)


def test_date_not_mistaken_for_phone() -> None:
    s = extract_fields("We spoke on 2026-10-17. Yes I'm interested.", PRODUCTS)
    assert s["date_of_call"].value == "2026-10-17"
    assert "customer_phone" in missing_fields(s)


def test_inline_cues_found() -> None:
    text = (
        "Hello, my name is Diya Patel. Reach me at 98111 22233 or "
        "diya.p@mail.com regarding your credit card. I live at 44 Park "
        "Street, Kolkata. I spoke to you on 15/10/2026. I am interested!"
    )
    s = extract_fields(text, PRODUCTS)
    assert s["customer_name"].value == "Diya Patel"
    assert s["customer_email"].value == "diya.p@mail.com"
    assert s["customer_phone"].found is True
    assert s["customer_address"].value == "44 Park Street, Kolkata"
    assert s["date_of_call"].value == "2026-10-15"


def test_name_triggers_are_case_insensitive_but_names_capitalized() -> None:
    assert extract_fields("My name is Riya Sen.")["customer_name"].value == "Riya Sen"
    assert extract_fields("I'm Arjun, calling back.")["customer_name"].value == "Arjun"
    assert extract_fields("my name is riya")["customer_name"].found is False


def test_product_matched_by_code_word_and_name_substring() -> None:
    s = extract_fields("we discussed product_b yesterday, the Product B plan", PRODUCTS)
    assert s["product_id"].value == "product_b" and s["product_name"].value == "Product B"
    s = extract_fields("about product_bx", PRODUCTS)
    assert s["product_id"].found is False


def test_strip_leading_header_keeps_body_only() -> None:
    body = strip_leading_header(HEADER_TX)
    assert body.strip() == "Yes, I'm interested! Please sign me up today."
    assert "Product ID" not in body


def test_strip_leading_header_never_eats_conversation() -> None:
    text = "Agent: hello!\nCaller: Date: tomorrow works for me."
    assert strip_leading_header(text) == text
    assert strip_leading_header("Just a plain transcript.") == "Just a plain transcript."


def test_strip_keeps_short_label_dialogue_lines() -> None:
    text = "Name: Riya here, thanks for calling.\nContact: me tomorrow after 5pm."
    assert strip_leading_header(text) == text


def test_strip_removes_short_aliases_with_unmistakable_values() -> None:
    text = "Date: 17-10-2026\nPhone: +91 98765 43210\nEmail: a@b.co\nAgent: hi\nCustomer: yes"
    assert strip_leading_header(text) == "Agent: hi\nCustomer: yes"


def test_parse_date_formats() -> None:
    assert parse_date("2026-10-17") == date(2026, 10, 17)
    assert parse_date("17/10/2026") == date(2026, 10, 17)
    assert parse_date("17 October 2026") == date(2026, 10, 17)
    assert parse_date("Oct 17, 2026") == date(2026, 10, 17)
    assert parse_date("10/17/2026") is None  # month-first is not accepted
    assert parse_date("31 Feb 2026") is None


@given(st.text(max_size=300))
def test_extraction_never_raises(raw: str) -> None:
    status = extract_fields(raw, PRODUCTS)
    assert set(status) == set(FIELDS)
    strip_leading_header(raw)
