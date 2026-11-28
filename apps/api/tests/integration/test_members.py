from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

from intentguard.accounts.models import User
from intentguard.core.errors import ConflictError, ForbiddenError
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs import services as org_services
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import change_member_role, remove_member, update_organization

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db

OWNER_KEPT = "An organization must keep at least one owner"


def test_owner_promotes_and_demotes(owner: Membership, analyst: Membership) -> None:
    promoted = change_member_role(actor=owner, membership_id=analyst.pk, role="admin")
    assert promoted.role == Role.ADMIN
    demoted = change_member_role(actor=owner, membership_id=analyst.pk, role="reviewer")
    assert demoted.role == Role.REVIEWER


def test_last_owner_cannot_be_demoted_or_removed(owner: Membership) -> None:
    with pytest.raises(ConflictError):
        change_member_role(actor=owner, membership_id=owner.pk, role="admin")
    with pytest.raises(ConflictError):
        remove_member(actor=owner, membership_id=owner.pk)


def test_admin_cannot_touch_owners(org: Organization, owner: Membership) -> None:
    admin_user = User.objects.create_user(email="admin@example.com", password="x" * 12)
    admin = Membership.objects.create(org=org, user=admin_user, role=Role.ADMIN)
    with pytest.raises(ForbiddenError):
        change_member_role(actor=admin, membership_id=owner.pk, role="analyst")
    with pytest.raises(ForbiddenError):
        change_member_role(actor=admin, membership_id=admin.pk, role="owner")
    with pytest.raises(ForbiddenError):
        remove_member(actor=admin, membership_id=owner.pk)


def test_analyst_cannot_manage(analyst: Membership) -> None:
    with pytest.raises(ForbiddenError):
        update_organization(membership=analyst, name="Nope")
    with pytest.raises(ForbiddenError):
        remove_member(actor=analyst, membership_id=analyst.pk)


def test_remove_member(owner: Membership, analyst: Membership) -> None:
    remove_member(actor=owner, membership_id=analyst.pk)
    assert not Membership.objects.filter(pk=analyst.pk).exists()


# ---- two owners changing each other at once ---------------------------------------------


def _hold_after_counting_owners(monkeypatch: pytest.MonkeyPatch, race: Race) -> None:
    """Each request counts the owners, then waits at the race's hold before it writes."""

    def count_then_hold(org: Organization) -> int:
        counted = org_selectors.owner_count(org)
        race.hold()
        return counted

    monkeypatch.setattr(org_services, "owner_count", count_then_hold)


def _change(change: str, actor: Membership, target: Membership) -> Callable[[], object]:
    """A request by `actor` that removes `target` or demotes it to admin, reading the
    actor on its own thread's connection."""

    def request() -> object:
        member = Membership.objects.select_related("org", "user").get(pk=actor.pk)
        if change == "remove":
            remove_member(actor=member, membership_id=target.pk)
            return "removed"
        return change_member_role(actor=member, membership_id=target.pk, role="admin")

    return request


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", ["remove", "demote"])
def test_two_owners_removing_or_demoting_each_other_at_once_keep_one(
    org: Organization, owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race, change: str
) -> None:
    """The organization's two owners remove (or demote) each other at once, and each
    counts the owners before writing. The organization's row is locked first, so the
    second request counts after the first one committed and is refused as the last
    owner's change is: one success, one 409, one owner left. Without the lock both
    count two owners, both changes go through, and no owner is left (only staff could
    restore one)."""
    second = Membership.objects.create(
        org=org,
        user=User.objects.create_user(email="second.owner@example.com"),
        role=Role.OWNER,
    )
    _hold_after_counting_owners(monkeypatch, race)

    outcomes = race.run(_change(change, owner, second), _change(change, second, owner))

    refused = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
    assert len(refused) == 1, f"{len(refused)} of the two changes refused: {outcomes}"
    [error] = refused
    assert isinstance(error, ConflictError) and error.detail == OWNER_KEPT
    kept = owner if outcomes[0] is not error else second  # the actor whose change went through
    changed = second if kept is owner else owner
    assert list(Membership.objects.filter(org=org, role=Role.OWNER)) == [kept]
    if change == "remove":
        assert not Membership.objects.filter(pk=changed.pk).exists()
    else:
        assert Membership.objects.get(pk=changed.pk).role == Role.ADMIN
    assert race.lock_waits == 1  # the second request waited for the organization's row lock


@pytest.mark.django_db(transaction=True)
def test_a_member_change_holds_the_organization_without_blocking_its_inserts(
    org: Organization, owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    """The organization's row lock that keeps an owner is FOR NO KEY UPDATE. While a
    change holds it (here, after counting the owners), committing an insert of an
    org-scoped row goes on: its foreign key is checked at commit with a KEY SHARE lock
    on the organization's row, which FOR UPDATE would block (and could deadlock with)."""
    second = Membership.objects.create(
        org=org,
        user=User.objects.create_user(email="second.owner@example.com"),
        role=Role.OWNER,
    )
    newcomer = User.objects.create_user(email="newcomer@example.com")
    _hold_after_counting_owners(monkeypatch, race)

    def join_the_organization() -> Membership:
        return Membership.objects.create(org=org, user=newcomer, role=Role.ANALYST)

    demoted, joined = race.run(
        _change("demote", owner, second), join_the_organization, in_turn=True
    )

    assert race.lock_waits == 0, "the insert waited for the change's lock on the organization"
    assert isinstance(joined, Membership)
    assert isinstance(demoted, Membership) and demoted.role == Role.ADMIN
