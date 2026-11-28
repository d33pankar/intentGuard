# ADR-0009: Organization scoping on every tenant table

Status: accepted · Date: 2026-10-29

## Decision
Every tenant table carries `org_id`; unique constraints are composite with it; selectors use the org-scoped queryset; Postgres row-level security is added in Phase 5 as defense in depth.

## Consequences
Multi-tenancy is a day-one property rather than a migration later.
