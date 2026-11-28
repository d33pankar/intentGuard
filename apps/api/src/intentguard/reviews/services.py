"""Review writes (ADR-0019): assigning queue items, and recording a verdict.

A verdict is one transaction: the human decision version (`decisions.services`),
the labelled example when a label was given (`datasets.services`), the `Review`
row, the pair's assignment removed, and the audit event. The database requires
the audit event for the review, and the review for the human version, when the
transaction commits (`reviews/0003_audit_invariants`), so a failure anywhere
leaves nothing behind.
"""

from __future__ import annotations

import uuid

from django.db import IntegrityError, transaction
from django.db.models import Q

from intentguard.audit.services import record
from intentguard.core.db import violated_constraint
from intentguard.core.errors import FieldError, InvalidInputError, NotFoundError
from intentguard.customers import selectors as customer_selectors
from intentguard.customers import services as customer_services
from intentguard.customers.models import ConflictStatus, Customer, IdentityConflict
from intentguard.customers.selectors import effective_customer_id
from intentguard.customers.services import ConflictAlreadyResolvedError
from intentguard.datasets import services as dataset_services
from intentguard.decisions import selectors as decision_selectors
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import Decision
from intentguard.decisions.services import (
    DecisionSupersededError,
    NotInReviewError,
    lock_effective_customer,
)
from intentguard.domain.annotation import ExampleScope
from intentguard.domain.audit import AuditAction, changes_between
from intentguard.domain.auth import Permission, can
from intentguard.domain.cases import case_key
from intentguard.domain.labels import DecisionSource, DecisionStatus
from intentguard.domain.masking import mask_text
from intentguard.domain.merge import conflict_review_problems
from intentguard.domain.reviews import ReviewKind, Verdict, review_problems
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import require
from intentguard.reviews.models import AssignmentSubject, Review, ReviewAssignment

ASSIGNMENT_TAKEN = "uniq_assignment_decision_pair"
CONFLICT_ASSIGNMENT_TAKEN = "uniq_assignment_conflict"
# The fields of a decision a verdict changes; none is personal data.
_VERDICT_FIELDS = ("status", "engine_resolution", "to_stop")


def _state_of(decision: Decision) -> dict[str, object]:
    return {field: getattr(decision, field) for field in _VERDICT_FIELDS}


def assign(
    *, actor: Membership, decision_id: uuid.UUID, assignee_membership_id: uuid.UUID | None
) -> ReviewAssignment:
    """Assign the pair a decision belongs to, to a member who may decide (the actor when
    none is named). Only a pair whose current version is in review can be assigned:
    the check runs under the effective customer's lock, the one every verdict takes,
    so an assignment never lands on a pair a verdict just closed. Reassigning replaces
    the assignee; the event says both."""
    require(actor, Permission.REVIEWS_DECIDE)
    assignee = _assignee(actor, assignee_membership_id)
    decision = decision_selectors.decision_or_404(actor.org, decision_id)
    try:
        return _assign(actor, assignee, decision)
    except IntegrityError as exc:
        if violated_constraint(exc) != ASSIGNMENT_TAKEN:
            raise
    # Another request assigned the pair after this one looked: the second look updates it.
    return _assign(actor, assignee, decision)


@transaction.atomic
def _assign(actor: Membership, assignee: Membership, decision: Decision) -> ReviewAssignment:
    locked = lock_effective_customer(decision.org_id, decision.customer_id)
    current = decision_selectors.current_decision_for(
        actor.org, decision.customer, decision.campaign
    )
    if current is None or current.pk != decision.pk:
        raise DecisionSupersededError("A newer version of this decision exists; reload")
    if decision.status != DecisionStatus.REQUIRES_REVIEW:
        raise NotInReviewError("This decision is not in review")
    pair = {
        "subject_kind": AssignmentSubject.DECISION,
        "customer_id": locked.pk,
        "campaign_id": decision.campaign_id,
        "window_id": decision.window_id,
    }
    existing = (
        ReviewAssignment.objects.for_org(actor.org)
        .select_for_update(no_key=True, of=("self",))
        .filter(**pair)
        .first()
    )
    previous = existing.assignee_id if existing is not None else None
    if existing is None:
        assignment = ReviewAssignment.objects.create(
            org=actor.org, assignee=assignee, assigned_by=actor, **pair
        )
    else:
        assignment = existing
        if assignment.assignee_id != assignee.pk:
            assignment.assignee = assignee
            assignment.assigned_by = actor
            assignment.save(update_fields=["assignee", "assigned_by", "updated_at"])
    if previous == assignee.pk:
        return _loaded(assignment)  # already theirs: nothing changed, nothing recorded
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=AuditAction.REVIEW_ASSIGNED,
        subject_type="review_assignment",
        subject_id=assignment.pk,
        subject_label=decision.customer.mid,
        context={
            "decision_id": str(decision.pk),
            "campaign_id": str(decision.campaign_id),
            "assignee_membership_id": str(assignee.pk),
            "previous_assignee_membership_id": str(previous) if previous else None,
        },
    )
    return _loaded(assignment)


def _loaded(assignment: ReviewAssignment) -> ReviewAssignment:
    """The row with what its payload reads, read inside the transaction that wrote it."""
    return ReviewAssignment.objects.select_related("assignee__user").get(pk=assignment.pk)


def _assignee(actor: Membership, membership_id: uuid.UUID | None) -> Membership:
    if membership_id is None or membership_id == actor.pk:
        return actor
    member = (
        Membership.objects.filter(org_id=actor.org_id, pk=membership_id)
        .select_related("user")
        .first()
    )
    if member is None or not can(member.role, Permission.REVIEWS_DECIDE):
        problem = "must be a member of the organization who may decide reviews"
        raise InvalidInputError(
            f"The assignee {problem}", fields=[FieldError("assignee_membership_id", problem)]
        )
    return member


@transaction.atomic
def unassign(*, actor: Membership, assignment_id: uuid.UUID) -> None:
    require(actor, Permission.REVIEWS_DECIDE)
    assignment = (
        ReviewAssignment.objects.for_org(actor.org)
        .select_for_update(of=("self",))  # the customer join is nullable: lock this row only
        .select_related("customer")
        .filter(pk=assignment_id)
        .first()
    )
    if assignment is None:
        raise NotFoundError("Assignment not found")
    context = {
        "subject_kind": assignment.subject_kind,
        "assignee_membership_id": str(assignment.assignee_id),
        "campaign_id": str(assignment.campaign_id) if assignment.campaign_id else None,
    }
    label = assignment.customer.mid if assignment.customer is not None else ""
    assignment.delete()
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=AuditAction.REVIEW_UNASSIGNED,
        subject_type="review_assignment",
        subject_id=assignment_id,
        subject_label=label,
        context=context,
    )


def record_review(
    *,
    actor: Membership,
    kind: str,
    decision_id: uuid.UUID,
    verdict: str,
    label: str | None,
    note: str = "",
) -> Review:
    """A verdict on a decision, as one transaction: the new version, the labelled
    example (when a label was given), the review, the pair's assignment gone, and the
    audit event. Refusals are the decision service's 409s and the rules' 422."""
    require(actor, Permission.REVIEWS_DECIDE)
    note = _stored_note(actor.org, note)
    problems = review_problems(kind, verdict, label=label, note=note)
    if problems:
        raise InvalidInputError(
            "The review is incomplete", fields=[FieldError(p.field, p.message) for p in problems]
        )
    source = DecisionSource.REVIEW if kind == ReviewKind.DECIDE else DecisionSource.OVERRIDE
    note = note.strip()
    with transaction.atomic():
        reviewed = decision_selectors.decision_or_404(actor.org, decision_id)
        before = _state_of(reviewed)
        resulting = decision_services.record_human_decision(
            reviewed=reviewed, verdict=Verdict(verdict), author=actor, source=source
        )
        assessment = decision_selectors.assessment_behind(reviewed)
        example = None
        if label and assessment is not None:
            # A fused version's verdict labels the case (the pair's window), not its
            # newest text (ADR-0035): text-level training reads communication-scoped
            # examples only.
            example = dataset_services.record_example(
                org=actor.org,
                communication=assessment.communication,
                assessment=assessment,
                label=label,
                source=source.value,
                annotator=actor,
                policy=reviewed.policy,
                scope=ExampleScope.CASE if reviewed.is_windowed else ExampleScope.COMMUNICATION,
                case_key=case_key_of(reviewed) if reviewed.is_windowed else "",
            )
        review = Review.objects.create(
            org=actor.org,
            kind=kind,
            decision=reviewed,
            resulting_decision=resulting,
            labeled_example=example,
            reviewer=actor.user,
            reviewer_role=actor.role,
            verdict=verdict,
            label=label or "",
            note=note,
        )
        _clear_assignment(actor, reviewed)
        record(
            org=actor.org,
            actor=audit_actor(actor),
            action=(
                AuditAction.REVIEW_RECORDED
                if kind == ReviewKind.DECIDE
                else AuditAction.DECISION_OVERRIDDEN
            ),
            subject_type="review",
            subject_id=review.pk,
            subject_label=reviewed.customer.mid,
            changes=changes_between(before, _state_of(resulting)),
            context={
                "kind": kind,
                "verdict": verdict,
                "label": label or None,
                "decision_id": str(reviewed.pk),
                "resulting_decision_id": str(resulting.pk),
                "labeled_example_id": str(example.pk) if example is not None else None,
                "communication_id": (
                    str(assessment.communication_id) if assessment is not None else None
                ),
                "campaign_id": str(reviewed.campaign_id),
            },
        )
    return review


def case_key_of(decision: Decision) -> str:
    """The case a fused version decides (ADR-0035): its effective customer, campaign and
    window, by ids: a month's id, or a rolling window's end (`20261120T090000Z`), so two
    verdicts months apart in one rolling series are two cases. A merge later regroups
    the customer; the key says which pair the verdict was given for then. At most 90
    characters (`datasets_labeledexample.case_key` holds 100)."""
    effective = effective_customer_id(decision.org_id, decision.customer_id)
    return case_key(effective, decision.campaign_id, decision.window_id, decision.window_end)


def _clear_assignment(actor: Membership, reviewed: Decision) -> None:
    """The pair's assignments, keyed on the effective customer or on a customer since
    merged into it (an assignment made before a merge follows it at read time)."""
    effective = effective_customer_id(actor.org, reviewed.customer_id)
    ReviewAssignment.objects.for_org(actor.org).filter(
        Q(customer_id=effective) | Q(customer__merged_into_id=effective),
        subject_kind=AssignmentSubject.DECISION,
        campaign_id=reviewed.campaign_id,
        window_id=reviewed.window_id,
    ).delete()


# ---- identity conflicts (ADR-0022) -------------------------------------------------------


def assign_conflict(
    *, actor: Membership, conflict_id: uuid.UUID, assignee_membership_id: uuid.UUID | None
) -> ReviewAssignment:
    """Assign an open conflict to a member who may decide (the actor when none is named),
    under the conflict's row lock, so an assignment never lands on a conflict a verdict
    just closed. Reassigning replaces the assignee; the event says both."""
    require(actor, Permission.REVIEWS_DECIDE)
    assignee = _assignee(actor, assignee_membership_id)
    conflict = customer_selectors.conflict_or_404(actor.org, conflict_id)
    try:
        return _assign_conflict(actor, assignee, conflict)
    except IntegrityError as exc:
        if violated_constraint(exc) != CONFLICT_ASSIGNMENT_TAKEN:
            raise
    # Another request assigned the conflict after this one looked: the second look updates it.
    return _assign_conflict(actor, assignee, conflict)


@transaction.atomic
def _assign_conflict(
    actor: Membership, assignee: Membership, conflict: IdentityConflict
) -> ReviewAssignment:
    locked = (
        IdentityConflict.objects.for_org(actor.org)
        .select_for_update(of=("self",))
        .get(pk=conflict.pk)
    )
    if locked.status != ConflictStatus.OPEN:
        raise ConflictAlreadyResolvedError("This conflict was already resolved; reload")
    existing = (
        ReviewAssignment.objects.for_org(actor.org)
        .select_for_update(no_key=True, of=("self",))
        .filter(subject_kind=AssignmentSubject.CONFLICT, conflict=locked)
        .first()
    )
    previous = existing.assignee_id if existing is not None else None
    if existing is None:
        assignment = ReviewAssignment.objects.create(
            org=actor.org,
            subject_kind=AssignmentSubject.CONFLICT,
            conflict=locked,
            assignee=assignee,
            assigned_by=actor,
        )
    else:
        assignment = existing
        if assignment.assignee_id != assignee.pk:
            assignment.assignee = assignee
            assignment.assigned_by = actor
            assignment.save(update_fields=["assignee", "assigned_by", "updated_at"])
    if previous == assignee.pk:
        return _loaded(assignment)
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=AuditAction.REVIEW_ASSIGNED,
        subject_type="review_assignment",
        subject_id=assignment.pk,
        context={
            "conflict_id": str(locked.pk),
            "assignee_membership_id": str(assignee.pk),
            "previous_assignee_membership_id": str(previous) if previous else None,
        },
    )
    return _loaded(assignment)


def record_conflict_review(
    *,
    actor: Membership,
    conflict_id: uuid.UUID,
    verdict: str,
    survivor_mid: str | None,
    note: str = "",
) -> Review:
    """A verdict on an identity conflict, as one transaction: the conflict resolved
    (`customers.services.resolve_conflict`, under its row lock), the review, the
    conflict's assignment gone, and the audit event the deferred trigger requires. A
    `same_customer` verdict names the survivor among the candidates; the merge itself
    is an owner's or admin's separate step (`customers.services.merge_customers`)."""
    require(actor, Permission.REVIEWS_DECIDE)
    note = _stored_note(actor.org, note)
    conflict = customer_selectors.conflict_or_404(actor.org, conflict_id)
    # A candidate merged since the conflict was recorded names its survivor: the verdict
    # is about the customers that exist today.
    candidates = conflict.effective_candidates
    problems = conflict_review_problems(
        verdict,
        survivor_mid=survivor_mid,
        candidate_mids=[candidate.mid for candidate in candidates],
        note=note,
    )
    if problems:
        raise InvalidInputError(
            "The review is incomplete", fields=[FieldError(p.field, p.message) for p in problems]
        )
    note = note.strip()
    survivor: Customer | None = next(
        (candidate for candidate in candidates if candidate.mid == survivor_mid), None
    )
    with transaction.atomic():
        resolved = customer_services.resolve_conflict(
            actor=actor, conflict=conflict, verdict=verdict, survivor=survivor
        )
        review = Review.objects.create(
            org=actor.org,
            kind=ReviewKind.CONFLICT,
            conflict=resolved,
            survivor=survivor,
            reviewer=actor.user,
            reviewer_role=actor.role,
            verdict=verdict,
            note=note,
        )
        ReviewAssignment.objects.for_org(actor.org).filter(
            subject_kind=AssignmentSubject.CONFLICT, conflict=resolved
        ).delete()
        record(
            org=actor.org,
            actor=audit_actor(actor),
            action=AuditAction.IDENTITY_CONFLICT_RESOLVED,
            subject_type="review",
            subject_id=review.pk,
            subject_label=survivor.mid if survivor is not None else "",
            context={
                "conflict_id": str(resolved.pk),
                "verdict": verdict,
                "survivor_customer_id": str(survivor.pk) if survivor is not None else None,
                "candidate_customer_ids": sorted(str(c.pk) for c in conflict.candidates),
            },
        )
    return review


def _stored_note(org: Organization, note: str) -> str:
    """A note or reason as it is stored: stripped, and with phones and emails masked
    while the organization masks (ADR-0024), before any rule reads it."""
    stripped = note.strip()
    if not org.mask_pii:
        return stripped
    return mask_text(stripped, region=org.default_region)
