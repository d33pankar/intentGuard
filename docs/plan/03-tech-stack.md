# 03 - Tech Stack

Versions marked ✓ were verified against PyPI and npm on 2026-10-29 (scaffold day).
Everything else: use the latest stable at scaffold time and pin it through
the lockfile (`uv.lock`, `package-lock.json`). Renovate keeps pins moving.

The backend framework choice (Django + Django Ninja over FastAPI, Litestar and
Flask) is argued in `08-backend-framework-decision.md`; this file records the
resulting stack.

## Frontend (`apps/web`)

| Piece | Choice | Why | Alternatives considered |
|---|---|---|---|
| Framework | Next.js 16.4.x ✓ (App Router, TypeScript) | Current LTS line. Turbopack is the default bundler, `proxy.ts` replaces middleware, React Compiler is stable, Cache Components are the recommended model and are on by default for new apps | Vite + TanStack Start (lighter, but no SSR/BFF conventions the team already knows); Remix |
| React | 19.3 ✓ (ships with Next 16.4) | View Transitions, `useEffectEvent`, `<Activity/>` | - |
| Rendering model | Cache Components (`cacheComponents: true`, `partialPrefetching: true`) | Explicit, opt-in caching; dashboard shells static, data dynamic | Legacy implicit caching (removed in Next 17) |
| Styling | Tailwind CSS 4.3 ✓ (CSS-first config) + shadcn/ui (CLI 4.23 ✓, Base UI primitives via the default `base-nova` preset); light theme only, tokens from palette 2 | Owned components, accessible primitives, no design-system lock-in | MUI, Mantine (heavier, harder to theme) |
| Charts | shadcn charts (Recharts) | Consistent with the UI kit | Tremor, visx |
| Data fetching | Server Components for reads; TanStack Query 5.105 ✓ for client interactivity and mutations | Standard pairing with App Router | SWR |
| API client | `@hey-api/openapi-ts` 0.99 ✓ with the TanStack Query plugin, generated from the API's OpenAPI document in CI | Types and hooks match the backend by construction; drift fails CI | orval (also fine), openapi-typescript + openapi-fetch (types only) |
| Forms / validation | react-hook-form 7.91 ✓ + Zod 4.6 ✓ | Schema validation on the client mirrors Pydantic on the server | - |
| Env validation | Zod-validated `env.ts` at build time | Fail fast on missing config | t3-env |
| Lint / format | Biome 2.6 ✓ | One fast tool for lint + format; `next lint` was removed in Next 16 | ESLint 10 flat config + Prettier (more plugins, slower) |
| Types | TypeScript 5.9 ✓ strict, `tsc --noEmit` in CI; TypeScript 7 (7.0.2 ✓) is adopted once Next.js and the generators declare support | - | - |
| Unit tests | Vitest 5 ✓ + Testing Library | - | Jest |
| E2E | Playwright 1.64 ✓ | Already in the team's toolbox (MCP available) | Cypress |
| Package manager | npm 11 ✓ (ships with Node 24) with npm workspaces | Native, nothing extra to install, consistent with the team's other repositories; pnpm's strict `node_modules` is not worth a second tool at this size | pnpm (faster, strict hoisting; declined), bun |
| Node | 24 LTS ✓ (installed); Next 16 needs ≥ 20.9 | - | - |

## Backend (`apps/api`)

| Piece | Choice | Why | Alternatives considered |
|---|---|---|---|
| Python | 3.14 ✓ | 3.15.0 shipped 2026-10-09, but PyTorch/Transformers wheels for 3.15 are still incomplete; 3.14 has full ML wheel coverage. Revisit in Q1 2027 | 3.15 (too early for the ML extras); 3.12 (installed, but no reason to start old) |
| Package manager | uv 0.13 ✓ (0.13.0 made 3.15 the default; pin with `uv python pin 3.14`) | Lockfile, workspaces, dependency groups, Docker images, `uv run` | Poetry, pip-tools |
| Web framework | Django 6.1.2 ✓ (6.1.x supports Python 3.12-3.15; 6.2 LTS April 2027, supported to April 2030) | Users, sessions, permissions, CSRF, CSP, admin, migrations, management commands and the Tasks framework are built in and reviewed for twenty years; predictable LTS policy. Full comparison in `08` | FastAPI (runner-up: best for API-only services, but no auth/admin/migrations; `fastapi-users` is in maintenance mode); Litestar (3.0 major in flight, small ecosystem, no admin); Flask (sync-first, extension assembly) |
| API layer | Django Ninja 1.7.3 ✓ at `/api/v1` | Pydantic v2 schemas, `async def` views, routers, OpenAPI with Swagger/Redoc, API-key and session auth classes, pagination, throttling, test client. FastAPI's developer experience on Django | Django REST Framework 3.17 (stable, but no Pydantic or async; fallback if ever needed, coexists) |
| Server | ASGI: uvicorn 0.54 ✓ (granian as an option) | Async views for long-poll and SSE; sync views run on worker threads for transactional writes | gunicorn + WSGI (loses SSE/long-poll ergonomics) |
| Validation / settings | Pydantic 2.14 ✓ for API schemas; pydantic-settings 2.16 ✓ typed `Env` feeding the settings split (base/dev/test/prod), validated at import; `manage.py check --deploy` in CI | Fail fast on missing config; deployment checks catch insecure settings | django-environ (fine, equivalent) |
| ORM / DB access | Django ORM on psycopg 3.3 ✓ with its connection pool; selectors for reads, services for writes; org-scoped managers | One system for models, migrations, admin and auth; typed with django-stubs | SQLAlchemy 2.0 (best typing, but outside Django's auth/admin/migrations) |
| Migrations | Django migrations; `makemigrations --check` and `check --deploy` in CI; `RunSQL` with reverse SQL for views, triggers and trigger functions; append-only tables get a row trigger, not a privilege revoke (ADR-0014) | Spec requirement for versioned schema; drift detection | Alembic (only with SQLAlchemy) |
| Auth | `django.contrib.auth` + django-allauth 65.21 ✓ headless (browser-client mode for Next.js: invitations, verification, password reset, MFA; 120+ OAuth/OIDC providers for SSO in Phase 5); DB-backed sessions in an `__Host-` cookie; own API-key model with a Ninja `APIKeyHeader` class; org roles in a membership table | No hand-written auth; instant revocation; one identity in Python | Hand-rolled sessions (the FastAPI draft); fastapi-users (maintenance mode); external IdP such as Zitadel/Keycloak (right at scale, extra infra now); Auth.js/Better Auth (TypeScript-owned identity, violates the constraint) |
| Admin | Django admin + django-unfold 0.110 ✓ + django-import-export; staff-only, MFA, behind the proxy's IP allowlist or VPN | Ops, support and research tool for free, including Procrastinate's job tables | sqladmin 0.17 / starlette-admin 0.16 (FastAPI path; list/edit tools without permissions or history); Flask-Admin 2.2 |
| Jobs / scheduling | Procrastinate 3.10 ✓ through its Django integration (settings from Django, tasks autoloaded, Django migrations, admin pages) behind a small `TaskQueue` port; `django.tasks` (6.0) API optionally in front of it later | Postgres is already the source of truth for job state; no Redis to run, back up or pay for on EC2; one less failure mode for H4 experiments. Maintainer bandwidth is the known risk; the port keeps the swap contained | Celery + Redis (standard, sync-first, second datastore), TaskIQ/arq (async, Redis), Hatchet (Postgres-backed, durable workflows, own server + dashboard; the upgrade path if we need DAG workflows or > ~1k jobs/min) |
| CLI | Django management commands | `manage.py migrate`, `eval`, `train`, `seed`, `export_openapi`, `procrastinate worker` | Typer (separate CLI would duplicate settings loading) |
| HTTP client | httpx | Async, used by tests too | - |
| Logging | structlog 26 ✓ + django-structlog 11 ✓ (JSON in prod, pretty in dev), request/org/job ids bound per context | Never logs transcript text | loguru |
| Telemetry | OpenTelemetry SDK 1.45 ✓ + instrumentations (Django, psycopg) with the OTLP/HTTP exporter; locally the `grafana/otel-lgtm` all-in-one container (Compose profile `observability`); any OTLP destination such as Logfire later | Vendor-neutral by construction: the code only knows OTLP | Logfire SDK (adds a vendor dependency), Sentry only (errors, not traces) |
| Rate limiting | Django Ninja throttling (per API key, per session) for Phase 1; edge limits (Caddy/ALB/WAF) in Phase 5 | Built in; no Redis needed | django-ratelimit |
| Security | Django security, CSRF, clickjacking and CSP middleware; `SECURE_*` settings per environment | Defaults, not a checklist | - |
| Lint / format | ruff (lint + format + import sort, incl. the `DJ` rule set) | One tool | black + isort + flake8 |
| Types | mypy 2.4 ✓ `--strict` with django-stubs 6.1 ✓; migrations excluded; `ty` in editors once it reaches 1.0 (still beta at 0.0.7x ✓) | Standard typed-Django setup | basedpyright (also fine) |
| Layering | import-linter contracts: `domain/` and `scoring/` import no Django; slices talk through services and selectors | Research scripts and the worker import pure code | - |
| Tests | pytest 9 ✓ + pytest-django 4.14 ✓ (`--reuse-db`), real Postgres 18 (testcontainers 4.15 ✓ locally, service container in CI), factory_boy, hypothesis for normalizers, coverage ≥ 80% | No SQLite anywhere | - |
| Hooks | pre-commit (or `prek`, the Rust drop-in) running ruff, mypy on changed files, biome | - | - |

## Data

| Piece | Choice | Why |
|---|---|---|
| Database | PostgreSQL 18 ✓ (19 is at rc1; move after GA + extension support) | time-ordered UUIDv7 primary keys (Python 3.14's `uuid.uuid7` generates them; the column has no database default, though Postgres 18 has `uuidv7()`); mature JSONB for evidence; views for latest-per-customer; row-level security later |
| Extensions | none required; `pgvector` 0.8.7 ✓ optional in Phase 4 (near-duplicate detection for leakage checks, retrieval for few-shot prompts) | Keep RDS-compatible |
| Object storage | S3 adapter (`django-storages` with the S3 backend): LocalStack Pro locally (ADR-0013), S3 on AWS | Raw uploads, batch files, model artifacts, eval reports |
| Caching | None in Phase 1-3. Postgres + Next.js Cache Components cover it; Django's cache framework points at the database if a cache is ever needed | Add Redis only with a measured need |

## Machine learning (worker and research)

| Piece | Choice | Why |
|---|---|---|
| Baseline | scikit-learn (TF-IDF + logistic regression), pickled with version + corpus hash | Reference point for every comparison |
| Zero-shot | `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` run as its ONNX export (`Xenova/DeBERTa-v3-base-mnli-fever-anli`, pinned by commit) on ONNX Runtime 1.31 + `tokenizers`; the worker extra `ml` installs them, the API never imports them | The prototype's hf-zeroshot scorer without PyTorch in the image; numbers reproduce (`docs/benchmark-results.md`) |
| Fine-tuning | SetFit (few-shot contrastive fine-tune of a sentence-transformer) first, full Transformers fine-tune when the labelled set grows | 62 items is few-shot territory; SetFit is built for it |
| Calibration | scikit-learn isotonic / Platt per model version, fitted on val | Required before cost-sensitive thresholds mean anything |
| LLM scorer (optional, Phase 4) | Provider-agnostic adapter with bring-your-own-key per organization: official SDKs for Anthropic (default `claude-opus-5-5`; `claude-haiku-5-5` for bulk via the Batch API), OpenAI and Google, plus any OpenAI-compatible endpoint (Ollama, vLLM, LM Studio) for local models; structured output per provider; org credentials encrypted at rest | Grounded rationales; strong on polite deflection; strictly opt-in per org; no vendor lock-in |
| Experiment tracking | `experiments` / `experiment_runs` tables + artifacts in object storage, written by `manage.py eval`; MLflow self-hosted is optional later | Reproducible thesis numbers without another service |
| Artifacts | Versioned under `models/<name>/<version>/` in object storage with a manifest (config, data hash, metrics) | Worker pulls by version; nothing loads by "latest" implicitly |

## Delivery

| Piece | Choice | Why |
|---|---|---|
| Containers | Multi-stage Dockerfiles; API/worker/management commands share one image built from `ghcr.io/astral-sh/uv` (`uv sync --locked --no-dev`); web uses Next.js standalone output | Small images, reproducible, same artifact in every environment |
| Local | Docker Compose ✓ (v5.4 installed): `db`, `migrate`, `api`, `worker`, `web`, `caddy`; profile `observability` (`otel-lgtm`); the `compose.localstack.yaml` overlay adds LocalStack for S3 mode | One command to a working stack; infrastructure beyond local is decided later |
| CI | GitHub Actions: api, web, contract, e2e, docker, security jobs (see `06-engineering-standards.md`) | - |
| Dependency updates | Renovate (weekly, grouped) | Keeps the ✓ versions from going stale |
| Cloud (Phase 5) | Decided later (answer to question 9: run locally first). The Compose stack and the two images keep AWS (EC2 + Compose, then ECS), Hetzner or any Docker host viable | Nothing in Phases 0-4 assumes a provider |
| IaC | Terraform | Matches the team's existing infra repos; CDK (Python) is the alternative if everything-Python is preferred |
| Reverse proxy | Caddy locally and on EC2; ALB on ECS | Single origin for web + API, so cookies work without CORS |

## Architecture decision records to write in Phase 0

| ADR | Decision |
|---|---|
| 0001 | Monorepo with `apps/web`, `apps/api`, `packages/*`; uv workspace for Python, npm workspaces for TypeScript; no Turborepo until the TypeScript side has more than one app |
| 0002 | Python 3.14 until ML wheels for 3.15 are complete |
| 0003 | Postgres-native job queue (Procrastinate, Django integration) behind a port; switch triggers: DAG workflows, > 1k jobs/min, need for a hosted dashboard |
| 0004 | Auth owned by the API: Django sessions + allauth headless for the web, API keys for integrations, org roles in memberships, OIDC later |
| 0005 | TypeScript API client generated from OpenAPI in CI; hand-written clients are not allowed |
| 0006 | Worker owns model weights; the API process never imports torch/onnxruntime |
| 0007 | No SQLite, no runtime DDL; every schema change is a Django migration |
| 0008 | Append-only assessments and decisions; current state is a view |
| 0009 | Organization scoping on every tenant table from the first migration |
| 0010 | Response envelope and RFC 9457 problem details for errors |
| 0011 | Django + Django Ninja as the backend framework; FastAPI documented as the fallback (`08-backend-framework-decision.md`) |
| 0012 | Deterministic guards run before models, opt-out first; the pipeline, not the scorer, owns guards and the policy band |
