"""Helpers for the annotation tests (ADR-0029): members of each role, calls to
annotate, tasks over them, and the readings two people give.

The calls are invented for the tests. None copies a line of the baseline's corpora or
a text of the frozen benchmark, and no two are near-duplicates, so a version cut from
them passes every leakage check unless a test plants a leak.
"""

from __future__ import annotations

from collections.abc import Sequence

from intentguard.accounts.models import User
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest
from intentguard.datasets.models import AnnotationItem, AnnotationTask
from intentguard.datasets.services import TaskSelection, create_task, record_annotation
from intentguard.orgs.models import Membership, Organization, Role

PASSWORD = "an-annotation-test-password"
CALLS = (
    "Agent: Hello, this is about the travel card. "
    "Customer: I need to check with my wife before deciding anything about cards.",
    "Agent: Calling about the platinum offer. "
    "Customer: Please stop calling, we are not switching providers this year.",
    "Agent: Can I book a demo? Customer: Thursday at four works, put me down for the demo.",
    "Agent: Any questions on the loan? "
    "Customer: The rate looks fine but the paperwork scares me a bit.",
    "Agent: Shall I send the forms? "
    "Customer: Send them over tonight and I will sign them tomorrow morning.",
    "Agent: Is now a good time? Customer: I am driving, maybe some other week, not sure really.",
    "Agent: Did you get our letter? "
    "Customer: Honestly I threw it away, no interest at all in that.",
    "Agent: Would you like the upgrade? "
    "Customer: Hmm, my neighbour said it was useful, let me think it over.",
)


def member(org: Organization, role: str, email: str | None = None) -> Membership:
    """A new member of `org` with `role`, loaded as the services read an actor."""
    user = User.objects.create_user(email=email or f"{role}@example.com", password=PASSWORD)
    created = Membership.objects.create(org=org, user=user, role=role)
    return Membership.objects.select_related("org", "user").get(pk=created.pk)


def reviewer(org: Organization) -> Membership:
    return member(org, Role.REVIEWER, "annotator@example.com")


def researcher(org: Organization) -> Membership:
    return member(org, Role.RESEARCHER, "researcher@example.com")


def calls(
    owner: Membership,
    texts: Sequence[str] = CALLS,
    *,
    first_phone: int = 9876540000,
    product_code: str = "gold-card",
) -> list[Communication]:
    """One call per text, each from its own customer, not scored."""
    return [
        ingest(
            actor=owner,
            request=IngestRequest(
                text=text, product_code=product_code, phone=f"+91 {first_phone + n}"
            ),
        ).communication
        for n, text in enumerate(texts)
    ]


def task_over(
    owner: Membership,
    size: int,
    *,
    seed: int = 7,
    name: str = "Calls to label",
    not_in_other_task: bool = False,
) -> AnnotationTask:
    """A task drawn from every call of the organization that still holds its text."""
    return create_task(
        actor=owner,
        name=name,
        instructions="Label the customer's intent by wts-label-rule-1.",
        label_rule="wts-label-rule-1",
        selection=TaskSelection(sample_size=size, seed=seed, not_in_other_task=not_in_other_task),
    )


def items_of(task: AnnotationTask) -> list[AnnotationItem]:
    return list(
        AnnotationItem.objects.filter(task=task)
        .select_related("communication")
        .order_by("position")
    )


def label_all(task: AnnotationTask, annotator: Membership, labels: Sequence[str]) -> None:
    """`annotator` labels the task's items in order, one label each."""
    for item, label in zip(items_of(task), labels, strict=True):
        record_annotation(actor=annotator, task_id=task.pk, item_id=item.pk, label=label)
