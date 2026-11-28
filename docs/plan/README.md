# IntentGuard v2 - Rebuild Plan

Status: proposal for review · Date: 2026-10-29 · Scope: planning only, no code yet

IntentGuard scores customer communications (call transcripts today; email and
feedback forms later) for interest vs disengagement and recommends whether an
outreach campaign should keep contacting a customer (the "When-To-Stop", WTS,
decision). The current repository is a working prototype whose structure will
not carry the product forward (see `01-current-state-audit.md`). This plan
proposes a greenfield rebuild on a standard, modern stack: a Next.js 16 web app
and a Python backend (uv, Django, Postgres), shaped so it can grow from thesis
prototype to a multi-tenant product without another rewrite.

The hard constraint is honoured: all backend logic, including auth, scoring,
decisions and jobs, is Python. Next.js is the UI layer and a thin
backend-for-frontend; it owns no business state.

## Documents

| # | File | Answers |
|---|---|---|
| 01 | `01-current-state-audit.md` | What exists, what is worth keeping, what is debt |
| 02 | `02-product-and-features.md` | What the product is, who uses it, feature inventory: exists / missing / add |
| 03 | `03-tech-stack.md` | Every stack choice with version, rationale and alternatives |
| 04 | `04-architecture.md` | System shape, repo layout, data model, API, scoring pipeline, auth |
| 05 | `05-roadmap.md` | Phases 0-6 with scope and exit criteria |
| 06 | `06-engineering-standards.md` | Quality gates, CI, testing, conventions, security |
| 07 | `07-open-questions.md` | Decisions needed from you, each with a default assumption |
| 08 | `08-backend-framework-decision.md` | Why the backend is Django + Django Ninja, and why not FastAPI, Litestar or Flask |
| 09 | `09-phase-2-plan.md` | Phase 2 sliced for one-session builds: scope, data model, API, UI, tests per slice, exit-criteria traceability, open questions |
| 10 | `10-phase-3-plan.md` | Phase 3 (batch ingestion and reliability) sliced the same way: batches, live progress and screens, job reliability, inbox discovery, observability and the H4 local baseline |
| 11 | `11-phase-4-plan.md` | Phase 4 (models and decision intelligence) sliced the same way: experiment and dataset registries, annotation, the model registry and promotion, training and calibration, shadow scoring, cost-sensitive thresholds, email and feedback channels, windows and fusion, the LLM scorer, the Hinglish track; risks, open questions and what is left for Phase 5 |
| 12 | `12-phase-5-plan.md` | Phase 5's local subset (production readiness without cloud cost) sliced the same way: database roles and row security, backups and a rehearsed restore, the edge, scanning, a nightly workflow, egress in the network, webhooks, OIDC sign-on, drift alerts, erasure, releases and the Python SDK; what waits for cost approval, risks and open questions |

The schema as built, table by table (columns, constraints, indexes, triggers
and which slice reads and writes each table), is in
[`docs/data-dictionary.md`](../data-dictionary.md). It changes in the same
commit as any migration. Decisions are ADRs in [`docs/adr/`](../adr/).

## Decisions at a glance

| Area | Choice | One-line why |
|---|---|---|
| Repo | Monorepo: `apps/web`, `apps/api`, `packages/*` (uv and npm workspaces) | One PR per feature across UI + API; one CI; shared OpenAPI contract |
| Frontend | Next.js 16.4 (App Router, Cache Components, TypeScript), Tailwind 4, shadcn/ui, TanStack Query, generated API client | Current LTS line; UI code is typed end-to-end against the API's OpenAPI spec |
| Backend | Python 3.14, uv, Django 6.1 (6.2 LTS in April 2027), Django Ninja for the typed API, Pydantic 2, Django ORM and migrations on psycopg 3 | Batteries where the product needs them (auth, admin, migrations, security) with a FastAPI-style typed API; see 08. 3.14 because ML wheels for 3.15 are not complete yet |
| Database | PostgreSQL 18, one normalized schema, org-scoped tables, append-only assessments/decisions | Replaces table-per-product and runtime DDL; Postgres is the single source of truth |
| Jobs | Procrastinate (Postgres-native queue) behind a thin task port | Durable jobs with zero extra infrastructure; swap to a Redis/Hatchet backend only if load demands it |
| Models | Worker-owned scorer registry: scikit-learn baseline, Transformers 5 zero-shot (ONNX Runtime on CPU), SetFit/fine-tuned classifier later, optional provider-agnostic LLM scorer with bring-your-own-key | API process never loads model weights; every model is versioned and evaluated on the frozen benchmark |
| Auth | Django sessions and django-allauth headless (invitations, verification, MFA, SSO), API keys, RBAC per organization | Auth is backend logic, so it lives in Python and is not hand-written; Next.js forwards the cookie |
| Admin | Django admin with django-unfold for ops, support and research; staff-only, behind an IP allowlist or VPN | An internal tool for free, job tables included; org admins get proper screens in Next.js |
| Observability | structlog JSON logs, OpenTelemetry (OTLP) traces; local Grafana LGTM container, any OTLP backend later | Vendor-neutral; never logs transcript text |
| Quality | ruff + mypy strict, Biome + tsc, pytest with real Postgres (testcontainers), Vitest, Playwright, 80% coverage gate, GitHub Actions | Standard tooling, enforced in CI from Phase 0 |
| Deployment | Docker Compose locally with Caddy as the single origin; cloud provider decided later (two images, no provider assumptions) | Same images everywhere; cloud cost is measured, not assumed |

## What changes for users

Nothing is removed. Everything the prototype does (upload a transcript, extract
the header fields, resolve the customer, score, decide, show the dashboard,
run the benchmark) is rebuilt with the same domain rules. What is added in the
first two phases: accounts and organizations, an internal admin, a proper schema with full history,
a human review queue, contact-attempt history that makes "Not contacted" real,
batch ingestion, and job visibility.

## How to start (once the open questions are settled)

1. Tag the current `main` as `v1-prototype` so nothing is lost.
2. Create an orphan branch `v2`, copy over `docs/plan/`, `datasets/` (the frozen
   benchmark must stay byte-identical) and `docs/PROJECT_SPEC.md` (as
   `docs/reference/`), and scaffold Phase 0.
3. When Phase 1 meets its exit criteria, open a PR that makes `v2` the new
   `main`. The old history stays reachable through the tag.

Carry the *rules* of the old code forward by re-implementing them test-first
(the list is in `01-current-state-audit.md`, section "Keep"), not by copying
files.
