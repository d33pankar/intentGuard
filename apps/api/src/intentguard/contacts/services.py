"""Recording contact attempts (ADR-0020), from a JSON request or a file.

A record names an event (its `event_id`), a customer (a MID, or a phone and/or an
email), a campaign (a product code or a campaign id), a channel, an outcome and a
moment. Every record of a batch gets a result; nothing a batch rejects keeps the
rest from being recorded. A known event id is a replay: it changes nothing, and
is a `duplicate` when it repeats the stored event and an `event_conflict` when it
contradicts it. New events resolve their customers in one batch
(`customers.services.resolve_many`), which may create customers or record identity
conflicts, and are then written in one transaction with one audit event.

Like `resolve_many`, `record_attempts` is not wrapped in a caller's transaction:
conflicts commit on their own, and the organization's row lock (taken to allocate
the new customers' MIDs) is released when their creation commits, not at the end
of the whole request.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from django.db import transaction
from django.utils import timezone

from intentguard.audit.services import record
from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog.models import Campaign
from intentguard.contacts import selectors
from intentguard.contacts.models import ContactAttempt
from intentguard.core.errors import DomainError, FieldError, InvalidInputError
from intentguard.core.tabular import Row, read_table
from intentguard.customers import selectors as customer_selectors
from intentguard.customers import services as customer_services
from intentguard.customers.models import Customer
from intentguard.customers.selectors import Identifiers, OwnerIndex
from intentguard.customers.services import CustomerRef, RefOutcome
from intentguard.domain.audit import AuditAction
from intentguard.domain.auth import Permission
from intentguard.domain.contacts import (
    AttemptFacts,
    ContactRecord,
    fact_differences,
    parse_duration,
    parse_occurred_at,
    record_problems,
)
from intentguard.domain.identity import ConflictSource
from intentguard.domain.problems import Problem
from intentguard.orgs.context import Actor, audit_actor
from intentguard.orgs.models import Organization
from intentguard.orgs.services import require

MAX_RECORDS = 1_000  # per JSON request; a file holds up to core.tabular.MAX_ROWS
MAX_RESULTS = 1_000  # rows a report lists
# Import format v1: the columns of a `.csv` or `.jsonl` file, in this order.
COLUMNS: Final = (
    "event_id",
    "occurred_at",
    "channel",
    "outcome",
    "mid",
    "phone",
    "email",
    "full_name",
    "product_code",
    "campaign_id",
    "duration_seconds",
    "agent_ref",
)
# A row's statuses in a report.
CREATED = "created"
DUPLICATE = "duplicate"
EVENT_CONFLICT = "event_conflict"
IDENTITY_CONFLICT = "identity_conflict"
REJECTED = "rejected"
_FACT_NAMES = {"customer_id": "customer", "campaign_id": "campaign"}


@dataclass(frozen=True, slots=True)
class SubmittedRecord:
    """A record and where it came from: the file line, or its 1-based position in a
    JSON request."""

    row: int
    record: ContactRecord


@dataclass(frozen=True, slots=True)
class RowResult:
    """What one record came to. `attempt_id` names the attempt created, or the stored
    one a replay repeated or contradicted; `conflict_id` the identity conflict that
    kept a record out; `problems` why a record was rejected, by field."""

    row: int
    event_id: str
    status: str
    attempt_id: uuid.UUID | None = None
    customer_mid: str | None = None
    conflict_id: uuid.UUID | None = None
    problems: tuple[Problem, ...] = ()


@dataclass(frozen=True, slots=True)
class ImportReport:
    import_id: uuid.UUID
    total: int
    created: int
    duplicates: int
    event_conflicts: int
    identity_conflicts: int
    rejected: int
    results: list[RowResult]
    results_truncated: bool


@dataclass(frozen=True, slots=True)
class _Prepared:
    """A record that passed its own checks, with its campaign and parsed values."""

    index: int
    row: int
    record: ContactRecord
    campaign: Campaign
    occurred_at: datetime
    duration_seconds: int | None
    ref: CustomerRef


type _Campaigns = dict[tuple[str | None, str | None], Campaign | DomainError]


def read_submissions(*, filename: str, data: bytes) -> list[SubmittedRecord]:
    """The records of an uploaded `.csv` or `.jsonl` file in import format v1."""
    return [_submitted(row) for row in read_table(filename=filename, data=data, columns=COLUMNS)]


def _submitted(row: Row) -> SubmittedRecord:
    v = row.values
    record = ContactRecord(
        event_id=v["event_id"],
        occurred_at=v["occurred_at"],
        channel=v["channel"],
        outcome=v["outcome"],
        mid=v["mid"],
        phone=v["phone"],
        email=v["email"],
        full_name=v["full_name"],
        product_code=v["product_code"],
        campaign_id=v["campaign_id"],
        duration_seconds=v["duration_seconds"],
        agent_ref=v["agent_ref"],
    )
    return SubmittedRecord(row=row.number, record=record)


def record_attempts(
    *,
    actor: Actor,
    submissions: Sequence[SubmittedRecord],
    source: str,
    list_every_row: bool = False,
) -> ImportReport:
    """Record a batch of attempts and report on every record.

    Records are checked first (their fields, then their campaign, which must exist),
    and a rejected record reaches nothing else. Known event ids are classified against
    the stored event without writing, before anything that may have changed since the
    event was stored is checked, so a replay is never refused. The rest must name a
    campaign that still takes attempts (active or paused, of a product not archived),
    resolve their customers in one batch and are written together; an event another
    request stored meanwhile is classified like a replay.
    The report lists every record, or (`list_every_row` false, for a file) only the
    records that were neither created nor duplicates, at most `MAX_RESULTS`.
    """
    require(actor, Permission.COMMUNICATIONS_INGEST)
    org = actor.org
    import_id = uuid.uuid7()
    now = timezone.now()
    campaigns: _Campaigns = {}
    results: dict[int, RowResult] = {}
    prepared: list[_Prepared] = []
    for index, submitted in enumerate(submissions):
        item = _prepare(org, index, submitted, now, campaigns)
        if isinstance(item, RowResult):
            results[index] = item
        else:
            prepared.append(item)
    stored = selectors.stored_events(org, [p.record.event_id for p in prepared])
    _classify_replays(org, [p for p in prepared if p.record.event_id in stored], stored, results)
    pending = _open_only([p for p in prepared if p.record.event_id not in stored], results)
    # An event id repeated in the batch: its first copy is the event, and each later
    # copy is classified against it once written, never resolving an identity of its
    # own. A copy whose predecessor was kept out (a conflict, say) is the event in turn.
    while pending:
        firsts, repeats = _first_of_each_event(pending)
        writes = _resolve_identities(actor, firsts, results)
        _write(actor, writes, import_id, source, results)
        written = selectors.stored_events(org, [p.record.event_id for p in repeats])
        _classify_replays(
            org, [p for p in repeats if p.record.event_id in written], written, results
        )
        pending = [p for p in repeats if p.record.event_id not in written]
    return _report(import_id, len(submissions), results, list_every_row=list_every_row)


def _first_of_each_event(
    prepared: Sequence[_Prepared],
) -> tuple[list[_Prepared], list[_Prepared]]:
    seen: set[str] = set()
    firsts, repeats = [], []
    for p in prepared:
        if p.record.event_id in seen:
            repeats.append(p)
        else:
            seen.add(p.record.event_id)
            firsts.append(p)
    return firsts, repeats


# ---- checking records ------------------------------------------------------------------


def _prepare(
    org: Organization, index: int, submitted: SubmittedRecord, now: datetime, campaigns: _Campaigns
) -> _Prepared | RowResult:
    record = _normalized(submitted.record)
    problems = record_problems(record, now=now)
    if problems:
        return RowResult(submitted.row, record.event_id, REJECTED, problems=tuple(problems))
    campaign = _campaign_of(org, record, campaigns)
    if isinstance(campaign, Problem):
        return RowResult(submitted.row, record.event_id, REJECTED, problems=(campaign,))
    occurred_at = parse_occurred_at(record.occurred_at)
    assert occurred_at is not None  # record_problems accepted it  # noqa: S101
    _, duration = parse_duration(record.duration_seconds)
    return _Prepared(
        index=index,
        row=submitted.row,
        record=record,
        campaign=campaign,
        occurred_at=occurred_at,
        duration_seconds=duration,
        ref=CustomerRef(
            mid=record.mid, phone=record.phone, email=record.email, full_name=record.full_name
        ),
    )


def _clean(value: object) -> str | None:
    """A cell or field trimmed; nothing when it is empty or missing."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalized(record: ContactRecord) -> ContactRecord:
    """The record with its text fields trimmed, the vocabularies in lower case and its
    empty optional fields absent, so that a file and a JSON request read the same."""
    return dataclasses.replace(
        record,
        event_id=(record.event_id or "").strip(),
        channel=(record.channel or "").strip().lower(),
        outcome=(record.outcome or "").strip().lower(),
        mid=_clean(record.mid),
        phone=_clean(record.phone),
        email=_clean(record.email),
        full_name=(record.full_name or "").strip(),
        product_code=_clean(record.product_code),
        campaign_id=_clean(record.campaign_id),
        agent_ref=(record.agent_ref or "").strip(),
    )


def _campaign_of(
    org: Organization, record: ContactRecord, campaigns: _Campaigns
) -> Campaign | Problem:
    """The record's campaign, looked up once per distinct (campaign id, product code)
    of the batch; the problem that keeps it from having one. Whether the campaign
    still takes attempts is `_open_only`'s question, asked of new events alone."""
    campaign_id: uuid.UUID | None = None
    if record.campaign_id:
        try:
            campaign_id = uuid.UUID(str(record.campaign_id))
        except ValueError:
            return Problem("campaign_id", "is not a UUID")
    key = (str(campaign_id) if campaign_id else None, record.product_code)
    if key not in campaigns:
        campaigns[key] = _looked_up(org, campaign_id, record.product_code)
    found = campaigns[key]
    if isinstance(found, DomainError):
        return _campaign_problem(found, record)
    return found


def _looked_up(
    org: Organization, campaign_id: uuid.UUID | None, product_code: str | None
) -> Campaign | DomainError:
    """The campaign named by id or by the product's default; a record naming both must
    name a campaign of that product (import format v1)."""
    try:
        campaign = catalog_selectors.campaign_for(
            org, campaign_id=campaign_id, product_code=product_code
        )
    except DomainError as exc:
        return exc
    if campaign_id is not None and product_code and campaign.product.code != product_code:
        problem = "belongs to another product"
        return InvalidInputError(
            f"Campaign {campaign.name!r} {problem}", fields=[FieldError("campaign_id", problem)]
        )
    return campaign


def _campaign_problem(error: DomainError, record: ContactRecord) -> Problem:
    fallback = "campaign_id" if record.campaign_id else "product_code"
    field = error.fields[0].field if error.fields else fallback
    return Problem(field, error.detail or error.title)


def _open_only(fresh: Sequence[_Prepared], results: dict[int, RowResult]) -> list[_Prepared]:
    """The new events whose campaign still takes attempts: active or paused, of a
    product not archived. The others are rejected here, each campaign checked once."""
    closed: dict[uuid.UUID, DomainError | None] = {}
    accepted = []
    for prepared in fresh:
        if prepared.campaign.pk not in closed:
            try:
                catalog_selectors.require_open(prepared.campaign, allow_paused=True)
                closed[prepared.campaign.pk] = None
            except DomainError as exc:
                closed[prepared.campaign.pk] = exc
        error = closed[prepared.campaign.pk]
        if error is None:
            accepted.append(prepared)
        else:
            problem = _campaign_problem(error, prepared.record)
            results[prepared.index] = RowResult(
                prepared.row, prepared.record.event_id, REJECTED, problems=(problem,)
            )
    return accepted


# ---- replays -----------------------------------------------------------------------------


def _classify_replays(
    org: Organization,
    replays: Sequence[_Prepared],
    stored: Mapping[str, ContactAttempt],
    results: dict[int, RowResult],
) -> None:
    """A record under a known event id against the stored event, read-only: the
    customer it names is looked up (never created), then the facts are compared."""
    if not replays:
        return
    identifiers = {p.index: _identifiers_of(org, p) for p in replays}
    index = customer_selectors.owner_index(
        org,
        phones=[i.phone for i in identifiers.values() if i is not None and i.phone],
        emails=[i.email for i in identifiers.values() if i is not None and i.email],
        mids=[p.ref.mid for p in replays if p.ref.mid],
    )
    for p in replays:
        customer = _lookup(index, p, identifiers[p.index])
        results[p.index] = _replay_result(p, stored[p.record.event_id], customer)


def _identifiers_of(org: Organization, prepared: _Prepared) -> Identifiers | None:
    """The record's phone and email as stored and matched; None for a MID record, or
    for an identifier that is not valid (it names no customer)."""
    if prepared.ref.mid:
        return None
    try:
        return customer_selectors.normalized_identifiers(
            org, phone=prepared.ref.phone, email=prepared.ref.email
        )
    except DomainError:
        return None


def _lookup(
    index: OwnerIndex, prepared: _Prepared, identifiers: Identifiers | None
) -> Customer | None:
    if prepared.ref.mid:
        return index.by_mid.get(prepared.ref.mid)
    if identifiers is None:
        return None
    return index.identify(identifiers).customer


def _replay_result(
    prepared: _Prepared, stored: ContactAttempt, customer: Customer | None
) -> RowResult:
    """`duplicate` when the record repeats the stored event, `event_conflict` when it
    states anything differently, the customer it names included."""
    if customer is None:
        problem = Problem("event_id", "already recorded, for a customer this record does not name")
        return RowResult(
            prepared.row,
            prepared.record.event_id,
            EVENT_CONFLICT,
            attempt_id=stored.pk,
            problems=(problem,),
        )
    incoming = AttemptFacts(
        customer_id=customer.pk,
        campaign_id=prepared.campaign.pk,
        channel=prepared.record.channel,
        outcome=prepared.record.outcome,
        occurred_at=prepared.occurred_at,
        duration_seconds=prepared.duration_seconds,
        agent_ref=prepared.record.agent_ref,
    )
    differences = fact_differences(_facts_of(stored), incoming)
    if not differences:
        # The same event: `customer` is the effective customer it belongs to today,
        # which the stored row's customer may have been merged into since.
        return RowResult(
            prepared.row,
            prepared.record.event_id,
            DUPLICATE,
            attempt_id=stored.pk,
            customer_mid=customer.mid,
        )
    named = ", ".join(_FACT_NAMES.get(name, name) for name in differences)
    return RowResult(
        prepared.row,
        prepared.record.event_id,
        EVENT_CONFLICT,
        attempt_id=stored.pk,
        problems=(Problem("event_id", f"already recorded with another {named}"),),
    )


def _facts_of(stored: ContactAttempt) -> AttemptFacts:
    """The stored event, its customer the effective one (ADR-0017)."""
    return AttemptFacts(
        customer_id=stored.customer.merged_into_id or stored.customer_id,
        campaign_id=stored.campaign_id,
        channel=stored.channel,
        outcome=stored.outcome,
        occurred_at=stored.occurred_at,
        duration_seconds=stored.duration_seconds,
        agent_ref=stored.agent_ref,
    )


# ---- new events ---------------------------------------------------------------------------


def _resolve_identities(
    actor: Actor, fresh: Sequence[_Prepared], results: dict[int, RowResult]
) -> list[tuple[_Prepared, Customer]]:
    """The customers of the new events, created where nobody holds the identifiers;
    a record whose identity conflicts or names nobody gets its result here."""
    if not fresh:
        return []
    outcomes = customer_services.resolve_many(
        actor=actor, refs=[p.ref for p in fresh], source=ConflictSource.CONTACT_ATTEMPT
    )
    writes: list[tuple[_Prepared, Customer]] = []
    for prepared, outcome in zip(fresh, outcomes, strict=True):
        if outcome.customer is not None:
            writes.append((prepared, outcome.customer))
        elif outcome.conflict is not None:
            results[prepared.index] = RowResult(
                prepared.row,
                prepared.record.event_id,
                IDENTITY_CONFLICT,
                conflict_id=outcome.conflict.pk,
                problems=(
                    Problem("phone", "the phone and the email belong to different customers"),
                ),
            )
        else:
            results[prepared.index] = RowResult(
                prepared.row,
                prepared.record.event_id,
                REJECTED,
                problems=_identity_problems(outcome),
            )
    return writes


def _identity_problems(outcome: RefOutcome) -> tuple[Problem, ...]:
    if outcome.status == "not_found":
        return (Problem("mid", "no customer holds this MID"),)
    error = outcome.error
    if error is not None and error.fields:
        return tuple(Problem(f.field, f.message) for f in error.fields)
    return (Problem("phone", error.detail or error.title if error else "could not be resolved"),)


def _write(
    actor: Actor,
    writes: Sequence[tuple[_Prepared, Customer]],
    import_id: uuid.UUID,
    source: str,
    results: dict[int, RowResult],
) -> None:
    """The new attempts, in one transaction with one audit event. An event stored
    meanwhile (another request, or the same id twice in the batch) is left to its
    first writer, read back and classified as a replay."""
    if not writes:
        return
    org = actor.org
    # In event-id order, so that two requests sharing events never insert them in
    # opposite orders and wait on each other.
    writes = sorted(writes, key=lambda write: write[0].record.event_id)
    rows = [
        ContactAttempt(
            id=uuid.uuid7(),
            org=org,
            event_id=prepared.record.event_id,
            customer=customer,
            campaign=prepared.campaign,
            channel=prepared.record.channel,
            outcome=prepared.record.outcome,
            occurred_at=prepared.occurred_at,
            duration_seconds=prepared.duration_seconds,
            agent_ref=prepared.record.agent_ref,
            source=source,
            import_id=import_id,
        )
        for prepared, customer in writes
    ]
    with transaction.atomic():
        ContactAttempt.objects.bulk_create(rows, ignore_conflicts=True)
        stored = selectors.stored_events(org, [row.event_id for row in rows])
        created = 0
        for (prepared, customer), row in zip(writes, rows, strict=True):
            winner = stored[row.event_id]
            if winner.pk == row.pk:
                created += 1
                results[prepared.index] = RowResult(
                    prepared.row,
                    row.event_id,
                    CREATED,
                    attempt_id=row.pk,
                    customer_mid=customer.mid,
                )
            else:
                results[prepared.index] = _replay_result(prepared, winner, customer)
        if created:
            record(
                org=org,
                actor=audit_actor(actor),
                action=AuditAction.CONTACT_ATTEMPTS_RECORDED,
                subject_type="contact_import",
                subject_id=import_id,
                context={**_counts(results.values()), "total": len(results), "source": source},
            )


# ---- the report ---------------------------------------------------------------------------


def _counts(results: Sequence[RowResult] | Mapping[int, RowResult].values) -> dict[str, int]:  # type: ignore[valid-type]
    statuses = [result.status for result in results]
    return {
        "created": statuses.count(CREATED),
        "duplicates": statuses.count(DUPLICATE),
        "event_conflicts": statuses.count(EVENT_CONFLICT),
        "identity_conflicts": statuses.count(IDENTITY_CONFLICT),
        "rejected": statuses.count(REJECTED),
    }


def _report(
    import_id: uuid.UUID, total: int, results: Mapping[int, RowResult], *, list_every_row: bool
) -> ImportReport:
    ordered = [results[index] for index in sorted(results)]
    listed = (
        ordered if list_every_row else [r for r in ordered if r.status not in (CREATED, DUPLICATE)]
    )
    return ImportReport(
        import_id=import_id,
        total=total,
        **_counts(ordered),
        results=listed[:MAX_RESULTS],
        results_truncated=len(listed) > MAX_RESULTS,
    )
