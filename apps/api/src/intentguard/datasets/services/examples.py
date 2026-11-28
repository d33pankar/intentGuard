"""Writing labelled examples (ADR-0019, ADR-0029). Called inside the transaction of the
review or the annotation that records them; that write's audit event is theirs too."""

from __future__ import annotations

from intentguard.audit.services import NotInTransactionError
from intentguard.catalog.models import Policy
from intentguard.communications.models import Assessment, Communication
from intentguard.datasets.models import AnnotationItem, Consent, LabeledExample
from intentguard.domain.annotation import ExampleScope
from intentguard.orgs.models import Membership, Organization


def record_example(
    *,
    org: Organization,
    communication: Communication,
    assessment: Assessment | None,
    label: str,
    source: str,
    annotator: Membership,
    policy: Policy | None,
    annotation_item: AnnotationItem | None = None,
    scenario: str = "",
    style: str = "",
    agreement: str = "",
    scope: str = ExampleScope.COMMUNICATION,
    case_key: str = "",
) -> LabeledExample:
    """One example: the annotator's label for the communication, with the origin ingest
    stamped on the communication, the organization's training consent as it is now,
    the transcript's hash (never its text), and what the model said about it. An
    annotation's example also names its item, how its label was reached (`agreement`),
    and the scenario and style. A verdict on a fused decision labels its case (`scope`
    `case`, with the case's key; ADR-0035): its communication is the case's newest, and
    no text-level reader takes it for that text's label."""
    if (scope == ExampleScope.CASE) != bool(case_key):
        msg = "a case-scoped example names its case, and only a case-scoped one"
        raise ValueError(msg)
    from django.db import connection

    if not connection.in_atomic_block:
        raise NotInTransactionError("record_example must run inside the write's transaction")
    # Consent as it is now, not as the request loaded it; the origin is the text's own,
    # stamped at ingest: the organization's flag may have changed since (ADR-0029).
    consent = (
        Organization.objects.filter(pk=org.pk).values_list("training_consent", flat=True).get()
    )
    origin = communication.origin
    return LabeledExample.objects.create(
        org=org,
        communication=communication,
        assessment=assessment,
        label=label,
        source=source,
        annotator=annotator.user,
        annotator_role=annotator.role,
        origin=origin,
        consent=Consent.GRANTED if consent else Consent.NOT_GRANTED,
        text_sha256=communication.text_sha256,
        model_version=assessment.model_version if assessment is not None else None,
        model_label=assessment.label if assessment is not None else "",
        model_score=assessment.score if assessment is not None else None,
        policy=policy,
        annotation_item=annotation_item,
        scenario=scenario,
        style=style,
        agreement=agreement,
        scope=scope,
        case_key=case_key,
    )
