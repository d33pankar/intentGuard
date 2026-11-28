import contextlib
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from django.db import IntegrityError, connection

from intentguard.audit.models import AuditEvent
from intentguard.core.db import sqlstate, violated_constraint
from intentguard.core.errors import ConflictError, DomainError, InvalidInputError, NotFoundError
from intentguard.customers import selectors as customer_selectors
from intentguard.customers import services as customer_services
from intentguard.customers.models import Customer, CustomerIdentifier, IdentityConflict
from intentguard.customers.services import (
    IdentityConflictError,
    Resolution,
    add_identifier,
    allocate_mid,
    resolve_customer,
    update_customer,
)
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization

pytestmark = pytest.mark.django_db

IDENTIFIER_TAKEN = "uniq_identifier_org_kind_value"


def _stale_lookups(monkeypatch: pytest.MonkeyPatch, *, misses: int) -> list[str]:
    """The first `misses` owner lookups find nothing, like a request that read before
    another request committed the same identifier. Returns the kinds looked up."""
    real = customer_selectors.owner_of_identifier
    calls: list[str] = []

    def lookup(org: Organization, kind: str, value_normalized: str) -> Customer | None:
        calls.append(kind)
        return None if len(calls) <= misses else real(org, kind, value_normalized)

    monkeypatch.setattr(customer_selectors, "owner_of_identifier", lookup)
    return calls


def test_new_customer_gets_a_system_mid_and_identifiers(owner: Membership) -> None:
    r = resolve_customer(
        actor=owner,
        phone="+91 98765 43210",
        email="A@Example.com",
        full_name=" Asha ",
        address="Patna",
    )
    assert r.status == "new"
    assert r.customer.mid == "MID-000001" and r.customer.full_name == "Asha"
    assert sorted((i.kind, i.value_normalized) for i in r.customer.identifiers.all()) == [
        ("email", "a@example.com"),
        ("phone", "+919876543210"),
    ]


def test_exact_phone_or_email_matches_existing_customer(owner: Membership) -> None:
    first = resolve_customer(actor=owner, phone="9876543210", email="x@example.com").customer
    by_phone = resolve_customer(actor=owner, phone="98765-43210", full_name="ignored")
    by_email = resolve_customer(actor=owner, email="X@EXAMPLE.COM")
    assert by_phone.status == by_email.status == "matched"
    assert by_phone.customer.pk == by_email.customer.pk == first.pk
    assert Customer.objects.count() == 1  # matched records are left untouched


def test_conflict_is_recorded_and_refused(owner: Membership) -> None:
    a = resolve_customer(actor=owner, phone="1111111111").customer
    b = resolve_customer(actor=owner, email="b@example.com").customer
    with pytest.raises(IdentityConflictError) as exc:
        resolve_customer(actor=owner, phone="1111111111", email="b@example.com", full_name="Who?")
    conflict = exc.value.conflict
    assert exc.value.status == 409 and exc.value.code == "identity_conflict"
    assert {c.pk for c in conflict.candidate_customers.all()} == {a.pk, b.pk}
    assert IdentityConflict.objects.count() == 1 and Customer.objects.count() == 2


def test_validation(owner: Membership) -> None:
    with pytest.raises(InvalidInputError):
        resolve_customer(actor=owner)
    with pytest.raises(InvalidInputError):
        resolve_customer(actor=owner, phone="123")
    with pytest.raises(InvalidInputError):
        resolve_customer(actor=owner, email="nope")


def test_at_most_five_identifiers_per_kind(owner: Membership) -> None:
    customer = resolve_customer(actor=owner, phone="2000000001").customer
    for n in range(2, 6):
        add_identifier(actor=owner, customer=customer, kind="phone", value=f"200000000{n}")
    with pytest.raises(ConflictError):
        add_identifier(actor=owner, customer=customer, kind="phone", value="2000000006")
    assert CustomerIdentifier.objects.filter(customer=customer, kind="phone").count() == 5
    with pytest.raises(ConflictError):
        add_identifier(actor=owner, customer=customer, kind="phone", value="2000000001")
    other = resolve_customer(actor=owner, email="o@example.com").customer
    with pytest.raises(ConflictError):
        add_identifier(actor=owner, customer=other, kind="phone", value="2000000002")


def test_mids_are_per_organization(owner: Membership, org: Organization) -> None:
    other = create_organization(name="Other", slug="other", owner=owner.user)
    assert allocate_mid(org) == "MID-000001"
    assert allocate_mid(org) == "MID-000002"
    assert allocate_mid(other) == "MID-000001"


def test_phones_are_read_against_the_org_region(owner: Membership, org: Organization) -> None:
    org.default_region = "US"
    org.save(update_fields=["default_region"])
    owner.org.refresh_from_db()
    us = resolve_customer(actor=owner, phone="(555) 010-9999").customer
    assert us.identifiers.get(kind="phone").value_normalized == "+15550109999"
    # A number with its own country code ignores the region and still matches exactly.
    first = resolve_customer(actor=owner, phone="+91 98765 43210").customer
    again = resolve_customer(actor=owner, phone="+919876543210")
    assert again.status == "matched" and again.customer.pk == first.pk


def test_update_customer_is_atomic(owner: Membership, monkeypatch: pytest.MonkeyPatch) -> None:
    """A write that fails after the update (an audit row, from 2.1) takes the update with it."""
    customer = resolve_customer(actor=owner, phone="+91 98765 43210", full_name="Asha").customer
    save = Customer.save

    def save_then_fail(self: Customer, *args: Any, **kwargs: Any) -> None:
        save(self, *args, **kwargs)
        raise IntegrityError("a later write in the same transaction failed")

    monkeypatch.setattr(Customer, "save", save_then_fail)
    with pytest.raises(IntegrityError):
        update_customer(actor=owner, customer=customer, full_name="Renamed", address="Gaya")
    stored = Customer.objects.get(pk=customer.pk)
    assert (stored.full_name, stored.address) == ("Asha", "")


@pytest.mark.parametrize(
    ("first", "late"),
    [
        ({"phone": "+91 98765 43210"}, {"phone": "98765-43210"}),
        ({"email": "late@example.com"}, {"email": "LATE@example.com"}),
    ],
    ids=["phone", "email"],
)
def test_identifier_race_resolves_instead_of_500(
    owner: Membership,
    org: Organization,
    monkeypatch: pytest.MonkeyPatch,
    first: dict[str, str],
    late: dict[str, str],
) -> None:
    stored = resolve_customer(actor=owner, **first).customer
    lookups = _stale_lookups(monkeypatch, misses=1)  # so the NEW path meets it at the insert

    again = resolve_customer(actor=owner, full_name="Late", **late)

    assert again.status == "matched" and again.customer.pk == stored.pk
    assert len(lookups) == 2  # the stale attempt, then one more resolution
    assert Customer.objects.count() == 1 and CustomerIdentifier.objects.count() == 1
    # The failed attempt rolled back with its MID increment: no MID skipped, none reused.
    org.refresh_from_db()
    assert org.mid_sequence == 1
    assert resolve_customer(actor=owner, phone="+91 91234 56789").customer.mid == "MID-000002"


def test_identifier_race_can_resolve_to_a_conflict(
    owner: Membership, org: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    by_phone = resolve_customer(actor=owner, phone="+91 98765 43210").customer
    by_email = resolve_customer(actor=owner, email="late@example.com").customer
    _stale_lookups(monkeypatch, misses=2)  # both lookups of the first attempt are stale

    with pytest.raises(IdentityConflictError) as caught:
        resolve_customer(actor=owner, phone="98765 43210", email="late@example.com")

    candidates = {c.pk for c in caught.value.conflict.candidate_customers.all()}
    assert candidates == {by_phone.pk, by_email.pk}
    assert Customer.objects.count() == 2 and IdentityConflict.objects.count() == 1
    org.refresh_from_db()
    assert org.mid_sequence == 2


def test_identifier_race_is_retried_only_once(
    owner: Membership, org: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve_customer(actor=owner, phone="+91 98765 43210")
    lookups = _stale_lookups(monkeypatch, misses=10)  # every lookup is stale

    with pytest.raises(IntegrityError) as caught:
        resolve_customer(actor=owner, phone="98765 43210")

    assert violated_constraint(caught.value) == IDENTIFIER_TAKEN
    assert len(lookups) == 2
    assert Customer.objects.count() == 1
    org.refresh_from_db()
    assert org.mid_sequence == 1


def test_other_integrity_errors_are_not_retried(
    owner: Membership, org: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    Customer.objects.create(org=org, mid="MID-000001")  # a MID the sequence never counted
    lookups = _stale_lookups(monkeypatch, misses=0)

    with pytest.raises(IntegrityError) as caught:
        resolve_customer(actor=owner, phone="+91 98765 43210")

    assert violated_constraint(caught.value) == "uniq_customer_org_mid"
    assert len(lookups) == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_resolutions_of_a_new_phone_make_one_customer(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two requests both see the phone as new before either inserts it: one creates the
    customer, the other matches it, and neither fails."""
    real = customer_selectors.owner_of_identifier
    both_looked = threading.Barrier(2, timeout=10)
    seen = threading.local()
    lookups: list[str] = []

    def lookup_then_wait(org: Organization, kind: str, value_normalized: str) -> Customer | None:
        lookups.append(kind)
        found = real(org, kind, value_normalized)
        if not getattr(seen, "waited", False):
            seen.waited = True
            both_looked.wait()  # neither request inserts until both have looked
        return found

    monkeypatch.setattr(customer_selectors, "owner_of_identifier", lookup_then_wait)
    resolutions: list[Resolution] = []
    errors: list[BaseException] = []

    def request() -> None:
        try:
            actor = Membership.objects.select_related("org").get(pk=owner.pk)
            resolutions.append(resolve_customer(actor=actor, phone="+91 98765 43210"))
        except BaseException as exc:
            errors.append(exc)
        finally:
            connection.close()  # this thread's connection

    threads = [threading.Thread(target=request) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not any(thread.is_alive() for thread in threads)
    assert errors == []
    assert len(lookups) == 3  # the request that lost the insert resolved once more
    assert sorted(r.status for r in resolutions) == ["matched", "new"]
    assert len({r.customer.pk for r in resolutions}) == 1
    assert Customer.objects.count() == 1 and CustomerIdentifier.objects.count() == 1
    assert Organization.objects.get(pk=owner.org_id).mid_sequence == 1  # no MID skipped


# ---- adding an identifier while another request adds one ---------------------------------


def _problem(error: DomainError) -> tuple[object, ...]:
    """Everything the API builds the problem response from."""
    return (type(error), error.code, error.title, error.status, error.detail, error.fields)


def _add_refusal(owner: Membership, customer: Customer, value: str) -> ConflictError:
    with pytest.raises(ConflictError) as caught:
        add_identifier(actor=owner, customer=customer, kind="phone", value=value)
    return caught.value


@pytest.mark.parametrize("holder", ["another customer", "this customer"])
def test_an_identifier_stored_after_the_lookup_is_refused_like_a_held_one(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, holder: str
) -> None:
    """The value was stored between this request's lookup and its insert: the insert
    hits the unique constraint, and the refusal is the one the lookup gives for a held
    value (which depends on who holds it), not a 500."""
    stored = resolve_customer(actor=owner, phone="+91 98765 43210").customer
    customer = (
        stored
        if holder == "this customer"
        else resolve_customer(actor=owner, email="b@example.com").customer
    )
    held = _add_refusal(owner, customer, "98765-43210")
    lookups = _stale_lookups(monkeypatch, misses=1)

    raced = _add_refusal(owner, customer, "98765-43210")

    assert len(lookups) == 2  # the stale attempt, then one more
    assert _problem(raced) == _problem(held)
    phones = CustomerIdentifier.objects.filter(kind="phone")
    assert list(phones.values_list("customer", flat=True)) == [stored.pk]


def test_an_add_identifier_race_is_retried_only_once(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve_customer(actor=owner, phone="+91 98765 43210")
    other = resolve_customer(actor=owner, email="b@example.com").customer
    lookups = _stale_lookups(monkeypatch, misses=10)  # every lookup is stale

    with pytest.raises(IntegrityError) as caught:
        add_identifier(actor=owner, customer=other, kind="phone", value="98765 43210")

    assert violated_constraint(caught.value) == IDENTIFIER_TAKEN
    assert len(lookups) == 2
    assert not CustomerIdentifier.objects.filter(customer=other, kind="phone").exists()


def test_adding_to_a_customer_deleted_meanwhile_is_not_found(owner: Membership) -> None:
    customer = resolve_customer(actor=owner, phone="+91 98765 43210").customer
    Customer.objects.filter(pk=customer.pk).delete()
    with pytest.raises(NotFoundError, match="Customer not found"):
        add_identifier(actor=owner, customer=customer, kind="phone", value="+91 91234 56789")


def _hold_inserts(monkeypatch: pytest.MonkeyPatch, *, seconds: float) -> threading.Barrier:
    """Each identifier insert waits for the other request's insert, at most `seconds`.

    Two requests that both get through their reads meet at the insert and insert at
    once. A request that a lock holds back never gets there while the first one waits,
    so the barrier breaks and the first one goes on alone: a broken barrier shows that
    the second request could not read before the first one committed.
    """
    barrier = threading.Barrier(2, timeout=seconds)
    save = CustomerIdentifier.save

    def save_with_the_other(self: CustomerIdentifier, *args: Any, **kwargs: Any) -> None:
        with contextlib.suppress(threading.BrokenBarrierError):  # it cannot get here yet
            barrier.wait()
        save(self, *args, **kwargs)

    monkeypatch.setattr(CustomerIdentifier, "save", save_with_the_other)
    return barrier


def _add_phone(owner: Membership, customer_id: uuid.UUID, value: str) -> Callable[[], object]:
    """A request adding a phone, reading the member and the customer on its own connection."""

    def request() -> CustomerIdentifier:
        actor = Membership.objects.select_related("org").get(pk=owner.pk)
        customer = Customer.objects.get(pk=customer_id)
        return add_identifier(actor=actor, customer=customer, kind="phone", value=value)

    return request


def _at_once(*requests: Callable[[], object]) -> tuple[list[Any], list[BaseException]]:
    """Each request on its own thread and connection; what they returned and raised."""
    returned: list[Any] = []
    raised: list[BaseException] = []

    def run(request: Callable[[], object]) -> None:
        try:
            returned.append(request())
        except BaseException as exc:
            raised.append(exc)
        finally:
            connection.close()  # this thread's connection

    threads = [threading.Thread(target=run, args=(request,)) for request in requests]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads)
    return returned, raised


@pytest.mark.django_db(transaction=True)
def test_one_phone_added_to_two_customers_at_once_goes_to_one(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both requests look the phone up before either stores it (each holds only its own
    customer's row): one stores it, and the other is refused the way the lookup refuses
    a phone another customer holds, instead of a 500 on the value's unique constraint."""
    first = resolve_customer(actor=owner, email="a@example.com").customer
    second = resolve_customer(actor=owner, email="b@example.com").customer
    inserts = _hold_inserts(monkeypatch, seconds=10)

    stored, refused = _at_once(
        _add_phone(owner, first.pk, "+91 98765 43210"),
        _add_phone(owner, second.pk, "98765 43210"),
    )

    assert not inserts.broken  # both got through their reads: they inserted at once
    [identifier] = stored
    [error] = refused
    holder = Customer.objects.get(pk=identifier.customer_id)
    assert isinstance(error, ConflictError)
    assert error.detail == f"That phone already belongs to {holder.mid}"
    phones = CustomerIdentifier.objects.filter(kind="phone")
    assert list(phones.values_list("customer", flat=True)) == [holder.pk]
    loser = second if holder.pk == first.pk else first
    assert _problem(error) == _problem(_add_refusal(owner, loser, "98765 43210"))


@pytest.mark.django_db(transaction=True)
def test_two_phones_added_to_one_customer_at_once_take_the_next_positions(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The customer's row is locked before anything is read, so the second request
    counts the first one's phone and takes the next position, instead of the same
    position and a 500 on the position's unique constraint."""
    customer = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    inserts = _hold_inserts(monkeypatch, seconds=1)

    stored, refused = _at_once(
        _add_phone(owner, customer.pk, "+91 90000 00002"),
        _add_phone(owner, customer.pk, "+91 90000 00003"),
    )

    assert refused == []
    assert inserts.broken  # the second request read only after the first one committed
    assert len(stored) == 2
    positions = CustomerIdentifier.objects.filter(customer=customer, kind="phone")
    assert sorted(positions.values_list("position", flat=True)) == [1, 2, 3]
    assert positions.get(position=1).value_normalized == "+919000000001"


# ---- creating a customer while another request adds its phone to a stored one ------------

STEP_TIMEOUT = 10  # seconds a step waits for the other request before it fails


def _wait_until(what: str, ready: Callable[[], bool]) -> None:
    """Poll until `ready()` holds. A step that waits longer than STEP_TIMEOUT fails, so
    an interleaving that cannot happen ends the test instead of hanging it."""
    deadline = time.monotonic() + STEP_TIMEOUT
    while not ready():
        if time.monotonic() > deadline:
            raise TimeoutError(f"gave up waiting until {what}")
        time.sleep(0.01)


def _backend_pid() -> int:
    """The Postgres backend serving this thread's connection."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        row = cursor.fetchone()
    assert row is not None
    return int(row[0])


def _waits_for_a_lock(pid: int) -> bool:
    """Whether the backend `pid` is waiting for a lock that another backend holds."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT cardinality(pg_blocking_pids(%s)) > 0", [pid])
        row = cursor.fetchone()
    return bool(row and row[0])


def _each_on_its_thread(
    requests: dict[str, Callable[[], object]],
    pids: dict[str, int],
    done: dict[str, threading.Event],
) -> tuple[dict[str, object], dict[str, BaseException]]:
    """Each request on a thread named after it, with its own connection, started once
    every backend pid is in `pids`; `done[name]` is set when that request has ended.
    Returns what each request returned and raised, by name."""
    returned: dict[str, object] = {}
    raised: dict[str, BaseException] = {}
    started = threading.Barrier(len(requests), timeout=STEP_TIMEOUT)

    def run(name: str, request: Callable[[], object]) -> None:
        try:
            pids[name] = _backend_pid()
            started.wait()
            returned[name] = request()
        except BaseException as exc:
            raised[name] = exc
        finally:
            done[name].set()
            connection.close()  # this thread's connection

    threads = [threading.Thread(target=run, args=item, name=item[0]) for item in requests.items()]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads)
    return returned, raised


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "first_to_wait", ["create", "add"], ids=["the create waits first", "the add waits first"]
)
def test_a_customer_created_while_its_phone_is_added_to_another_does_not_deadlock(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, first_to_wait: str
) -> None:
    """One request creates a customer for a new phone while another adds that phone to a
    stored customer, and the add inserts it first. The create holds the organization's
    row from allocating the MID and meets the add's uncommitted phone, so it waits for
    the add; the add's commit checks its foreign key to the organization (Django makes
    foreign keys DEFERRABLE INITIALLY DEFERRED) with FOR KEY SHARE on that row. Under
    FOR UPDATE that check waited for the create, and Postgres killed whichever of the two
    began waiting first (SQLSTATE 40P01, a 500): the create, when it met the phone before
    the add committed, or the add, when its commit began first. Now the add commits, and
    the create meets the stored phone and matches the customer that holds it."""
    stored = resolve_customer(actor=owner, email="a@example.com").customer
    pids: dict[str, int] = {}
    done = {"create": threading.Event(), "add": threading.Event()}
    allocated, added = threading.Event(), threading.Event()
    allocate, save = customer_services.allocate_mid, CustomerIdentifier.save

    def allocate_and_tell(org: Organization) -> str:
        mid = allocate(org)
        allocated.set()  # the create holds the organization's row until it ends
        return mid

    def create_waits_on_the_phone() -> bool:
        return _waits_for_a_lock(pids["create"])

    def add_committed_or_waits() -> bool:
        return done["add"].is_set() or (added.is_set() and _waits_for_a_lock(pids["add"]))

    def insert_in_turn(self: CustomerIdentifier, *args: Any, **kwargs: Any) -> None:
        if threading.current_thread().name == "add":
            _wait_until("the create holds the organization's row", allocated.is_set)
            save(self, *args, **kwargs)
            added.set()
            if first_to_wait == "create":  # the add commits only once the create waits
                _wait_until("the create waits on the add's phone", create_waits_on_the_phone)
        elif first_to_wait == "create":
            _wait_until("the add inserted the phone", added.is_set)
            save(self, *args, **kwargs)
        else:  # the create inserts only once the add has committed or waits in its commit
            _wait_until("the add committed or waits on its commit", add_committed_or_waits)
            save(self, *args, **kwargs)

    def create() -> Resolution:
        actor = Membership.objects.select_related("org").get(pk=owner.pk)
        return resolve_customer(actor=actor, phone="+91 98765 43210")

    monkeypatch.setattr(customer_services, "allocate_mid", allocate_and_tell)
    monkeypatch.setattr(CustomerIdentifier, "save", insert_in_turn)
    returned, raised = _each_on_its_thread(
        {"create": create, "add": _add_phone(owner, stored.pk, "98765 43210")}, pids, done
    )

    escaped = {name: f"{type(exc).__name__} {sqlstate(exc)}" for name, exc in raised.items()}
    assert escaped == {}
    resolution, identifier = returned["create"], returned["add"]
    assert isinstance(resolution, Resolution) and isinstance(identifier, CustomerIdentifier)
    assert (resolution.status, resolution.customer.pk) == ("matched", stored.pk)
    assert identifier.customer_id == stored.pk
    assert list(Customer.objects.values_list("pk", flat=True)) == [stored.pk]
    phones = CustomerIdentifier.objects.filter(kind="phone")
    assert list(phones.values_list("customer", "value_normalized")) == [
        (stored.pk, "+919876543210")
    ]
    # The create's MID increment rolled back with its customer: none skipped.
    assert Organization.objects.get(pk=owner.org_id).mid_sequence == 1


# ---- positions after identifiers were removed or renumbered ------------------------------


def _customer_with_three_phones(owner: Membership) -> Customer:
    customer = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    for n in (2, 3):
        add_identifier(actor=owner, customer=customer, kind="phone", value=f"+91 90000 0000{n}")
    return customer


def _phones_by_position(customer: Customer) -> dict[int, str]:
    phones = CustomerIdentifier.objects.filter(customer=customer, kind="phone")
    return dict(phones.values_list("position", "value_normalized"))


def _remove(position: int) -> Callable[[Customer], None]:
    def edit(customer: Customer) -> None:
        CustomerIdentifier.objects.filter(
            customer=customer, kind="phone", position=position
        ).delete()

    return edit


def _renumber(position: int, to: int) -> Callable[[Customer], None]:
    def edit(customer: Customer) -> None:
        CustomerIdentifier.objects.filter(
            customer=customer, kind="phone", position=position
        ).update(position=to)

    return edit


# How the admin's inline once left a customer's phones (at positions 1, 2 and 3), and the
# position the next phone takes: the lowest one free.
GAPS: dict[str, tuple[Callable[[Customer], None], int]] = {
    "a middle one removed": (_remove(2), 2),
    "the first one removed": (_remove(1), 1),
    "the first one renumbered": (_renumber(1, to=4), 1),
    "the last one renumbered": (_renumber(3, to=5), 3),
}


@pytest.mark.parametrize(("edit", "free"), list(GAPS.values()), ids=list(GAPS))
def test_a_new_identifier_takes_the_lowest_free_position(
    owner: Membership, edit: Callable[[Customer], None], free: int
) -> None:
    customer = _customer_with_three_phones(owner)
    edit(customer)
    before = _phones_by_position(customer)

    added = add_identifier(actor=owner, customer=customer, kind="phone", value="+91 90000 00009")

    assert added.position == free
    assert _phones_by_position(customer) == {**before, free: "+919000000009"}


def test_every_gap_is_filled_before_a_sixth_identifier_is_refused(owner: Membership) -> None:
    customer = _customer_with_three_phones(owner)
    _remove(2)(customer)
    _renumber(3, to=5)(customer)  # phones at 1 and 5

    added = [
        add_identifier(actor=owner, customer=customer, kind="phone", value=f"+91 90000 0001{n}")
        for n in range(3)
    ]

    assert [identifier.position for identifier in added] == [2, 3, 4]
    assert sorted(_phones_by_position(customer)) == [1, 2, 3, 4, 5]
    with pytest.raises(ConflictError, match="at most 5 phones"):
        add_identifier(actor=owner, customer=customer, kind="phone", value="+91 90000 00019")
    # The other kind keeps its own positions.
    email = add_identifier(actor=owner, customer=customer, kind="email", value="a@example.com")
    assert email.position == 1


def test_a_repeated_conflict_reuses_the_open_one_and_writes_nothing(owner: Membership) -> None:
    """The same disagreeing phone and email submitted again (a replayed import, a retried
    form) name the conflict already open: no second conflict, no second event, and the
    first sighting's source stays."""
    resolve_customer(actor=owner, phone="+91 90000 00001")
    resolve_customer(actor=owner, email="asha@example.com")
    events_before = AuditEvent.objects.filter(action="identity_conflict.recorded").count()

    with pytest.raises(IdentityConflictError) as first:
        resolve_customer(actor=owner, phone="+91 90000 00001", email="asha@example.com")
    with pytest.raises(IdentityConflictError) as again:
        resolve_customer(
            actor=owner,
            phone="+91 90000 00001",
            email="asha@example.com",
            full_name="Another name",
            source="contact_attempt",
        )

    assert again.value.conflict == first.value.conflict
    assert first.value.conflict.source == "customer_form"
    assert first.value.instance == f"/api/v1/identity-conflicts/{first.value.conflict.pk}"
    assert IdentityConflict.objects.count() == 1
    assert (
        AuditEvent.objects.filter(action="identity_conflict.recorded").count() == events_before + 1
    )
    # Once resolved, the same disagreement may be recorded again as a new open conflict.
    IdentityConflict.objects.filter(pk=first.value.conflict.pk).update(status="resolved")
    with pytest.raises(IdentityConflictError) as third:
        resolve_customer(actor=owner, phone="+91 90000 00001", email="asha@example.com")
    assert third.value.conflict != first.value.conflict
    assert IdentityConflict.objects.filter(status="open").count() == 1


def test_the_backfill_computes_the_runtime_fingerprint() -> None:
    """`customers/0005` carries a copy of the recipe so that the migration never
    changes meaning; this pins the copy to `domain.identity.conflict_fingerprint`."""
    from importlib import import_module

    from intentguard.domain.identity import conflict_fingerprint

    backfill = import_module("intentguard.customers.migrations.0005_backfill_conflict_fingerprints")
    org, a, b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assert backfill._fingerprint(org, "+919876543210", "a@example.com", [b, a]) == (
        conflict_fingerprint(org, "+919876543210", "a@example.com", [a, b])
    )
    assert backfill._fingerprint(org, None, "a@example.com", [a]) == (
        conflict_fingerprint(org, None, "a@example.com", [a])
    )
