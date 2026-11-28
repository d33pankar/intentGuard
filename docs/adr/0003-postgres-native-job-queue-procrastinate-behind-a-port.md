# ADR-0003: Postgres-native job queue (Procrastinate) behind a port

Status: accepted · Date: 2026-10-29

## Context
Every score is a job; ingestion is scheduled; the spec makes PostgreSQL the source of truth for job state. The thesis measures resilience (H4) and cost.

## Decision
Procrastinate through its Django integration (jobs in Postgres, admin pages, Django migrations). Task definitions stay thin so the queue can be swapped.

## Alternatives
Celery or TaskIQ with Redis (a second datastore to run, back up and pay for); Hatchet (Postgres-backed with its own server and dashboard).

## Switch triggers
DAG workflows, more than roughly 1k jobs per minute, or a need for a hosted dashboard.
