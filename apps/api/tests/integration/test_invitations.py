import smtplib
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import pytest
from allauth.account.models import EmailAddress
from django.contrib import auth
from django.contrib.auth.base_user import AbstractBaseUser
from django.core import mail
from django.db import IntegrityError
from django.http import HttpRequest
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.core.db import violated_constraint
from intentguard.core.errors import (
    ConflictError,
    DomainError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
)
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs import services as org_services
from intentguard.orgs.models import Invitation, Membership, Organization, Role
from intentguard.orgs.selectors import pending_invitations_of
from intentguard.orgs.services import (
    AcceptedInvitation,
    IssuedInvitation,
    accept_invitation,
    create_organization,
    invite_member,
    pending_invitation_for_token,
    revoke_invitation,
)

if TYPE_CHECKING:
    from conftest import Race, RenderedLogs

pytestmark = pytest.mark.django_db(transaction=True)

INVITEE = "canary.invitee@example.org"
RACER = "racer@example.com"
PASSWORD = "a-long-enough-password"
EXISTING_ACCOUNT = "This email already has an account; use its password to accept"


def _rejection(address: str) -> bytes:
    return f"5.1.1 <{address}>: Recipient address rejected".encode()


@pytest.mark.parametrize(
    ("error", "smtp_code"),
    [
        (smtplib.SMTPRecipientsRefused({INVITEE: (550, _rejection(INVITEE))}), 550),
        (smtplib.SMTPDataError(554, _rejection(INVITEE)), 554),
        (ValueError(f'Invalid address "{INVITEE}"'), None),
    ],
    ids=["recipients-refused", "data-error", "not-smtp"],
)
def test_a_failed_invitation_email_logs_no_address(
    owner: Membership,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    smtp_code: int | None,
    rendered_logs: RenderedLogs,
) -> None:
    def fail_to_send(**kwargs: object) -> int:
        raise error

    monkeypatch.setattr(org_services, "send_mail", fail_to_send)
    issued = invite_member(actor=owner, email=INVITEE, role="analyst")

    rendered = rendered_logs.text
    assert "invitation_email_failed" in rendered
    leaked = [part for part in (INVITEE, "canary", "invitee", "example.org") if part in rendered]
    assert leaked == []
    failures = rendered_logs.named("invitation_email_failed")
    assert len(failures) == 1
    assert "exc_info" not in failures[0]  # a traceback ends with the exception's message
    assert failures[0]["invitation_id"] == str(issued.invitation.pk)
    assert failures[0]["error_type"] == type(error).__name__
    assert failures[0]["smtp_code"] == smtp_code


def test_invite_sends_email_with_link_and_accept_creates_user(owner: Membership) -> None:
    issued = invite_member(actor=owner, email="New.Person@Example.com", role="reviewer")
    assert issued.invitation.email == "new.person@example.com"
    assert Invitation.objects.get(pk=issued.invitation.pk).token_hash != issued.token
    assert len(mail.outbox) == 1
    assert f"/signup?token={issued.token}" in mail.outbox[0].body

    accepted = accept_invitation(
        token=issued.token, password="a-long-enough-password", display_name="New"
    )
    assert accepted.created_account is True
    assert accepted.membership.role == Role.REVIEWER
    assert EmailAddress.objects.get(user=accepted.user).verified is True
    with pytest.raises(NotFoundError):
        pending_invitation_for_token(issued.token)  # single use


def test_existing_user_accepts_with_their_password(owner: Membership) -> None:
    existing = User.objects.create_user(email="old@example.com", password="existing-password-1")
    issued = invite_member(actor=owner, email="old@example.com", role="analyst")
    with pytest.raises(InvalidInputError):
        accept_invitation(token=issued.token, password="wrong-password-123")
    accepted = accept_invitation(token=issued.token, password="existing-password-1")
    assert accepted.created_account is False
    assert accepted.user == existing


def test_expired_and_revoked_invitations_are_rejected(owner: Membership) -> None:
    expired = invite_member(actor=owner, email="late@example.com", role="analyst")
    Invitation.objects.filter(pk=expired.invitation.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    with pytest.raises(NotFoundError):
        pending_invitation_for_token(expired.token)
    revoked = invite_member(actor=owner, email="gone@example.com", role="analyst")
    revoke_invitation(actor=owner, invitation_id=revoked.invitation.pk)
    with pytest.raises(NotFoundError):
        pending_invitation_for_token(revoked.token)
    with pytest.raises(NotFoundError):
        pending_invitation_for_token("not-a-token")


def test_revoking_changes_only_a_pending_invitation_of_the_organization(
    owner: Membership,
) -> None:
    """Revoking an invitation that is no longer pending leaves it as it is, with the same
    answer; an unknown invitation, or another organization's, is not found, and the
    other organization's invitation stays pending."""
    accepted = invite_member(actor=owner, email="kept@example.com", role="analyst")
    accept_invitation(token=accepted.token, password=PASSWORD)
    other = User.objects.create_user(email="other.owner@example.com")
    beta = create_organization(name="Beta", slug="beta", owner=other)
    theirs = invite_member(
        actor=Membership.objects.get(org=beta, user=other),
        email="theirs@example.com",
        role="analyst",
    )

    kept = revoke_invitation(actor=owner, invitation_id=accepted.invitation.pk)

    assert kept.accepted_at is not None and kept.revoked_at is None
    for invitation_id in (uuid.uuid7(), theirs.invitation.pk):
        with pytest.raises(NotFoundError, match="Invitation not found"):
            revoke_invitation(actor=owner, invitation_id=invitation_id)
    assert Invitation.objects.get(pk=theirs.invitation.pk).is_pending


def test_permissions_and_duplicates(owner: Membership, analyst: Membership) -> None:
    with pytest.raises(ForbiddenError):
        invite_member(actor=analyst, email="x@example.com", role="analyst")
    with pytest.raises(ConflictError):
        invite_member(actor=owner, email=analyst.user.email, role="analyst")
    with pytest.raises(InvalidInputError):
        invite_member(actor=owner, email="y@example.com", role="emperor")
    first = invite_member(actor=owner, email="twice@example.com", role="analyst")
    invite_member(actor=owner, email="twice@example.com", role="admin")
    with pytest.raises(NotFoundError):
        pending_invitation_for_token(first.token)  # superseded


# ---- one token, used once, while other writes race it ------------------------------------


def _hold_password_hashing(monkeypatch: pytest.MonkeyPatch, race: Race) -> None:
    """Accepting for a new account hashes its password after reading the invitation:
    each hash waits at the race's hold first."""
    set_password = User.set_password

    def hold_then_hash(self: User, raw_password: str | None) -> None:
        race.hold()
        set_password(self, raw_password)

    monkeypatch.setattr(User, "set_password", hold_then_hash)


def _hold_password_checks(monkeypatch: pytest.MonkeyPatch, race: Race) -> None:
    """Accepting for an existing account checks its password after reading the
    invitation: each check waits at the race's hold first."""

    def hold_then_check(
        request: HttpRequest | None = None, **credentials: Any
    ) -> AbstractBaseUser | None:
        race.hold()
        return auth.authenticate(request, **credentials)

    monkeypatch.setattr(org_services, "authenticate", hold_then_check)


def _hold_new_tokens(monkeypatch: pytest.MonkeyPatch, race: Race) -> None:
    """Inviting hashes the new token after superseding the address's pending
    invitations: each hash waits at the race's hold first."""

    def hold_then_hash(raw: str) -> str:
        race.hold()
        return org_selectors.hash_token(raw)

    monkeypatch.setattr(org_services, "hash_token", hold_then_hash)


def _member(owner: Membership) -> Membership:
    """The member as a request on this thread reads it, on this thread's connection."""
    return Membership.objects.select_related("org", "user").get(pk=owner.pk)


def _accept(token: str, password: str = PASSWORD) -> Callable[[], AcceptedInvitation]:
    return lambda: accept_invitation(token=token, password=password, display_name="Racer")


def _revoke(owner: Membership, invitation_id: uuid.UUID) -> Callable[[], Invitation]:
    return lambda: revoke_invitation(actor=_member(owner), invitation_id=invitation_id)


def _invite(owner: Membership, role: str) -> Callable[[], IssuedInvitation]:
    return lambda: invite_member(actor=_member(owner), email=RACER, role=role)


def _problem(error: DomainError) -> tuple[object, ...]:
    """Everything the API builds the problem response from."""
    return (type(error), error.code, error.title, error.status, error.detail, error.fields)


def _accept_refusal(token: str) -> NotFoundError:
    """How accepting the token is refused once the race is over."""
    with pytest.raises(NotFoundError) as caught:
        accept_invitation(token=token, password=PASSWORD)
    return caught.value


def _reinvite_refusal(owner: Membership) -> ConflictError:
    """How re-inviting the address is refused once the race is over."""
    with pytest.raises(ConflictError) as caught:
        invite_member(actor=owner, email=RACER, role="admin")
    return caught.value


def _as_stored(invitation: Invitation) -> tuple[object, ...]:
    return (invitation.pk, invitation.accepted_at, invitation.accepted_by_id, invitation.revoked_at)


@pytest.mark.parametrize("account", ["new", "existing"])
def test_one_token_accepted_twice_at_once_joins_once(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race, account: str
) -> None:
    """Two requests accept one token at once. The first holds the invitation's row until
    it commits, so the second reads the invitation accepted and is refused as a used
    token is: one account, one membership, and neither a 500 on the email's unique
    constraint (a new account) nor a second join (an existing account)."""
    if account == "existing":
        User.objects.create_user(email=RACER, password=PASSWORD)
    issued = invite_member(actor=owner, email=RACER, role="analyst")
    if account == "existing":
        _hold_password_checks(monkeypatch, race)
    else:
        _hold_password_hashing(monkeypatch, race)

    outcomes = race.run(_accept(issued.token), _accept(issued.token))

    assert sorted(type(outcome).__name__ for outcome in outcomes) == [
        "AcceptedInvitation",
        "NotFoundError",
    ], outcomes
    [accepted] = [outcome for outcome in outcomes if isinstance(outcome, AcceptedInvitation)]
    [refused] = [outcome for outcome in outcomes if isinstance(outcome, NotFoundError)]
    assert _problem(refused) == _problem(_accept_refusal(issued.token))  # a used token's 404
    assert accepted.created_account is (account == "new")
    assert User.objects.filter(email=RACER).count() == 1
    assert list(Membership.objects.filter(user__email=RACER)) == [accepted.membership]
    stored = Invitation.objects.get(pk=issued.invitation.pk)
    assert (stored.accepted_by_id, stored.revoked_at) == (accepted.user.pk, None)
    assert race.lock_waits == 1  # the second accept waited for the first one's row lock


def test_an_accept_and_a_revoke_at_once_leave_one_of_them(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    """The owner revokes the invitation while it is being accepted: after the accept
    read the invitation, while it hashes the new account's password. Exactly one wins.
    Either the invitation is accepted, and the revoke finds it no longer pending and
    answers as revoking an accepted invitation does (it is left as it is); or it is
    revoked, and the accept is refused as a revoked token is, with no account made.
    Never an invitation both accepted and revoked with its member joined."""
    issued = invite_member(actor=owner, email=RACER, role="analyst")
    _hold_password_hashing(monkeypatch, race)

    accepted, revoked = race.run(
        _accept(issued.token), _revoke(owner, issued.invitation.pk), in_turn=True
    )

    stored = Invitation.objects.get(pk=issued.invitation.pk)
    assert (stored.accepted_at is None) != (stored.revoked_at is None), (
        "both accepted and revoked" if stored.accepted_at else "neither accepted nor revoked"
    )
    members = Membership.objects.filter(user__email=RACER)
    if stored.accepted_at is not None:  # the accept won
        assert isinstance(accepted, AcceptedInvitation)
        assert list(members) == [accepted.membership]
        assert isinstance(revoked, Invitation)
        again = revoke_invitation(actor=owner, invitation_id=stored.pk)  # not pending today
        assert _as_stored(revoked) == _as_stored(again) == _as_stored(stored)
    else:  # the revoke won
        assert isinstance(accepted, NotFoundError)
        assert _problem(accepted) == _problem(_accept_refusal(issued.token))
        assert not members.exists()
        assert not User.objects.filter(email=RACER).exists()


@pytest.mark.parametrize("first", ["accept", "re-invite"])
def test_an_accept_and_a_superseding_invitation_at_once_leave_one_of_them(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race, first: str
) -> None:
    """The owner invites the address again, with another role, while its invitation is
    being accepted: the re-invite arrives while the accept hashes the new account's
    password, or the accept arrives while the re-invite has superseded the invitation
    and not yet committed. Either the accept wins and the re-invite is refused because
    the person is now a member (409), or the re-invite wins and the accept is refused
    as a superseded token is. Never a member with the old role while an invitation
    with the new one is pending."""
    issued = invite_member(actor=owner, email=RACER, role="analyst")
    if first == "accept":
        _hold_password_hashing(monkeypatch, race)
        accepted, reinvited = race.run(_accept(issued.token), _invite(owner, "admin"), in_turn=True)
    else:
        _hold_new_tokens(monkeypatch, race)
        reinvited, accepted = race.run(_invite(owner, "admin"), _accept(issued.token), in_turn=True)

    member = Membership.objects.filter(user__email=RACER).first()
    pending = list(pending_invitations_of(owner.org).filter(email=RACER))
    assert member is None or pending == [], (
        f"a member with the {member.role} role and a pending {pending[0].role} invitation"
    )
    if member is not None:  # the accept won
        assert isinstance(accepted, AcceptedInvitation)
        assert (member, member.role) == (accepted.membership, Role.ANALYST)
        assert isinstance(reinvited, ConflictError)
        assert _problem(reinvited) == _problem(_reinvite_refusal(owner))
    else:  # the re-invite won
        assert isinstance(reinvited, IssuedInvitation)
        assert [(i.pk, i.role) for i in pending] == [(reinvited.invitation.pk, Role.ADMIN)]
        assert isinstance(accepted, NotFoundError)
        assert _problem(accepted) == _problem(_accept_refusal(issued.token))
        assert not User.objects.filter(email=RACER).exists()


def test_an_accept_holds_its_invitation_and_leaves_the_organization_free(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    """While an accept holds the invitation's row (here, hashing the new account's
    password), other writes in the organization go on. Committing an insert of an
    org-scoped row takes a KEY SHARE lock on the organization's row (its foreign key is
    checked at commit), which an accept holding the organization's row too would block."""
    issued = invite_member(actor=owner, email=RACER, role="analyst")
    colleague = User.objects.create_user(email="colleague@example.com", password=PASSWORD)
    _hold_password_hashing(monkeypatch, race)

    def join_the_organization() -> Membership:
        return Membership.objects.create(org_id=owner.org_id, user=colleague, role=Role.ANALYST)

    accepted, joined = race.run(_accept(issued.token), join_the_organization, in_turn=True)

    assert race.lock_waits == 0, "the insert waited for the accept's lock on the organization"
    assert isinstance(joined, Membership)
    assert isinstance(accepted, AcceptedInvitation)


@pytest.mark.parametrize("passwords", ["same", "different"])
def test_two_invitations_for_one_new_address_accepted_at_once_make_one_account(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race, passwords: str
) -> None:
    """Two organizations invite an address that has no account, and both invitations are
    accepted at once: each accept reads no account before either one creates it. The
    first creates the account. The second is answered as the existing-account check
    answers once the account exists, instead of a 500 on the email's unique constraint:
    the account's password joins with it, and another password is refused (422)."""
    other = User.objects.create_user(email="other.owner@example.com", password=PASSWORD)
    beta = create_organization(name="Beta", slug="beta", owner=other)
    issued = [
        invite_member(actor=owner, email=RACER, role="analyst"),
        invite_member(actor=_owner_of(beta), email=RACER, role="reviewer"),
    ]
    _hold_password_hashing(monkeypatch, race)
    second_password = PASSWORD if passwords == "same" else "another-long-password"

    outcomes = race.run(_accept(issued[0].token), _accept(issued[1].token, second_password))

    assert not [o for o in outcomes if isinstance(o, IntegrityError)], outcomes
    assert race.held >= 2  # both read no account and went on to create it
    [created] = [o for o in outcomes if isinstance(o, AcceptedInvitation) and o.created_account]
    [user] = User.objects.filter(email=RACER)
    assert created.user.pk == user.pk
    [other_outcome] = [o for o in outcomes if o is not created]
    if passwords == "same":
        assert isinstance(other_outcome, AcceptedInvitation)
        assert (other_outcome.user.pk, other_outcome.created_account) == (user.pk, False)
        joined = Membership.objects.filter(user=user).values_list("org__slug", "role")
        assert sorted(joined) == [("acme", "analyst"), ("beta", "reviewer")]
    else:
        assert isinstance(other_outcome, InvalidInputError)
        assert other_outcome.detail == EXISTING_ACCOUNT
        assert list(Membership.objects.filter(user=user)) == [created.membership]
        refused = issued[outcomes.index(other_outcome)].invitation
        assert Invitation.objects.get(pk=refused.pk).is_pending  # it can still be accepted


def test_another_constraint_while_accepting_propagates(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the email's constraint means that another request created the account: any
    other violation propagates as it is, and the accept rolls back with it."""
    issued = invite_member(actor=owner, email=RACER, role="analyst")
    attempts: list[str] = []

    def violate_another_constraint(*args: object, **kwargs: object) -> None:
        attempts.append("email address")
        Organization.objects.create(name="Again", slug="acme")  # that slug is taken

    monkeypatch.setattr(EmailAddress, "save", violate_another_constraint)
    with pytest.raises(IntegrityError) as caught:
        accept_invitation(token=issued.token, password=PASSWORD)

    assert violated_constraint(caught.value) == "orgs_organization_slug_key"
    assert attempts == ["email address"]  # not accepted once more
    assert not User.objects.filter(email=RACER).exists()
    assert Invitation.objects.get(pk=issued.invitation.pk).is_pending


def _owner_of(org: Organization) -> Membership:
    return Membership.objects.select_related("org", "user").get(org=org, role=Role.OWNER)


# ---- one address, invited twice at once --------------------------------------------------


@pytest.mark.parametrize("earlier", ["none", "pending"], ids=["new-address", "earlier-pending"])
def test_two_invitations_for_one_address_at_once_leave_one_pending(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race, earlier: str
) -> None:
    """Two requests invite one address at once, with two roles, and each holds once it
    has superseded the address's pending invitations and found no member: a new address,
    or one with an earlier invitation pending. Each takes the organization's row lock
    before it supersedes, so the second waits for the first to commit and then
    supersedes the first one's invitation too: one invitation stays pending, the one
    issued last, and the others are revoked. Unlocked, both stayed pending: the second
    supersede read the invitations before the first one's insert was committed, and no
    constraint makes a pending invitation unique per organization and email."""
    if earlier == "pending":
        invite_member(actor=owner, email=RACER, role="reviewer")
    _hold_new_tokens(monkeypatch, race)

    outcomes = race.run(_invite(owner, "analyst"), _invite(owner, "admin"))

    assert all(isinstance(outcome, IssuedInvitation) for outcome in outcomes), outcomes
    invitations = list(Invitation.objects.filter(org=owner.org, email=RACER))  # latest first
    pending = [invitation for invitation in invitations if invitation.is_pending]
    assert len(pending) == 1, f"{len(pending)} invitations for one address are pending"
    assert pending == invitations[:1]  # the one issued last
    assert len(invitations) == (3 if earlier == "pending" else 2)
    assert all(invitation.revoked_at is not None for invitation in invitations[1:])
    assert race.lock_waits == 1  # the second waited for the first one's lock on the organization
