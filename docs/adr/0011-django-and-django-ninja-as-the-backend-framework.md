# ADR-0011: Django and Django Ninja as the backend framework

Status: accepted · Date: 2026-10-29

## Context
See `docs/plan/08-backend-framework-decision.md` for the full comparison of Django, FastAPI, Litestar and Flask against the product's requirements.

## Decision
Django 6.1 (6.2 LTS from April 2027) with Django Ninja for the typed API, django-allauth headless for authentication, the Django admin with django-unfold for internal operations, Django migrations, and Procrastinate's Django integration for jobs. FastAPI is the documented fallback.

## Consequences
Auth, admin, migrations and security defaults come from the framework; the ML worker and the domain layer stay framework-free.
