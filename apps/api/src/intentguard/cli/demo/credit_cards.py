"""The demo credit-card calls (`credit_cards.jsonl`) and the cards they are about.

Framework-free on purpose: `manage.py seed_demo` ingests these calls through
the services, and a unit test checks the file against the annotation contract
without a database. Every call and person is invented (README.md).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import phonenumbers

DATA_FILE = Path(__file__).with_name("credit_cards.jsonl")

# Product code -> name. Each becomes a product with its Default campaign.
PRODUCTS: Mapping[str, str] = {
    "hdfc-regalia-gold": "HDFC Bank Regalia Gold Credit Card",
    "hdfc-millennia": "HDFC Bank Millennia Credit Card",
    "axis-magnus": "Axis Bank Magnus Credit Card",
    "axis-ace": "Axis Bank ACE Credit Card",
    "icici-amazon-pay": "Amazon Pay ICICI Bank Credit Card",
    "sbi-simplyclick": "SBI Card SimplyCLICK",
}

# The benchmark's scenario vocabulary (datasets/README.md).
SCENARIOS = frozenset(
    {
        "clear_interest",
        "explicit_rejection",
        "polite_deflection",
        "not_now",
        "contradictory",
        "varied_style",
        "opt_out",
        "thin_reply",
    }
)

MAX_DAYS_AGO = 13  # two weeks of calls, today included
# +91 50 and eight digits derived from the customer key: a possible Indian number,
# which is all the identity rules ask for (`domain.identity.normalize_phone`), in
# a range India's numbering plan leaves unassigned, so it is nobody's real number.
PHONE_PREFIX = "+9150"
PHONE_SUFFIX_SPACE = 10**8


@dataclass(frozen=True, slots=True)
class DemoCall:
    id: str
    product_code: str
    scenario: str
    expected: str
    customer_key: str
    customer_name: str
    email: str | None
    days_ago: int
    text: str


@dataclass(frozen=True, slots=True)
class DemoCustomer:
    key: str
    name: str
    email: str | None
    phone: str


def load_calls(path: Path = DATA_FILE) -> tuple[DemoCall, ...]:
    """Every call, in file order."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return tuple(DemoCall(**json.loads(line)) for line in lines if line.strip())


def demo_phone(customer_key: str) -> str:
    """The customer's phone number, spaced in international format as people write it.

    Derived from the key alone, so adding or reordering calls never moves a
    customer to another number: reruns must keep matching the same customers.
    """
    digest = int(hashlib.sha256(customer_key.encode("utf-8")).hexdigest(), 16)
    number = phonenumbers.parse(f"{PHONE_PREFIX}{digest % PHONE_SUFFIX_SPACE:08d}")
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.INTERNATIONAL)


def customers_of(calls: Iterable[DemoCall]) -> tuple[DemoCustomer, ...]:
    """One customer per key, in order of first appearance."""
    first_calls: dict[str, DemoCall] = {}
    for call in calls:
        first_calls.setdefault(call.customer_key, call)
    return tuple(
        DemoCustomer(key=key, name=call.customer_name, email=call.email, phone=demo_phone(key))
        for key, call in first_calls.items()
    )


def oldest_first(calls: Iterable[DemoCall]) -> tuple[DemoCall, ...]:
    """The order to ingest in. Decision versions follow scoring order, and the
    worker takes jobs first in, first out, so a follow-up call must be queued
    after the call it follows up. Calls on the same day keep file order."""
    return tuple(sorted(calls, key=lambda call: call.days_ago, reverse=True))
