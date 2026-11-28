"""Two requests at once that want one product code, or one campaign name for a product:
two creates, or a create and a rename. One gets it and leaves nothing half written (no
product without its Default campaign, no campaign without its first policy version);
the other is refused with the 409 the check gives and changes nothing; neither is a
500."""

import threading
from collections.abc import Callable
from typing import Any

import pytest
from django.db import IntegrityError, connection

from intentguard.accounts.models import User
from intentguard.catalog import services as catalog_services
from intentguard.catalog.models import Campaign, CampaignStatus, Policy, Product
from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError
from intentguard.orgs.models import Membership

pytestmark = pytest.mark.django_db


def _both_check_first(monkeypatch: pytest.MonkeyPatch, check: str) -> None:
    """Neither request inserts until both have run the existence `check`."""
    real = getattr(catalog_services, check)
    both_checked = threading.Barrier(2, timeout=10)

    def check_then_wait(*args: object) -> bool:
        taken = bool(real(*args))
        both_checked.wait()
        return taken

    monkeypatch.setattr(catalog_services, check, check_then_wait)


def _write_in_turn(monkeypatch: pytest.MonkeyPatch, first: str) -> None:
    """A create's insert of a campaign and a rename's update of one each wait until both
    requests have reached theirs, so both ran the name check before either wrote; then
    the `first` ("create" or "rename") writes, and the other writes only after it, so
    the other's write meets the first's row in the unique index.

    Unlike `_both_check_first`, the requests meet at the campaign's save: ordering the
    writes needs a step right before each of them, and the save is the one step that a
    create and a rename both take there."""
    real_save = Campaign.save
    both_there = threading.Barrier(2, timeout=10)
    first_wrote = threading.Event()

    def save_in_turn(campaign: Campaign, **options: Any) -> None:
        writer = "create" if campaign._state.adding else "rename"
        both_there.wait()
        if writer != first:
            assert first_wrote.wait(10), f"the {first} never wrote"
        try:
            real_save(campaign, **options)
        finally:
            if writer == first:
                first_wrote.set()

    monkeypatch.setattr(Campaign, "save", save_in_turn)


def _at_once[T](*requests: Callable[[], T]) -> tuple[list[T], list[BaseException]]:
    """The requests on threads of their own at once, each with its own connection; what
    they returned and what they raised."""
    returned: list[T] = []
    raised: list[BaseException] = []

    def run(request: Callable[[], T]) -> None:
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


def _member(owner: Membership) -> Membership:
    """The owner read on the calling thread's connection, as a request reads it."""
    return Membership.objects.select_related("org", "user").get(pk=owner.pk)


@pytest.mark.django_db(transaction=True)
def test_two_creates_of_one_product_code_at_once_make_one_product(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    _both_check_first(monkeypatch, "_product_code_taken")

    def create() -> Product:
        return catalog_services.create_product(
            actor=_member(owner), code="gold-card", name="Gold Card"
        )

    created, raised = _at_once(create, create)

    [product] = created
    [error] = raised
    assert isinstance(error, ConflictError), repr(error)
    assert error.detail == "A product with code 'gold-card' already exists"
    assert list(Product.objects.values_list("pk", flat=True)) == [product.pk]
    [campaign] = Campaign.objects.all()
    assert (campaign.product_id, campaign.is_default) == (product.pk, True)
    assert list(Policy.objects.values_list("campaign", "version")) == [(campaign.pk, 1)]


@pytest.mark.django_db(transaction=True)
def test_two_creates_of_one_campaign_name_at_once_make_one_campaign(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    product = catalog_services.create_product(actor=owner, code="gold-card", name="Gold Card")
    _both_check_first(monkeypatch, "_campaign_name_taken")

    def create() -> Campaign:
        return catalog_services.create_campaign(
            actor=_member(owner), product=Product.objects.get(pk=product.pk), name="Q4 push"
        )

    created, raised = _at_once(create, create)

    [campaign] = created
    [error] = raised
    assert isinstance(error, ConflictError), repr(error)
    assert error.detail == "Campaign 'Q4 push' already exists for this product"
    pushes = Campaign.objects.filter(product=product, name="Q4 push")
    assert list(pushes.values_list("pk", flat=True)) == [campaign.pk]
    assert list(Policy.objects.filter(campaign__in=pushes).values_list("version", flat=True)) == [1]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first", ["create", "rename"])
def test_a_create_and_a_rename_to_one_campaign_name_at_once_give_it_to_one_campaign(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    """A create of a campaign and a rename of another campaign of the product to the same
    name, both past the name check before either writes: whichever writes first has the
    name, the other is refused with the 409 the check gives and changes nothing."""
    product = catalog_services.create_product(actor=owner, code="gold-card", name="Gold Card")
    default = Campaign.objects.get(product=product, is_default=True)
    q3 = catalog_services.create_campaign(actor=owner, product=product, name="Q3 push")
    _write_in_turn(monkeypatch, first)

    def create() -> tuple[str, Campaign]:
        return "create", catalog_services.create_campaign(
            actor=_member(owner), product=Product.objects.get(pk=product.pk), name="Q4 push"
        )

    def rename() -> tuple[str, Campaign]:
        return "rename", catalog_services.update_campaign(
            actor=_member(owner), campaign=Campaign.objects.get(pk=q3.pk), name="Q4 push"
        )

    [(writer, campaign)], [error] = _at_once(create, rename)

    assert isinstance(error, ConflictError), repr(error)
    assert error.detail == "Campaign 'Q4 push' already exists for this product"
    assert writer == first
    names = dict(Campaign.objects.filter(product=product).values_list("pk", "name"))
    if first == "create":  # the rename changed nothing
        assert names == {default.pk: "Default", q3.pk: "Q3 push", campaign.pk: "Q4 push"}
    else:  # the create added no campaign
        assert names == {default.pk: "Default", q3.pk: "Q4 push"}
    versions = Policy.objects.filter(campaign__product=product).values_list("campaign", "version")
    assert sorted(versions) == sorted((pk, 1) for pk in names)


def _violate_another_constraint(monkeypatch: pytest.MonkeyPatch, owner: Membership) -> None:
    """The first policy version's insert fails on a constraint that is not the code's or
    the name's: the owner's email already has an account."""

    def insert_a_second_account(**kwargs: object) -> None:
        User.objects.create_user(email=owner.user.email)

    monkeypatch.setattr(catalog_services, "add_policy_version", insert_a_second_account)


def test_another_violation_creating_a_product_is_not_a_taken_code(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only uniq_product_org_code means "taken": another violation propagates as it is,
    and the product and its Default campaign roll back with it."""
    _violate_another_constraint(monkeypatch, owner)

    with pytest.raises(IntegrityError) as caught:
        catalog_services.create_product(actor=owner, code="gold-card", name="Gold Card")

    assert violated_constraint(caught.value) == "accounts_user_email_key"
    assert not Product.objects.exists() and not Campaign.objects.exists()


def test_another_violation_creating_a_campaign_is_not_a_taken_name(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only uniq_campaign_org_product_name means "taken": another violation propagates
    as it is, and the campaign rolls back with it."""
    product = catalog_services.create_product(actor=owner, code="gold-card", name="Gold Card")
    _violate_another_constraint(monkeypatch, owner)

    with pytest.raises(IntegrityError) as caught:
        catalog_services.create_campaign(actor=owner, product=product, name="Q4 push")

    assert violated_constraint(caught.value) == "accounts_user_email_key"
    assert list(Campaign.objects.values_list("name", flat=True)) == ["Default"]


def test_another_violation_renaming_a_campaign_is_not_a_taken_name(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only uniq_campaign_org_product_name means "taken": another violation during a
    rename propagates as it is, and the rename and the status sent with it roll back with
    it."""
    product = catalog_services.create_product(actor=owner, code="gold-card", name="Gold Card")
    q3 = catalog_services.create_campaign(actor=owner, product=product, name="Q3 push")
    real_save = Campaign.save

    def save_then_insert_a_second_account(campaign: Campaign, **options: Any) -> None:
        real_save(campaign, **options)
        User.objects.create_user(email=owner.user.email)

    monkeypatch.setattr(Campaign, "save", save_then_insert_a_second_account)

    with pytest.raises(IntegrityError) as caught:
        catalog_services.update_campaign(
            actor=owner, campaign=q3, name="Q4 push", status=CampaignStatus.PAUSED
        )

    assert violated_constraint(caught.value) == "accounts_user_email_key"
    stored = Campaign.objects.get(pk=q3.pk)
    assert (stored.name, stored.status) == ("Q3 push", CampaignStatus.ACTIVE)
