"""Best-effort field extraction from free-form transcripts (prototype rules kept).

A transcript may start with a `Key: value` header block; fields may also be
mentioned in the dialogue ("my name is …", "+91 …", "17-10-2026"). Every
field comes back found-with-value or missing so the UI can highlight what to
complete. Extraction is a convenience: the service re-validates everything.

Header stripping is destructive, so it is conservative: full-phrase keys
("Customer Name:") always count as header lines, short aliases ("Date:",
"Phone:", "Email:") only when the value is unmistakably that field. Dialogue
lines such as "Name: Riya here, thanks for calling." are never eaten.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from intentguard.domain.identity import MIN_PHONE_DIGITS, phone_digits

# Canonical field -> accepted `Key:` spellings (compared case-insensitively).
KEY_ALIASES: Mapping[str, tuple[str, ...]] = {
    "product_id": ("product id", "product_id", "productid", "product code", "product_code"),
    "product_name": ("product name", "product_name", "productname"),
    "date_of_call": ("date of call", "date_of_call", "call date", "calldate", "date"),
    "customer_name": ("customer name", "customer_name", "name"),
    "customer_phone": ("customer phone", "customer_phone", "phone", "mobile", "contact"),
    "customer_email": ("customer email", "customer_email", "email", "e-mail"),
    "customer_address": ("customer address", "customer_address", "address"),
}
FIELDS: tuple[str, ...] = tuple(KEY_ALIASES)

DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH_RE = "|".join(_MONTHS)

# Bounded as `masking._EMAIL` is: an unbounded local part backtracks quadratically on a
# long run of its characters, and an email's text reaches this from outside (ADR-0034).
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}")
PHONE_RE = re.compile(r"\+?\d[\d\s\-()]{5,17}\d")
NUMERIC_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{2}[-/]\d{2}[-/]\d{4})\b")
TEXT_DATE_RE = re.compile(
    rf"\b(\d{{1,2}}\s+(?:{_MONTH_RE})[a-z]*\s+\d{{4}}"
    rf"|(?:{_MONTH_RE})[a-z]*\s+\d{{1,2}},?\s+\d{{4}})",
    re.IGNORECASE,
)
# The trigger phrase is case-insensitive; the name itself must be capitalized.
_NAME = r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})"
NAME_RES = (
    re.compile(rf"\b(?i:my name is)\s+{_NAME}"),
    re.compile(rf"\b(?i:this is)\s+{_NAME}\s+(?i:speaking)\b"),
    re.compile(rf"\b(?i:i am)\s+{_NAME}"),
    re.compile(rf"\b(?i:i'm)\s+{_NAME}"),
)
ADDRESS_RES = (
    re.compile(r"\bmy address is\s+(.+?)(?:\.|$)", re.IGNORECASE),
    re.compile(r"\bi live at\s+(.+?)(?:\.|$)", re.IGNORECASE),
    re.compile(r"\bi reside at\s+(.+?)(?:\.|$)", re.IGNORECASE),
)
# Full-phrase spellings: always header lines when they open the transcript.
_FULL_HEADER_KEYS = frozenset(
    {
        "product id",
        "product_id",
        "product code",
        "product_code",
        "product name",
        "product_name",
        "date of call",
        "date_of_call",
        "call date",
        "customer name",
        "customer_name",
        "customer phone",
        "customer_phone",
        "customer email",
        "customer_email",
        "customer address",
        "customer_address",
    }
)
_MIN_ADDRESS_CHARS = 4


@dataclass(frozen=True, slots=True)
class FieldStatus:
    value: str | None
    found: bool


def parse_date(raw: str) -> date | None:
    """Day-first numeric formats, ISO, and `17 Oct 2026` / `Oct 17, 2026`."""
    raw = raw.strip().rstrip(",")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    m = re.match(rf"(\d{{1,2}})\s+({_MONTH_RE})[a-z]*\s+(\d{{4}})$", raw, re.IGNORECASE)
    if m:
        day, mon, year = int(m.group(1)), m.group(2).lower(), int(m.group(3))
        return _safe_date(year, _MONTHS.index(mon[:3]) + 1, day)
    m = re.match(rf"({_MONTH_RE})[a-z]*\s+(\d{{1,2}}),?\s+(\d{{4}})$", raw, re.IGNORECASE)
    if m:
        mon, day, year = m.group(1).lower(), int(m.group(2)), int(m.group(3))
        return _safe_date(year, _MONTHS.index(mon[:3]) + 1, day)
    return None


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _normalize_key(key: str) -> str:
    return " ".join(key.strip().lower().split())


def _field_for_key(key: str) -> str | None:
    for field, spellings in KEY_ALIASES.items():
        if key in spellings:
            return field
    return None


def _value_fits(field: str, value: str) -> bool:
    """A short alias counts as a header line only when its value is clearly that field."""
    if field == "date_of_call":
        return parse_date(value) is not None
    if field == "customer_phone":
        return (
            PHONE_RE.fullmatch(value) is not None and len(phone_digits(value)) >= MIN_PHONE_DIGITS
        )
    if field == "customer_email":
        return EMAIL_RE.fullmatch(value) is not None
    return False


def _is_header_line(stripped: str) -> bool:
    if ":" not in stripped:
        return False
    key, _, value = stripped.partition(":")
    key = _normalize_key(key)
    if key in _FULL_HEADER_KEYS:
        return True
    field = _field_for_key(key)
    return field is not None and _value_fits(field, value.strip())


def strip_leading_header(text: str) -> str:
    """Drop the leading metadata block so models score conversation text only.

    Consumes lines from the top while they are blank, a `---` rule, or a header
    line; stops at the first conversation line. Body lines are never touched.
    """
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped or stripped == "---" or _is_header_line(stripped):
            i += 1
            continue
        break
    return "\n".join(lines[i:])


def _header_values(text: str) -> dict[str, str]:
    """Line-anchored `Key: value` pairs anywhere in the text; first occurrence wins."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or ":" not in stripped:
            continue
        key, _, val = stripped.partition(":")
        field = _field_for_key(_normalize_key(key))
        val = val.strip()
        if field is not None and val and field not in values:
            values[field] = val
    if "date_of_call" in values:
        parsed = parse_date(values["date_of_call"])
        if parsed is not None:
            values["date_of_call"] = parsed.isoformat()
    return values


def _find_product(text: str, products: Sequence[tuple[str, str]], found: dict[str, str]) -> None:
    lowered = text.lower()
    for code, name in products:
        if "product_id" not in found and re.search(rf"\b{re.escape(code.lower())}\b", lowered):
            found["product_id"] = code
        if "product_name" not in found and name and name.lower() in lowered:
            found["product_name"] = name


def _find_date(text: str, found: dict[str, str]) -> None:
    m = NUMERIC_DATE_RE.search(text) or TEXT_DATE_RE.search(text)
    if m:
        parsed = parse_date(m.group(1))
        if parsed:
            found["date_of_call"] = parsed.isoformat()


def _find_contact(text: str, found: dict[str, str]) -> None:
    if "customer_email" not in found:
        m = EMAIL_RE.search(text)
        if m:
            found["customer_email"] = m.group(0)
    if "customer_phone" not in found:
        # Dates hold eight digits: remove them before hunting for a phone number.
        de_dated = TEXT_DATE_RE.sub(" ", NUMERIC_DATE_RE.sub(" ", text))
        for m in PHONE_RE.finditer(de_dated):
            if len(phone_digits(m.group(0))) >= MIN_PHONE_DIGITS:
                found["customer_phone"] = m.group(0).strip()
                break


def _find_person(text: str, found: dict[str, str]) -> None:
    if "customer_name" not in found:
        for rx in NAME_RES:
            m = rx.search(text)
            if m:
                found["customer_name"] = m.group(1).strip()
                break
    if "customer_address" not in found:
        for rx in ADDRESS_RES:
            m = rx.search(text)
            if m and len(m.group(1).strip()) >= _MIN_ADDRESS_CHARS:
                found["customer_address"] = m.group(1).strip().rstrip(".")
                break


def extract_fields(text: str, products: Sequence[tuple[str, str]] = ()) -> dict[str, FieldStatus]:
    """The seven fields; `products` are `(code, name)` pairs for catalogue matching."""
    found: dict[str, str] = _header_values(text)
    _find_product(text, products, found)
    if "date_of_call" not in found:
        _find_date(text, found)
    _find_contact(text, found)
    _find_person(text, found)
    return {field: FieldStatus(value=found.get(field), found=field in found) for field in FIELDS}


def missing_fields(status: Mapping[str, FieldStatus]) -> list[str]:
    return [f for f, s in status.items() if not s.found or not (s.value or "").strip()]
