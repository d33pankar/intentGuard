# 08 - Backend Framework Decision

Status: decided (pending your confirmation) · Date: 2026-10-29 · Supersedes the
FastAPI choice in the first draft of `03-tech-stack.md`

**Decision: Django 6.1 (moving to 6.2 LTS in April 2027) with Django Ninja
for the typed `/api/v1`, django-allauth headless for authentication flows,
the Django admin (django-unfold theme) for internal operations, Django
migrations, and Procrastinate through its Django integration for jobs.**

FastAPI is the runner-up and would be the right choice if IntentGuard were an
API-only ML service. It is not: the product's core is accounts, organizations,
roles, review queues and audit history, with the ML work isolated in a worker
that does not use the web framework at all.

## 1. What we are choosing for

The requirements come from `02-product-and-features.md` and
`04-architecture.md`, not from framework popularity.

| # | Requirement | Weight | Why it carries that weight |
|---|---|---|---|
| A | Accounts, sessions, RBAC, CSRF, password hashing, invitations, SSO | 15 | Multi-tenant product from Phase 1; this is the largest security surface we would otherwise write ourselves |
| B | Internal admin for ops, support and research | 10 | Explicit requirement from this discussion; needed for data fixes, identity conflicts, job inspection, thesis demos |
| C | Typed request/response schemas and OpenAPI for the generated TypeScript client | 12 | The Next.js app is typed end to end against the API contract |
| D | ORM, migrations, static typing of models | 10 | Append-only history, views, org-scoped constraints, drift checks in CI |
| E | Security defaults and checks | 10 | CSRF, CSP, clickjacking, secure cookies, deployment checks |
| F | Async I/O, long-poll, SSE, WebSockets | 6 | `?wait=` long-poll in Phase 1, SSE job events in Phase 3, WebSockets in Phase 6; CPU work lives in the worker |
| G | Background jobs and scheduling integration | 6 | Every score is a job; hourly ingestion; retention purge |
| H | Multi-tenancy patterns (row scoping, RLS) | 6 | `org_id` on everything, RLS in Phase 5 |
| I | Ecosystem maturity, maintenance, release policy | 12 | A rewrite is what we are doing now; we do not want another |
| J | Familiarity: team, hiring, AI coding tools | 8 | One to two engineers building with Claude Code |
| K | Amount of security-sensitive code we must own | 5 | Owning auth and admin code is tech debt by another name |

Not weighted: raw requests per second. All candidates serve far more than
this product needs; scoring throughput is a worker property.

## 2. Candidates

Long list, with the one-line reason the dismissed ones did not reach the
short list:

| Framework | Short-listed? | Reason |
|---|---|---|
| Django (+ Django Ninja or DRF) | Yes | Full-stack, batteries included, LTS policy |
| FastAPI | Yes | The default for new Python APIs; typed, async |
| Litestar | Yes | Typed, async, more built in than FastAPI; the credible challenger |
| Flask (+ Quart) | Yes | Most-downloaded framework; must be assessed, not assumed |
| Starlette | No | Toolkit FastAPI is built on; choosing it means rebuilding FastAPI |
| Django REST Framework alone | Folded into Django | Compared against Ninja in section 6 |
| Sanic, BlackSheep, Robyn, Falcon, aiohttp, Tornado | No | Raw-speed or niche frameworks; no auth/admin/ORM story; small communities. Speed is not our constraint |
| Quart | No | Flask's ASGI sibling; inherits Flask's extension ecosystem gaps for our needs |
| Pyramid, Bottle, CherryPy, web2py | No | Legacy or micro; no advantage over the short list |

## 3. Evidence (verified 2026-10-29)

### Django 6.1 + Django Ninja

- Django 6.1 is current (released 2026-08-05); 5.2 is the LTS until April
  2028; 6.2 LTS lands April 2027 with support to April 2030; calendar
  versioning starts in 2028 with three years of support per release. 6.1.x
  supports Python 3.12-3.15.
- Built in: `django.contrib.auth` (users, groups, permissions, hashers;
  PBKDF2 default raised to 1.5M iterations in 6.1), DB-backed sessions, CSRF,
  clickjacking and security middleware, Content Security Policy middleware
  with nonces (6.0), system checks for deployment, migrations with
  `makemigrations --check` for drift, the admin, management commands, and
  the Tasks framework (`django.tasks`, 6.0: API, validation, queuing and
  results; execution needs a backend).
- Async: views, middleware, ORM query methods (`afirst()`, `acreate()`,
  `asave()`, `async for` over querysets), cache, auth, sessions and signals
  have async APIs. Transactions do not work in async mode: transactional code
  is a sync function called through `sync_to_async()`. Under ASGI, sync views
  run on a per-request worker thread; the docs say the sync/async crossing
  costs tens of microseconds and "for typical ORM request/response views the
  penalty is usually not significant".
- Django Ninja: 1.7.3 (PyPI, 2026-10-29),
  Pydantic v2 schemas, first-class `async def` views, OpenAPI with Swagger
  and Redoc, routers, API-key/bearer/session auth classes, pagination,
  throttling, a test client. 3.7 million PyPI downloads in the last month.
  Primarily one maintainer, rated "healthy" by package-health trackers.
- Django REST Framework: 3.17.x (2026-03), supports Django 4.2-6.0 and
  Python 3.14; no Pydantic, no async views; mature and stable.
- django-allauth 65.x: headless JSON API for SPAs (browser clients with
  cookies and CSRF, app clients with tokens, pluggable token strategy),
  120+ OAuth/OIDC providers, OIDC relying party and provider, MFA.
- django-unfold: 0.110.0 (PyPI, 2026-10-29), Tailwind 4, integrations for
  import-export, simple-history, guardian.
- django-stubs: 6.0.x with mypy 2.0 support; the next release targets
  Django 6.1. Strict mypy works with the plugin; migrations are excluded.
- Procrastinate 3.10's Django integration configures itself from Django's
  database settings, loads tasks from apps, ships Django migrations, and
  registers admin pages for the job tables.
- Multi-tenancy: shared-schema with `org_id` and custom managers is the
  common pattern; `django-rls-tenants` (Django 4.2-6.0, PostgreSQL 15+) adds
  database-enforced RLS; `django-tenants` offers schema-per-tenant, which we
  do not want because migrations run per schema.
- Downloads last month: 41.1 million (framework packages are pulled by
  applications, not as transitive dependencies, so this undercounts Django
  relative to FastAPI; see the note under FastAPI).
- JetBrains Python Developers Survey (published 2025, multi-select): Django
  35%, FastAPI 38%, Flask 34%.

### FastAPI

- 0.143.0 (2026-10-08) with newer point releases; native OpenTelemetry since
  0.142. Still a 0.x line; minor releases occasionally change behaviour.
- The project page states most code changes and discussions are now handled
  by paid team members rather than volunteers, which lowers the
  single-maintainer risk that existed earlier.
- Auth: nothing built in beyond OAuth2 password-flow helpers. `fastapi-users`
  15.0.5 (2026-03-27) is "now in maintenance mode": security and dependency
  updates only, no features, while the maintainers build a successor. The
  realistic options are hand-rolled sessions, invitations, password reset,
  RBAC and API keys, or an external identity provider.
- Admin: `sqladmin` 0.17 (Tabler UI, WTForms, sync and async engines) and
  `starlette-admin` 0.16.1 (patched CVE-2026-54553 in August 2026; repository
  activity lower). Both are list/edit/filter tools over SQLAlchemy models,
  not a permissions-aware admin with history.
- ORM: SQLAlchemy 2.0 (2.1 at rc2) with the best static typing of any Python
  ORM; Alembic for migrations. Both are assembled and wired by us.
- Downloads last month: 381.6 million. A large share is transitive: FastAPI
  is a dependency of many ML serving and tooling packages, so the number
  measures the ML ecosystem more than application choice.

### Litestar

- 2.24.0 (2026-06-11) is stable; 3.0 is planned for Q3-Q4 2026 with beta
  hints in July 2026, so year one of our build would straddle a major
  version. Six maintainers under a flat governance model.
- Strong design: DTOs, msgspec, dependency injection, guards, channels,
  OpenAPI, a first-party SQLAlchemy plugin (Advanced Alchemy) with repository
  and service patterns.
- No admin, no user model, no sessions beyond middleware primitives.
- Downloads last month: 1.7 million. Ecosystem, hiring pool and the amount
  of material AI coding tools have seen are all an order of magnitude
  smaller than Django or FastAPI.

### Flask

- 3.1.3 (2026-02-19, Pallets); 3.2 pending. WSGI and sync-first; `async def`
  views run on a per-request event loop with no concurrency benefit; Quart
  is the ASGI sibling.
- Flask-Admin 2.2 (2026) is alive under pallets-eco. Auth is Flask-Login or
  Flask-Security-Too; typed OpenAPI needs apiflask or flask-smorest;
  migrations need Flask-Migrate over Alembic. Every piece is a separately
  maintained extension.
- Downloads last month: 136.5 million, much of it from the long tail of
  existing services and tooling.

## 4. Scorecard

Scores are 1-5 judgments against each requirement, multiplied by weight.
They are a structured opinion, not a measurement.

| Req | Weight | Django + Ninja | FastAPI | Litestar | Flask |
|---|---|---|---|---|---|
| A Auth and accounts | 15 | 5 | 2 | 2 | 3 |
| B Internal admin | 10 | 5 | 3 | 1 | 3 |
| C Typed API and OpenAPI | 12 | 4 | 5 | 5 | 2 |
| D ORM, migrations, typing | 10 | 4 | 4 | 4 | 3 |
| E Security defaults | 10 | 5 | 2 | 3 | 2 |
| F Async and streaming | 6 | 3 | 5 | 5 | 1 |
| G Jobs integration | 6 | 4 | 3 | 3 | 3 |
| H Multi-tenancy patterns | 6 | 4 | 3 | 3 | 2 |
| I Maturity and release policy | 12 | 5 | 4 | 2 | 4 |
| J Familiarity | 8 | 5 | 5 | 2 | 4 |
| K Code we must own (5 = least) | 5 | 5 | 2 | 2 | 2 |
| **Weighted total (of 500)** | | **454** | **344** | **286** | **275** |

Sensitivity: removing A and B entirely still leaves Django ahead (329 of 375
vs 284 for FastAPI). Raising the async weight from 6 to 20 leaves Django
ahead (496 of 640 vs 414). The result does not depend on one criterion.

## 5. Why Django + Ninja

1. **It removes the plan's biggest risk.** The FastAPI draft hand-rolled
   sessions, invitations, password reset, RBAC and API keys, and I flagged it
   as the main security risk. Django ships all of it with twenty years of
   review, and allauth adds invitations-by-email, verification, MFA and SSO
   without new code.
2. **The admin is free and good.** Ops, support and the research team get
   search, filters, inline edits, bulk actions, per-model permissions and
   change history on day one, including Procrastinate's job tables.
3. **The API layer is as modern as FastAPI's.** Ninja gives Pydantic v2
   schemas, async views, routers and OpenAPI, so the generated TypeScript
   client workflow in `04-architecture.md` is unchanged.
4. **Security is a default, not a checklist.** CSRF, secure cookies, CSP with
   nonces, clickjacking protection, deployment checks and password hashing
   are configured, not written.
5. **Migrations and the ORM are one system.** `makemigrations --check` in CI,
   data migrations, and the ORM's org-scoped managers cover `04`'s
   conventions. Append-only tables, views and RLS are plain migrations.
6. **Release policy matches a product.** LTS every two years, then
   three-year supported releases from 2028. We know what we are upgrading to
   and when.
7. **The ML parts do not care.** `domain/` and `scoring/` stay framework-free
   Python packages; the worker is Procrastinate; the research scripts import
   neither Django nor an HTTP framework.

## 6. Why not the others

**FastAPI.** Everything that makes FastAPI the right default for an ML
service is irrelevant to IntentGuard's web tier, and everything the web tier
needs is missing: no users, sessions, permissions, admin, migrations or
security middleware. `fastapi-users` entering maintenance mode in 2026
confirms that auth on FastAPI means owning it. The ORM typing advantage of
SQLAlchemy 2 is real but does not outweigh owning the auth and admin code.
FastAPI would win if the product were a scoring API consumed by someone
else's application.

**Litestar.** Technically the most coherent of the API frameworks, but a
3.0 major release is landing during our first year, the ecosystem is a
twentieth the size of Django's, there is no admin or auth model, and fewer
people and tools know it. Its advantages (DTOs, msgspec speed) solve problems
we do not have.

**Flask.** Sync-first on WSGI, with every capability we need supplied by a
separately maintained extension of varying quality. Flask-Admin 2.2 is a
fair admin, but typed OpenAPI, auth, migrations and async would all be
third-party assembly with less cohesion than Django and less typing than
FastAPI. Right for small services and prototypes; wrong for a multi-tenant
product.

**Django REST Framework instead of Ninja.** DRF is stable and widely known
but has no Pydantic schemas, no async views and verbose serializers; OpenAPI
needs drf-spectacular. Ninja gives the FastAPI developer experience on top of
Django. DRF stays available as a fallback in the same project if Ninja's
single-maintainer risk ever materialises; the two coexist.

**External identity provider (Keycloak, Zitadel, Ory) with any framework.**
Correct at enterprise scale, but it adds a service to run and an integration
to maintain now, while Django and allauth cover the same ground for the next
several phases. OIDC in Phase 5 keeps the door open.

## 7. Choices inside the Django decision

| Topic | Choice | Reason |
|---|---|---|
| API layer | Django Ninja 1.7 at `/api/v1`; DRF not installed | Pydantic, async, OpenAPI; one way to write endpoints |
| Server | ASGI via uvicorn (or granian) | Async views for long-poll and SSE; sync views for transactional writes run on worker threads |
| Auth flows | allauth headless, browser-client mode (cookie + CSRF) for Next.js; app-client tokens for integrations if needed | Designed for decoupled frontends; invitations, verification, reset, MFA, SSO |
| API keys | Own model, Ninja `APIKeyHeader` auth class, hashed secrets, Ninja throttling per key | Small, explicit; no third-party package needed |
| Admin | Django admin + django-unfold; restricted to staff over VPN or IP allowlist; `django-import-export` for CSV | Ops and research tool, not an end-user surface |
| Jobs | Procrastinate with its Django integration (admin pages, Django migrations); `django.tasks` API optionally in front of it later | Keeps ADR-0003; jobs visible in the admin |
| Tenancy | Shared schema, `org_id` on every tenant table, request-scoped org, custom managers that require it; Postgres RLS (`django-rls-tenants` or a `SET LOCAL` middleware) in Phase 5 | Schema-per-tenant multiplies migrations |
| Audit | `audit_events` table as planned; `django-simple-history` considered for model-level history on customers and policies | Admin integration via unfold |
| Typing | mypy strict with `django-stubs` 6.x; migrations excluded | Standard for typed Django |
| Testing | pytest-django against Postgres 18 (testcontainers or CI service), factory classes, hypothesis for normalizers | No SQLite |
| Layering | `domain/` and `scoring/` as framework-free packages; Django apps as the vertical slices; import-linter forbids Django imports in `domain/` and `scoring/` | Research scripts and the worker import pure code |
| Settings | `django-environ` or pydantic-settings feeding `settings.py`; fail fast on missing secrets | 12-factor |

## 8. Consequences for the plan

Documents updated to match: `README.md` (decisions table), `03-tech-stack.md`
(backend table and ADRs), `04-architecture.md` (layout, layering, auth, data
model conventions), `06-engineering-standards.md` (Python section, CI job).
Unchanged: Next.js stack, uv, Postgres 18, object storage, Procrastinate,
worker ownership of models, the data model, the roadmap phases and exit
criteria, observability.

Effort effect on the roadmap: Phase 1 loses the auth and admin build (roughly
a week) and gains a day or two of Django configuration. Net earlier.

## 9. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Async transactions unsupported; mixing sync and async badly costs performance or correctness | Write paths are sync services called from Ninja sync views (threads) or via `sync_to_async`; async only for long-poll, SSE and fan-out I/O; connection pooling through psycopg, `CONN_MAX_AGE=0` under ASGI |
| Django ORM typing weaker than SQLAlchemy 2 | django-stubs, explicit `QuerySet[Model]` annotations, typed managers; the domain layer uses frozen dataclasses so the ORM never leaks into rules |
| Django Ninja has a small maintainer base | It is a thin layer over Django; DRF is a drop-in fallback in the same project; pin and review on upgrade |
| Admin exposed on the internet | Served at a non-obvious path, staff-only, behind the proxy's IP allowlist or VPN, with MFA via allauth |
| allauth headless learning curve | Follow its browser-client flow verbatim; one spike in Phase 1 before building the Next.js login pages |
| Phase 6 WebSockets | Django Channels, or a small separate ASGI service that imports `domain/` and `scoring/`; decided when Phase 6 starts |
| Django 6.1 to 6.2 LTS upgrade in April 2027 | Small, same-year upgrade; Renovate and the nightly job catch deprecations early |

## 10. Sources

- Django 6.1 release notes: https://docs.djangoproject.com/en/6.1/releases/6.1/
- Django 6.0 release notes: https://docs.djangoproject.com/en/6.0/releases/6.0/
- Django asynchronous support: https://docs.djangoproject.com/en/6.1/topics/async/
- Django Tasks framework: https://docs.djangoproject.com/en/6.0/topics/tasks/
- Django Ninja: https://django-ninja.dev/ and release listings on PyPI
- django-allauth headless: https://docs.allauth.org/en/dev/headless/introduction.html
- django-unfold: https://unfoldadmin.com/
- django-stubs releases: https://github.com/typeddjango/django-stubs/releases
- Procrastinate Django integration: https://procrastinate.readthedocs.io/en/stable/howto/django.html
- django-rls-tenants: https://forum.djangoproject.com/t/django-rls-tenants-database-enforced-multitenancy-using-postgresql-rls/44522
- FastAPI release notes: https://fastapi.tiangolo.com/release-notes/
- FastAPI people (team structure): https://fastapi.tiangolo.com/fastapi-people/
- fastapi-users on PyPI (maintenance notice): https://pypi.org/project/fastapi-users/
- sqladmin on PyPI: https://pypi.org/project/sqladmin/
- starlette-admin advisory CVE-2026-54553: https://www.mend.io/vulnerability-database/CVE-2026-54553/
- Litestar about and roadmap: https://litestar.dev/about
- Flask releases: https://pypi.org/project/Flask/ · Flask-Admin changelog: https://flask-admin.readthedocs.io/en/stable/changelog/
- PyPI download counts (pypistats.org, 30-day, 7-day smoothing): django 41.1M, flask 136.5M, fastapi 381.6M, django-ninja 3.7M, litestar 1.7M
- JetBrains "Most popular Python frameworks and libraries in 2025": https://blog.jetbrains.com/pycharm/2025/09/the-most-popular-python-frameworks-and-libraries-in-2025/
