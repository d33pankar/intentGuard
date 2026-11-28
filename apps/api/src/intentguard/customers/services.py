"""Identity resolution and customer writes (spec section 7.0, prototype rules preserved).

The MID is always assigned here, never trusted from input. Matching is exact on
normalized phone or email; a phone and an email that point at different
customers is recorded as a conflict and refused with 409, and nothing else is
written. The same disagreement submitted again names the conflict already open
(ADR-0020), so a replay changes no row. Each write records its audit event in its
transaction (ADR-0016); a customer's name, address and identifier values never
appear in one.

`resolve_customer` resolves one submission; `resolve_many` resolves a batch (an
import) with the same rules: one lookup per identifier kind, MIDs allocated under
one lock, customers created in bulk, and each conflict committed on its own.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from django.db import IntegrityError, transaction
from django.utils import timezone

from intentguard.audit.services import record
from intentguard.core.db import violated_constraint
from intentguard.core.errors import (
    API_ROOT,
    ConflictError,
    DomainError,
    FieldError,
    InvalidInputError,
    NotFoundError,
)
from intentguard.customers import selectors
from intentguard.customers.models import (
    ConflictStatus,
    Customer,
    CustomerIdentifier,
    CustomerMerge,
    IdentityConflict,
)
from intentguard.customers.selectors import Identifiers, OwnerIndex
from intentguard.domain.audit import AuditAction, changes_between
from intentguard.domain.auth import Permission
from intentguard.domain.identity import (
    MAX_IDENTIFIERS_PER_KIND,
    ConflictSource,
    MatchOutcome,
    conflict_fingerprint,
    format_mid,
    normalize_email,
    normalize_phone,
)
from intentguard.domain.merge import (
    MERGE_NOTE_MAX_CHARS,
    ConflictFacts,
    ConflictVerdict,
    MergeCandidate,
    MergeRefusal,
    flattening_map,
    merge_refusal,
    resolution_summary,
)
from intentguard.orgs.context import Actor, audit_actor
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import require

# The customer fields that are personal data: an event says they changed, never to what.
PII_FIELDS = frozenset({"full_name", "address"})
# Two requests that both saw an identifier as new race to insert it; the loser hits this.
IDENTIFIER_TAKEN = "uniq_identifier_org_kind_value"
# Two requests that both saw a disagreement as new race to record it; the loser hits this.
OPEN_CONFLICT_TAKEN = "uniq_identityconflict_open_fingerprint"
# Passes a batch makes before giving up on identifier races with other requests.
BATCH_ATTEMPTS = 3
_KIND_NOUNS = {"phone": "phone number", "email": "email address"}


class ConflictAlreadyResolvedError(ConflictError):
    code = "conflict_already_resolved"
    title = "Conflict already resolved"


class ConflictNotResolvedError(ConflictError):
    code = "conflict_not_resolved"
    title = "Conflict not resolved"


class AlreadyMergedError(ConflictError):
    code = "already_merged"
    title = "Already merged"


class IdentityConflictError(ConflictError):
    code = "identity_conflict"
    title = "Identity conflict"

    def __init__(self, conflict: IdentityConflict) -> None:
        super().__init__(
            f"The phone and the email belong to different customers; {_standing(conflict)}, "
            "nothing recorded",
            instance=f"{API_ROOT}/identity-conflicts/{conflict.pk}",
        )
        self.conflict = conflict


def _standing(conflict: IdentityConflict) -> str:
    """Where the conflict the 409 names stands: waiting for review, or already judged."""
    if conflict.status == ConflictStatus.OPEN:
        return "flagged for review"
    if conflict.verdict == ConflictVerdict.SAME_CUSTOMER:
        return "already reviewed as the same customer (a merge is the next step)"
    return "already reviewed as different customers"


@dataclass(frozen=True, slots=True)
class Resolution:
    status: str  # matched | new
    customer: Customer


@dataclass(frozen=True, slots=True)
class CustomerRef:
    """One record's customer as submitted: a MID, or a phone and/or an email, with the
    name and address a customer created for it would take."""

    mid: str | None = None
    phone: str | None = None
    email: str | None = None
    full_name: str = ""
    address: str = ""


@dataclass(frozen=True, slots=True)
class RefOutcome:
    """What a ref of a batch resolved to: `matched` or `new` with the customer,
    `conflict` with the conflict recorded or reused, `not_found` for a MID nobody in the
    organization holds, `invalid` with the error the submission earned."""

    status: str
    customer: Customer | None = None
    conflict: IdentityConflict | None = None
    error: DomainError | None = None


@dataclass(frozen=True, slots=True)
class _Submitted:
    """The identity a caller submitted, normalized once for every resolution attempt."""

    identifiers: Identifiers
    phone_raw: str
    email_raw: str
    full_name: str
    address: str


def allocate_mid(org: Organization) -> str:
    """Next MID for the organization; see `allocate_mids`."""
    return allocate_mids(org, 1)[0]


def allocate_mids(org: Organization, count: int) -> list[str]:
    """The next `count` MIDs for the organization, one contiguous block, serialized by
    a row lock on the org.

    Inside a caller's transaction the increment commits or rolls back with it, so a
    customer insert that fails gives its MIDs back rather than leaving a gap.

    The lock is FOR NO KEY UPDATE, never FOR UPDATE. Every row that names the
    organization has its foreign key checked when its transaction commits (Django makes
    foreign keys DEFERRABLE INITIALLY DEFERRED), and the check takes FOR KEY SHARE on
    this row, which FOR UPDATE blocks: a request that inserted the phone this caller is
    about to store would wait at its commit for this caller, while this caller waits on
    that request's phone, and Postgres would kill one of them (SQLSTATE 40P01). FOR NO KEY
    UPDATE still conflicts with itself, so blocks are allocated one at a time, and the
    update below changes no key column.
    """
    if count <= 0:
        return []
    with transaction.atomic():
        locked = Organization.objects.select_for_update(no_key=True).get(pk=org.pk)
        first = locked.mid_sequence + 1
        locked.mid_sequence += count
        locked.save(update_fields=["mid_sequence", "updated_at"])
        return [format_mid(sequence) for sequence in range(first, first + count)]


def store_identifier(
    customer: Customer, kind: str, value_normalized: str, value_raw: str
) -> CustomerIdentifier | None:
    """Keep up to five valid values per kind, each at the lowest free position; None
    once the customer keeps five.

    Positions follow first sight until a gap opens: an identifier removed or renumbered
    outside the services (the admin once allowed both) frees its position, and the
    count plus one would then name a position still taken.

    Callers look the value up first: one stored since violates IDENTIFIER_TAKEN, which
    they handle. Positions are read before the insert, so a caller adding to a customer
    that is already stored holds the customer's row lock (see `add_identifier`).
    """
    taken = set(
        CustomerIdentifier.objects.filter(customer=customer, kind=kind).values_list(
            "position", flat=True
        )
    )
    free = next((p for p in range(1, MAX_IDENTIFIERS_PER_KIND + 1) if p not in taken), None)
    if free is None:
        return None
    return CustomerIdentifier.objects.create(
        org=customer.org,
        customer=customer,
        kind=kind,
        value_normalized=value_normalized,
        value_raw=value_raw.strip(),
        position=free,
    )


def resolve_customer(
    *,
    actor: Actor,
    phone: str | None = None,
    email: str | None = None,
    full_name: str = "",
    address: str = "",
    source: str = ConflictSource.CUSTOMER_FORM,
) -> Resolution:
    """The customer a submission names, created when nobody holds its identifiers.
    `source` says where the submission came from, for a conflict it records."""
    require(actor, Permission.COMMUNICATIONS_INGEST)
    org = actor.org
    submitted = _Submitted(
        identifiers=selectors.normalized_identifiers(org, phone=phone, email=email),
        phone_raw=phone or "",
        email_raw=email or "",
        full_name=full_name.strip(),
        address=address.strip(),
    )
    try:
        return _resolve(actor, submitted, source)
    except IntegrityError as exc:
        if violated_constraint(exc) != IDENTIFIER_TAKEN:
            raise
    # Another request stored one of these identifiers after this attempt looked them up.
    # The attempt rolled back whole (customer, identifiers, MID increment, its event), so
    # resolving once more matches that customer or records a conflict.
    return _resolve(actor, submitted, source)


def _resolve(actor: Actor, submitted: _Submitted, source: str) -> Resolution:
    identification = selectors.identify(actor.org, submitted.identifiers)
    if identification.outcome == MatchOutcome.NO_IDENTIFIER:
        raise InvalidInputError("Provide at least a valid phone number or email address")
    if identification.outcome == MatchOutcome.CONFLICT:
        conflict = _record_conflict(actor, submitted, identification.owners, source)
        raise IdentityConflictError(conflict)
    if identification.customer is not None:
        return Resolution(status="matched", customer=identification.customer)
    return Resolution(status="new", customer=_create_customer(actor, submitted))


def _submitted_kinds(submitted: _Submitted) -> list[str]:
    """Which identifiers a submission carried, without their values."""
    kinds = {"phone": submitted.identifiers.phone, "email": submitted.identifiers.email}
    return [kind for kind, value in kinds.items() if value]


def _record_conflict(
    actor: Actor, submitted: _Submitted, candidates: list[Customer], source: str
) -> IdentityConflict:
    """The conflict recording this disagreement: the open one that already does, or
    the resolved one whose verdict settled it (ADR-0022), else one recorded now, with
    its event, in its own transaction, so that it survives the 409 the caller answers
    with. A repeat writes nothing (ADR-0020). Two requests that both saw the
    disagreement as new race to record it; the loser (the partial unique index
    refuses its insert) reads the winner's."""
    fingerprint = conflict_fingerprint(
        actor.org.pk,
        submitted.identifiers.phone,
        submitted.identifiers.email,
        [customer.pk for customer in candidates],
    )
    try:
        return _conflict_for(actor, submitted, candidates, source, fingerprint)
    except IntegrityError as exc:
        if violated_constraint(exc) != OPEN_CONFLICT_TAKEN:
            raise
    return _conflict_for(actor, submitted, candidates, source, fingerprint)


def _conflict_for(
    actor: Actor,
    submitted: _Submitted,
    candidates: list[Customer],
    source: str,
    fingerprint: str,
) -> IdentityConflict:
    org = actor.org
    existing = selectors.open_conflict(org, fingerprint) or selectors.remembered_conflict(
        org, fingerprint
    )
    if existing is not None:
        return existing
    with transaction.atomic():
        conflict = IdentityConflict.objects.create(
            org=org,
            submitted={
                "phone": submitted.identifiers.phone,
                "email": submitted.identifiers.email,
                "full_name": submitted.full_name,
                "address": submitted.address,
            },
            fingerprint=fingerprint,
            source=source,
        )
        conflict.candidate_customers.set(candidates)
        record(
            org=org,
            actor=audit_actor(actor),
            action=AuditAction.IDENTITY_CONFLICT_RECORDED,
            subject_type="identity_conflict",
            subject_id=conflict.pk,
            context={
                "submitted": _submitted_kinds(submitted),
                "candidate_customer_ids": sorted(str(customer.pk) for customer in candidates),
                "source": source,
            },
        )
    return conflict


def _create_customer(actor: Actor, submitted: _Submitted) -> Customer:
    """The customer, its MID, its identifiers and its event commit together or not at all."""
    org = actor.org
    with transaction.atomic():
        customer = Customer.objects.create(
            org=org,
            mid=allocate_mid(org),
            full_name=submitted.full_name,
            address=submitted.address,
        )
        phone, email = submitted.identifiers.phone, submitted.identifiers.email
        if phone:
            store_identifier(customer, "phone", phone, submitted.phone_raw)
        if email:
            store_identifier(customer, "email", email, submitted.email_raw)
        record(
            org=org,
            actor=audit_actor(actor),
            action=AuditAction.CUSTOMER_CREATED,
            subject_type="customer",
            subject_id=customer.pk,
            subject_label=customer.mid,
            context={"identifiers": _submitted_kinds(submitted)},
        )
    return customer


# ---- batches ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Planned:
    """A customer a batch will create: its row, with the id its later refs and
    conflicts already name, and the identifiers it is created with."""

    customer: Customer
    submitted: _Submitted


@dataclass(frozen=True, slots=True)
class _PendingConflict:
    submitted: _Submitted
    candidates: list[Customer]


@dataclass
class _Batch:
    """A pass over a batch's refs: who holds each identifier (stored customers first,
    then the ones the pass plans), what each ref resolved to, and what remains to
    write: the planned customers in one transaction, then each conflict in its own."""

    index: OwnerIndex
    outcomes: list[RefOutcome] = dataclasses.field(default_factory=list)
    planned: list[_Planned] = dataclasses.field(default_factory=list)
    conflicts: dict[int, _PendingConflict] = dataclasses.field(default_factory=dict)


def resolve_many(*, actor: Actor, refs: Sequence[CustomerRef], source: str) -> list[RefOutcome]:
    """`resolve_customer` for every ref of a batch, in order, as one pass: the same
    customers, identifiers and conflicts as resolving them one by one, with one lookup
    per identifier kind, the new customers' MIDs allocated as one block and the
    customers created together. A ref that repeats an identifier of an earlier ref
    matches the customer that ref created, as it would one by one. A ref's MID names
    the effective customer; `not_found` when nobody in the organization holds it.

    Callers do not wrap it in a transaction of their own: each conflict commits on its
    own, so that it survives whatever the caller refuses; the customers commit before
    the conflicts that name them; and the organization's row, locked to allocate the
    MIDs, is released when the customers' creation commits rather than at the end of
    the caller's work.
    """
    require(actor, Permission.COMMUNICATIONS_INGEST)
    parsed = [_parse_ref(actor.org, ref) for ref in refs]
    for attempt in range(BATCH_ATTEMPTS):
        try:
            batch = _resolve_batch(actor, parsed)
        except IntegrityError as exc:
            # Another request stored one of the batch's identifiers after this pass
            # looked them up; the pass rolled back whole, so the next one matches that
            # customer. Overlapping batches may do this to each other a few times.
            if violated_constraint(exc) != IDENTIFIER_TAKEN or attempt == BATCH_ATTEMPTS - 1:
                raise
            continue
        return _record_batch_conflicts(actor, batch, source)
    raise AssertionError("unreachable")  # pragma: no cover


def _parse_ref(org: Organization, ref: CustomerRef) -> str | _Submitted | DomainError:
    """A ref as the pass reads it: the MID it names, the identity it submits, or the
    error that refuses it (a phone or email given but not valid)."""
    if ref.mid:
        return ref.mid.strip()
    try:
        identifiers = selectors.normalized_identifiers(org, phone=ref.phone, email=ref.email)
    except InvalidInputError as exc:
        return exc
    return _Submitted(
        identifiers=identifiers,
        phone_raw=ref.phone or "",
        email_raw=ref.email or "",
        full_name=ref.full_name.strip(),
        address=ref.address.strip(),
    )


def _resolve_batch(actor: Actor, parsed: Sequence[str | _Submitted | DomainError]) -> _Batch:
    """One pass: look the identifiers up, decide every ref, create the planned
    customers. Raises the identifier race's IntegrityError, rolled back whole."""
    org = actor.org
    submitted = [item for item in parsed if isinstance(item, _Submitted)]
    batch = _Batch(
        index=selectors.owner_index(
            org,
            phones=[s.identifiers.phone for s in submitted if s.identifiers.phone],
            emails=[s.identifiers.email for s in submitted if s.identifiers.email],
            mids=[item for item in parsed if isinstance(item, str)],
        )
    )
    for index, item in enumerate(parsed):
        batch.outcomes.append(_decide_ref(org, batch, index, item))
    _create_planned(actor, batch)
    return batch


def _decide_ref(
    org: Organization, batch: _Batch, index: int, item: str | _Submitted | DomainError
) -> RefOutcome:
    if isinstance(item, DomainError):
        return RefOutcome("invalid", error=item)
    if isinstance(item, str):
        customer = batch.index.by_mid.get(item)
        if customer is None:
            return RefOutcome("not_found", error=NotFoundError("Customer not found"))
        return RefOutcome("matched", customer=customer)
    return _decide_identifiers(org, batch, index, item)


def _decide_identifiers(
    org: Organization, batch: _Batch, index: int, submitted: _Submitted
) -> RefOutcome:
    """`identify` over the owners the pass knows, stored or planned."""
    identification = batch.index.identify(submitted.identifiers)
    if identification.outcome == MatchOutcome.NO_IDENTIFIER:
        error = InvalidInputError("Provide at least a valid phone number or email address")
        return RefOutcome("invalid", error=error)
    if identification.outcome == MatchOutcome.CONFLICT:
        batch.conflicts[index] = _PendingConflict(submitted, identification.owners)
        return RefOutcome("conflict")
    if identification.outcome == MatchOutcome.MATCHED:
        return RefOutcome("matched", customer=identification.customer)
    return RefOutcome("new", customer=_plan_customer(org, batch, submitted))


def _plan_customer(org: Organization, batch: _Batch, submitted: _Submitted) -> Customer:
    """A customer the pass will create, holding the identifiers from now on so that the
    batch's later refs match it; its MID comes with the block at creation."""
    customer = Customer(
        id=uuid.uuid7(), org=org, full_name=submitted.full_name, address=submitted.address
    )
    batch.planned.append(_Planned(customer, submitted))
    if submitted.identifiers.phone:
        batch.index.by_phone[submitted.identifiers.phone] = customer
    if submitted.identifiers.email:
        batch.index.by_email[submitted.identifiers.email] = customer
    return customer


def _create_planned(actor: Actor, batch: _Batch) -> None:
    """The planned customers, their MIDs, identifiers and events, together or not at
    all; an identifier another request stored meanwhile raises out of here."""
    if not batch.planned:
        return
    org = actor.org
    with transaction.atomic():
        for plan, mid in zip(batch.planned, allocate_mids(org, len(batch.planned)), strict=True):
            plan.customer.mid = mid
        Customer.objects.bulk_create([plan.customer for plan in batch.planned])
        CustomerIdentifier.objects.bulk_create(
            [
                CustomerIdentifier(
                    org=org,
                    customer=plan.customer,
                    kind=kind,
                    value_normalized=normalized,
                    value_raw=raw.strip(),
                    position=1,
                )
                for plan in batch.planned
                for kind, normalized, raw in (
                    ("phone", plan.submitted.identifiers.phone, plan.submitted.phone_raw),
                    ("email", plan.submitted.identifiers.email, plan.submitted.email_raw),
                )
                if normalized
            ]
        )
        for plan in batch.planned:
            record(
                org=org,
                actor=audit_actor(actor),
                action=AuditAction.CUSTOMER_CREATED,
                subject_type="customer",
                subject_id=plan.customer.pk,
                subject_label=plan.customer.mid,
                context={"identifiers": _submitted_kinds(plan.submitted)},
            )


def _record_batch_conflicts(actor: Actor, batch: _Batch, source: str) -> list[RefOutcome]:
    """The batch's conflicts, each recorded (or found open) in its own transaction once
    the customers they name exist; a disagreement the batch repeats is looked up once."""
    outcomes = list(batch.outcomes)
    recorded: dict[tuple[str | None, str | None, tuple[uuid.UUID, ...]], IdentityConflict] = {}
    for index, pending in batch.conflicts.items():
        key = (
            pending.submitted.identifiers.phone,
            pending.submitted.identifiers.email,
            tuple(sorted(customer.pk for customer in pending.candidates)),
        )
        if key not in recorded:
            recorded[key] = _record_conflict(actor, pending.submitted, pending.candidates, source)
        outcomes[index] = RefOutcome("conflict", conflict=recorded[key])
    return outcomes


@transaction.atomic
def update_customer(
    *,
    actor: Membership,
    customer: Customer,
    full_name: str | None = None,
    address: str | None = None,
) -> Customer:
    """The customer's new name or address, and an event that says which changed (never
    to what), computed against the row read again under its lock; a request that
    changes nothing writes nothing."""
    require(actor, Permission.COMMUNICATIONS_INGEST)
    requested = {
        field: value.strip()
        for field, value in (("full_name", full_name), ("address", address))
        if value is not None
    }
    locked = Customer.objects.select_for_update(no_key=True).get(pk=customer.pk)
    before = {"full_name": locked.full_name, "address": locked.address}
    changes = changes_between(before, {**before, **requested}, pii=PII_FIELDS)
    if not changes:
        return locked
    for field in changes:
        setattr(locked, field, requested[field])
    locked.save(update_fields=[*changes, "updated_at"])
    record(
        org=locked.org,
        actor=audit_actor(actor),
        action=AuditAction.CUSTOMER_UPDATED,
        subject_type="customer",
        subject_id=locked.pk,
        subject_label=locked.mid,
        changes=changes,
    )
    return locked


def add_identifier(
    *, actor: Membership, customer: Customer, kind: str, value: str
) -> CustomerIdentifier:
    """Add a phone or an email to a stored customer, at its lowest free position.

    Refused when a customer (another one or this one) already holds the value, or when
    this one keeps five of the kind. A value another request stores between the lookup
    and the insert is refused the same way, never with a 500.
    """
    require(actor, Permission.COMMUNICATIONS_INGEST)
    normalized = _normalized_identifier(customer.org, kind, value)
    try:
        return _add_identifier(actor, customer, kind, normalized, value)
    except IntegrityError as exc:
        if violated_constraint(exc) != IDENTIFIER_TAKEN:
            raise
    # Another request stored this value after this attempt looked it up. The attempt
    # rolled back, so looking once more finds who holds it and refuses accordingly.
    return _add_identifier(actor, customer, kind, normalized, value)


def _normalized_identifier(org: Organization, kind: str, value: str) -> str:
    if kind == "phone":
        normalized = normalize_phone(value, region=org.default_region)
    elif kind == "email":
        normalized = normalize_email(value)
    else:
        raise InvalidInputError(f"Unknown identifier kind {kind!r}")
    if normalized is None:
        problem = f"is not a valid {_KIND_NOUNS[kind]}"  # never the value: a phone or an email
        raise InvalidInputError(f"The value {problem}", fields=[FieldError("value", problem)])
    return normalized


@transaction.atomic
def _add_identifier(
    actor: Membership, customer: Customer, kind: str, normalized: str, value: str
) -> CustomerIdentifier:
    """One attempt, holding the customer's row until it commits: requests adding to the
    same customer take turns, so each sees the positions taken before it."""
    if not Customer.objects.select_for_update().filter(pk=customer.pk).exists():
        raise NotFoundError("Customer not found")
    owner = selectors.owner_of_identifier(customer.org, kind, normalized)
    if owner is not None and owner.pk != customer.pk:
        raise ConflictError(f"That {kind} already belongs to {owner.mid}")
    if owner is not None:
        raise ConflictError(f"That {kind} is already on this customer")
    stored = store_identifier(customer, kind, normalized, value)
    if stored is None:
        raise ConflictError(f"A customer keeps at most {MAX_IDENTIFIERS_PER_KIND} {kind}s")
    record(
        org=customer.org,
        actor=audit_actor(actor),
        action=AuditAction.IDENTIFIER_ADDED,
        subject_type="customer",
        subject_id=customer.pk,
        subject_label=customer.mid,
        context={"kind": kind, "position": stored.position},  # never the value
    )
    return stored


# ---- resolving conflicts and merging customers (ADR-0022) -------------------------------


def resolve_conflict(
    *, actor: Membership, conflict: IdentityConflict, verdict: str, survivor: Customer | None
) -> IdentityConflict:
    """The conflict resolved once, inside the caller's transaction (the review's, which
    also writes the review and its audit event): its row is locked, so two reviewers
    resolving at once leave one verdict and the other a 409. `resolution` is a fixed
    summary of the verdict; the reviewer's note stays on the review, which only
    sessions read."""
    locked = (
        IdentityConflict.objects.for_org(actor.org)
        .select_for_update(of=("self",))
        .get(pk=conflict.pk)
    )
    if locked.status != ConflictStatus.OPEN:
        raise ConflictAlreadyResolvedError("This conflict was already resolved; reload")
    locked.status = ConflictStatus.RESOLVED
    locked.verdict = verdict
    locked.survivor = survivor
    locked.resolution = resolution_summary(verdict, survivor.mid if survivor else None)
    locked.resolved_by = actor.user
    locked.resolved_at = timezone.now()
    locked.save(
        update_fields=[
            "status",
            "verdict",
            "survivor",
            "resolution",
            "resolved_by",
            "resolved_at",
            "updated_at",
        ]
    )
    return locked


# What runs inside a merge's transaction after the redirection is written, under both
# customers' locks: the decisions slice's re-fusion of the merge group's windowed
# decisions (ADR-0035), connected at start-up (`decisions.apps`), since `customers` sits
# below `decisions`. Given the organization, the survivor and the customers merged away
# (the merged one and those re-pointed from it); answers the ids of the versions it wrote.
type MergeReceiver = Callable[[uuid.UUID, Customer, list[uuid.UUID]], list[uuid.UUID]]
_merge_receiver: list[MergeReceiver] = []


def connect_merge_receiver(receiver: MergeReceiver) -> None:
    """The decisions slice's receiver, connected at start-up, as the registry's readers
    are."""
    _merge_receiver[:] = [receiver]


def merge_customers(
    *, actor: Membership, survivor_mid: str, merged_mid: str, conflict_id: uuid.UUID, note: str = ""
) -> Customer:
    """Merge one customer into another by redirection (ADR-0017), on the strength of a
    conflict resolved as the same customer that names both and this survivor.

    Nothing moves: `merged_into` is set on the merged customer, customers already
    merged into it are re-pointed at the survivor (merges stay flat), open conflicts
    whose candidates now share one effective customer are resolved by the merge, and
    the `CustomerMerge` record and the audit event are written in the same
    transaction. Both customer rows are locked in primary-key order (`FOR NO KEY
    UPDATE`, as decision writers lock the effective customer), so two merges of one
    pair take turns and the second finds the first's redirection and is refused. Under
    those locks the connected receiver fuses the merge group's windowed decisions again
    (ADR-0035), taking no other lock.
    """
    require(actor, Permission.CUSTOMERS_MERGE)
    note = note.strip()
    if len(note) > MERGE_NOTE_MAX_CHARS:
        problem = f"is at most {MERGE_NOTE_MAX_CHARS} characters"
        raise InvalidInputError(f"The note {problem}", fields=[FieldError("note", problem)])
    org = actor.org
    survivor = selectors.customer_or_404(org, survivor_mid)
    merged = selectors.customer_or_404(org, merged_mid)
    conflict = selectors.conflict_or_404(org, conflict_id)
    _refuse_unless_mergeable(survivor, merged, conflict)
    with transaction.atomic():
        locked: dict[uuid.UUID, Customer] = {}
        for pk in sorted([survivor.pk, merged.pk]):
            row = Customer.objects.for_org(org).select_for_update(no_key=True).get(pk=pk)
            # Checked as soon as each row is held: a customer merged meanwhile is refused
            # before this merge waits on anything else, so merges never wait in a cycle.
            if row.merged_into_id is not None:
                raise AlreadyMergedError("One of the customers was merged meanwhile; reload")
            locked[pk] = row
        locked_survivor, locked_merged = locked[survivor.pk], locked[merged.pk]
        now = timezone.now()
        members = list(
            Customer.objects.for_org(org)
            .select_for_update(no_key=True)
            .filter(merged_into=locked_merged)
            .values_list("pk", flat=True)
        )
        pointing = flattening_map(locked_survivor.pk, locked_merged.pk, members)
        Customer.objects.filter(pk__in=members).update(merged_into=locked_survivor, updated_at=now)
        locked_merged.merged_into = locked_survivor
        locked_merged.merged_at = now
        locked_merged.save(update_fields=["merged_into", "merged_at", "updated_at"])
        # Still under both rows' locks: the pair's windowed decisions read the merged
        # customer's evidence before anyone reads the pair again (ADR-0035).
        fused = [
            decision_id
            for receiver in _merge_receiver
            for decision_id in receiver(org.pk, locked_survivor, [locked_merged.pk, *members])
        ]
        merge = CustomerMerge.objects.create(
            org=org,
            survivor=locked_survivor,
            merged=locked_merged,
            conflict=conflict,
            actor=actor.user,
            note=note,
            flattened_ids=[str(member) for member in members],
        )
        collapsed = _resolve_collapsed_conflicts(actor, locked_survivor, pointing, merge)
        record(
            org=org,
            actor=audit_actor(actor),
            action=AuditAction.CUSTOMER_MERGED,
            subject_type="customer",
            subject_id=locked_survivor.pk,
            subject_label=locked_survivor.mid,
            context={
                "merge_id": str(merge.pk),
                "merged_customer_id": str(locked_merged.pk),
                "merged_mid": locked_merged.mid,
                "conflict_id": str(conflict.pk),
                "flattened_customer_ids": [str(member) for member in members],
                "auto_resolved_conflict_ids": [str(pk) for pk in collapsed],
                # The windowed versions the merge's re-fusion wrote (ADR-0035): ids only.
                "fused_decision_ids": [str(pk) for pk in fused],
            },
        )
    return selectors.customer_or_404(org, locked_survivor.mid)


def _refuse_unless_mergeable(
    survivor: Customer, merged: Customer, conflict: IdentityConflict
) -> None:
    """The merge rules' answer as the API's refusals."""
    refusal = merge_refusal(
        survivor=MergeCandidate(survivor.mid, survivor.merged_into_mid),
        merged=MergeCandidate(merged.mid, merged.merged_into_mid),
        conflict=ConflictFacts(
            conflict.status,
            conflict.verdict,
            conflict.survivor_mid,
            conflict.effective_candidate_mids,  # a candidate merged since names its survivor
        ),
    )
    if refusal is None:
        return
    if refusal == MergeRefusal.SAME_CUSTOMER:
        problem = "is the survivor itself"
        raise InvalidInputError(
            f"The merged customer {problem}", fields=[FieldError("merged_mid", problem)]
        )
    if refusal == MergeRefusal.CONFLICT_NOT_RESOLVED:
        raise ConflictNotResolvedError(
            "The conflict must be resolved as the same customer before a merge"
        )
    if refusal == MergeRefusal.CONFLICT_NAMES_OTHERS:
        problem = "does not name these two customers with this survivor"
        raise InvalidInputError(
            f"The conflict {problem}", fields=[FieldError("conflict_id", problem)]
        )
    raise AlreadyMergedError("One of the customers was already merged")


def _resolve_collapsed_conflicts(
    actor: Membership,
    survivor: Customer,
    pointing: dict[uuid.UUID, uuid.UUID],
    merge: CustomerMerge,
) -> list[uuid.UUID]:
    """Open conflicts whose candidates are all one effective customer after the merge
    are resolved by it, each with its own event and without a review: nobody judged
    them, the merge settled them."""
    org = actor.org
    group = set(pointing) | {survivor.pk}
    candidates_of: dict[uuid.UUID, set[uuid.UUID]] = {}
    for conflict_id, customer_id, merged_into_id in (
        IdentityConflict.candidate_customers.through.objects.filter(
            identityconflict__org=org,
            identityconflict__status=ConflictStatus.OPEN,
            identityconflict__candidate_customers__in=group,
        )
        .values_list("identityconflict_id", "customer_id", "customer__merged_into_id")
        .distinct()
    ):
        effective = pointing.get(customer_id, merged_into_id or customer_id)
        candidates_of.setdefault(conflict_id, set()).add(effective)
    collapsed = sorted(pk for pk, effective in candidates_of.items() if len(effective) == 1)
    if not collapsed:
        return []
    now = timezone.now()
    resolved: list[uuid.UUID] = []
    # Locked, in primary-key order, and still open: a verdict a reviewer is recording at
    # this moment holds the conflict's lock, and once it commits the row is no longer
    # open and is left as the reviewer decided.
    for conflict in (
        IdentityConflict.objects.for_org(org)
        .select_for_update(of=("self",))
        .filter(pk__in=collapsed, status=ConflictStatus.OPEN)
        .order_by("pk")
    ):
        resolved.append(conflict.pk)
        conflict.status = ConflictStatus.RESOLVED
        conflict.verdict = ConflictVerdict.SAME_CUSTOMER.value
        conflict.survivor = survivor
        conflict.resolution = f"resolved by merge into {survivor.mid}"
        conflict.resolved_by = actor.user
        conflict.resolved_at = now
        conflict.save(
            update_fields=[
                "status",
                "verdict",
                "survivor",
                "resolution",
                "resolved_by",
                "resolved_at",
                "updated_at",
            ]
        )
        record(
            org=org,
            actor=audit_actor(actor),
            action=AuditAction.IDENTITY_CONFLICT_AUTO_RESOLVED,
            subject_type="identity_conflict",
            subject_id=conflict.pk,
            subject_label=survivor.mid,
            context={"merge_id": str(merge.pk), "survivor_customer_id": str(survivor.pk)},
        )
    return resolved


# ---- retention (ADR-0024) ---------------------------------------------------------------------

REDACTED_SUBMISSION: dict[str, object] = {"redacted": True}


def redact_resolved_conflicts(
    org: Organization, *, before: datetime, now: datetime, batch: int
) -> int:
    """Up to `batch` resolved conflicts recorded before `before` lose their submitted
    values (`submitted` becomes `{"redacted": true}`, `submitted_redacted_at` is set),
    in the caller's transaction, each row locked and skipped when another run holds
    it. Open conflicts keep theirs for review; the fingerprint keeps the dedupe working.
    Returns how many rows changed."""
    ids = list(
        selectors.redactable_conflicts(org, before=before)
        .select_for_update(skip_locked=True)
        .order_by("created_at", "id")
        .values_list("pk", flat=True)[:batch]
    )
    if not ids:
        return 0
    IdentityConflict.objects.filter(pk__in=ids).update(
        submitted=REDACTED_SUBMISSION, submitted_redacted_at=now, updated_at=now
    )
    return len(ids)
