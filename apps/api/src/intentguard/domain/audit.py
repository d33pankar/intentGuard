"""The audit trail's vocabulary (ADR-0016): what happened, who did it, what changed.

Pure data, like the rest of `domain`. `audit.services.record` stores these; the
services that change state build them.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum


class AuditAction(StrEnum):
    """Every action the trail records, named `<subject>.<what happened>`."""

    ORG_CREATED = "org.created"
    ORG_UPDATED = "org.updated"
    MEMBER_ADDED = "member.added"
    MEMBER_ROLE_CHANGED = "member.role_changed"
    MEMBER_REMOVED = "member.removed"
    INVITATION_CREATED = "invitation.created"
    INVITATION_REVOKED = "invitation.revoked"
    INVITATION_ACCEPTED = "invitation.accepted"
    API_KEY_CREATED = "api_key.created"
    API_KEY_REVOKED = "api_key.revoked"
    PRODUCT_CREATED = "product.created"
    PRODUCT_UPDATED = "product.updated"
    CAMPAIGN_CREATED = "campaign.created"
    CAMPAIGN_UPDATED = "campaign.updated"
    POLICY_VERSION_CREATED = "policy.version_created"
    CUSTOMER_CREATED = "customer.created"
    CUSTOMER_UPDATED = "customer.updated"
    IDENTIFIER_ADDED = "identifier.added"
    IDENTITY_CONFLICT_RECORDED = "identity_conflict.recorded"
    COMMUNICATION_INGESTED = "communication.ingested"
    REVIEW_ASSIGNED = "review.assigned"
    REVIEW_UNASSIGNED = "review.unassigned"
    REVIEW_RECORDED = "review.recorded"
    DECISION_OVERRIDDEN = "decision.overridden"
    DECISION_RECOMPUTED = "decision.recomputed"
    CONTACT_ATTEMPTS_RECORDED = "contact_attempts.recorded"
    IDENTITY_CONFLICT_RESOLVED = "identity_conflict.resolved"
    IDENTITY_CONFLICT_AUTO_RESOLVED = "identity_conflict.auto_resolved"
    CUSTOMER_MERGED = "customer.merged"
    EXPORT_DOWNLOADED = "export.downloaded"
    RETENTION_PURGED = "retention.purged"
    BATCH_CREATED = "batch.created"
    BATCH_RECORDS_ADDED = "batch.records_added"
    BATCH_FINALIZED = "batch.finalized"
    BATCH_COMPLETED = "batch.completed"
    BATCH_EXPIRED = "batch.expired"
    BATCH_CANCELLED = "batch.cancelled"
    BATCH_RETRIED = "batch.retried"
    SCORING_RETRIED = "scoring.retried"
    INBOX_SCAN_REQUESTED = "inbox.scan_requested"
    DATASET_CREATED = "dataset.created"
    DATASET_VERSION_CREATED = "dataset_version.created"
    ANNOTATION_TASK_CREATED = "annotation_task.created"
    ANNOTATION_TASK_CLOSED = "annotation_task.closed"
    ANNOTATION_ITEM_CREATED = "annotation_item.created"  # a case added to a task (4.9)
    ANNOTATION_RECORDED = "annotation.recorded"
    ANNOTATION_ADJUDICATED = "annotation.adjudicated"
    MODEL_REGISTERED = "model.registered"
    MODEL_PROMOTED = "model.promoted"
    MODEL_DEMOTED = "model.demoted"
    MODEL_DISABLED = "model.disabled"
    MODEL_ENABLED = "model.enabled"
    MODEL_CALIBRATED = "model.calibrated"
    SHADOW_STARTED = "shadow.started"
    SHADOW_STOPPED = "shadow.stopped"
    LLM_CREDENTIAL_CREATED = "llm_credential.created"
    LLM_CREDENTIAL_REVOKED = "llm_credential.revoked"
    LLM_CREDENTIAL_TESTED = "llm_credential.tested"
    EGRESS_CONSENT_GRANTED = "egress_consent.granted"
    EGRESS_CONSENT_REVOKED = "egress_consent.revoked"
    BACKFILL_STARTED = "backfill.started"  # a past period set to be shadow scored (4.11)
    BACKFILL_CANCELLED = "backfill.cancelled"


class ActorKind(StrEnum):
    MEMBER = "member"
    API_KEY = "api_key"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class AuditActor:
    """Who acted, as it was when the event was written: a member (their user and role),
    an API key, or the system (a command or a job, by name). Ids, not references:
    deleting a user or a key never touches the trail."""

    kind: ActorKind
    user_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None
    display: str = ""
    role: str = ""

    def __post_init__(self) -> None:
        names_user = self.user_id is not None
        names_key = self.api_key_id is not None
        shapes = {
            ActorKind.MEMBER: names_user and not names_key,
            ActorKind.API_KEY: names_key and not names_user,
            ActorKind.SYSTEM: not names_user and not names_key,
        }
        if not shapes[self.kind]:
            raise ValueError(f"A {self.kind} actor names {_SHAPES[self.kind]}")

    @classmethod
    def system(cls, name: str) -> AuditActor:
        return cls(kind=ActorKind.SYSTEM, display=name)


_SHAPES = {
    ActorKind.MEMBER: "a user and no API key",
    ActorKind.API_KEY: "an API key and no user",
    ActorKind.SYSTEM: "neither a user nor an API key",
}

# What a change set says about a personal-data field: that it changed, never its values.
PII_CHANGED: Mapping[str, bool] = {"changed": True}


def changes_between(
    before: Mapping[str, object],
    after: Mapping[str, object],
    *,
    pii: Collection[str] = (),
) -> dict[str, dict[str, object]]:
    """Each field whose value differs between `before` and `after` (a field missing on
    one side counts as None there), as `{"before": old, "after": new}`. A field named in
    `pii` (a customer's name or address, an identifier's value, a conflict's submission,
    a review note) shows only `{"changed": True}`: audit rows are never redacted later.
    Values must be JSON values; the row stores them as they are."""
    changed: dict[str, dict[str, object]] = {}
    for field in sorted(set(before) | set(after)):
        old, new = before.get(field), after.get(field)
        if old == new:
            continue
        changed[field] = dict(PII_CHANGED) if field in pii else {"before": old, "after": new}
    return changed
