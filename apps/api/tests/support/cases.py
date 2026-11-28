"""Helpers for the case annotation tests (slice 4.9): monthly campaigns, a customer's
month of a call, an email and a form, case tasks and their cases.

The texts are invented for the tests. None copies a line of the baseline's corpora or a
text of the frozen benchmark, and no two are near-duplicates, so a version cut from them
passes every leakage check unless a test plants a leak. Nothing is scored: a case's
texts are what the customer wrote, whatever their status.
"""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from intentguard.accounts.models import User
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import create_campaign
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, form_submission, ingest
from intentguard.datasets import selectors
from intentguard.datasets.models import Annotation, AnnotationItem, AnnotationTask
from intentguard.datasets.services import CaseRequest, add_case, create_task, record_annotation
from intentguard.orgs.models import Membership, Organization, Role

CASE_RULE = "wts-case-rule-1"
OCTOBER = "2026-10"
_keys = itertools.count()

# Six customers' months: a call, an email and a form answer each, in that order of
# event time unless a test says otherwise.
MONTHS: tuple[tuple[str, str, str], ...] = (
    (
        "Agent: About the gold card upgrade. Customer: Book the branch visit for Friday, I am in.",
        "Following our call, I confirm Friday works and I will bring my salary slips.",
        "The relationship manager explained the lounge benefits patiently and clearly.",
    ),
    (
        "Agent: Calling about the home loan top up. "
        "Customer: We already refinanced elsewhere, please drop it.",
        "We closed the refinancing with another lender last week, so there is nothing to discuss.",
        "Your representative was courteous though our family has decided against borrowing more.",
    ),
    (
        "Agent: Is this a good moment for the term plan? "
        "Customer: Hard to say, my father handles insurance matters.",
        "My father is travelling until the festival and he decides about the policy.",
        "Nothing much to report yet, perhaps after the harvest season.",
    ),
    (
        "Agent: Shall I share the mutual fund factsheet? "
        "Customer: Yes, mail it and I will start the SIP this week.",
        "Received the factsheet, I have filled the mandate form for the monthly SIP.",
        "Quick onboarding, the app walkthrough over video helped a lot.",
    ),
    (
        "Agent: About the travel insurance renewal. "
        "Customer: My company covers trips now, so no renewal needed.",
        "Since my employer pays for travel cover, I will not renew this year.",
        "The agent was polite but kept repeating the same brochure points.",
    ),
    (
        "Agent: The credit limit increase is approved, shall I apply it? "
        "Customer: Hmm, maybe, give me some days to consider.",
        "I am still weighing whether a higher limit tempts me to overspend.",
        "Undecided for now, the paperwork felt lengthy but manageable.",
    ),
)
CHANNELS = ("call", "email", "form")


@dataclass(frozen=True)
class Month:
    """A customer's month in a campaign: the communications in time order."""

    campaign: Campaign
    communications: list[Communication]
    window_id: str = OCTOBER

    @property
    def customer_id(self) -> uuid.UUID:
        return self.communications[0].customer_id


def monthly(owner: Membership, product: Product, name: str = "Monthly retention") -> Campaign:
    return create_campaign(actor=owner, product=product, name=name, window_policy="monthly")


def at(day: int, hour: int = 9, month: int = 10) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=UTC)


def write(
    owner: Membership,
    campaign: Campaign,
    *,
    channel: str,
    text: str,
    when: datetime,
    phone: str,
) -> Communication:
    """One communication of the customer with `phone`, ingested and not scored."""
    fields: dict[str, object] = {
        "channel": channel,
        "campaign_id": campaign.pk,
        "event_time": when,
        "phone": phone,
        "idempotency_key": f"case-{next(_keys)}",
    }
    if channel == "form":
        fields["form"] = form_submission(
            rating=4, max_rating=5, answers=[("How was it?", text)], comment=""
        )
    else:
        fields["text"] = text
    return ingest(actor=owner, request=IngestRequest(**fields)).communication  # type: ignore[arg-type]


def month(
    owner: Membership,
    campaign: Campaign,
    n: int,
    *,
    days: Sequence[int] = (3, 10, 17),
    phone: str | None = None,
    channels: Sequence[str] = CHANNELS,
) -> Month:
    """Customer `n`'s October in `campaign`: the texts of `MONTHS[n]`, one per channel."""
    phone = phone or f"+91 98765 5{n:04d}"
    made = [
        write(owner, campaign, channel=channel, text=text, when=at(day), phone=phone)
        for channel, text, day in zip(channels, MONTHS[n], days, strict=False)
    ]
    return Month(campaign, made)


def case_task(owner: Membership, name: str = "October cases") -> AnnotationTask:
    """A case task under the case rule (its kind's default)."""
    return create_task(
        actor=owner,
        name=name,
        instructions="Label each case by wts-case-rule-1, reading its texts in order.",
        selection=None,
        kind="case",
    )


ADDER = "case-adder@example.com"


def adder(org: Organization) -> Membership:
    """The researcher who adds the tests' cases from their decisions: not blind, so
    never one of their annotators (409 `adder_not_blind`)."""
    found = Membership.objects.filter(org=org, user__email=ADDER).first()
    if found is None:
        user = User.objects.create_user(email=ADDER, password="a-case-adder-password")
        found = Membership.objects.create(org=org, user=user, role=Role.RESEARCHER)
    return Membership.objects.select_related("org", "user").get(pk=found.pk)


def add(owner: Membership, task: AnnotationTask, of: Month) -> AnnotationItem:
    """`of` added to `task` by the organization's case adder (`adder`), never `owner`,
    who stays free to annotate it."""
    return add_case(
        actor=adder(owner.org),
        task_id=task.pk,
        case=CaseRequest(
            customer_id=of.customer_id,
            campaign_id=of.campaign.pk,
            window_id=of.window_id,
        ),
    )


def read(item: AnnotationItem) -> str:
    """The `texts_digest` of the case as a person reads it now (its annotate view)."""
    return selectors.case_view(item).texts_digest


def annotate(
    reader: Membership, task: AnnotationTask, item: AnnotationItem, value: str, **fields: str
) -> Annotation:
    """`reader` reads the case now and annotates it with what they read."""
    return record_annotation(
        actor=reader,
        task_id=task.pk,
        item_id=item.pk,
        label=value,
        texts_digest=read(item),
        **fields,
    )


def label(
    task: AnnotationTask, item: AnnotationItem, readers: Sequence[Membership], labels: Sequence[str]
) -> None:
    for reader, value in zip(readers, labels, strict=True):
        annotate(reader, task, item, value)
