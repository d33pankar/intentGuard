"""A retry of failed scoring locks the communications it reopens in the order of their
ids (`communications.services.recovery._reopen_scoring`): two retries over overlapping
communications, or a retry and any other writer that locks several in that order, take
turns instead of waiting for each other in a circle (the review of slice 4.9)."""

from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import retry_failed_scoring
from intentguard.orgs.models import Membership
from support.annotation import CALLS, calls

pytestmark = pytest.mark.django_db


def test_a_retry_locks_the_failed_communications_in_the_order_of_their_ids(
    owner: Membership, product: Product
) -> None:
    made = calls(owner, CALLS[:3])
    Communication.objects.filter(pk__in=[c.pk for c in made]).update(status="failed")

    with CaptureQueriesContext(connection) as captured:
        assert retry_failed_scoring(org=owner.org) == {owner.org_id: 3}

    [locking] = [q["sql"] for q in captured.captured_queries if "FOR UPDATE" in q["sql"]]
    # It selects the ids alone and orders by them (Django names the first column `1`).
    assert locking.startswith('SELECT "communications_communication"."id" AS "pk" FROM'), locking
    assert " ORDER BY 1 ASC FOR UPDATE" in locking or (
        ' ORDER BY "communications_communication"."id" ASC FOR UPDATE' in locking
    ), locking
    assert set(Communication.objects.values_list("status", flat=True)) == {"pending"}
