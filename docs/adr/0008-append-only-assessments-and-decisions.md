# ADR-0008: Append-only assessments and decisions

Status: accepted · Date: 2026-10-29 · Amended by ADR-0014

## Decision
`assessments`, `decisions`, `policies` and `audit_events` are append-only; the application role has UPDATE and DELETE revoked by migration; current state is a view.

## Consequences
History is never rewritten; late data creates new versions; admin pages for these tables are read-only.
