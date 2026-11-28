# ADR-0014: Append-only enforcement

Status: accepted · Date: 2026-10-31 · Amends ADR-0008 · Amended by ADR-0038 (the runtime role owns no table and cannot disable a trigger, truncate or set `session_replication_role`)

## Context
ADR-0008 made assessments, decisions, policies and audit events append-only,
and said a migration would revoke UPDATE and DELETE from the application
role. No migration revokes anything. Phase 1 added row triggers instead, and
a REVOKE could not have held: the migrations, the API and the worker connect
as one role, which owns the tables and can grant itself the privileges back.
Locally and in CI that role is the database superuser, which privileges do
not bind at all.

The triggers had a gap of their own. Django applies `on_delete` in Python, so
deleting the author of a policy version ran `UPDATE catalog_policy SET
created_by_id = NULL` (`SET_NULL`), and deleting a campaign ran `DELETE FROM
catalog_policy` (`CASCADE`). The trigger rejected both statements, and the
user got a 500 instead of a refusal.

## Decision
- An append-only table refuses change in the database through a `BEFORE
  UPDATE OR DELETE` row trigger that calls `intentguard_forbid_change()`
  (created by `catalog/0002_policy_append_only`). The function raises
  `<table> rows are append-only (<operation>)` with SQLSTATE 23000. There is
  no REVOKE. The tables today are `catalog_policy`,
  `communications_assessment`, `decisions_decision` and
  `decisions_decisioninput`.
- A new append-only table gets its trigger, named
  `trg_<model>_append_only`, in a migration that depends on
  `catalog/0002_policy_append_only` and has `DROP TRIGGER IF EXISTS` as its
  reverse SQL. Its admin is read-only.
- Every foreign key from an append-only table is `PROTECT`.
  `catalog/0003_policy_fks_protect` changed the two on `catalog_policy`
  (state only: Django emulates `on_delete`, so no SQL runs); the others were
  `PROTECT` already. Deleting a row that history points at now fails in the
  ORM with `ProtectedError` before any statement reaches a trigger, and the
  admin shows its "Cannot delete" page.
- Users are deactivated (`is_active = false`) and campaigns archived
  (`status = archived`); neither is deleted. Products are archived too
  (`is_archived`), since each one has campaigns.
- The generic tests in `tests/integration/test_append_only.py` find the
  append-only tables through `pg_trigger` (trigger names matching
  `trg_%_append_only`), check that each rejects a raw UPDATE and a raw
  DELETE, and check that every foreign key from their models is `PROTECT`.

## Consequences
The rule binds every role that connects, the owner and a superuser included,
and raw SQL as well as the ORM. Only an owner who disables a trigger, or a
session running with `session_replication_role = replica`, gets past it. Row
triggers do not fire on `TRUNCATE`; the test runner flushes tables with it,
and no application code issues it.

Nothing that history points at can be deleted: users, campaigns, customers,
communications, model versions and policy versions stay. Erasing personal
data is therefore not a delete; it is planned for Phase 5 (question 16 of
`docs/plan/09-phase-2-plan.md`). A value that must change after insert does
not belong on an append-only row: slice 2.8 moves evidence snippets to a
mutable column on the communication for that reason. A many-to-many field on
an append-only model is not covered unless its table gets a trigger of its
own.
