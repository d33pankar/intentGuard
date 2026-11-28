from datetime import datetime
from typing import Any

import pytest
from django.db import DatabaseError, IntegrityError, transaction
from django.test import Client

from intentguard.audit.models import AuditEvent
from intentguard.catalog import services as catalog_services
from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.catalog.services import add_policy_version
from intentguard.core.errors import InvalidInputError
from intentguard.orgs.models import Membership

pytestmark = pytest.mark.django_db
JSON = "application/json"


def _stale_checks(monkeypatch: pytest.MonkeyPatch, check: str, *, misses: int) -> list[str]:
    """The first `misses` runs of the catalogue's existence `check` find nothing, like a
    request that checked before another request committed the same row. Returns one
    entry per run."""
    real = getattr(catalog_services, check)
    runs: list[str] = []

    def stale(*args: object, **kwargs: object) -> bool:
        runs.append(check)
        return False if len(runs) <= misses else bool(real(*args, **kwargs))

    monkeypatch.setattr(catalog_services, check, stale)
    return runs


def _product_with_campaigns(client: Client, code: str, *names: str) -> dict[str, dict[str, Any]]:
    """A new product with campaigns of these names beside its Default campaign: each of
    its campaigns as the API lists it, by name."""
    created = client.post("/api/v1/products", {"code": code, "name": code}, content_type=JSON)
    assert created.status_code == 201, created.json()
    product_id = created.json()["data"]["id"]
    for name in names:
        res = client.post(
            "/api/v1/campaigns", {"product_id": product_id, "name": name}, content_type=JSON
        )
        assert res.status_code == 201, res.json()
    listed = client.get(f"/api/v1/campaigns?product_id={product_id}").json()["data"]
    return {campaign["name"]: campaign for campaign in listed}


def _stored_campaigns() -> list[tuple[str, str, str, datetime]]:
    """Every campaign's product code, name, status and last update, as stored."""
    rows = Campaign.objects.order_by("product__code", "name")
    return list(rows.values_list("product__code", "name", "status", "updated_at"))


def test_product_creates_default_campaign_and_policy_v1(owner_client: Client) -> None:
    res = owner_client.post(
        "/api/v1/products", {"code": "gold-card", "name": "Gold Card"}, content_type=JSON
    )
    assert res.status_code == 201, res.json()
    product_id = res.json()["data"]["id"]
    campaigns = owner_client.get(f"/api/v1/campaigns?product_id={product_id}").json()["data"]
    assert (
        len(campaigns) == 1
        and campaigns[0]["is_default"] is True
        and campaigns[0]["name"] == "Default"
    )
    policies = owner_client.get(f"/api/v1/campaigns/{campaigns[0]['id']}/policies").json()["data"]
    assert [p["version"] for p in policies] == [1]
    assert (policies[0]["threshold"], policies[0]["review_low"], policies[0]["review_high"]) == (
        0.5,
        0.4,
        0.6,
    )
    # A review costs nothing by default, and the numbers were stated by hand (ADR-0033).
    assert (policies[0]["cost_review"], policies[0]["source_run_id"]) == (0.0, None)
    res = owner_client.post(
        "/api/v1/products", {"code": "gold-card", "name": "Dup"}, content_type=JSON
    )
    assert res.status_code == 409


def test_a_product_code_taken_after_the_check_is_the_same_409_not_a_500(
    owner_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another request created the code between this one's check and its insert: the
    insert hits uniq_product_org_code, the refusal is the taken-code one, and nothing is
    left half-written (no product without its Default campaign and first policy)."""
    body = {"code": "gold-card", "name": "Gold Card"}
    created = owner_client.post("/api/v1/products", body, content_type=JSON)
    assert created.status_code == 201, created.json()
    held = owner_client.post("/api/v1/products", body, content_type=JSON)
    runs = _stale_checks(monkeypatch, "_product_code_taken", misses=1)

    raced = owner_client.post("/api/v1/products", body, content_type=JSON)

    assert (held.status_code, raced.status_code) == (409, 409), raced.json()
    assert raced.json()["error"] == held.json()["error"]
    assert raced.json()["error"]["detail"] == "A product with code 'gold-card' already exists"
    assert len(runs) == 1  # the check missed, so the insert met the stored code
    [product] = Product.objects.all()
    [campaign] = Campaign.objects.all()
    assert (campaign.product_id, campaign.name, campaign.is_default) == (
        product.pk,
        "Default",
        True,
    )
    assert list(Policy.objects.values_list("campaign", "version")) == [(campaign.pk, 1)]


def test_a_campaign_name_taken_after_the_check_is_the_same_409_not_a_500(
    owner_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another request created the campaign between this one's check and its insert: the
    insert hits uniq_campaign_org_product_name, the refusal is the taken-name one, and
    nothing is left half-written (no campaign without its first policy version)."""
    product = owner_client.post(
        "/api/v1/products", {"code": "p4", "name": "P4"}, content_type=JSON
    ).json()["data"]
    body = {"product_id": product["id"], "name": "Q4 push"}
    created = owner_client.post("/api/v1/campaigns", body, content_type=JSON)
    assert created.status_code == 201, created.json()
    held = owner_client.post("/api/v1/campaigns", body, content_type=JSON)
    runs = _stale_checks(monkeypatch, "_campaign_name_taken", misses=1)

    raced = owner_client.post("/api/v1/campaigns", body, content_type=JSON)

    assert (held.status_code, raced.status_code) == (409, 409), raced.json()
    assert raced.json()["error"] == held.json()["error"]
    assert raced.json()["error"]["detail"] == "Campaign 'Q4 push' already exists for this product"
    assert len(runs) == 1  # the check missed, so the insert met the stored name
    campaigns = dict(Campaign.objects.values_list("name", "pk"))
    assert sorted(campaigns) == ["Default", "Q4 push"]
    policies = Policy.objects.values_list("campaign", "version")
    assert sorted(policies) == sorted((pk, 1) for pk in campaigns.values())


def test_renaming_a_campaign_to_a_name_its_product_has_is_the_creates_409(
    owner_client: Client,
) -> None:
    """Another campaign of the product, the Default one included, has the name: the
    rename is refused with the 409 that creating a campaign of that name gets, and
    nothing changes, not even the status sent with the name."""
    campaigns = _product_with_campaigns(owner_client, "p5", "Q3 push", "Q4 push")
    q3 = campaigns["Q3 push"]
    stored = _stored_campaigns()
    for taken in ("Default", "Q4 push"):
        renamed = owner_client.patch(
            f"/api/v1/campaigns/{q3['id']}", {"name": taken, "status": "paused"}, content_type=JSON
        )
        assert renamed.status_code == 409, renamed.json()
        created = owner_client.post(
            "/api/v1/campaigns", {"product_id": q3["product_id"], "name": taken}, content_type=JSON
        )
        assert created.status_code == 409, created.json()
        assert renamed.json()["error"] == created.json()["error"]
        detail = f"Campaign {taken!r} already exists for this product"
        assert renamed.json()["error"]["detail"] == detail
    assert _stored_campaigns() == stored


def test_renaming_a_campaign_to_its_own_name_or_a_free_one_is_a_200(
    owner_client: Client,
) -> None:
    """A campaign's own name is not taken by another campaign, and neither is a name that
    only a campaign of another product has."""
    campaigns = _product_with_campaigns(owner_client, "p6", "Q3 push")
    _product_with_campaigns(owner_client, "p7", "Q3 final")
    for campaign, name in (
        (campaigns["Default"], "Default"),
        (campaigns["Q3 push"], "Q3 push"),
        (campaigns["Q3 push"], "Q3 final"),
    ):
        res = owner_client.patch(
            f"/api/v1/campaigns/{campaign['id']}", {"name": name}, content_type=JSON
        )
        assert res.status_code == 200, res.json()
        assert res.json()["data"]["name"] == name
    stored = Campaign.objects.filter(product_id=campaigns["Q3 push"]["product_id"])
    assert sorted(stored.values_list("name", flat=True)) == ["Default", "Q3 final"]


def test_a_campaign_update_with_neither_field_is_a_200_that_writes_nothing(
    owner_client: Client,
) -> None:
    campaigns = _product_with_campaigns(owner_client, "p9", "Q3 push")
    stored = _stored_campaigns()

    res = owner_client.patch(
        f"/api/v1/campaigns/{campaigns['Q3 push']['id']}", {}, content_type=JSON
    )

    assert res.status_code == 200, res.json()
    assert res.json()["data"]["name"] == "Q3 push"
    assert _stored_campaigns() == stored


def test_a_campaign_name_taken_after_a_renames_check_is_the_same_409_not_a_500(
    owner_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another request gave the name to another campaign of the product between this
    rename's check and its update: the update hits uniq_campaign_org_product_name, the
    refusal is the taken-name one a create gets, and the campaign is left as it was, the
    status sent with the name included."""
    campaigns = _product_with_campaigns(owner_client, "p8", "Q3 push", "Q4 push")
    q3 = campaigns["Q3 push"]
    held = owner_client.post(
        "/api/v1/campaigns", {"product_id": q3["product_id"], "name": "Q4 push"}, content_type=JSON
    )
    stored = _stored_campaigns()
    runs = _stale_checks(monkeypatch, "_campaign_name_taken", misses=1)

    raced = owner_client.patch(
        f"/api/v1/campaigns/{q3['id']}", {"name": "Q4 push", "status": "paused"}, content_type=JSON
    )

    assert (held.status_code, raced.status_code) == (409, 409), raced.json()
    assert raced.json()["error"] == held.json()["error"]
    assert raced.json()["error"]["detail"] == "Campaign 'Q4 push' already exists for this product"
    assert len(runs) == 1  # the check missed, so the update met the stored name
    assert _stored_campaigns() == stored


def test_policy_versions_append_and_validate(owner_client: Client) -> None:
    product = owner_client.post(
        "/api/v1/products", {"code": "p1", "name": "P1"}, content_type=JSON
    ).json()["data"]
    campaign = owner_client.get(f"/api/v1/campaigns?product_id={product['id']}").json()["data"][0]
    url = f"/api/v1/campaigns/{campaign['id']}/policies"
    res = owner_client.post(
        url,
        {"threshold": 0.55, "review_low": 0.35, "review_high": 0.7, "note": "wider band"},
        content_type=JSON,
    )
    assert res.status_code == 201, res.json()
    assert res.json()["data"]["version"] == 2
    current = owner_client.get(f"{url}/current").json()["data"]
    assert current["version"] == 2 and current["note"] == "wider band"
    bad = owner_client.post(
        url, {"threshold": 0.3, "review_low": 0.4, "review_high": 0.6}, content_type=JSON
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_input"
    bad = owner_client.post(url, {"fusion": "magic"}, content_type=JSON)
    assert bad.status_code == 422
    # A review cost is 0 or more, stored with the version and shown with it.
    costly = owner_client.post(
        url, {"cost_false_stop": 5, "cost_review": 0.2}, content_type=JSON
    ).json()["data"]
    assert (costly["cost_false_stop"], costly["cost_review"], costly["source_run_id"]) == (
        5.0,
        0.2,
        None,
    )
    assert owner_client.get(f"{url}/current").json()["data"]["cost_review"] == 0.2
    bad = owner_client.post(url, {"cost_review": -0.1}, content_type=JSON)
    assert bad.status_code == 422
    # A run is named by its id; one that is no threshold run this organization may read
    # is refused, and nothing is written.
    bad = owner_client.post(url, {"source_run_id": "not-a-uuid"}, content_type=JSON)
    assert bad.status_code == 422
    bad = owner_client.post(
        url, {"source_run_id": "01a20000-0000-7000-8000-000000000000"}, content_type=JSON
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "policy_run_mismatch"
    assert [p["version"] for p in owner_client.get(url).json()["data"]] == [3, 2, 1]


def test_policies_cannot_be_updated_or_deleted(owner: Membership) -> None:
    from intentguard.catalog.services import create_product

    product = create_product(actor=owner, code="p2", name="P2")
    policy = Policy.objects.get(campaign__product=product)
    with pytest.raises(DatabaseError), transaction.atomic():
        Policy.objects.filter(pk=policy.pk).update(threshold=0.9)
    with pytest.raises(DatabaseError), transaction.atomic():
        policy.delete()
    assert Policy.objects.get(pk=policy.pk).threshold == 0.5


def test_campaigns_crud_and_permissions(owner_client: Client, analyst_client: Client) -> None:
    created = owner_client.post("/api/v1/products", {"code": "p3", "name": "P3"}, content_type=JSON)
    assert created.status_code == 201, created.json()
    product = created.json()["data"]
    res = owner_client.post(
        "/api/v1/campaigns",
        {"product_id": product["id"], "name": "Q4 push", "window_policy": "monthly"},
        content_type=JSON,
    )
    assert res.status_code == 201, res.json()
    campaign = res.json()["data"]
    assert campaign["window_policy"] == "monthly" and campaign["is_default"] is False
    assert (
        owner_client.patch(
            f"/api/v1/campaigns/{campaign['id']}", {"status": "paused"}, content_type=JSON
        ).json()["data"]["status"]
        == "paused"
    )
    assert (
        owner_client.patch(
            f"/api/v1/campaigns/{campaign['id']}", {"status": "weird"}, content_type=JSON
        ).status_code
        == 422
    )
    assert (
        owner_client.post(
            "/api/v1/campaigns", {"product_id": product["id"], "name": "Q4 push"}, content_type=JSON
        ).status_code
        == 409
    )
    # analysts read, never write
    assert analyst_client.get("/api/v1/products").status_code == 200
    assert (
        analyst_client.post(
            "/api/v1/products", {"code": "x", "name": "X"}, content_type=JSON
        ).status_code
        == 403
    )
    assert (
        analyst_client.post(
            f"/api/v1/campaigns/{campaign['id']}/policies", {}, content_type=JSON
        ).status_code
        == 403
    )
    assert Campaign.objects.filter(product_id=product["id"]).count() == 2


def test_archived_products_are_hidden_by_default(owner_client: Client) -> None:
    product = owner_client.post(
        "/api/v1/products", {"code": "old", "name": "Old"}, content_type=JSON
    ).json()["data"]
    owner_client.patch(
        f"/api/v1/products/{product['id']}", {"is_archived": True}, content_type=JSON
    )
    assert owner_client.get("/api/v1/products").json()["data"] == []
    assert [
        p["code"] for p in owner_client.get("/api/v1/products?include_archived=true").json()["data"]
    ] == ["old"]
    assert Product.objects.get(pk=product["id"]).is_archived is True


@pytest.mark.parametrize(
    "field", ["cost_false_stop", "cost_false_continue", "cost_review", "threshold"]
)
def test_a_policy_number_that_is_not_finite_is_refused(
    owner_client: Client, product: Product, field: str
) -> None:
    """`1e999` is valid JSON that Python reads as infinity: it could be stored in the
    version but not in its audit event (JSON), so it is refused up front, not with a
    500 from the event's insert."""
    campaign = Campaign.objects.get(product=product, is_default=True)

    res = owner_client.post(
        f"/api/v1/campaigns/{campaign.pk}/policies",
        f'{{"{field}": 1e999}}',
        content_type="application/json",
    )

    assert res.status_code == 422, res.content
    assert Policy.objects.filter(campaign=campaign).count() == 1


def test_a_policy_says_how_a_window_fuses(owner_client: Client, product: Product) -> None:
    """ADR-0035: the four fields are stored with the version, shown with it and named in
    its event; the defaults are open question 12's."""
    campaign = Campaign.objects.get(product=product, is_default=True)
    url = f"/api/v1/campaigns/{campaign.pk}/policies"
    first = owner_client.get(f"{url}/current").json()["data"]
    assert (
        first["fusion"],
        first["channel_weights"],
        first["expected_channels"],
        first["within_channel"],
        first["review_on_conflict"],
    ) == ("average", {}, [], "latest", True)

    res = owner_client.post(
        url,
        {
            "fusion": "weighted",
            "channel_weights": {"call": 2, "email": 1, "form": 0},
            "expected_channels": ["call", "email"],
            "within_channel": "mean",
            "review_on_conflict": False,
        },
        content_type=JSON,
    )

    assert res.status_code == 201, res.json()
    got = res.json()["data"]
    assert got["channel_weights"] == {"call": 2.0, "email": 1.0, "form": 0.0}
    assert (got["expected_channels"], got["within_channel"], got["review_on_conflict"]) == (
        ["call", "email"],
        "mean",
        False,
    )
    event = AuditEvent.objects.filter(action="policy.version_created").latest("created_at")
    assert event.changes["channel_weights"] == {
        "before": {},
        "after": {"call": 2.0, "email": 1.0, "form": 0.0},
    }
    assert event.changes["review_on_conflict"] == {"before": True, "after": False}


@pytest.mark.parametrize(
    ("fields", "field"),
    [
        ({"channel_weights": {"call": -1}}, None),  # the schema's bound
        ({"channel_weights": {"sms": 1}}, "channel_weights"),
        ({"channel_weights": {"call": 0, "email": 0, "chat": 0, "form": 0}}, "channel_weights"),
        ({"expected_channels": ["call", "call"]}, "expected_channels"),
        ({"expected_channels": ["fax"]}, "expected_channels"),
        ({"within_channel": "max"}, None),
        ({"fusion": "learned"}, "config.learned"),
        ({"fusion": "blended"}, "fusion"),
        ({"channel_weights": {"call": 1.7e308, "email": 1.7e308}}, None),  # past 1e6
        ({"channel_weights": {"call": 1_000_001}}, None),
        ({"channel_weights": {"call": 5e-324}}, None),  # 0, or at least 1e-6
        ({"channel_weights": {"call": 1e-7, "email": 1}}, None),
    ],
)
def test_a_fusion_the_engine_cannot_apply_is_refused(
    owner_client: Client, product: Product, fields: dict[str, object], field: str | None
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)

    res = owner_client.post(f"/api/v1/campaigns/{campaign.pk}/policies", fields, content_type=JSON)

    assert res.status_code == 422, res.json()
    if field is not None:
        assert [f["field"] for f in res.json()["error"]["fields"]] == [field]
    assert Policy.objects.filter(campaign=campaign).count() == 1


def test_a_policy_says_when_a_window_is_ready(owner_client: Client, product: Product) -> None:
    """Slice 4.8: `min_channels` and `cutoff_hours`, stored with the version, shown with
    it and named in its event; the defaults decide at the first assessment."""
    campaign = Campaign.objects.get(product=product, is_default=True)
    url = f"/api/v1/campaigns/{campaign.pk}/policies"
    first = owner_client.get(f"{url}/current").json()["data"]
    assert (first["min_channels"], first["cutoff_hours"]) == (1, 72)

    res = owner_client.post(url, {"min_channels": 2, "cutoff_hours": 24}, content_type=JSON)

    assert res.status_code == 201, res.json()
    assert (res.json()["data"]["min_channels"], res.json()["data"]["cutoff_hours"]) == (2, 24)
    event = AuditEvent.objects.filter(action="policy.version_created").latest("created_at")
    assert event.changes["min_channels"] == {"before": 1, "after": 2}
    assert event.changes["cutoff_hours"] == {"before": 72, "after": 24}


@pytest.mark.parametrize(
    "fields",
    [
        {"min_channels": 0},
        {"min_channels": 5},
        {"min_channels": 1.5},
        {"cutoff_hours": 0},
        {"cutoff_hours": 721},
        {"cutoff_hours": "soon"},
    ],
)
def test_a_readiness_outside_its_bounds_is_refused(
    owner_client: Client, product: Product, fields: dict[str, object]
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)

    res = owner_client.post(f"/api/v1/campaigns/{campaign.pk}/policies", fields, content_type=JSON)

    assert res.status_code == 422, res.json()
    assert Policy.objects.filter(campaign=campaign).count() == 1


@pytest.mark.parametrize(
    ("fields", "field"),
    [
        ({"min_channels": 0}, "min_channels"),
        ({"min_channels": 5}, "min_channels"),
        ({"cutoff_hours": 0}, "cutoff_hours"),
        ({"cutoff_hours": 721}, "cutoff_hours"),
    ],
)
def test_the_service_refuses_a_readiness_outside_its_bounds(
    owner: Membership, product: Product, fields: dict[str, int], field: str
) -> None:
    """The service holds the bounds for every caller, the API's schema aside, and the
    database's checks behind it."""
    campaign = Campaign.objects.get(product=product, is_default=True)

    with pytest.raises(InvalidInputError) as refused:
        add_policy_version(campaign=campaign, created_by=owner.user, **fields)  # type: ignore[arg-type]

    assert [f.field for f in refused.value.fields] == [field]


@pytest.mark.parametrize(
    "column", [("min_channels", 0), ("min_channels", 5), ("cutoff_hours", 0), ("cutoff_hours", 721)]
)
def test_the_database_refuses_a_readiness_outside_its_bounds(
    owner: Membership, product: Product, column: tuple[str, int]
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    name, value = column
    with pytest.raises(IntegrityError), transaction.atomic():
        Policy.objects.create(org=owner.org, campaign=campaign, version=9, **{name: value})


def test_a_campaigns_window_policy_never_changes(owner: Membership, product: Product) -> None:
    """ADR-0035: a trigger refuses an UPDATE that changes it (the admin shows it
    read-only, `campaigns_update` never took it); the row's other fields stay writable."""
    campaign = catalog_services.create_campaign(
        actor=owner, product=product, name="Q4", window_policy="monthly"
    )

    with pytest.raises(DatabaseError, match="window policy"), transaction.atomic():
        Campaign.objects.filter(pk=campaign.pk).update(window_policy="per_communication")

    Campaign.objects.filter(pk=campaign.pk).update(name="Q4 push", window_policy="monthly")
    assert Campaign.objects.get(pk=campaign.pk).name == "Q4 push"


def test_a_weight_past_the_bound_is_refused_by_the_database(
    owner: Membership, product: Product
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    policy = Policy.objects.get(campaign=campaign)
    fields = {
        f.name: getattr(policy, f.name)
        for f in Policy._meta.concrete_fields
        if f.name not in ("id", "created_at", "updated_at", "version")
    }
    weights: object
    for weights in (
        {"call": 2e6},
        {"call": -1},
        {"call": "heavy"},
        {"call": 1e-7},
        # A lax path unwraps arrays: `strict` (`catalog/0011`) refuses each of these.
        {"call": [5]},
        {"call": []},
        {"call": None},
        {"call": {"x": 1}},
        {"call": True},
    ):
        refused = pytest.raises(DatabaseError, match="ck_policy_channel_weights_bounded")
        with refused, transaction.atomic():
            Policy.objects.create(**{**fields, "version": 9, "channel_weights": weights})


def test_the_bounds_of_a_weight_are_accepted(owner_client: Client, product: Product) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)

    res = owner_client.post(
        f"/api/v1/campaigns/{campaign.pk}/policies",
        {"fusion": "weighted", "channel_weights": {"call": 1e6, "email": 1e-6, "form": 0}},
        content_type=JSON,
    )

    assert res.status_code == 201, res.json()
    assert res.json()["data"]["channel_weights"] == {"call": 1e6, "email": 1e-6, "form": 0.0}


LEARNED = {
    "schema": 1,
    "channels": ["call", "email", "form"],
    "intercept": -0.4,
    "score": {"call": 2.5, "email": 1.0, "form": 0.5},
    "presence": {"call": 0.1, "email": -0.2, "form": 0.0},
    "fitted_by": "",
}


def test_a_learned_fusion_carries_its_numbers(owner_client: Client, product: Product) -> None:
    """Slice 4.9: `learned` takes its numbers in `config.learned`, stored with the
    version and shown with it (`learned`, its `schema` as `schema_version`)."""
    campaign = Campaign.objects.get(product=product, is_default=True)
    url = f"/api/v1/campaigns/{campaign.pk}/policies"

    res = owner_client.post(
        url, {"fusion": "learned", "config": {"learned": LEARNED}}, content_type=JSON
    )

    assert res.status_code == 201, res.json()
    shown = res.json()["data"]
    assert shown["fusion"] == "learned" and shown["config"]["learned"] == LEARNED
    assert shown["learned"] == {
        "schema_version": 1,
        **{key: value for key, value in LEARNED.items() if key != "schema"},
    }
    current = owner_client.get(f"{url}/current").json()["data"]
    assert current["learned"] == shown["learned"]
    first = owner_client.get(url).json()["data"][-1]
    assert first["learned"] is None
    event = AuditEvent.objects.filter(action="policy.version_created").latest("created_at")
    assert event.changes["learned"] == {"before": None, "after": LEARNED}


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"learned": None},
        {"learned": {**LEARNED, "schema": 2}},
        {"learned": {**LEARNED, "intercept": 1001}},
        {"learned": {**LEARNED, "channels": ["call", "email"]}},
        {"learned": {**LEARNED, "fitted_by": "a run"}},
    ],
)
def test_learned_without_valid_numbers_is_refused(
    owner_client: Client, product: Product, config: dict[str, object]
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)

    res = owner_client.post(
        f"/api/v1/campaigns/{campaign.pk}/policies",
        {"fusion": "learned", "config": config},
        content_type=JSON,
    )

    assert res.status_code == 422, res.json()
    assert res.json()["error"]["code"] == "learned_config_invalid"
    assert [f["field"] for f in res.json()["error"]["fields"]] == ["config.learned"]
    assert Policy.objects.filter(campaign=campaign).count() == 1


def test_learned_numbers_are_checked_under_any_fusion(
    owner_client: Client, product: Product
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    url = f"/api/v1/campaigns/{campaign.pk}/policies"

    junk = owner_client.post(url, {"config": {"learned": {"schema": 1}}}, content_type=JSON)
    kept = owner_client.post(url, {"config": {"learned": LEARNED}}, content_type=JSON)

    assert junk.status_code == 422 and junk.json()["error"]["code"] == "learned_config_invalid"
    assert kept.status_code == 201 and kept.json()["data"]["fusion"] == "average"


def test_numbers_past_float_range_are_refused_never_raised_on(
    owner_client: Client, product: Product
) -> None:
    """An integer past float range in `config.learned` or `channel_weights` is a 422, not
    a 500: the bounds are compared before anything converts it."""
    campaign = Campaign.objects.get(product=product, is_default=True)
    url = f"/api/v1/campaigns/{campaign.pk}/policies"
    huge = "1" + "0" * 400
    learned = (
        '{"fusion": "learned", "config": {"learned": {"schema": 1, "channels": ["call", '
        f'"email", "form"], "intercept": {huge}, "score": {{"call": 1, "email": 1, "form": 1}}, '
        '"presence": {"call": 0, "email": 0, "form": 0}, "fitted_by": ""}}}'
    )

    res = owner_client.post(url, learned, content_type=JSON)
    weights = owner_client.post(
        url, '{"fusion": "weighted", "channel_weights": {"call": ' + huge + "}}", content_type=JSON
    )

    assert res.status_code == 422 and res.json()["error"]["code"] == "learned_config_invalid"
    assert weights.status_code == 422
    assert Policy.objects.filter(campaign=campaign).count() == 1
