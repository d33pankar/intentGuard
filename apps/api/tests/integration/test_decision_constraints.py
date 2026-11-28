"""The database holds the decision and merge vocabularies (ADR-0017, ADR-0018).

`decisions_decision` accepts only the statuses, sources and resolutions the
domain defines, so `Not contacted`, which is derived from contact history, can
never be stored (EC3 in part); an engine row has no author, and a human row
names the version it supersedes. `customers_customer` never points a customer
at itself, and `merged_at` travels with `merged_into`.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.catalog.models import Product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core.db import violated_constraint
from intentguard.customers.models import Customer
from intentguard.decisions.models import Decision
from intentguard.decisions.services import process_communication
from intentguard.domain.fusion import AVAILABILITIES
from intentguard.orgs.models import Membership, Organization

pytestmark = pytest.mark.django_db


@pytest.fixture
def decision(owner: Membership, product: Product) -> Decision:
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, send me the details", product_code="gold-card", phone="9000000001"
        ),
    ).communication
    outcome = process_communication(communication.pk)
    assert outcome.decision is not None
    return outcome.decision


def _insert(model: type[Any], **fields: object) -> str | None:
    """The constraint the database named when refusing the row, or None when it took it
    (and the savepoint is rolled back either way)."""
    try:
        with transaction.atomic():
            model.objects.create(**fields)
            transaction.set_rollback(True)
    except IntegrityError as exc:
        return violated_constraint(exc)
    return None


def _version(decision: Decision, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "org": decision.org,
        "customer": decision.customer,
        "campaign": decision.campaign,
        "window_id": decision.window_id,
        "version": 99,
        "status": "DECIDED",
        "engine_resolution": "Interested",
        "to_stop": False,
        "aggregate_score": 0.9,
        "policy": decision.policy,
        "reason": "test",
    }
    row.update(overrides)
    return row


def test_not_contacted_is_never_stored(decision: Decision) -> None:
    refused = _insert(Decision, **_version(decision, engine_resolution="Not contacted"))
    assert refused == "ck_decision_resolution_vocabulary"


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"engine_resolution": "Maybe"}, "ck_decision_resolution_vocabulary"),
        ({"status": "PENDING"}, "ck_decision_status"),
        ({"source": "robot", "supersedes": "DECISION"}, "ck_decision_source"),
        ({"source": "engine", "created_by": "USER"}, "ck_decision_provenance"),
        ({"source": "review", "created_by": "USER", "supersedes": None}, "ck_decision_provenance"),
        (
            {"source": "override", "created_by": "USER", "supersedes": None},
            "ck_decision_provenance",
        ),
    ],
    ids=[
        "unknown resolution",
        "unknown status",
        "unknown source",
        "engine row with an author",
        "review without supersedes",
        "override without supersedes",
    ],
)
def test_the_checks_refuse_rows_outside_the_vocabulary(
    decision: Decision, user: User, overrides: dict[str, object], constraint: str
) -> None:
    rows = {"USER": user, "DECISION": decision}
    fields = {k: rows.get(v, v) if isinstance(v, str) else v for k, v in overrides.items()}
    assert _insert(Decision, **_version(decision, **fields)) == constraint


def test_the_checks_accept_engine_and_human_versions(decision: Decision, user: User) -> None:
    assert _insert(Decision, **_version(decision)) is None
    assert _insert(Decision, **_version(decision, status="REQUIRES_REVIEW")) is None
    human = _version(decision, source="review", created_by=user, supersedes=decision)
    assert _insert(Decision, **human) is None
    # The author is required by the service, not the database (an override may one day
    # come from an integration); the superseded version always is.
    assert _insert(Decision, **_version(decision, source="override", supersedes=decision)) is None
    # An engine version may name the one it follows; nothing writes that today.
    assert _insert(Decision, **_version(decision, supersedes=decision)) is None


def test_the_engine_default_source_is_in_the_database(decision: Decision) -> None:
    """A row inserted without a source, by raw SQL, an older build during a rolling deploy
    or a future migration, is an engine row: the default lives in the column, not only
    in the model."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_default FROM information_schema.columns"
            " WHERE table_schema = current_schema()"
            " AND table_name = 'decisions_decision' AND column_name = 'source'"
        )
        (column_default,) = cursor.fetchone() or (None,)
    assert column_default == "'engine'::character varying"
    with transaction.atomic():
        row = Decision.objects.create(**_version(decision))
        assert Decision.objects.filter(pk=row.pk).values_list("source", flat=True).get() == "engine"
        transaction.set_rollback(True)


def test_a_customer_is_never_merged_into_itself(org: Organization) -> None:
    customer = Customer.objects.create(org=org, mid="MID-000777")
    refused = _insert(
        Customer, org=org, mid="MID-000778", merged_into=customer, merged_at=timezone.now()
    )
    assert refused is None  # into another customer: fine
    with transaction.atomic():
        try:
            Customer.objects.filter(pk=customer.pk).update(
                merged_into=customer, merged_at=timezone.now()
            )
        except IntegrityError as exc:
            assert violated_constraint(exc) == "ck_customer_not_merged_into_self"
        else:  # pragma: no cover - the assertion below reports it
            pytest.fail("a customer was merged into itself")


def test_merged_at_travels_with_merged_into(org: Organization) -> None:
    survivor = Customer.objects.create(org=org, mid="MID-000777")
    assert (
        _insert(Customer, org=org, mid="MID-000778", merged_into=survivor, merged_at=None)
        == "ck_customer_merged_at_with_merged_into"
    )
    assert (
        _insert(Customer, org=org, mid="MID-000779", merged_into=None, merged_at=timezone.now())
        == "ck_customer_merged_at_with_merged_into"
    )


def test_an_inputs_availability_is_held_to_the_fusions_vocabulary() -> None:
    """`ck_decisioninput_availability` (`decisions/0008`) is `domain.fusion.AVAILABILITIES`."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname = 'ck_decisioninput_availability'"
        )
        (definition,) = cursor.fetchone() or ("",)
    assert set(re.findall(r"'([a-z_]+)'", definition)) == set(AVAILABILITIES)
