"""`catalog/0009_policy_fusion`, `decisions/0007_windows` and
`dashboard/0003_status_newest_window`, and `catalog/0010`, `decisions/0008` and
`dashboard/0004` after them, on a database that holds per-communication decisions,
both ways (ADR-0035).

Over existing rows (window `default` only: merged customers, several versions, a human
verdict) `decisions_current` v4 returns exactly v2's rows and the status view exactly
`0001`'s, and no existing row changes. While a windowed version exists, or a policy
version sets how windows fuse, the reverse is refused and nothing is dropped."""

from __future__ import annotations

import importlib
from typing import Any

import pytest
from django.apps import apps
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version, create_campaign
from intentguard.communications.services import IngestRequest, ingest
from intentguard.customers.models import Customer
from intentguard.decisions.models import Decision
from intentguard.decisions.selectors import producing_communication
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership
from intentguard.reviews.services import record_review
from support.db import db_fingerprint
from support.windows import deciding_per_communication

pytestmark = pytest.mark.django_db(transaction=True)

SLICE = ("catalog", "decisions", "dashboard")
BEFORE = (
    "0008_policy_finite_costs",
    "0006_decisioninput_score_kind",
    "0002_customercampaignstatus",
)
EXISTING = (
    "catalog_campaign",
    "catalog_policy",
    "communications_communication",
    "communications_assessment",
    "decisions_decision",
    "decisions_decisioninput",
)
# `decisions_decision` and the other tables apart: `0008`'s two columns come back empty.
KEPT = tuple(table for table in EXISTING if table != "decisions_decision")
DECISION_ROWS = (
    "SELECT id, created_at, updated_at, window_id, version, status, engine_resolution,"
    " to_stop, aggregate_score, reason, campaign_id, customer_id, org_id, policy_id, source,"
    " created_by_id, supersedes_id FROM decisions_decision ORDER BY id"
)
# The view's columns before the slice, as v2 has them.
V2_COLUMNS = (
    "id, created_at, updated_at, window_id, version, status, engine_resolution, to_stop, "
    "aggregate_score, reason, campaign_id, customer_id, decided_customer_id, org_id, "
    "policy_id, source, created_by_id, supersedes_id"
)


def _migrate(names: tuple[str, ...] | None) -> None:
    executor = MigrationExecutor(connection)
    leaves: list[tuple[str, str]] = executor.loader.graph.leaf_nodes()
    if names is not None:
        leaves = [node for node in leaves if node[0] not in SLICE] + list(
            zip(SLICE, names, strict=True)
        )
    executor.migrate(leaves)


def _query(sql: str) -> list[tuple[Any, ...]]:
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return [tuple(row) for row in cursor.fetchall()]


def _current_rows() -> list[tuple[Any, ...]]:
    return _query(f"SELECT {V2_COLUMNS} FROM decisions_current ORDER BY id")  # noqa: S608 - constant


def _producing() -> dict[Any, Any]:
    return dict(
        Decision.objects.annotate(named=producing_communication()).values_list("pk", "named")
    )


def _status_rows() -> list[tuple[Any, ...]]:
    return _query("SELECT * FROM customer_campaign_status ORDER BY id")


def _score(owner: Membership, text: str, phone: str, campaign: Campaign | None = None) -> Any:
    fields: dict[str, Any] = {"text": text, "phone": phone}
    if campaign is None:
        fields["product_code"] = "gold-card"
    else:
        fields["campaign_id"] = campaign.pk
    call = ingest(actor=owner, request=IngestRequest(**fields)).communication
    outcome = process_communication(call.pk)
    assert outcome.status == "scored"
    return outcome.decision


def _history(owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch) -> None:
    """Per-communication decisions of every kind the database held before the slice."""
    first = _score(owner, "Customer: Yes, please send me the details today.", "+91 98765 53001")
    _score(owner, "Customer: No thanks, I'm not interested. Stop calling me.", "+91 98765 53001")
    review = _score(owner, "Agent: Can you hear me? Customer: Yes.", "+91 98765 53002")
    record_review(
        actor=owner,
        kind="decide",
        decision_id=review.pk,
        verdict="not_interested",
        label="DISENGAGED",
        note="",
    )
    _score(owner, "Customer: Maybe later in the year, not now.", "+91 98765 53003")
    survivor = Customer.objects.get(pk=first.customer_id)
    merged = Customer.objects.get(identifiers__value_raw="+91 98765 53003")
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())
    # A campaign created monthly before the slice decided per communication too.
    monthly = create_campaign(actor=owner, product=product, name="Monthly", window_policy="monthly")
    with deciding_per_communication(monkeypatch):
        _score(owner, "Customer: Send me the brochure please.", "+91 98765 53004", monthly)


def test_v4_returns_exactly_v2s_rows_over_existing_data(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Back to v2 (`decisions/0006`) and forward to v4 (`0008`, through v3): the same
    rows, and the status view's are `0001`'s."""
    try:
        _history(owner, product, monkeypatch)
        rows_v3, status_v3 = _current_rows(), _status_rows()
        before = db_fingerprint(*KEPT)
        decisions_before = _query(DECISION_ROWS)
        producing = _producing()
        assert len(rows_v3) == 3  # two customers merged into one pair, a review, the monthly one

        _migrate(BEFORE)

        assert _query(
            "SELECT count(*) FROM information_schema.columns"
            " WHERE table_name = 'decisions_decision' AND column_name LIKE 'window_%'"
        ) == [(1,)]  # `window_id` alone
        assert _current_rows() == rows_v3
        assert _status_rows() == status_v3

        _migrate(None)

        assert _current_rows() == rows_v3 and _status_rows() == status_v3
        assert db_fingerprint(*KEPT) == before and _query(DECISION_ROWS) == decisions_before
        # A per-communication version names its one input, so `decisions/0008`'s
        # `scored_communication_id`, dropped and added again as null, loses nothing.
        assert _producing() == producing
        assert _query("SELECT count(*) FROM decisions_current WHERE window_start IS NOT NULL") == [
            (0,)
        ]
    finally:
        _migrate(None)


def test_the_reverse_is_refused_while_a_windowed_version_exists(
    owner: Membership, product: Product
) -> None:
    try:
        monthly = create_campaign(
            actor=owner, product=product, name="Monthly", window_policy="monthly"
        )
        decision = _score(
            owner, "Customer: Yes, please send me the details.", "+91 98765 53011", monthly
        )
        assert decision.window_id != "default"

        # The status view goes back first (it depends on `decisions/0007`): it refuses.
        with pytest.raises(RuntimeError, match="1 windowed version"):
            _migrate(("0009_policy_fusion", BEFORE[1], BEFORE[2]))
        # And so would `decisions/0007` itself.
        for name in ("0007_windows", "0008_window_provenance"):
            migration = importlib.import_module(f"intentguard.decisions.migrations.{name}")
            with pytest.raises(RuntimeError, match="1 windowed version"):
                migration.refuse_while_windowed(apps, None)

        assert _query("SELECT count(*) FROM decisions_decision WHERE window_end IS NOT NULL") == [
            (1,)
        ]
        assert _query("SELECT count(*) FROM decisions_current WHERE window_id <> 'default'") == [
            (1,)
        ]
    finally:
        _migrate(None)


def test_the_reverse_is_refused_while_a_policy_sets_how_windows_fuse(
    owner: Membership, product: Product
) -> None:
    try:
        campaign = Campaign.objects.get(product=product, is_default=True)
        add_policy_version(
            campaign=campaign, created_by=owner.user, expected_channels=["call", "email"]
        )

        with pytest.raises(RuntimeError, match="1 policy version"):
            _migrate(BEFORE)

        assert _query("SELECT count(*) FROM catalog_policy WHERE expected_channels <> '[]'") == [
            (1,)
        ]
    finally:
        _migrate(None)
