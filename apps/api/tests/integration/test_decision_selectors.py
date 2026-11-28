"""Decision payloads read the policy version and the author's email through model
properties, so the selectors load `policy` and `created_by` with the row: a list
page costs no query per decision."""

from __future__ import annotations

import pytest
from pytest_django import DjangoAssertNumQueries

from intentguard.accounts.models import User
from intentguard.catalog.models import Product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.dashboard import selectors as dashboard_selectors
from intentguard.decisions.selectors import communication_detail, decisions_of
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership
from intentguard.reviews.services import record_review

pytestmark = pytest.mark.django_db


def test_payloads_read_policy_version_and_author_without_further_queries(
    owner: Membership,
    product: Product,
    user: User,
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, send me the details", product_code="gold-card", phone="9000000001"
        ),
    ).communication
    engine = process_communication(communication.pk).decision
    assert engine is not None
    # A human version with an author: the owner overrides the engine.
    human = record_review(
        actor=owner,
        kind="override",
        decision_id=engine.pk,
        verdict="not_interested",
        label=None,
        note="overridden after a call-back from the customer",
    ).resulting_decision
    assert human is not None
    mid = engine.customer.mid

    rows = list(decisions_of(owner.org, customer_mid=mid))
    with django_assert_num_queries(0):
        assert [(r.version, r.author_display, r.policy_version, r.customer.mid) for r in rows] == [
            (2, user.email, 1, mid),
            (1, "Engine", 1, mid),
        ]
        assert [r.supersedes_id for r in rows] == [engine.pk, None]

    results = list(dashboard_selectors.results(owner.org))
    with django_assert_num_queries(0):
        assert [(r.pk, r.author_display, r.policy_version, r.customer.mid) for r in results] == [
            (human.pk, user.email, 1, mid)
        ]

    # The communication's newest version is the human one: it copied the inputs.
    detail = communication_detail(owner.org, communication.pk)
    with django_assert_num_queries(0):
        assert detail.decision is not None and detail.decision.pk == human.pk
        assert (detail.decision.author_display, detail.decision.policy_version) == (user.email, 1)
