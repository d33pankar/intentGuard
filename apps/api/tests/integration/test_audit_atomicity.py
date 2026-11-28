"""Audit events are written in the transaction of the change they record (ADR-0016).

An event never outlives a change that rolled back, and a change never commits without
its event: `record()` refuses to run outside a transaction.
"""

from __future__ import annotations

import uuid

import pytest
import structlog
from django.db import IntegrityError, transaction

from intentguard.audit.models import AuditEvent
from intentguard.audit.services import NotInTransactionError, record
from intentguard.catalog.models import Product
from intentguard.domain.audit import ActorKind, AuditAction, AuditActor
from intentguard.orgs.models import Organization

SYSTEM = AuditActor.system("test")


def _record(org: Organization, **overrides: object) -> AuditEvent:
    fields: dict[str, object] = {
        "org": org,
        "actor": SYSTEM,
        "action": AuditAction.PRODUCT_CREATED,
        "subject_type": "product",
        "subject_id": uuid.uuid7(),
        "subject_label": "gold-card",
    }
    return record(**(fields | overrides))  # type: ignore[arg-type]


@pytest.mark.django_db(transaction=True)
def test_record_outside_a_transaction_is_refused(org: Organization) -> None:
    with pytest.raises(NotInTransactionError):
        _record(org)
    assert not AuditEvent.objects.filter(subject_label="gold-card").exists()


@pytest.mark.django_db(transaction=True)
def test_an_error_after_record_rolls_back_the_change_and_its_event(org: Organization) -> None:
    class BoomError(Exception):
        pass

    with pytest.raises(BoomError), transaction.atomic():
        product = Product.objects.create(org=org, code="gold-card", name="Gold")
        _record(org, subject_id=product.pk)
        raise BoomError

    assert not Product.objects.filter(code="gold-card").exists()
    assert not AuditEvent.objects.filter(subject_label="gold-card").exists()


@pytest.mark.django_db
def test_record_stores_the_actor_snapshot_and_the_ids_bound_to_the_log_context(
    org: Organization,
) -> None:
    user_id = uuid.uuid7()
    actor = AuditActor(
        kind=ActorKind.MEMBER, user_id=user_id, display="owner@example.com", role="owner"
    )
    with (
        structlog.contextvars.bound_contextvars(request_id="req-1", job_id=42),
        transaction.atomic(),
    ):
        event = _record(
            org, actor=actor, changes={"name": {"before": "A", "after": "B"}}, context={"n": 1}
        )

    event.refresh_from_db()
    assert (event.actor_kind, event.actor_user_id, event.actor_api_key_id) == (
        "member",
        user_id,
        None,
    )
    assert (event.actor_display, event.actor_role) == ("owner@example.com", "owner")
    assert (event.request_id, event.job_id) == ("req-1", "42")
    assert event.changes == {"name": {"before": "A", "after": "B"}}
    assert event.context == {"n": 1}


@pytest.mark.django_db
def test_without_a_bound_request_or_job_the_ids_are_empty(org: Organization) -> None:
    with transaction.atomic():
        event = _record(org)

    assert (event.request_id, event.job_id) == ("", "")


@pytest.mark.django_db
def test_the_database_refuses_an_actor_of_the_wrong_shape(org: Organization) -> None:
    """`ck_auditevent_actor_shape` holds even for a row written without `record()`."""
    with pytest.raises(IntegrityError, match="ck_auditevent_actor_shape"), transaction.atomic():
        AuditEvent.objects.create(
            org=org,
            action=AuditAction.ORG_UPDATED.value,
            subject_type="organization",
            actor_kind=ActorKind.MEMBER.value,  # a member with no user
        )
