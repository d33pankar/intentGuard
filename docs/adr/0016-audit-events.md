# ADR-0016: Audit events

Status: accepted · Date: 2026-11-01

## Context
ADR-0008 listed audit events among the append-only records, but Phase 1 wrote
none: a changed role, a revoked key, a renamed campaign or a customer edited by
hand left no trace beyond the row's new state. Phase 2's review queue (2.3) and
merges (2.6) need to say who decided what (EC4b), and owners need to see who
changed their organization. Django's admin `LogEntry` records staff edits only.

An audit row must be trustworthy and safe to keep: it cannot be changed or
deleted, so whatever it holds is held for the life of the organization, and it
cannot be redacted later.

## Decision
- **One table, append-only.** `audit.AuditEvent` (`audit_auditevent`) is
  org-scoped and has the row trigger `trg_auditevent_append_only` (ADR-0014).
  Its only foreign key, `org`, is `PROTECT`.
- **Written in the change's transaction.** Every service that changes state
  calls `audit.services.record(...)` after the change and inside its own
  transaction, so the event commits with the change or rolls back with it.
  `record` raises `NotInTransactionError` outside a transaction. A refused
  identity conflict is recorded, with its event, in the conflict's own
  transaction, so both survive the 409. A replayed ingest writes nothing.
  An update reads its row again under a row lock (`FOR NO KEY UPDATE`) and
  computes the change set from that read, and a key is revoked by one UPDATE
  filtered on active keys: overlapping writes record what each changed
  against what the one before left, never a stale "before" or a second
  revoke.
- **The actor is a snapshot, not a reference.** `domain.audit.AuditActor`
  names a member (user id, email, role), an API key (key id, "name
  (ig_prefix)") or the system ("bootstrap"); `orgs.context.audit_actor` maps a
  request's actor to it. The row keeps the ids and the display and role as
  they were, with no foreign keys, so deleting a user or a key never touches
  history. A check (`ck_auditevent_actor_shape`) holds the shape.
- **Payloads carry no customer personal data.** `subject_label` is a handle (a
  MID, a product code, a campaign name, a key prefix, an organization's slug,
  or the email of a member or invitee, who are the organization's own users).
  `changes` comes from `domain.audit.changes_between`: a customer's name or
  address appears only as `{"changed": true}`; identifier values, conflict
  submissions and transcripts never appear. `context` holds counts, related ids
  and reason codes. `record` logs nothing. `request_id` and `job_id` come from
  the log context.
- **The action catalogue** is `domain.audit.AuditAction`, dotted
  `<subject>.<what happened>`: `org.created`, `org.updated`, `member.added`,
  `member.role_changed`, `member.removed`, `invitation.created`,
  `invitation.revoked`, `invitation.accepted`, `api_key.created`,
  `api_key.revoked`, `product.created`, `product.updated`,
  `campaign.created`, `campaign.updated`, `policy.version_created`,
  `customer.created`, `customer.updated`, `identifier.added`,
  `identity_conflict.recorded`, `communication.ingested`. An update that
  changes nothing writes nothing and records nothing.
- **Not audited:** the retention purge (`communications.services.purge_expired`,
  a scheduled job), until slice 2.8 reworks it; `communications_extract` (a preview), `invitations_lookup`
  (writes nothing; a POST only so that the token travels in the body),
  `me_set_active_org` (a session preference), allauth's `/api/auth` flows,
  `ApiKey.last_used_at`, and the worker's outputs (assessments, engine
  decisions, status transitions), which are history already.
  `tests/api/test_audit_coverage.py` maps every POST, PATCH, PUT and DELETE
  operation of the OpenAPI document to its events or to a reason; an unmapped
  endpoint fails CI.
- **Readers.** `GET /api/v1/orgs/current/audit-events` (`audit_events_list`)
  is for owners and admins (`audit.view`, not a key scope), session only,
  filtered and keyset-paginated, and throttled per caller
  (`core.throttling.ActorRateThrottle`, every endpoint from 2.1 on; counts in
  the per-process `throttle` cache, kept per request in locals, since one
  throttle instance serves every request of its route).
- **Place in the layers:** `accounts > audit > core`, so `orgs` and every slice
  above it can write events. `audit` imports `Organization` only under
  `TYPE_CHECKING`, and joins the ADR-0006 model-runtime contract.

## Consequences
- An organization can no longer be deleted: from its `org.created` event on,
  every organization owns audit rows, which `PROTECT` keeps and the trigger
  keeps from being deleted. The admin refuses to delete organizations (2.1
  removed slice 2.0's `delete_organizations`, whose locking only guarded
  deletes that can no longer happen), and offboarding becomes a Phase 5
  maintenance procedure, not runtime DDL. This conflicts with 06's planned
  runbook "purge an organization's data" until then.
- Admin edits bypass services, so they write no events; the admin pages whose
  data only a service may write are read-only, and those whose rows only a
  service may create refuse to add (`tests/api/test_admin_read_only.py`).
- Payloads cannot be redacted later. Every change that writes `changes` or
  `context` needs review; `tests/integration/test_audit_leak.py` is the guard,
  and each slice extends it.
- Every audited write gains one insert; the Phase 3 load test measures ingest.
- Each later slice adds its operations to both coverage maps.
- Commands act as a member, since the services take one: `seed_demo` writes
  its invented data as the organization's first owner, and its events say so.
  `bootstrap` alone acts as the system, and its `org.created` names the new
  owner in `context`.
