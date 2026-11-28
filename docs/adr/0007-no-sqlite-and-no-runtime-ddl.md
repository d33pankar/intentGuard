# ADR-0007: No SQLite and no runtime DDL

Status: accepted · Date: 2026-10-29

## Decision
Tests and development run on PostgreSQL 18 (testcontainers locally, a service container in CI). Every schema change is a Django migration with `makemigrations --check` in CI. Adding a product, campaign or model is a row, never a table.

## Consequences
Postgres-specific behaviour is tested; the schema history is reviewable.
