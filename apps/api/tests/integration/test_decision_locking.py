"""Every writer of a decision version locks the effective customer (ADR-0017).

Versions are numbered per decided customer, but the lock that orders them is the
survivor's row, so writers for every customer of a merge group take turns, and a
merge (an UPDATE of the customer row, which takes the same lock) waits for them.
A merge that commits between the writer's first read of `merged_into` and its lock
is seen under the lock: the writer lets the stale row go and locks the new survivor,
once, so it never holds two customer rows. The lock is FOR NO KEY UPDATE, so a call
ingested for the customer meanwhile commits without waiting.
"""

from __future__ import annotations

import threading
import uuid
from typing import TYPE_CHECKING

import pytest
from django.db import OperationalError, connection, transaction
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, IngestResult, ingest
from intentguard.core.db import sqlstate
from intentguard.customers.models import Customer
from intentguard.customers.selectors import effective_customer_id
from intentguard.customers.services import resolve_customer
from intentguard.decisions import services
from intentguard.decisions.models import CurrentDecision, Decision
from intentguard.decisions.services import (
    MergeInProgressError,
    ProcessOutcome,
    process_communication,
)
from intentguard.orgs.models import Membership, Organization

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db(transaction=True)

LOCK_NOT_AVAILABLE = "55P03"
WAIT = 10.0
TEXT = "Customer: Call me back next quarter, maybe then."
ANOTHER_TEXT = "Customer: Another call; send me the brochure please."


def _pending_call(owner: Membership, customer: Customer) -> Communication:
    return ingest(
        actor=owner, request=IngestRequest(text=TEXT, product_code="gold-card", mid=customer.mid)
    ).communication


def _merge_now(merged_id: uuid.UUID, into_id: uuid.UUID) -> None:
    """Redirect a customer on another connection and commit, as a concurrent merge would."""

    def run() -> None:
        try:
            Customer.objects.filter(pk=merged_id).update(
                merged_into_id=into_id, merged_at=timezone.now()
            )
        finally:
            connection.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(WAIT)
    assert not thread.is_alive(), "the merge never committed"


def _probe(customer_id: uuid.UUID) -> str:
    """Whether another connection can take a decision writer's lock on the row now."""
    try:
        with transaction.atomic():
            Customer.objects.select_for_update(no_key=True, nowait=True).get(pk=customer_id)
    except OperationalError as exc:
        assert sqlstate(exc) == LOCK_NOT_AVAILABLE
        return "locked"
    return "free"


def _hold_with_the_lock_held(monkeypatch: pytest.MonkeyPatch, race: Race) -> None:
    """Hold the writer right after its customer lock, before it numbers the version."""
    next_version = services._next_version

    def hold(customer_id: uuid.UUID, campaign_id: uuid.UUID, window_id: str = "default") -> int:
        race.hold()
        return next_version(customer_id, campaign_id, window_id)

    monkeypatch.setattr(services, "_next_version", hold)


def test_engine_versions_carry_their_provenance(owner: Membership, product: Product) -> None:
    customer = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    outcome = process_communication(_pending_call(owner, customer).pk)

    decision = outcome.decision
    assert decision is not None
    assert decision.source == "engine" and decision.created_by_id is None
    assert decision.supersedes_id is None and decision.author_display == "Engine"
    assert decision.policy_version == 1


def test_a_writer_locks_the_survivor_not_the_decided_customer(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    survivor = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    merged = resolve_customer(actor=owner, phone="+91 90000 00002").customer
    pending = _pending_call(owner, merged)
    _merge_now(merged.pk, survivor.pk)
    _hold_with_the_lock_held(monkeypatch, race)

    scored, survivor_row, merged_row = race.run(
        lambda: process_communication(pending.pk),
        lambda: _probe(survivor.pk),
        lambda: _probe(merged.pk),
        in_turn=True,
    )

    assert (survivor_row, merged_row) == ("locked", "free")
    assert not isinstance(scored, BaseException), scored
    decision = Decision.objects.get(inputs__assessment__communication=pending)
    assert decision.customer_id == merged.pk and decision.version == 1
    (current,) = CurrentDecision.objects.for_org(owner.org)
    assert current.pk == decision.pk and current.customer_id == survivor.pk


def test_a_merge_between_the_read_and_the_lock_is_followed_and_the_stale_lock_let_go(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    survivor = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    customer = resolve_customer(actor=owner, phone="+91 90000 00002").customer
    pending = _pending_call(owner, customer)
    reads: list[uuid.UUID] = []

    def read_then_lose_a_race(org: Organization | uuid.UUID, customer_id: uuid.UUID) -> uuid.UUID:
        effective = effective_customer_id(org, customer_id)
        reads.append(effective)
        if len(reads) == 1:
            _merge_now(customer.pk, survivor.pk)  # commits before the writer takes its lock
        return effective

    monkeypatch.setattr(services, "effective_customer_id", read_then_lose_a_race)
    _hold_with_the_lock_held(monkeypatch, race)

    scored, stale_row, survivor_row = race.run(
        lambda: process_communication(pending.pk),
        lambda: _probe(customer.pk),
        lambda: _probe(survivor.pk),
        in_turn=True,
    )

    assert isinstance(scored, ProcessOutcome), scored
    # Read the customer; under its lock, read the survivor; under the survivor's lock, again.
    assert reads == [customer.pk, survivor.pk, survivor.pk]
    # The writer holds one customer row: the survivor's. The stale lock went with its savepoint.
    assert (stale_row, survivor_row) == ("free", "locked")
    decision = scored.decision
    assert decision is not None and decision.customer_id == customer.pk
    (current,) = CurrentDecision.objects.for_org(owner.org)
    assert current.pk == decision.pk and current.customer_id == survivor.pk


def test_a_merge_state_that_keeps_changing_is_refused_not_chased(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    second = resolve_customer(actor=owner, phone="+91 90000 00002").customer
    pending = _pending_call(owner, second)
    answers = iter([second.pk, first.pk, second.pk, first.pk])
    monkeypatch.setattr(services, "effective_customer_id", lambda org, customer_id: next(answers))

    with pytest.raises(MergeInProgressError):
        process_communication(pending.pk)

    assert Communication.objects.get(pk=pending.pk).status == "pending"
    assert not Decision.objects.exists()


def test_a_call_ingested_for_the_customer_commits_while_a_writer_holds_the_lock(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lock is FOR NO KEY UPDATE: the FOR KEY SHARE an ingest's commit takes on the
    customer row it references does not wait for the writer."""
    customer = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    pending = _pending_call(owner, customer)
    _hold_with_the_lock_held(monkeypatch, race)

    def ingest_another_call() -> object:
        member = Membership.objects.select_related("org", "user").get(pk=owner.pk)
        return ingest(
            actor=member,
            request=IngestRequest(text=ANOTHER_TEXT, product_code="gold-card", mid=customer.mid),
        )

    scored, ingested = race.run(
        lambda: process_communication(pending.pk), ingest_another_call, in_turn=True
    )

    assert isinstance(scored, ProcessOutcome), scored
    assert isinstance(ingested, IngestResult), ingested
    assert ingested.created and ingested.communication.customer_id == customer.pk
    assert race.lock_waits == 0  # the ingest never waited for the writer
    assert Communication.objects.filter(customer=customer).count() == 2
