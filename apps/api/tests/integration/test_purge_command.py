"""`manage.py purge_expired` (ADR-0024): a dry run counts and writes nothing, `--org`
narrows the run to one organization, an unknown slug is refused."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest
from intentguard.orgs.models import Membership, Organization

pytestmark = pytest.mark.django_db


@pytest.fixture
def expired(owner: Membership, org: Organization, product: Product) -> Communication:
    org.retention_days = 7
    org.save(update_fields=["retention_days"])
    comm = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: send me the details", product_code="gold-card", phone="+91 98765 46001"
        ),
    ).communication
    Communication.objects.filter(pk=comm.pk).update(created_at=timezone.now() - timedelta(days=8))
    return comm


def test_dry_run_counts_and_writes_nothing(expired: Communication, org: Organization) -> None:
    out = StringIO()

    call_command("purge_expired", "--dry-run", stdout=out)

    assert out.getvalue().startswith("would purge 1 communications and redacted 0 resolved")
    assert Communication.objects.get(pk=expired.pk).text is not None


def test_the_run_purges_one_organization(expired: Communication, org: Organization) -> None:
    out = StringIO()

    call_command("purge_expired", "--org", org.slug, stdout=out)

    assert out.getvalue().startswith("purged 1 communications")
    assert "raw objects deleted: 1, still pending: 0" in out.getvalue()
    assert Communication.objects.get(pk=expired.pk).text is None


def test_an_unknown_slug_is_refused_and_a_windowless_org_purges_nothing(
    org: Organization,
) -> None:
    with pytest.raises(CommandError, match="No organization with slug 'nope'"):
        call_command("purge_expired", "--org", "nope")
    org.retention_days = None
    org.save(update_fields=["retention_days"])
    out = StringIO()
    call_command("purge_expired", "--org", org.slug, stdout=out)
    assert out.getvalue().startswith("purged 0 communications and redacted 0 resolved")
