"""`manage.py seed_demo`: the demo credit-card calls go in through the services,
as the organization's owner, and wait in the queue for the worker."""

import re
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, CampaignStatus, Product
from intentguard.catalog.services import create_product, update_campaign, update_product
from intentguard.cli.demo.credit_cards import PRODUCTS, demo_phone, load_calls
from intentguard.cli.management.commands import seed_demo
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, IngestResult, ingest
from intentguard.contacts import selectors as contact_selectors
from intentguard.contacts.models import ContactAttempt
from intentguard.customers.models import Customer, IdentityConflict
from intentguard.decisions.services import process_communication
from intentguard.domain.identity import normalize_phone
from intentguard.orgs.models import Membership, Organization, ValidationPolicy
from intentguard.orgs.services import create_organization

pytestmark = pytest.mark.django_db

CALLS = {call.id: call for call in load_calls()}


def _score_queued(org: Organization) -> None:
    """What the worker's jobs run, in queue order."""
    queued = Communication.objects.filter(org=org, status="pending").order_by("created_at", "id")
    for comm in queued:
        process_communication(comm.pk)


def _seed(org: Organization, *args: str) -> str:
    out = StringIO()
    call_command("seed_demo", "--org-slug", org.slug, "--wait", "0", *args, stdout=out)
    return out.getvalue()


def _counts(org: Organization) -> tuple[int, int, int, int]:
    return (
        Product.objects.filter(org=org).count(),
        Campaign.objects.filter(org=org).count(),
        Customer.objects.filter(org=org).count(),
        Communication.objects.filter(org=org).count(),
    )


def _scoring_jobs(communications: Iterable[Communication]) -> list[ProcrastinateJob]:
    """Jobs for these communications only: the queue table outlives other tests."""
    ids = {str(c.pk) for c in communications}
    return [
        job
        for job in ProcrastinateJob.objects.filter(task_name="score_communication")
        if job.args.get("communication_id") in ids
    ]


def _set_default_campaign(owner: Membership, code: str, status: str) -> None:
    default = Campaign.objects.get(org=owner.org, product__code=code, is_default=True)
    update_campaign(actor=owner, campaign=default, status=status)


def _pause_a_campaign(owner: Membership) -> None:
    _set_default_campaign(owner, "axis-ace", CampaignStatus.PAUSED)


def _archive_a_card(owner: Membership) -> None:
    card = Product.objects.get(org=owner.org, code="axis-magnus")
    update_product(actor=owner, product=card, is_archived=True)


def _make_the_policy_strict(owner: Membership) -> None:
    org = owner.org
    org.validation_policy = ValidationPolicy.STRICT
    org.save(update_fields=["validation_policy"])


def _ingest_results(monkeypatch: pytest.MonkeyPatch) -> list[IngestResult]:
    """What `ingest` returns to the command from now on, call by call."""
    results: list[IngestResult] = []

    def spy(*, actor: Membership, request: IngestRequest) -> IngestResult:
        results.append(ingest(actor=actor, request=request))
        return results[-1]

    monkeypatch.setattr(seed_demo, "ingest", spy)
    return results


def test_seeding_creates_the_cards_customers_and_queued_calls(owner: Membership) -> None:
    org = owner.org
    out = _seed(org)
    assert dict(Product.objects.filter(org=org).values_list("code", "name")) == PRODUCTS
    defaults = Campaign.objects.filter(org=org, is_default=True, status=CampaignStatus.ACTIVE)
    assert sorted(defaults.values_list("product__code", flat=True)) == sorted(PRODUCTS)
    assert _counts(org) == (6, 6, 36, 42)
    calls = Communication.objects.filter(org=org)
    assert set(calls.values_list("interaction_ref", flat=True)) == set(CALLS)
    assert set(calls.values_list("status", flat=True)) == {"pending"}
    jobs = _scoring_jobs(calls)
    assert len(jobs) == 42
    assert {job.args["communication_id"] for job in jobs} == {str(c.pk) for c in calls}
    assert {(job.status, job.queue_name) for job in jobs} == {("todo", "scoring")}
    assert IdentityConflict.objects.filter(org=org, status="open").count() == 2
    assert "conflicts: 2 open for review" in out
    assert "products: 6 created, 0 reused" in out
    assert "customers: 36" in out
    assert "calls: 42 created, 0 existing" in out
    assert "just dev-worker" in out  # nothing waited for the worker: say how to start one


def test_a_second_run_creates_nothing_new(owner: Membership) -> None:
    org = owner.org
    _seed(org)
    attempts = ContactAttempt.objects.filter(org=org).count()
    again = _seed(org, "--verbosity", "2")
    assert _counts(org) == (6, 6, 36, 42)
    assert len(_scoring_jobs(Communication.objects.filter(org=org))) == 42
    assert "products: 0 created, 6 reused" in again
    assert "calls: 0 created, 42 existing" in again
    assert f"attempts: 0 created, {attempts} existing" in again
    assert "conflicts: 2 open for review" in again
    assert "cc-a01 existing: MID-" in again
    assert ContactAttempt.objects.filter(org=org).count() == attempts
    assert IdentityConflict.objects.filter(org=org).count() == 2  # reused, not recorded again


def test_seeding_records_the_calls_contact_history(owner: Membership) -> None:
    """Each call has the connected attempt it came from, some have failed tries before
    it, and a few customers have failed attempts about a card they never called about."""
    org = owner.org
    out = _seed(org)

    attempts = ContactAttempt.objects.filter(org=org)
    reached = attempts.filter(outcome="connected")
    assert reached.count() == 42
    comm = Communication.objects.get(org=org, interaction_ref="cc-a01")
    attempt = reached.get(event_id="cc-a01-reached")
    assert (attempt.customer_id, attempt.campaign_id) == (comm.customer_id, comm.campaign_id)
    assert attempt.occurred_at < comm.event_time and attempt.source == "api"
    tries = attempts.exclude(outcome="connected")
    assert tries.exists() and set(tries.values_list("outcome", flat=True)) <= {
        "no_answer",
        "busy",
        "voicemail",
        "declined",
    }
    assert f"attempts: {attempts.count()} created, 0 existing" in out
    not_contacted = [
        metrics
        for customer in Customer.objects.filter(org=org)
        for metrics in contact_selectors.metrics_of(org, customer=customer)
        if metrics.first_contacted_at is None
    ]
    assert len(not_contacted) == 4
    assert {m.attempts_failed for m in not_contacted} == {3}


@pytest.mark.parametrize(
    "change",
    [_pause_a_campaign, _archive_a_card, _make_the_policy_strict],
    ids=lambda f: f.__name__,
)
def test_a_rerun_reports_the_stored_calls_whatever_changed_since(
    owner: Membership, change: Callable[[Membership], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every call goes through `ingest` again, which finds a stored one by its
    interaction ref before it checks today's campaign, card and policy, and returns it
    as it is (`created=False`): a change since the first run refuses none of them."""
    org = owner.org
    _seed(org)
    change(owner)
    results = _ingest_results(monkeypatch)
    out, err = StringIO(), StringIO()
    # No CommandError: the command exits 0.
    call_command("seed_demo", "--org-slug", org.slug, "--wait", "0", stdout=out, stderr=err)
    text = out.getvalue()
    assert [result.created for result in results] == [False] * 42
    assert {result.communication.interaction_ref for result in results} == set(CALLS)
    assert "customers: 36" in text
    assert "calls: 0 created, 42 existing" in text
    assert "scoring: 0 scored, 0 failed, 0 skipped, 42 queued" in text
    assert "refused" not in text and err.getvalue() == ""
    assert _counts(org) == (6, 6, 36, 42)
    assert len(_scoring_jobs(Communication.objects.filter(org=org))) == 42


def test_a_rerun_ingests_only_the_calls_still_missing(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = owner.org
    create_product(actor=owner, code="axis-ace", name=PRODUCTS["axis-ace"])
    _pause_a_campaign(owner)  # so the first run refuses the card's seven calls
    with pytest.raises(CommandError, match="7 of 42 calls were refused"):
        call_command(
            "seed_demo", "--org-slug", org.slug, "--wait", "0", stdout=StringIO(), stderr=StringIO()
        )
    # The card's calls can go in now; another card's stored calls must not be refused.
    _set_default_campaign(owner, "axis-ace", CampaignStatus.ACTIVE)
    _set_default_campaign(owner, "hdfc-millennia", CampaignStatus.PAUSED)
    results = _ingest_results(monkeypatch)
    out = _seed(org, "--verbosity", "2")
    created = {r.communication.interaction_ref for r in results if r.created}
    assert len(results) == 42
    assert {CALLS[ref].product_code for ref in created} == {"axis-ace"} and len(created) == 7
    assert "calls: 7 created, 35 existing" in out
    assert "cc-a04 created: MID-" in out  # an axis-ace call
    assert _counts(org) == (6, 6, 36, 42)
    assert len(_scoring_jobs(Communication.objects.filter(org=org))) == 42


def test_another_organizations_calls_are_not_this_ones(owner: Membership) -> None:
    _seed(owner.org)
    other = create_organization(
        name="Other", slug="other", owner=User.objects.create_user(email="other@example.com")
    )
    assert "calls: 42 created, 0 existing" in _seed(other)
    assert _counts(other) == (6, 6, 36, 42)


def test_a_call_carries_its_customer_card_date_and_demo_metadata(owner: Membership) -> None:
    _seed(owner.org)
    comm = Communication.objects.select_related("customer", "campaign__product").get(
        org=owner.org, interaction_ref="cc-a01"
    )
    assert comm.campaign.product.code == "hdfc-regalia-gold" and comm.campaign.is_default
    assert comm.channel == "call" and comm.source == "api" and comm.requested_model == "baseline"
    assert comm.metadata == {"demo": True, "scenario": "clear_interest", "expected": "INTERESTED"}
    assert comm.text == CALLS["cc-a01"].text
    today = timezone.now().astimezone(UTC).date()
    midnight = datetime(today.year, today.month, today.day, tzinfo=UTC)
    assert comm.event_time == midnight - timedelta(days=13)
    assert comm.customer.full_name == "Rohan Malhotra"
    assert {(i.kind, i.value_normalized) for i in comm.customer.identifiers.all()} == {
        ("phone", normalize_phone(demo_phone("a-rohan-malhotra"), region="IN")),
        ("email", "rohan.malhotra@example.com"),
    }


def test_calls_go_in_oldest_first_and_follow_ups_reach_the_same_customer(
    owner: Membership,
) -> None:
    _seed(owner.org)
    ordered = Communication.objects.filter(org=owner.org).order_by("created_at", "id")
    days = [CALLS[c.interaction_ref].days_ago for c in ordered]
    assert days == sorted(days, reverse=True)
    first, follow_up = (
        Communication.objects.get(org=owner.org, interaction_ref=ref)
        for ref in ("cc-a07", "cc-a12")
    )
    assert first.customer_id == follow_up.customer_id
    assert first.created_at < follow_up.created_at
    # Same name, different keys: two people, two customers.
    assert Customer.objects.filter(org=owner.org, full_name="Meera Pillai").count() == 2


def test_waiting_without_a_worker_says_how_to_start_one(owner: Membership) -> None:
    out = StringIO()
    call_command("seed_demo", "--org-slug", owner.org.slug, "--wait", "0.2", stdout=out)
    text = out.getvalue()
    assert "timed out after 0.2s with 42 of 42 calls still queued" in text
    assert "just dev-worker" in text and "just up" in text
    assert "outcomes:" not in text


def test_waiting_follows_the_worker_and_reports_the_outcomes(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(owner.org)
    # The worker scores the whole queue while the command sleeps between polls.
    monkeypatch.setattr(time, "sleep", lambda seconds: _score_queued(owner.org))
    out = StringIO()
    call_command("seed_demo", "--org-slug", owner.org.slug, "--wait", "60", stdout=out)
    text = out.getvalue()
    assert "waiting up to 60s for the worker" in text
    assert "worker progress: 0 of 42 done" in text and "worker progress: 42 of 42 done" in text
    assert "scoring: 42 scored, 0 failed, 0 skipped, 0 queued" in text
    assert "timed out" not in text and "just dev-worker" not in text
    found = re.search(
        r"outcomes: INTERESTED (\d+), UNCERTAIN (\d+), DISENGAGED (\d+); "
        r"(\d+) of 42 match the expected label",
        text,
    )
    assert found is not None
    interested, uncertain, disengaged, matched = map(int, found.groups())
    assert interested + uncertain + disengaged == 42
    # The guards decide four opt-outs and abstain on four thin replies, whatever the model says.
    assert disengaged >= 4 and uncertain >= 4 and matched >= 8


def test_nothing_queued_means_nothing_to_wait_for(owner: Membership) -> None:
    _seed(owner.org)
    _score_queued(owner.org)
    out = StringIO()
    call_command("seed_demo", "--org-slug", owner.org.slug, "--wait", "60", stdout=out)
    text = out.getvalue()
    assert "waiting up to" not in text
    assert "scoring: 42 scored, 0 failed, 0 skipped, 0 queued" in text
    assert "outcomes: INTERESTED" in text


def test_calls_the_organization_refuses_are_reported_and_the_rest_seeded(
    owner: Membership,
) -> None:
    product = create_product(actor=owner, code="axis-ace", name="ACE, created by hand")
    default = Campaign.objects.get(product=product, is_default=True)
    update_campaign(actor=owner, campaign=default, status=CampaignStatus.PAUSED)
    out, err = StringIO(), StringIO()
    with pytest.raises(CommandError, match="7 of 42 calls were refused"):
        call_command(
            "seed_demo", "--org-slug", owner.org.slug, "--wait", "0", stdout=out, stderr=err
        )
    assert "cc-a04 refused: Campaign 'Default' is paused" in err.getvalue()
    assert "products: 5 created, 1 reused" in out.getvalue()
    assert "calls: 35 created, 0 existing, 7 refused" in out.getvalue()
    assert Product.objects.get(org=owner.org, code="axis-ace").name == "ACE, created by hand"
    assert Communication.objects.filter(org=owner.org).count() == 35


def test_a_strict_organization_refuses_the_calls_and_says_why(owner: Membership) -> None:
    org = owner.org
    org.validation_policy = ValidationPolicy.STRICT
    org.save(update_fields=["validation_policy"])
    err = StringIO()
    with pytest.raises(CommandError, match="42 of 42 calls were refused"):
        call_command(
            "seed_demo", "--org-slug", org.slug, "--wait", "0", stdout=StringIO(), stderr=err
        )
    # The demo calls carry no address, which the strict policy requires.
    assert (
        "cc-a01 refused: The communication is incomplete "
        "(address: required by the strict validation policy)"
    ) in err.getvalue()
    assert not Communication.objects.filter(org=org).exists()


def test_an_unknown_organization_is_an_error(db: None) -> None:
    with pytest.raises(CommandError, match="No organization with slug 'nowhere'"):
        call_command("seed_demo", "--org-slug", "nowhere", "--wait", "0")


def test_an_organization_without_an_owner_is_an_error(db: None) -> None:
    Organization.objects.create(name="Ownerless", slug="ownerless")
    with pytest.raises(CommandError, match="no owner"):
        call_command("seed_demo", "--org-slug", "ownerless", "--wait", "0")


def test_an_unknown_model_is_refused_before_anything_is_written(owner: Membership) -> None:
    with pytest.raises(CommandError, match=r"Unknown or inactive model$"):
        call_command("seed_demo", "--org-slug", owner.org.slug, "--model", "gpt-9")
    assert _counts(owner.org) == (0, 0, 0, 0)


def test_a_negative_wait_is_an_error(owner: Membership) -> None:
    with pytest.raises(CommandError, match="--wait"):
        call_command("seed_demo", "--org-slug", owner.org.slug, "--wait", "-1")


def test_seeding_marks_the_organization_synthetic_once(owner: Membership) -> None:
    """Labelled examples made from the demo's invented calls must say so (ADR-0019): the
    seed sets `data_origin` through the audited service, and only the first run changes it."""
    org = owner.org
    _seed(org)
    org.refresh_from_db()
    assert org.data_origin == "synthetic"
    marked = AuditEvent.objects.filter(org=org, action="org.updated")
    assert [event.changes["data_origin"] for event in marked] == [
        {"before": "real", "after": "synthetic"}
    ]
    _seed(org)
    assert marked.count() == 1


def test_the_seeded_conflicts_are_two_customers_each_and_a_merge_settles_one(
    owner: Membership,
) -> None:
    """Each seeded conflict names two customers of the demo; resolving one as the same
    customer and merging leaves a rerun with nothing to record for it."""
    from intentguard.customers.services import merge_customers
    from intentguard.reviews.services import record_conflict_review

    org = owner.org
    _seed(org)
    first, second = IdentityConflict.objects.filter(org=org, status="open").order_by("created_at")
    assert len(first.candidate_mids) == 2 and len(second.candidate_mids) == 2
    survivor_mid, merged_mid = sorted(first.candidate_mids)
    record_conflict_review(
        actor=owner, conflict_id=first.pk, verdict="same_customer", survivor_mid=survivor_mid
    )
    merge_customers(
        actor=owner, survivor_mid=survivor_mid, merged_mid=merged_mid, conflict_id=first.pk
    )

    again = _seed(org)

    assert "conflicts: 1 open for review" in again
    assert IdentityConflict.objects.filter(org=org).count() == 2
    assert (
        Customer.objects.get(mid=merged_mid).merged_into_id
        == Customer.objects.get(mid=survivor_mid).pk
    )
