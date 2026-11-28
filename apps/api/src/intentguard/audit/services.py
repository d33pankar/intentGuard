"""The one way to write the audit trail (ADR-0016).

Every service that changes state calls `record` in its own transaction, after the
change, so the event commits with the change or rolls back with it. Payloads are
never logged here or anywhere else.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import TYPE_CHECKING

import structlog
from django.db import connection

from intentguard.audit.models import AuditEvent
from intentguard.domain.audit import AuditAction, AuditActor

if TYPE_CHECKING:
    from intentguard.orgs.models import Organization

# Column sizes in audit/models.py; a snapshot longer than its column is cut, not refused.
LABEL_MAX = 120
DISPLAY_MAX = 200
TRACE_ID_MAX = 64


class NotInTransactionError(RuntimeError):
    """`record` was called outside a transaction: its event could commit without the
    change it records, or the change without its event."""


def record(
    *,
    org: Organization,
    actor: AuditActor,
    action: AuditAction,
    subject_type: str,
    subject_id: uuid.UUID | None,
    subject_label: str = "",
    changes: Mapping[str, object] | None = None,
    context: Mapping[str, object] | None = None,
) -> AuditEvent:
    """Write one event in the caller's transaction.

    `request_id` and `job_id` come from the log context the request middleware or the
    worker bound. `subject_label` is a handle that is never a customer's personal data
    (a MID, a product code, a campaign name, a key prefix); `changes` comes from
    `domain.audit.changes_between`, and `context` holds counts, related ids and reason
    codes only.
    """
    if not connection.in_atomic_block:
        raise NotInTransactionError("Audit events are written in the change's transaction")
    bound = structlog.contextvars.get_contextvars()
    return AuditEvent.objects.create(
        org=org,
        action=action.value,
        subject_type=subject_type,
        subject_id=subject_id,
        subject_label=subject_label[:LABEL_MAX],
        actor_kind=actor.kind.value,
        actor_user_id=actor.user_id,
        actor_api_key_id=actor.api_key_id,
        actor_display=actor.display[:DISPLAY_MAX],
        actor_role=actor.role,
        request_id=_trace_id(bound.get("request_id")),
        job_id=_trace_id(bound.get("job_id")),
        changes=dict(changes or {}),
        context=dict(context or {}),
    )


def _trace_id(value: object) -> str:
    return "" if value is None else str(value)[:TRACE_ID_MAX]
