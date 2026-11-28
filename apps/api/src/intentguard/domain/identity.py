"""Deterministic identity rules (spec section 7.0). Pure functions, no I/O.

- Phones are compared in E.164 (`+919876543210`); a number written without a
  country code is read against the organization's default region. "Possible"
  numbers (right length for the region) are accepted rather than only "valid"
  ones, so numbering-plan changes never reject a real customer.
- Emails are compared lowercased with a basic shape check.
- Exact matches only: a phone hit or an email hit selects a customer; both
  pointing at different customers is a conflict for a human, never a guess.
- A customer keeps at most five identifiers per kind, in first-seen order.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

import phonenumbers

MAX_IDENTIFIERS_PER_KIND = 5
MIN_PHONE_DIGITS = 7
MAX_EMAIL_CHARS = 320  # the width of the identifier columns
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class IdentifierKind(StrEnum):
    PHONE = "phone"
    EMAIL = "email"


def phone_digits(raw: str) -> str:
    """The digits of a phone-like string; the shape phones are stored and searched in."""
    return re.sub(r"\D", "", raw)


def is_supported_region(code: str) -> bool:
    """ISO 3166-1 alpha-2 code with a numbering plan in libphonenumber."""
    return code in phonenumbers.SUPPORTED_REGIONS


def normalize_phone(raw: str | None, *, region: str) -> str | None:
    """E.164 form of a phone number, or None when it is not a possible number.

    `region` resolves numbers written without a country code; a number that
    starts with `+` carries its own and the region is ignored.
    """
    if not raw or len(phone_digits(raw)) < MIN_PHONE_DIGITS:
        return None
    try:
        parsed = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_possible_number(parsed):
        return None
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def normalize_email(raw: str | None) -> str | None:
    if not raw:
        return None
    email = raw.strip().lower()
    if len(email) > MAX_EMAIL_CHARS or not _EMAIL_RE.match(email):
        return None
    return email


class MatchOutcome(StrEnum):
    MATCHED = "matched"
    NEW = "new"
    CONFLICT = "conflict"
    NO_IDENTIFIER = "no_identifier"


@dataclass(frozen=True, slots=True)
class MatchDecision:
    outcome: MatchOutcome
    customer_key: object | None = None
    conflicting_keys: tuple[object, ...] = ()


def decide_match(
    *, phone: str | None, email: str | None, phone_owner: object | None, email_owner: object | None
) -> MatchDecision:
    """Combine the lookups for a normalized phone and email into one decision."""
    if phone is None and email is None:
        return MatchDecision(MatchOutcome.NO_IDENTIFIER)
    if phone_owner is not None and email_owner is not None and phone_owner != email_owner:
        return MatchDecision(MatchOutcome.CONFLICT, conflicting_keys=(phone_owner, email_owner))
    owner = phone_owner if phone_owner is not None else email_owner
    if owner is not None:
        return MatchDecision(MatchOutcome.MATCHED, customer_key=owner)
    return MatchDecision(MatchOutcome.NEW)


def format_mid(sequence: int) -> str:
    return f"MID-{sequence:06d}"


class ConflictSource(StrEnum):
    """Where a conflicting submission first came from (ADR-0020)."""

    COMMUNICATION = "communication"
    CONTACT_ATTEMPT = "contact_attempt"
    CUSTOMER_FORM = "customer_form"


def conflict_fingerprint(
    org_id: uuid.UUID, phone: str | None, email: str | None, candidate_ids: Iterable[uuid.UUID]
) -> str:
    """One value per disagreement: the organization, the normalized phone and email,
    and the effective customers they name, sorted. The same disagreement submitted
    again (a replayed import, a retried form) reuses the open conflict it names."""
    candidates = ",".join(sorted(str(candidate) for candidate in candidate_ids))
    raw = f"{org_id}|{phone or ''}|{email or ''}|{candidates}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
