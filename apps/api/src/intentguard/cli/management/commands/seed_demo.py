"""Seed an organization with the demo credit-card calls; the worker scores them.

    manage.py seed_demo --org-slug lab [--model zeroshot] [--wait 120]
        [--candidate] [--no-calls]

Six cards (HDFC Bank, Axis Bank, ICICI Bank, SBI Card), 36 customers and 42
invented calls covering every outcome (`intentguard/cli/demo`). Everything goes
through the services as the organization's first owner, the way the API would:
missing products get their Default campaign, customers are resolved by phone
and email, and each call is ingested and queued for scoring. Reruns are
idempotent: a call's id is its `interaction_ref`, so `ingest` returns a call
already stored as it is, before it checks the campaign, the card or the
validation policy. A campaign paused, a card archived or a strict policy since
the first run never refuses one; only the missing calls are stored and queued.

The calls get a contact history too (ADR-0020): failed tries and the connected
attempt each transcript came from, and for a few customers failed attempts
about a card they never called about. Event ids and times derive from the
stored calls, so a rerun replays the same events and records nothing. Two
deliberate identity conflicts (one customer's phone with another's email) are
left open for the review queue (ADR-0022); a rerun meets them again by their
fingerprint, is answered with them once they are reviewed as the same or as
different customers, and finds one customer once they are merged.

`--candidate` also registers the demo's candidate model (ADR-0030): a small `tfidf`
model version trained on the frozen benchmark's train split, which ships with the
package (`intentguard/cli/demo/tfidf-candidate`), and imports the val run that evaluated
it as the organization's run, so an owner can promote it with its evidence. A rerun
finds both and writes nothing. `--no-calls` leaves the calls out (the journeys need
the candidate alone).
"""

from __future__ import annotations

import hashlib
import tempfile
import time
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from django.core.management.base import CommandError, CommandParser
from django.utils import timezone

from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog import services as catalog_services
from intentguard.cli.demo import candidate
from intentguard.cli.demo.credit_cards import (
    PRODUCTS,
    DemoCall,
    customers_of,
    load_calls,
    oldest_first,
)
from intentguard.communications import selectors as communication_selectors
from intentguard.communications.models import Channel, CommunicationStatus, Source
from intentguard.communications.services import IngestRequest, ingest
from intentguard.contacts.models import AttemptSource
from intentguard.contacts.services import ImportReport, SubmittedRecord, record_attempts
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.customers.models import IdentityConflict
from intentguard.customers.services import IdentityConflictError, resolve_customer
from intentguard.domain.contacts import ContactRecord
from intentguard.domain.identity import ConflictSource
from intentguard.domain.labels import Label
from intentguard.experiments import selectors as run_selectors
from intentguard.experiments.services import import_run
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry.services import register_candidate, resolve_model
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs.models import DataOrigin, Membership, Organization
from intentguard.orgs.services import update_organization

DEFAULT_WAIT_SECONDS = 120.0
POLL_SECONDS = 2.0
WORKER_HINT = (
    "Start a worker to score them: `just dev-worker` on the host, or the Compose stack "
    "(`just up`) with its worker service. Rerun this command to see the outcomes."
)
# The contact history: a call's failed tries (zero to two) and the connected attempt it
# came from, all in the hours before the call's stored time; and for a few customers
# failed attempts about another card, which show as not contacted.
TRY_OUTCOMES = ("no_answer", "busy", "voicemail")
NOT_CONTACTED_CUSTOMERS = 4
NOT_CONTACTED_OUTCOMES = ("no_answer", "busy", "declined")


@dataclass(frozen=True, slots=True)
class Seeded:
    call: DemoCall
    communication_id: uuid.UUID
    customer_id: uuid.UUID
    created: bool
    customer_mid: str
    event_time: datetime


@dataclass(frozen=True, slots=True)
class Refused:
    call: DemoCall
    reason: str


class Command(ScopedCommand):
    help = "Seed demo credit-card products, customers and calls, then wait for their scoring"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--org-slug", default="lab")
        parser.add_argument(
            "--model", default=None, help="model to score with (default: the default model)"
        )
        parser.add_argument(
            "--wait",
            type=float,
            default=DEFAULT_WAIT_SECONDS,
            help="seconds to wait for the worker to score the calls (0: do not wait)",
        )
        parser.add_argument(
            "--candidate",
            action="store_true",
            help="also register the demo's candidate model and import its val run",
        )
        parser.add_argument(
            "--no-calls", action="store_true", help="seed no calls (with --candidate)"
        )

    def handle(self, *args: Any, **options: Any) -> None:
        wait = float(options["wait"])
        if wait < 0:
            raise CommandError("--wait takes zero or more seconds")
        owner = _owner_of(options["org_slug"])
        model = _model_name(owner.org, options["model"])  # before anything is written
        if options["candidate"]:
            self.stdout.write(_seed_candidate(owner))
        if options["no_calls"]:
            return
        org = owner.org
        calls = load_calls()
        self.stdout.write(
            f"Seeding {len(calls)} demo credit-card calls into {org.name} ({org.slug}) "
            f"as {owner.user.email}; new calls ask for model {model}"
        )
        _mark_synthetic(owner)
        products = _ensure_products(owner)
        seeded, refused = self._ingest(owner, calls, model, verbose=options["verbosity"] > 1)
        attempts = self._record_attempts(owner, calls, seeded)
        conflicts = _record_conflicts(owner, calls)
        ids = [s.communication_id for s in seeded]
        waited = wait > 0 and _queued(org, ids) > 0
        if waited:
            self._wait_for_scoring(org, ids, wait)
        self._report(org, products, seeded, refused, attempts, conflicts=conflicts, waited=waited)
        if refused:
            raise CommandError(f"{len(refused)} of {len(calls)} calls were refused; reasons above")

    def _ingest(
        self, owner: Membership, calls: Sequence[DemoCall], model: str, *, verbose: bool
    ) -> tuple[list[Seeded], list[Refused]]:
        """Every call through `ingest`, oldest first (see `oldest_first`).

        A call stored by an earlier run comes back as it is (`created=False`):
        `ingest` finds it by its interaction ref before checking anything that may
        have changed since, such as the campaign's status.
        """
        phones = {customer.key: customer.phone for customer in customers_of(calls)}
        today = timezone.now().astimezone(UTC).date()  # a date of call is a UTC day
        seeded: list[Seeded] = []
        refused: list[Refused] = []
        for call in oldest_first(calls):
            request = _request(call, phones[call.customer_key], today, model)
            try:
                result = ingest(actor=owner, request=request)
            except DomainError as exc:
                reason = _reason(exc)
                refused.append(Refused(call, reason))
                self.stderr.write(f"{call.id} refused: {reason}")
                continue
            comm, created = result.communication, result.created
            seeded.append(
                Seeded(call, comm.pk, comm.customer_id, created, comm.customer.mid, comm.event_time)
            )
            if verbose:
                state = "created" if created else "existing"
                self.stdout.write(
                    f"{call.id} {state}: {comm.customer.mid} {call.customer_name}, "
                    f"{call.product_code}"
                )
        return seeded, refused

    def _record_attempts(
        self, owner: Membership, calls: Sequence[DemoCall], seeded: Sequence[Seeded]
    ) -> ImportReport | None:
        """The stored calls' contact history, through `record_attempts` as a dialer's
        request would go; a rerun submits the same events, which are duplicates."""
        submissions = _attempt_submissions(calls, seeded)
        if not submissions:
            return None
        report = record_attempts(actor=owner, submissions=submissions, source=AttemptSource.API)
        for result in report.results:
            if result.status not in ("created", "duplicate"):
                problems = "; ".join(f"{p.field} {p.message}" for p in result.problems)
                self.stderr.write(f"attempt {result.event_id} {result.status}: {problems}")
        return report

    def _wait_for_scoring(
        self, org: Organization, ids: Sequence[uuid.UUID], seconds: float
    ) -> None:
        """Poll until none of the calls is queued; on timeout, say how to start a worker."""
        self.stdout.write(f"waiting up to {seconds:g}s for the worker")
        deadline = time.monotonic() + seconds
        last: int | None = None
        while (queued := _queued(org, ids)) > 0:
            if queued != last:
                self.stdout.write(f"worker progress: {len(ids) - queued} of {len(ids)} done")
                last = queued
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.stdout.write(
                    self.style.WARNING(
                        f"timed out after {seconds:g}s with {queued} of {len(ids)} calls "
                        f"still queued. {WORKER_HINT}"
                    )
                )
                return
            time.sleep(min(POLL_SECONDS, remaining))
        self.stdout.write(f"worker progress: {len(ids)} of {len(ids)} done")

    def _report(
        self,
        org: Organization,
        products: tuple[int, int],
        seeded: Sequence[Seeded],
        refused: Sequence[Refused],
        attempts: ImportReport | None,
        *,
        conflicts: int,
        waited: bool,
    ) -> None:
        ids = [s.communication_id for s in seeded]
        statuses = Counter(communication_selectors.statuses_of(org, ids).values())
        labels = communication_selectors.latest_labels(org, ids)
        created = sum(s.created for s in seeded)
        refusals = f", {len(refused)} refused" if refused else ""
        queued = statuses[CommunicationStatus.PENDING]
        self.stdout.write(f"products: {products[0]} created, {products[1]} reused")
        self.stdout.write(f"customers: {len({s.customer_id for s in seeded})}")
        self.stdout.write(f"calls: {created} created, {len(seeded) - created} existing{refusals}")
        if attempts is not None:
            self.stdout.write(_attempts_line(attempts))
        self.stdout.write(f"conflicts: {conflicts} open for review")
        self.stdout.write(
            f"scoring: {statuses[CommunicationStatus.SCORED]} scored, "
            f"{statuses[CommunicationStatus.FAILED]} failed, "
            f"{statuses[CommunicationStatus.SKIPPED]} skipped, {queued} queued"
        )
        if labels:
            self.stdout.write(_outcomes(seeded, labels))
        if queued and not waited:
            self.stdout.write(f"{queued} calls are queued for the worker. {WORKER_HINT}")


def _owner_of(slug: str) -> Membership:
    org = org_selectors.organization_by_slug(slug)
    if org is None:
        raise CommandError(f"No organization with slug {slug!r}; create one with `just bootstrap`")
    owner = org_selectors.first_owner(org)
    if owner is None:
        raise CommandError(f"Organization {slug!r} has no owner to act as")
    return owner


def _model_name(org: Organization, requested: str | None) -> str:
    """The model the calls ask for, checked before anything is written."""
    try:
        return resolve_model(org, requested or None, None).name
    except DomainError as exc:
        raise CommandError(str(exc)) from exc


def _seed_candidate(owner: Membership) -> str:
    """The demo's candidate, registered for the owner's organization with its val run's
    headline figures, and that run imported as the organization's. A rerun finds the
    version (the same bundle, or it refuses) and the run, and writes nothing."""
    org = owner.org
    export = candidate.val_run()
    bundle = candidate.bundle_bytes()
    imported_run = run_selectors.run_by_id(export.run.id)
    if imported_run is not None and imported_run.org_id != org.pk:
        # Runs keep their ids: checked before anything is written, so no candidate is
        # left without its evidence.
        raise CommandError(
            f"The demo candidate's val run is already in this database for another "
            f"organization: one organization per database takes the demo candidate, "
            f"and {org.slug} is not it"
        )
    existing = model_selectors.version_named(org, candidate.NAME, candidate.VERSION)
    try:
        if existing is None:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "bundle.zip"
                path.write_bytes(bundle)
                model = register_candidate(
                    actor=owner,
                    bundle_path=path,
                    name=candidate.NAME,
                    version=candidate.VERSION,
                    label=candidate.LABEL,
                    description=candidate.DESCRIPTION,
                    metrics=candidate.metrics_of(export),
                    measured_sha256=str(export.run.artifacts.get("bundle_sha256", "")),
                )
        elif existing.artifact_sha256 != hashlib.sha256(bundle).hexdigest():
            raise CommandError(
                f"{org.slug} holds {candidate.NAME} {candidate.VERSION} with another bundle"
            )
        else:
            model = existing
        imported = import_run(export, owner=org)
    except DomainError as exc:
        raise CommandError(_reason(exc)) from None
    state = "registered" if existing is None else "already registered"
    run_state = "imported" if imported.created else "already here"
    return (
        f"candidate: {model.name} {model.version} {state} ({model.status}), "
        f"its val run {imported.run.pk} {run_state}"
    )


def _ensure_products(owner: Membership) -> tuple[int, int]:
    """Create the missing cards; a code that exists is reused as it is. (created, reused)"""
    existing = {p.code for p in catalog_selectors.products_of(owner.org, include_archived=True)}
    missing = [code for code in PRODUCTS if code not in existing]
    for code in missing:
        catalog_services.create_product(
            actor=owner, code=code, name=PRODUCTS[code], metadata={"demo": True}
        )
    return len(missing), len(PRODUCTS) - len(missing)


def _request(call: DemoCall, phone: str, today: date, model: str) -> IngestRequest:
    return IngestRequest(
        text=call.text,
        channel=Channel.CALL,  # a stored call is found by its channel and interaction ref
        product_code=call.product_code,
        phone=phone,
        email=call.email,
        full_name=call.customer_name,
        date_of_call=(today - timedelta(days=call.days_ago)).isoformat(),
        interaction_ref=call.id,
        source=Source.API,
        model=model,
        metadata={"demo": True, "scenario": call.scenario, "expected": call.expected},
    )


def _digest(key: str) -> int:
    return int(hashlib.sha256(key.encode("utf-8")).hexdigest(), 16)


def _attempt_submissions(
    calls: Sequence[DemoCall], seeded: Sequence[Seeded]
) -> list[SubmittedRecord]:
    """The contact history of the stored calls, derived from them alone (ids, times
    and customers), so that every run submits the same events."""
    records: list[ContactRecord] = []
    for s in seeded:
        digest = _digest(s.call.id)
        reached_at = s.event_time - timedelta(hours=1)
        agent = f"agent-{digest % 5 + 1}"
        for n in range(digest % 3):
            records.append(
                ContactRecord(
                    event_id=f"{s.call.id}-try-{n + 1}",
                    occurred_at=reached_at - timedelta(minutes=20 * (n + 1)),
                    channel="call",
                    outcome=TRY_OUTCOMES[(digest + n) % len(TRY_OUTCOMES)],
                    mid=s.customer_mid,
                    product_code=s.call.product_code,
                    agent_ref=agent,
                )
            )
        records.append(
            ContactRecord(
                event_id=f"{s.call.id}-reached",
                occurred_at=reached_at,
                channel="call",
                outcome="connected",
                mid=s.customer_mid,
                product_code=s.call.product_code,
                duration_seconds=120 + digest % 480,
                agent_ref=agent,
            )
        )
    records.extend(_not_contacted_records(calls, seeded))
    return [SubmittedRecord(row=i, record=r) for i, r in enumerate(records, start=1)]


def _not_contacted_records(
    calls: Sequence[DemoCall], seeded: Sequence[Seeded]
) -> list[ContactRecord]:
    """For the first few customers of the data file, failed attempts about the card
    after theirs in the catalogue, in the days before their earliest stored call:
    pairs with tries and no contact."""
    earliest: dict[str, Seeded] = {}
    for s in sorted(seeded, key=lambda s: (s.event_time, s.call.id)):
        earliest.setdefault(s.call.customer_key, s)
    codes = list(PRODUCTS)
    records = []
    for customer in customers_of(calls)[:NOT_CONTACTED_CUSTOMERS]:
        first = earliest.get(customer.key)
        if first is None:
            continue
        other = codes[(codes.index(first.call.product_code) + 1) % len(codes)]
        for n, outcome in enumerate(NOT_CONTACTED_OUTCOMES, start=1):
            records.append(
                ContactRecord(
                    event_id=f"{customer.key}-{other}-try-{n}",
                    occurred_at=first.event_time - timedelta(days=n, hours=14),
                    channel="call",
                    outcome=outcome,
                    mid=first.customer_mid,
                    product_code=other,
                )
            )
    return records


# Customers of the data file whose phone is submitted with another's email: the first
# two with an email are the email side, the next two the phone side.
CONFLICT_PAIRS = 2


def _record_conflicts(owner: Membership, calls: Sequence[DemoCall]) -> int:
    """Two disagreements the reviewers can work: each one customer's phone with another
    customer's email, submitted as a customer form would. A submission that meets the
    conflict already recorded (or resolved) is answered with it and records nothing;
    one that meets a merged pair is just that customer. Returns how many are open."""
    customers = customers_of(calls)
    with_email = [c for c in customers if c.email][:CONFLICT_PAIRS]
    phone_side = [c for c in customers if c not in with_email][:CONFLICT_PAIRS]
    for by_phone, by_email in zip(phone_side, with_email, strict=True):
        try:
            resolve_customer(
                actor=owner,
                phone=by_phone.phone,
                email=by_email.email,
                full_name=by_phone.name,
                source=ConflictSource.CUSTOMER_FORM,
            )
        except IdentityConflictError:
            continue  # recorded, or answered with the one already recorded
    return IdentityConflict.objects.for_org(owner.org).filter(status="open").count()


def _attempts_line(report: ImportReport) -> str:
    others = report.event_conflicts + report.identity_conflicts + report.rejected
    not_recorded = f", {others} not recorded (see above)" if others else ""
    return f"attempts: {report.created} created, {report.duplicates} existing{not_recorded}"


def _reason(exc: DomainError) -> str:
    """The service's message and field errors; services never quote the transcript."""
    details = "; ".join(f"{f.field}: {f.message}" for f in exc.fields)
    return f"{exc} ({details})" if details else str(exc)


def _queued(org: Organization, ids: Sequence[uuid.UUID]) -> int:
    statuses = communication_selectors.statuses_of(org, ids)
    return sum(1 for status in statuses.values() if status == CommunicationStatus.PENDING)


def _outcomes(seeded: Sequence[Seeded], labels: Mapping[uuid.UUID, str]) -> str:
    """Label counts of the scored calls and how many match the expected label."""
    counts = Counter(labels.values())
    expected = {s.communication_id: s.call.expected for s in seeded}
    matched = sum(1 for pk, label in labels.items() if expected[pk] == label)
    tally = ", ".join(f"{label} {counts[label]}" for label in Label)
    return f"outcomes: {tally}; {matched} of {len(labels)} match the expected label"


def _mark_synthetic(owner: Membership) -> None:
    """The demo's calls are invented: the organization says so, and every labelled
    example made from them carries that origin (ADR-0019). Acting as the owner, the
    change is audited; an organization already marked changes nothing."""
    update_organization(membership=owner, data_origin=DataOrigin.SYNTHETIC)
