"""Read-side queries for customers, and the read-only half of identity resolution.

`normalized_identifiers` and `identify` are what `customers.services.resolve_customer`
does before its first write, and all that ingest's replay lookup does: one place
decides who a phone and an email name.

Merges redirect (ADR-0017): a merged customer's identifiers name the survivor
(`owner_of_identifier`), a MID resolves to it (`effective_customer`), lists hide
merged customers (`customers_of`), and the filters by MID on other slices' lists
cover the whole group (`merge_group_ids`). The effective customer is always
`merged_into` or the customer itself, because merges stay flat.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from django.db.models import Q, QuerySet

from intentguard.core.errors import FieldError, InvalidInputError, NotFoundError
from intentguard.customers.models import (
    ConflictStatus,
    Customer,
    CustomerIdentifier,
    IdentifierKind,
    IdentityConflict,
)
from intentguard.domain.identity import (
    MatchOutcome,
    decide_match,
    normalize_email,
    normalize_phone,
    phone_digits,
)
from intentguard.orgs.models import Organization

MIN_SEARCH_DIGITS = 3


@dataclass(frozen=True, slots=True)
class Identifiers:
    """A submission's phone (E.164) and email (lowercased); None where none was given."""

    phone: str | None
    email: str | None


@dataclass(frozen=True, slots=True)
class Identification:
    """Who a submission's identifiers name: the owner of each, and the decision."""

    outcome: MatchOutcome
    phone_owner: Customer | None = None
    email_owner: Customer | None = None

    @property
    def customer(self) -> Customer | None:
        """The customer the identifiers name, when they matched one."""
        if self.outcome != MatchOutcome.MATCHED:
            return None
        return self.phone_owner or self.email_owner

    @property
    def owners(self) -> list[Customer]:
        """The distinct customers holding one of the identifiers: two on a conflict."""
        held = [owner for owner in (self.phone_owner, self.email_owner) if owner is not None]
        return list(dict.fromkeys(held))


def normalized_identifiers(
    org: Organization, *, phone: str | None, email: str | None
) -> Identifiers:
    """The submitted phone, read against the organization's region, and email, in the
    forms identifiers are stored and matched in.

    A phone or email that was given but is not valid is refused with InvalidInputError,
    whose message never repeats it.
    """
    identifiers = Identifiers(
        phone=normalize_phone(phone, region=org.default_region), email=normalize_email(email)
    )
    if phone and identifiers.phone is None:
        problem = "is not a valid phone number"
        raise InvalidInputError(f"customer_phone {problem}", fields=[FieldError("phone", problem)])
    if email and identifiers.email is None:
        problem = "is not a valid email address"
        raise InvalidInputError(f"customer_email {problem}", fields=[FieldError("email", problem)])
    return identifiers


def identify(org: Organization, identifiers: Identifiers) -> Identification:
    """Who the identifiers name in the organization, found without writing anything:
    the owner of each (an exact match), combined by `decide_match`."""
    phone, email = identifiers.phone, identifiers.email
    phone_owner = owner_of_identifier(org, "phone", phone) if phone else None
    email_owner = owner_of_identifier(org, "email", email) if email else None
    return _identification(identifiers, phone_owner, email_owner)


def _identification(
    identifiers: Identifiers, phone_owner: Customer | None, email_owner: Customer | None
) -> Identification:
    decision = decide_match(
        phone=identifiers.phone,
        email=identifiers.email,
        phone_owner=phone_owner.pk if phone_owner else None,
        email_owner=email_owner.pk if email_owner else None,
    )
    return Identification(decision.outcome, phone_owner, email_owner)


@dataclass(frozen=True, slots=True)
class OwnerIndex:
    """Who holds a batch's phones, emails and MIDs, read once (one query per kind):
    each the effective customer, because a merged customer's identifiers and MID name
    its survivor. `identify` is `identify` against the index."""

    by_phone: dict[str, Customer]
    by_email: dict[str, Customer]
    by_mid: dict[str, Customer]

    def identify(self, identifiers: Identifiers) -> Identification:
        phone, email = identifiers.phone, identifiers.email
        phone_owner = self.by_phone.get(phone) if phone else None
        email_owner = self.by_email.get(email) if email else None
        return _identification(identifiers, phone_owner, email_owner)


def owner_index(
    org: Organization,
    *,
    phones: Iterable[str] = (),
    emails: Iterable[str] = (),
    mids: Iterable[str] = (),
) -> OwnerIndex:
    wanted = set(mids)
    by_mid = (
        {
            customer.mid: customer.merged_into or customer
            for customer in Customer.objects.for_org(org)
            .select_related("merged_into")
            .filter(mid__in=wanted)
        }
        if wanted
        else {}
    )
    return OwnerIndex(
        by_phone=_owners_of(org, "phone", set(phones)),
        by_email=_owners_of(org, "email", set(emails)),
        by_mid=by_mid,
    )


def _owners_of(org: Organization, kind: str, values: set[str]) -> dict[str, Customer]:
    if not values:
        return {}
    rows = (
        CustomerIdentifier.objects.for_org(org)
        .select_related("customer", "customer__merged_into")
        .filter(kind=kind, value_normalized__in=values)
    )
    return {row.value_normalized: row.customer.merged_into or row.customer for row in rows}


def customers_of(org: Organization, *, q: str | None = None) -> QuerySet[Customer]:
    """The organization's customers, merged ones left out: their identity lives on
    their survivor, which the list shows."""
    qs = (
        Customer.objects.for_org(org)
        .filter(merged_into__isnull=True)
        .prefetch_related("identifiers", "merged_customers")
    )
    if q:
        term = q.strip()
        cond = Q(mid__icontains=term) | Q(full_name__icontains=term)
        digits, email = phone_digits(term), normalize_email(term)
        if len(digits) >= MIN_SEARCH_DIGITS:
            cond |= Q(identifiers__kind="phone", identifiers__value_normalized__contains=digits)
        if email:
            cond |= Q(identifiers__kind="email", identifiers__value_normalized=email)
        else:
            cond |= Q(
                identifiers__kind="email", identifiers__value_normalized__icontains=term.lower()
            )
        qs = qs.filter(cond).distinct()
    return qs


def customer_or_404(org: Organization, mid: str) -> Customer:
    """The customer with this MID, merged or not (its detail says where it went)."""
    customer = (
        Customer.objects.for_org(org)
        .select_related("merged_into")
        .prefetch_related("identifiers", "merged_customers")
        .filter(mid=mid)
        .first()
    )
    if customer is None:
        raise NotFoundError("Customer not found")
    return customer


def effective_customer(org: Organization, mid: str) -> Customer:
    """The customer a MID names today: the one it was merged into, else itself. One hop
    is enough, because a survivor is never itself merged."""
    customer = customer_or_404(org, mid)
    return customer.merged_into or customer


def effective_customer_id(org: Organization | uuid.UUID, customer_id: uuid.UUID) -> uuid.UUID:
    """The effective customer's id, read from the database now (not from an instance
    that may predate a merge): what decision writers lock (ADR-0017)."""
    merged_into_id = (
        Customer.objects.for_org(org)
        .filter(pk=customer_id)
        .values_list("merged_into_id", flat=True)
        .get()
    )
    return merged_into_id or customer_id


def effective_ids(
    org: Organization | uuid.UUID, customer_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """`effective_customer_id` for many customers in one query: each id the
    organization holds, mapped to its effective customer's id (itself unless merged)."""
    rows = (
        Customer.objects.for_org(org)
        .filter(pk__in=list(customer_ids))
        .values_list("pk", "merged_into_id")
    )
    return {pk: merged_into_id or pk for pk, merged_into_id in rows}


def merge_group_ids(customer: Customer) -> list[uuid.UUID]:
    """The ids whose history the customer's effective customer gathers: the effective
    customer itself and every customer merged into it. One element when nobody was."""
    effective_id = customer.merged_into_id or customer.pk
    merged = (
        Customer.objects.for_org(customer.org_id)
        .filter(merged_into_id=effective_id)
        .values_list("pk", flat=True)
    )
    return [effective_id, *merged]


@dataclass(frozen=True, slots=True)
class MergeGroup:
    """A customer's merge group now: its effective customer and every id it gathers."""

    effective_id: uuid.UUID
    ids: tuple[uuid.UUID, ...]


def merge_group_of(org: Organization | uuid.UUID, customer_id: uuid.UUID) -> MergeGroup:
    """The merge group of the customer's effective customer, read now (a case's texts:
    slice 4.9); 404 when the customer is not the organization's."""
    row = Customer.objects.for_org(org).filter(pk=customer_id).values("merged_into_id").first()
    if row is None:
        raise NotFoundError("Customer not found")
    effective_id = row["merged_into_id"] or customer_id
    merged = (
        Customer.objects.for_org(org)
        .filter(merged_into_id=effective_id)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    return MergeGroup(effective_id=effective_id, ids=(effective_id, *merged))


def merge_groups_holding(
    org: Organization | uuid.UUID, customer_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Every customer of the merge groups these customers are in, mapped to its group's
    effective customer, in two queries: what a case item may name (the effective
    customer when it was added) for a communication of one of them."""
    effective = set(effective_ids(org, customer_ids).values())
    rows = (
        Customer.objects.for_org(org)
        .filter(Q(pk__in=list(effective)) | Q(merged_into_id__in=list(effective)))
        .values_list("pk", "merged_into_id")
    )
    return {pk: merged_into_id or pk for pk, merged_into_id in rows}


def merge_group_ids_of(org: Organization, mid: str) -> list[uuid.UUID]:
    """`merge_group_ids` for a MID, for the list filters: a MID nobody holds names an
    empty group, so the filter matches nothing instead of failing."""
    customer = Customer.objects.for_org(org).filter(mid=mid).first()
    return merge_group_ids(customer) if customer is not None else []


def owner_of_identifier(org: Organization, kind: str, value_normalized: str) -> Customer | None:
    """The effective customer holding the identifier: a merged customer's phone or
    email names its survivor."""
    row = (
        CustomerIdentifier.objects.for_org(org)
        .select_related("customer", "customer__merged_into")
        .filter(kind=kind, value_normalized=value_normalized)
        .first()
    )
    if row is None:
        return None
    return row.customer.merged_into or row.customer


# What a conflict's detail shows of each candidate: its identifiers and where it went.
_CONFLICT_RELATIONS = (
    "candidate_customers__identifiers",
    "candidate_customers__merged_into",
    "survivor",
)


def conflicts_of(org: Organization, *, status: str | None = "open") -> QuerySet[IdentityConflict]:
    qs = IdentityConflict.objects.for_org(org).prefetch_related(*_CONFLICT_RELATIONS)
    if status:
        qs = qs.filter(status=status)
    return qs


def open_conflict(org: Organization, fingerprint: str) -> IdentityConflict | None:
    """The open conflict recording this disagreement, if one is. The dedupe path needs
    the row alone (its id travels in the 409), so nothing is prefetched."""
    return (
        IdentityConflict.objects.for_org(org).filter(fingerprint=fingerprint, status="open").first()
    )


def remembered_conflict(org: Organization, fingerprint: str) -> IdentityConflict | None:
    """The newest resolved conflict of this disagreement whose verdict settles it
    (ADR-0022): `different_customers` (the two are not one person) or
    `same_customer` (they are, and a merge is the next step). A repeat names it and
    records nothing; `not_actionable` leaves the next repeat open for a new try."""
    return (
        IdentityConflict.objects.for_org(org)
        .filter(
            fingerprint=fingerprint,
            status="resolved",
            verdict__in=["different_customers", "same_customer"],
        )
        .order_by("-resolved_at", "-id")
        .first()
    )


def conflict_or_404(org: Organization, conflict_id: uuid.UUID) -> IdentityConflict:
    conflict = (
        IdentityConflict.objects.for_org(org)
        .prefetch_related(*_CONFLICT_RELATIONS)
        .filter(pk=conflict_id)
        .first()
    )
    if conflict is None:
        raise NotFoundError("Identity conflict not found")
    return conflict


def redactable_conflicts(org: Organization, *, before: datetime) -> QuerySet[IdentityConflict]:
    """Resolved conflicts recorded before `before` whose submitted values are still
    stored: what retention redacts (ADR-0024). Open conflicts keep theirs for review."""
    return (
        IdentityConflict.objects.for_org(org)
        .exclude(status=ConflictStatus.OPEN)
        .filter(created_at__lt=before, submitted_redacted_at__isnull=True)
    )


def identifier_values_many(
    org_id: uuid.UUID, customer_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[list[str], list[str]]]:
    """`identifier_values` of several customers in one query: each customer's phones and
    emails, a customer with none given empty lists."""
    wanted = set(customer_ids)
    found: dict[uuid.UUID, tuple[list[str], list[str]]] = {pk: ([], []) for pk in wanted}
    rows = CustomerIdentifier.objects.for_org(org_id).filter(customer_id__in=wanted)
    for customer_id, kind, raw, normalized in rows.values_list(
        "customer_id", "kind", "value_raw", "value_normalized"
    ):
        phones, emails = found[customer_id]
        target = phones if kind == IdentifierKind.PHONE else emails
        target.extend(value for value in (raw, normalized) if value)
    return found


def identifier_values(org_id: uuid.UUID, customer_id: uuid.UUID) -> tuple[list[str], list[str]]:
    """The customer's phones and emails as stored (raw and normalized), for masking what
    leaves for an LLM provider (ADR-0036): a number written as the matcher does not read
    it is masked all the same."""
    phones: list[str] = []
    emails: list[str] = []
    rows = CustomerIdentifier.objects.for_org(org_id).filter(customer_id=customer_id)
    for kind, raw, normalized in rows.values_list("kind", "value_raw", "value_normalized"):
        target = phones if kind == IdentifierKind.PHONE else emails
        target.extend(value for value in (raw, normalized) if value)
    return phones, emails
