import threading
import uuid
from typing import Any

import pytest
from django.db import IntegrityError, connection

from intentguard.accounts.models import User
from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError, DomainError
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs import services as org_services
from intentguard.orgs.models import ApiKey, Membership, Organization, Role
from intentguard.orgs.services import (
    create_organization,
    find_api_key,
    issue_api_key,
    record_api_key_use,
    revoke_api_key,
    update_organization,
)

pytestmark = pytest.mark.django_db

SLUG_TAKEN = "An organization with slug 'acme' already exists"


def _refusal(**kwargs: Any) -> DomainError:
    """The typed error `create_organization` refuses these arguments with."""
    with pytest.raises(DomainError) as caught:
        create_organization(**kwargs)
    return caught.value


def _problem(error: DomainError) -> tuple[object, ...]:
    """Everything the API builds the problem response from."""
    return (type(error), error.code, error.title, error.status, error.detail, error.fields)


def _stale_slug_checks(monkeypatch: pytest.MonkeyPatch, *, misses: int) -> list[str]:
    """The first `misses` slug checks find nothing, like a request that checked before
    another request committed the same slug. Returns the slugs checked."""
    real = org_selectors.organization_by_slug
    checked: list[str] = []

    def check(slug: str) -> Organization | None:
        checked.append(slug)
        return None if len(checked) <= misses else real(slug)

    monkeypatch.setattr(org_services, "organization_by_slug", check)
    return checked


def test_create_organization_makes_owner_membership(org: Organization, user: User) -> None:
    membership = Membership.objects.get(org=org, user=user)
    assert membership.role == Role.OWNER


def test_create_organization_is_atomic(user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse_membership(*args: object, **kwargs: object) -> None:
        raise IntegrityError("the owner membership insert failed")

    monkeypatch.setattr(Membership, "save", refuse_membership)
    with pytest.raises(IntegrityError):
        create_organization(name="Half", slug="half", owner=user)
    assert not Organization.objects.filter(slug="half").exists()  # no org without its owner


def test_a_taken_slug_is_refused(org: Organization) -> None:
    founder = User.objects.create_user(email="founder@example.com")
    refused = _refusal(name="Again", slug="acme", owner=founder)
    assert isinstance(refused, ConflictError) and refused.detail == SLUG_TAKEN
    assert not Membership.objects.filter(user=founder).exists()


def test_a_slug_taken_after_the_check_is_refused_the_same_way(
    org: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another request created the slug between this one's check and its insert: the
    insert hits the unique constraint, and the refusal is the taken-slug one, not a 500."""
    founder = User.objects.create_user(email="founder@example.com")
    taken = _refusal(name="Again", slug="acme", owner=founder)
    checked = _stale_slug_checks(monkeypatch, misses=1)

    raced = _refusal(name="Again", slug="acme", owner=founder)

    assert checked == ["acme"]  # the check missed, so the insert met the stored slug
    assert _problem(raced) == _problem(taken)
    assert list(Organization.objects.values_list("pk", flat=True)) == [org.pk]
    assert not Membership.objects.filter(user=founder).exists()  # nothing half-written


def test_another_constraint_is_not_a_taken_slug(
    user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the slug's constraint means "taken": another violation propagates as it is,
    and the organization rolls back with it."""

    def violate_another_constraint(*args: object, **kwargs: object) -> None:
        User.objects.create_user(email=user.email)  # that address has an account

    monkeypatch.setattr(Membership, "save", violate_another_constraint)
    with pytest.raises(IntegrityError) as caught:
        create_organization(name="Half", slug="half", owner=user)
    assert violated_constraint(caught.value) == "accounts_user_email_key"
    assert not Organization.objects.filter(slug="half").exists()


@pytest.mark.django_db(transaction=True)
def test_two_creates_with_one_slug_at_once_make_one_organization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both requests check the slug before either inserts it: one creates the
    organization with its owner, the other is refused as a taken slug, neither is a 500."""
    founders = [User.objects.create_user(email=f"founder{n}@example.com") for n in (1, 2)]
    real = org_selectors.organization_by_slug
    both_checked = threading.Barrier(2, timeout=10)

    def check_then_wait(slug: str) -> Organization | None:
        found = real(slug)
        both_checked.wait()  # neither request inserts until both have checked
        return found

    monkeypatch.setattr(org_services, "organization_by_slug", check_then_wait)
    created: list[Organization] = []
    errors: list[BaseException] = []

    def create(founder: User) -> None:
        try:
            created.append(create_organization(name="Acme", slug="acme", owner=founder))
        except BaseException as exc:
            errors.append(exc)
        finally:
            connection.close()  # this thread's connection

    threads = [threading.Thread(target=create, args=(founder,)) for founder in founders]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not any(thread.is_alive() for thread in threads)
    [org] = created
    [error] = errors
    assert isinstance(error, ConflictError) and error.detail == SLUG_TAKEN
    assert list(Organization.objects.values_list("pk", flat=True)) == [org.pk]
    [membership] = Membership.objects.filter(org=org)
    assert membership.role == Role.OWNER
    assert Membership.objects.count() == 1  # the refused founder got nothing
    monkeypatch.undo()  # the checks see the slug again
    assert _problem(error) == _problem(_refusal(name="Acme", slug="acme", owner=founders[0]))


def test_update_organization_is_atomic(owner: Membership, monkeypatch: pytest.MonkeyPatch) -> None:
    """A write that fails after the update (an audit row, from 2.1) takes the update with it."""
    save = Organization.save

    def save_then_fail(self: Organization, *args: Any, **kwargs: Any) -> None:
        save(self, *args, **kwargs)
        raise IntegrityError("a later write in the same transaction failed")

    monkeypatch.setattr(Organization, "save", save_then_fail)
    with pytest.raises(IntegrityError):
        update_organization(membership=owner, name="Renamed", default_region="US")
    stored = Organization.objects.get(pk=owner.org_id)
    assert (stored.name, stored.default_region) == ("Acme", "IN")


def test_uuid7_primary_keys_are_time_ordered(org: Organization) -> None:
    first = Organization.objects.create(name="A", slug="a")
    second = Organization.objects.create(name="B", slug="b")
    assert uuid.UUID(str(first.pk)).version == 7
    assert str(first.pk) < str(second.pk)


def test_user_logs_in_with_email_only(user: User) -> None:
    assert User.USERNAME_FIELD == "email"
    assert user.check_password("correct-horse-battery-staple")
    assert getattr(user, "username", None) is None


def test_api_key_roundtrip(org: Organization, user: User) -> None:
    issued = issue_api_key(org=org, name="ci", scopes=["org.view"], created_by=user)
    assert issued.secret.startswith("ig_")
    assert ApiKey.objects.get(pk=issued.api_key.pk).key_hash != issued.secret
    found = find_api_key(issued.secret)
    assert found is not None
    assert found.org_id == org.pk
    assert ApiKey.objects.get(pk=found.pk).last_used_at is None  # a lookup writes nothing
    record_api_key_use(found)
    assert ApiKey.objects.get(pk=found.pk).last_used_at is not None


def test_api_key_rejects_tampered_and_revoked(org: Organization, user: User) -> None:
    issued = issue_api_key(org=org, name="ci", scopes=[], created_by=user)
    assert find_api_key(issued.secret[:-1] + "x") is None
    assert find_api_key("not-a-key") is None
    revoke_api_key(issued.api_key)
    assert find_api_key(issued.secret) is None
