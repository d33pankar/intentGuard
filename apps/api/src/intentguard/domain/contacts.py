"""Contact attempts (ADR-0020), as pure rules: the vocabulary and which outcome
counts as contact, what a submitted record must carry, when two records are the
same event, and the metrics a history yields (`summarize`, the oracle the
selector is tested against).

An attempt is identified by its event id within an organization. Only a two-way
exchange (`connected`) counts as contact: it moves first and last contacted. Every
other outcome is a failed attempt, counted but never contact. Transcripts never
create attempts.
"""

from __future__ import annotations

import dataclasses
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from intentguard.domain.identity import MAX_EMAIL_CHARS
from intentguard.domain.problems import Problem


class ContactChannel(StrEnum):
    CALL = "call"
    EMAIL = "email"
    SMS = "sms"
    CHAT = "chat"
    VISIT = "visit"


class ContactOutcome(StrEnum):
    CONNECTED = "connected"
    NO_ANSWER = "no_answer"
    BUSY = "busy"
    DECLINED = "declined"
    VOICEMAIL = "voicemail"
    UNREACHABLE = "unreachable"
    WRONG_NUMBER = "wrong_number"


# A two-way exchange on any channel (question 1 of 09).
SUCCESSFUL_OUTCOMES = frozenset({ContactOutcome.CONNECTED})
EVENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
MAX_EVENT_ID_CHARS = 128
MAX_DURATION_SECONDS = 86_400
MAX_AGENT_REF_CHARS = 64
MAX_FULL_NAME_CHARS = 240
FUTURE_TOLERANCE = timedelta(minutes=5)
# Nothing before the epoch: a dialer never reports one, and the stores agree on it.
MIN_OCCURRED_AT = datetime(1970, 1, 1, tzinfo=UTC)
# The widths of the columns and request fields a record's text lands in.
MAX_MID_CHARS = 32
MAX_PHONE_CHARS = 64
MAX_PRODUCT_CODE_CHARS = 64
MAX_CAMPAIGN_ID_CHARS = 36
_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")


def is_successful(outcome: str) -> bool:
    return outcome in SUCCESSFUL_OUTCOMES


@dataclass(frozen=True, slots=True)
class ContactRecord:
    """One submitted attempt as it arrived (strings from a file, typed values from
    JSON), before anything is checked or resolved."""

    event_id: str
    occurred_at: datetime | str | None
    channel: str
    outcome: str
    mid: str | None = None
    phone: str | None = None
    email: str | None = None
    full_name: str = ""
    product_code: str | None = None
    campaign_id: uuid.UUID | str | None = None
    duration_seconds: int | str | None = None
    agent_ref: str = ""


def parse_occurred_at(value: object) -> datetime | None:
    """The moment as an aware datetime, or None when it is missing, unreadable or
    carries no UTC offset (a dialer's local time would be read in the wrong zone)."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else None
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def parse_duration(value: object) -> tuple[bool, int | None]:
    """(valid, seconds): None when nothing was given; invalid for anything that is not
    a whole number of seconds within a day."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return True, None
    if isinstance(value, bool):
        return False, None
    try:
        seconds = int(str(value).strip())
    except ValueError:
        return False, None
    return 0 <= seconds <= MAX_DURATION_SECONDS, seconds


def record_problems(record: ContactRecord, *, now: datetime) -> list[Problem]:
    """What keeps a record from being stored: nothing, or each field at fault. The
    identifiers' own validity (a phone against the organization's region, an email)
    is the identity rules' business, at resolution time."""
    problems: list[Problem] = []
    if not EVENT_ID_PATTERN.fullmatch(record.event_id or ""):
        problems.append(
            Problem(
                "event_id",
                f"must be 1 to {MAX_EVENT_ID_CHARS} characters: letters, digits, '.', '_', ':' or"
                " '-', starting with a letter or a digit",
            )
        )
    occurred_at = parse_occurred_at(record.occurred_at)
    if occurred_at is None:
        problems.append(Problem("occurred_at", "must be an RFC 3339 time with a UTC offset"))
    elif occurred_at > now + FUTURE_TOLERANCE:
        problems.append(Problem("occurred_at", "is in the future"))
    elif occurred_at < MIN_OCCURRED_AT:
        problems.append(Problem("occurred_at", f"is before {MIN_OCCURRED_AT.year}"))
    if record.channel not in ContactChannel:
        problems.append(Problem("channel", f"must be one of {', '.join(ContactChannel)}"))
    if record.outcome not in ContactOutcome:
        problems.append(Problem("outcome", f"must be one of {', '.join(ContactOutcome)}"))
    if not (record.mid or record.phone or record.email):
        problems.append(Problem("phone", "a MID, a phone number or an email address is required"))
    if not (record.product_code or record.campaign_id):
        problems.append(Problem("product_code", "a product code or a campaign id is required"))
    valid_duration, _ = parse_duration(record.duration_seconds)
    if not valid_duration:
        problems.append(
            Problem("duration_seconds", f"must be 0 to {MAX_DURATION_SECONDS} whole seconds")
        )
    problems.extend(_text_problems(record))
    return problems


# Each text field with the width of the column or request field it lands in; a value
# wider than that, or one holding a control character, would be refused by the
# database, so it is refused here, row by row, before anything is resolved.
_TEXT_WIDTHS = (
    ("mid", MAX_MID_CHARS),
    ("phone", MAX_PHONE_CHARS),
    ("email", MAX_EMAIL_CHARS),
    ("full_name", MAX_FULL_NAME_CHARS),
    ("product_code", MAX_PRODUCT_CODE_CHARS),
    ("campaign_id", MAX_CAMPAIGN_ID_CHARS),
    ("agent_ref", MAX_AGENT_REF_CHARS),
)


def _text_problems(record: ContactRecord) -> list[Problem]:
    problems = []
    for field, width in _TEXT_WIDTHS:
        value = getattr(record, field)
        text = "" if value is None else str(value)
        if _CONTROL_CHARACTER.search(text):
            problems.append(Problem(field, "contains control characters"))
        elif len(text) > width:
            problems.append(Problem(field, f"is at most {width} characters"))
    return problems


@dataclass(frozen=True, slots=True)
class AttemptFacts:
    """What an event says once its customer and campaign are resolved: the fields a
    replay must repeat exactly to be the same event."""

    customer_id: uuid.UUID
    campaign_id: uuid.UUID
    channel: str
    outcome: str
    occurred_at: datetime
    duration_seconds: int | None
    agent_ref: str


def fact_differences(stored: AttemptFacts, incoming: AttemptFacts) -> tuple[str, ...]:
    """The facts a record arriving under a known event id states differently from the
    stored event: nothing for a replay (`duplicate`), the fields' names (never their
    values) for an `event_conflict`. Instants compare as instants, whatever offset they
    were written in."""
    return tuple(
        field.name
        for field in dataclasses.fields(AttemptFacts)
        if getattr(stored, field.name) != getattr(incoming, field.name)
    )


def same_event(stored: AttemptFacts, incoming: AttemptFacts) -> bool:
    """Whether a record arriving under a known event id repeats the stored event."""
    return not fact_differences(stored, incoming)


@dataclass(frozen=True, slots=True)
class AttemptEvent:
    """The part of a stored attempt the metrics read."""

    event_id: str
    outcome: str
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class ContactMetrics:
    attempts_total: int
    attempts_successful: int
    attempts_failed: int
    first_contacted_at: datetime | None
    last_contacted_at: datetime | None
    last_attempt_at: datetime | None
    last_outcome: str | None


def summarize(attempts: Iterable[AttemptEvent]) -> ContactMetrics:
    """The metrics of a history, from the events alone: each event id once, whatever
    order they come in and however often a replay repeats them."""
    unique = {attempt.event_id: attempt for attempt in attempts}
    ordered = sorted(unique.values(), key=lambda a: (a.occurred_at, a.event_id))
    connected = [a for a in ordered if is_successful(a.outcome)]
    last = ordered[-1] if ordered else None
    return ContactMetrics(
        attempts_total=len(ordered),
        attempts_successful=len(connected),
        attempts_failed=len(ordered) - len(connected),
        first_contacted_at=connected[0].occurred_at if connected else None,
        last_contacted_at=connected[-1].occurred_at if connected else None,
        last_attempt_at=last.occurred_at if last else None,
        last_outcome=last.outcome if last else None,
    )
