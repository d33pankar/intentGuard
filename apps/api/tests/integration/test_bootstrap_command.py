from io import StringIO

import pytest
from allauth.account.models import EmailAddress
from django.core.management import CommandError, call_command

from intentguard.orgs.models import Membership

pytestmark = pytest.mark.django_db


def test_bootstrap_is_idempotent() -> None:
    out = StringIO()
    args = [
        "--email",
        "boss@example.com",
        "--password",
        "boss-password-123",
        "--org-name",
        "Boss Co",
        "--org-slug",
        "boss",
    ]
    call_command("bootstrap", *args, stdout=out)
    call_command("bootstrap", *args, stdout=out)
    assert Membership.objects.filter(org__slug="boss", role="owner").count() == 1
    assert EmailAddress.objects.get(email="boss@example.com").verified is True
    assert "ready: boss@example.com owns boss" in out.getvalue()


def test_bootstrap_creates_a_reviewer_once(db: None) -> None:
    out = StringIO()
    args = [
        "--email",
        "boss@example.com",
        "--password",
        "boss-password-123",
        "--org-name",
        "Boss Co",
        "--org-slug",
        "boss",
        "--reviewer-email",
        "checker@example.com",
        "--reviewer-password",
        "checker-password-123",
    ]
    call_command("bootstrap", *args, stdout=out)
    call_command("bootstrap", *args, stdout=out)

    reviewer = Membership.objects.get(org__slug="boss", role="reviewer")
    assert reviewer.user.email == "checker@example.com" and not reviewer.user.is_staff
    assert reviewer.user.check_password("checker-password-123")
    assert EmailAddress.objects.get(email="checker@example.com").verified is True
    assert Membership.objects.filter(org__slug="boss").count() == 2
    assert "reviewer checker@example.com" in out.getvalue()
    with pytest.raises(CommandError, match="go together"):
        call_command("bootstrap", *args[:-2], stdout=out)
