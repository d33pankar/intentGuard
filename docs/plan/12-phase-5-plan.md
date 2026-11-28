# 12 - Phase 5 plan: production readiness, the local subset

Status: plan, revised after an independent review · Date: 2026-11-24 · Base: `main` at `e8cab47` (Phase 4 complete) · Scope and exit criteria: `05-roadmap.md`, Phase 5, split below

## Overview

The roadmap's Phase 5 is "a deployed, secured, measured system and a packaged
engine". The product owner has not approved any cloud cost. This plan covers
what can be built and proven on the laptop and in the existing CI, and names
what waits for that approval and what is ready for it.

The local subset prepares the system for a second organization. It does not
finish that: the cloud step, an outside review of the auth slice and the
answers to questions 1 and 16 remain. Row security becomes a second line
between tenants: a query that forgets its organization filter gets no rows
instead of another tenant's. The API and the workers stop connecting as a
superuser. A backup exists and a restore has been rehearsed. Requests are
limited per client address, and responses carry the security headers. CI
scans what it builds. A container built from our image leaves the stack only
through a proxy. Integrators are told when a decision changes, staff can sign
in through an identity provider, a drifting model raises an alert, a customer
or an organization can be erased, and the product has a version, a release
and a Python SDK.

It ships as eighteen slices, one of them conditional on an answer. Each takes
one session and ships on its own: migrations, API, regenerated client, UI,
tests, docs and a green CI.

The rules that run through the plan:
- **Nothing here costs money.** No slice creates, calls or prices a cloud
  resource, runs `terraform init`, or needs AWS credentials or a paid API. CI
  reaches the services it reaches today and gains one free download, Trivy's
  vulnerability database. Two more wait for the owner's answer to question 8:
  fetching the pinned model from the Hugging Face Hub, and the training smoke
  test, whose Linux build of torch brings the CUDA libraries. The repository
  is private, so Actions minutes are metered: every slice says what it adds,
  and nothing runs on a schedule without the owner's word. S3 behaviour is
  tested through moto, as it is today.
- **The database is the second line, not the first.** Selectors keep calling
  `.for_org(org)` and `.visible_to(org)`. Row Level Security catches the one
  that forgets.
- **No scope, no rows.** Every process starts with no scope: the API, each
  worker, a management command, a shell, the test settings. A query that runs
  before a scope is entered sees no tenant row and writes none. What that
  covers is proven, not assumed: every request path the suite and the
  journeys run, two organizations' jobs in a worker that starts with no
  scope, each unit of the periodic work called from no scope, and a job
  stripped of its scope, which must see nothing.
- **The runtime role is neither a superuser nor the owner.** In the stack and
  the dev loop the API and the workers cannot change the schema, disable a
  trigger or drop a policy, and they refuse to start as a role that could.
  The role still chooses its own scope, so the policies stop a mistake, not
  hostile SQL.
- **Tenant data leaves only to listed hosts.** An LLM call, a webhook and a
  call to the identity provider each name a host an operator listed, and use
  a client that follows no redirect and reads no environment. In the stack, a
  container built from our image has no route out but the proxy. Mail, object
  storage and telemetry stay inside the stack locally; their routes in the
  cloud wait.
- **A notification is not an action.** A webhook carries ids and an outcome.
  Nothing a receiver answers changes anything (02's non-goal stands: no
  automatic suppression or contact).
- **Erasing is not deleting.** History rows stay (ADR-0014). Personal data is
  emptied where a row allows it; what a row does not allow is counted and
  reported, never hidden.
- **A restore that was not rehearsed is not a backup.**
- **Recorded numbers do not move.** No slice changes a recorded run's keys or
  a published number. `tests/unit/test_benchmark_harness.py`, `test_guard_keys.py`
  and the thesis-number index stay green without edits.
- **The laptop's disk is a budget.** Between 6 and 9 GiB are free. Each slice
  says what must be free before it starts. Work stops below 5 GiB.

The estimate is about 32.5 engineer-days, 35 with the conditional slice. The
roadmap gives 3-4 weeks to all of Phase 5, cloud included. Question 20 lists
what to cut.

## Local now, and waiting for approval

### (a) Built and proven locally

| Roadmap item (05, Phase 5) | Local form | Slice |
|---|---|---|
| Row Level Security | A scope per request and job; forced policies on every tenant table; a runtime role that is neither a superuser nor the owner | 5.0, 5.1a, 5.1b, 5.2 |
| Backups and restore runbook | `just backup`, `just restore`, a rehearsal that proves a restored copy, the runbook with the measured times | 5.3 |
| Edge rate limits, security headers | The real client address reaching the application; limits per client address and per account in the application; response headers and timeouts at Caddy; the admin fenced by address, its login behind allauth; a TLS overlay with the production cookie settings. A limit at the proxy itself is in group (b) | 5.4 |
| Dependency and image scanning in CI | Trivy on the built images and the Dockerfiles, an SBOM per image, actions and images pinned by digest | 5.5 |
| Nightly job (06) | A workflow run by hand until the owner turns its schedule on: the committed runs repeated where CI holds the models, and the full scan gate | 5.6 |
| Network-level egress (11's leftover) | Internal Compose networks and one forward proxy with the operator's allowlist | 5.7 |
| Phase 4 follow-ups | The request cap held for single calls; researchers can register an LLM scorer from the web; 11's question 16 (question 1 here) answered, and built if the answer is yes | 5.7, 5.12 |
| Webhooks (notification only) | Signed `decision.changed` events to allowlisted endpoints, retried through the job queue | 5.8a, 5.8b |
| OIDC SSO | allauth's OpenID Connect provider, tested against a stub identity provider | 5.9 |
| Drift monitoring with alerts | A daily check per campaign and model on scores and on agreement with a shadowed model; alerts in the product, by email and in Grafana | 5.10 |
| Erasure (11's leftover, 09's question 16) | One customer on request; an organization's text, master data, models, credentials and consents at offboarding | 5.11 |
| Packaging | A generated Python SDK that installs from a wheel and runs its quickstart; a version, a tag-driven release, labelled images, the installation guide | 5.13a, 5.13b |
| On-call notes | `docs/runbooks/on-call.md`: what each alert means, the first checks, which runbook to open | 5.14 |
| H4, the local half | The 3.4 harness run again on the final local configuration | 5.14 |

### (b) Waiting for cost approval, or for the owner's word

Nothing in this group is planned as work. The middle column is what the local
slices leave ready, so each item starts fast once it is approved.

| Item | Ready locally | The product owner decides |
|---|---|---|
| Terraform for AWS (EC2 + Compose, then ECS Fargate) | One Compose stack; two images that build in CI (api, web), scanned, with SBOMs; the stock Caddy and Squid, pinned; `/health` and `/ready`; graceful stop times per service; every setting read from the environment and checked at start; the role script; the proxy's allowlist as a file. Terraform 1.15.5 and aws-cli 2.36 are on the laptop and stay unused: `terraform init` downloads providers | Region, a spending ceiling and alert thresholds before anything is created, which variant goes first, how long it lives, a domain name |
| RDS Postgres | Migrations that need no superuser and no extension (5.0's CI step); roles that are not superusers; forced policies; the two logging parameters of ADR-0015 as a list for a parameter group. ADR-0039's rule: no transaction-mode pooler (PgBouncer in that mode, RDS Proxy without pinning) between the application and Postgres, because the scope is a session setting | Instance class, one zone or two, snapshot retention. Whether a dump role can hold `BYPASSRLS` on RDS is to be read in AWS's documentation then (snapshots need none) |
| S3 | The object store port (`core/objects.py`), S3 mode tested through moto in every run, verbatim listed reads and deletes, the backup written through the same port. ADR-0027 lists the bucket permissions the worker needs | Bucket policy, versioning, encryption keys, a lifecycle for backups |
| Secrets Manager | Every secret is an environment value read once at start (`config/env.py`), so a task definition can inject it with no code change; `core.secrets.SecretBox` is a protocol with one implementation; the `docker` job asserts which service holds which key; the rotation runbook (5.13b) | Whether the sealing keys stay injected Fernet keys or move behind a managed key |
| ALB with ACM | `SECURE_PROXY_SSL_HEADER`, the `__Host-` session cookie and HSTS in `prod.py`, proven by the TLS overlay's journeys (5.4); the trusted-proxy count; the admin's fence matched on the client address, which stays right behind a load balancer | The domain and certificate |
| A limit at the proxy itself | Limits per client address and per account in the application (5.4), which meet L1 | A paid WAF at the load balancer, or a Caddy build with `caddy-ratelimit`. That module's README calls it "not an official repository of the Caddy Web Server organization", and it has no release |
| CloudWatch and OTel export | OTLP export by setting; dashboards and alert rules as files; the privacy rules for logs, spans and metric attributes | The backend (CloudWatch, a managed Grafana, any OTLP service) and log retention |
| A paging service for on-call | The on-call notes (5.14) and the alert rules (5.10) | Who is paged, and through what |
| Retention jobs in the cloud | Nothing to build: the purge is the worker's nightly task and `manage.py purge_expired`, the same in any deployment. It is checked when one exists | - |
| H4 cloud comparison and the real bill | The harness takes `--base-url`; local results in one format (3.4, and again in 5.14); 06's budgets | Instance types, run length, the most it may cost |
| SDK publishing to an index | A wheel and an sdist built and tested in CI; the quickstart; the version and changelog | Which index (a private one, a public one, or release assets), the package name, the licence |
| Image publishing | Images built with version labels, scanned, with SBOMs; a push step that stays off | The registry. The repository is private, so package storage is metered |
| The model files in a deployment | `just fetch-models` on a host with Python (5.7) | How a cloud host gets them: a volume snapshot, a bucket, or the Hub through the proxy |
| The nightly schedule, the Hub and the training test in CI | The workflow, run by hand (5.6) | Question 8: recurring minutes, a new download source, several GB of wheels per run |
| External review of the auth slice | A review packet (5.14): flows, threat model, tests, known gaps, the missing MFA among them | Who reviews, and when |
| Teardown with no billable resources | Nothing to tear down | - |

### Exit criteria

From 05, with the labels used below and the part each group holds:
- **EC1**: reachable over HTTPS with authentication; tenants isolated at the
  database level; secrets only in Secrets Manager.
  - **EC1a** (local, whole): tenants isolated at the database level, against
    a forgotten filter. It does not claim isolation against arbitrary SQL run
    as the runtime role.
  - **EC1b** (local part): the stack served over TLS with the production
    cookie settings passes the auth journeys. A public address waits.
  - **EC1c** (local part): each deployment secret is read from the
    environment and reaches only the services that use it; the `docker` job
    asserts that for `CREDENTIALS_KEYS`, `WEBHOOK_SECRET_KEYS`, the identity
    provider's client secret and the database URLs. The repository holds
    test-only values, each marked as one. Leak tests cover the LLM, webhook
    and sign-on paths. Secrets Manager waits.
- **EC2**: restore from backup rehearsed; teardown leaves no billable
  resources.
  - **EC2a** (local, whole): a restore rehearsed, timed and recorded.
  - EC2b waits: there is nothing to tear down.
- **EC3**: the H4 report. The local half is measured again on the final local
  configuration (5.14). The cloud half and the bill wait.
- **EC4**: the SDK installs and runs the quickstart. Locally it installs from
  a built wheel in a clean environment. The index waits.

The roadmap's exit list does not mention every scope item. The local subset
adds a criterion for each:
- **L1**: requests are limited per client address and per account in the
  application; the proxy sets the security headers; the admin answers only to
  listed addresses and signs in through allauth.
- **L2**: CI scans every image it builds. A tag, the nightly workflow and a
  manual run fail on a high or critical finding that has a fix, and a push
  fails on a critical one. The nightly workflow repeats the committed runs it
  can.
- **L3**: a container built from our image has no route out of the stack but
  the proxy.
- **L4**: a changed decision reaches a subscribed endpoint once, signed, and a
  failing endpoint never costs a decision.
- **L5**: a member signs in through an OpenID Connect provider, and a person
  nobody invited does not.
- **L6**: a shifted score distribution or a fallen agreement raises one alert,
  and too little data raises none.
- **L7**: after an erasure, no personal data of the customer or the
  organization is left where a row or an object can be emptied, and what
  cannot be emptied, or was held back, is listed with the reason.
- **L8**: the Phase 4 follow-ups are closed or answered.
- **L9**: a pre-release tag produces a release whose version every part
  reports.
- **L10**: no slice created a cloud resource or made a paid call.

### Versions and tools

In `uv.lock` and the stack today: Django 6.1.2, psycopg 3.3.6, psycopg-pool
3.3.3, Procrastinate 3.10.0, django-allauth 65.21.0 (the `headless` extra
only), Django Ninja 1.7.3, django-unfold 0.110.0, cryptography 50.0.2, httpx
0.28.1, PostgreSQL 18 (`postgres:18`), Caddy 2 (the stock `caddy:2` image),
Next.js 16.4.6.

New tools, each with its reason. Nothing else is added.

| Tool | Why | Where it runs | Cost |
|---|---|---|---|
| Trivy | 06 already names it for the image scan. Free, one binary, also writes the SBOM | CI only | CI minutes and a free database download; nothing on the laptop |
| Squid, the `ubuntu/squid` image | A forward proxy is the feature in 5.7. A proxy the project does not write is independent of the code it fences. It comes after that slice's spike | Compose | About 0.25 GiB (estimate; read at the pre-flight) |
| `openapi-python-client`, through `uvx` at a pinned version | The SDK must be generated, as the TypeScript client is. hey-api stays for TypeScript | `just gen-sdk`, CI's `contract` job | No dependency of the project, nothing in the image |
| oauthlib | Arrives with allauth's `socialaccount` extra (5.9) | The API image | Under 1 MB |

Not added: a Caddy build with `caddy-ratelimit`. It is unofficial and
unreleased, and the application's limits meet L1. It is in group (b).

Facts checked against current documentation on 2026-11-24 (Context7). Each
slice checks its own again at its pre-flight.

| Fact | Source |
|---|---|
| Superusers and `BYPASSRLS` roles always bypass row security; a table's owner does too unless the table has `FORCE ROW LEVEL SECURITY`; with RLS on and no policy, nothing is visible; foreign-key and unique checks bypass it; `TRUNCATE` is not subject to it | postgresql.org/docs/18/ddl-rowsecurity.html, sql-altertable.html, sql-createpolicy.html |
| A view applies its owner's policies unless it has `security_invoker` | postgresql.org/docs/18/sql-createview.html |
| `SET LOCAL` lasts to the end of the transaction and does nothing outside one; a `SET` made in a transaction that rolls back is undone; `set_config(name, value, is_local)`; `current_setting(name, true)` gives NULL for a name never set | postgresql.org/docs/18/sql-set.html, functions-admin.html |
| A function's `SET` clause holds for the call and is restored at exit; functions run as their caller unless `SECURITY DEFINER` | postgresql.org/docs/18/sql-createfunction.html |
| An index scan cannot be chosen on a table with policies when the operator's function is not `LEAKPROOF` | postgresql.org/docs/18/rules-privileges.html |
| `pg_dump` turns `row_security` off and fails when its role cannot bypass a policy; it refuses a server newer than itself | postgresql.org/docs/18/app-pgdump.html, sql-createrole.html |
| `pg_terminate_backend` is allowed to a member of the target's role; only a superuser ends a superuser's session | postgresql.org/docs/18/functions-admin.html |
| Django's pool is `OPTIONS["pool"]`, a dictionary passed to psycopg's `ConnectionPool`; `CONN_MAX_AGE` must be 0; `assume_role` exists; transactions do not work in async code | docs.djangoproject.com/en/6.1/ref/databases/, topics/async/ |
| `SECURE_CSP` and `SECURE_CSP_REPORT_ONLY` (Django 6.0), `csp_override` per view; a report-only policy with no `report-uri` reports nowhere | docs.djangoproject.com/en/6.1/ref/settings/, ref/csp/, howto/csp/ |
| psycopg-pool's `reset` callback runs when a connection comes back, in idle state; a connection it leaves otherwise is discarded | psycopg docs 3.3.6, api/pool.rst, advanced/pool.rst |
| allauth's OpenID Connect provider: `SOCIALACCOUNT_PROVIDERS["openid_connect"]["APPS"]` with `provider_id`, `client_id`, `secret`, `settings.server_url`, PKCE, `fetch_userinfo`, `openid_configuration_overrides`; the callback is `/accounts/oidc/{provider_id}/login/callback/`; headless starts the flow with a form POST to `auth/provider/redirect`; `SOCIALACCOUNT_EMAIL_AUTHENTICATION` is off by default | docs.allauth.org socialaccount/providers/openid_connect.html, headless/openapi-specification/, socialaccount/configuration.html |
| Caddy's `header` directive, server timeouts and `trusted_proxies` are standard. A `>` prefix sets a header with `defer`, which is needed for it to be written after a proxied upstream's. The `client_ip` matcher follows `trusted_proxies`; without them it equals `remote_ip`. `rate_limit` needs a build with `github.com/mholt/caddy-ratelimit` | caddyserver.com/docs/caddyfile/directives/header, /matchers, /options; the module's README |
| An `internal: true` network has no connection to the host's interfaces and no gateway out; a service on it and on an ordinary network reaches out through the ordinary one | docs.docker.com/compose/how-tos/networking |
| A Next.js nonce needs every page rendered per request; `experimental.sri` adds integrity hashes at build time and keeps static rendering; without either, inline scripts need `'unsafe-inline'` | Next.js 16.4 docs, guides/content-security-policy |
| Browsers differ on whether `form-action` applies to the redirect after a form's POST; Chromium applies it | MDN, CSP `form-action` (as the review read it; 5.9's journey proves it) |
| Standard Webhooks: headers `webhook-id`, `webhook-timestamp`, `webhook-signature`; the signed content is `id.timestamp.body`; `v1,` and a base64 HMAC-SHA256; several signatures allow rotation; five minutes of tolerance | github.com/standard-webhooks/standard-webhooks, spec/standard-webhooks.md |

Read in the installed packages and the lock file, not in documentation:
- Django 6.1.2 sends `connection_created` on every `connect()`, and with a
  pool `connect()` is a checkout (`db/backends/base/base.py`,
  `postgresql/base.py`). It passes the `OPTIONS["pool"]` dictionary to
  `ConnectionPool` as keyword arguments beside its own `configure`, so `reset`
  can be given and `configure` cannot.
- Django refuses `ATOMIC_REQUESTS` with an async view
  (`core/handlers/base.py`: "You cannot use ATOMIC_REQUESTS with async views").
- Procrastinate's Django app wraps every task in a middleware that calls
  `close_old_connections()` before and after it, in the task's own thread
  (`contrib/django/db_cleanup.py`). It runs a sync task through
  `sync_to_async(thread_sensitive=False)`, which copies the caller's context
  into the task's thread (`utils.py`). Its worker builds its own pool from
  Django's connection parameters (`contrib/django/django_connector.py`), and
  its first SQL file runs `CREATE EXTENSION IF NOT EXISTS plpgsql`.
- allauth reads a rate such as `5/5m` as per client address
  (`core/internal/ratelimit.py`), and takes the address from `REMOTE_ADDR`
  unless `ALLAUTH_TRUSTED_PROXY_COUNT` is set (`core/internal/httpkit.py`).
  Its `secure_admin_login` sends an unauthenticated visitor to `LOGIN_URL`
  and refuses a signed-in user who is not staff (`account/decorators.py`).
- Ninja's throttles take the whole `X-Forwarded-For` string as the caller's
  identity unless `NINJA_NUM_PROXIES` is set (`ninja/throttling.py`).
- Unfold ships the standard Alpine build, which contains `new Function`, and
  its page skeleton puts `x-data` on `<html>` (`unfold/static/unfold/js/alpine/`,
  `templates/unfold/layouts/skeleton.html`). Ninja's docs page loads two
  static scripts and a JSON block, no inline script (`templates/ninja/swagger.html`).
- `uv.lock` holds 15 `nvidia-*` packages for the `train` group's torch on
  Linux.

## Checked against the code

Facts read from `main` at `e30e03f` and checked again at `e8cab47`: the
commits between them touch tests, docs and the thesis index only. An
independent review confirmed every row. Where the roadmap, 03, 04, 06 or 08
says otherwise, the code wins.

| Topic | What the code holds | Consequence |
|---|---|---|
| The database role | Compose, CI and `.env.example` connect every process as `intentguard`, the role `POSTGRES_USER` creates: the cluster's bootstrap superuser, with `BYPASSRLS`. One `DATABASE_URL` serves `migrate`, the api, the three workers and the tests. `public` belongs to `pg_database_owner` | A superuser bypasses every policy, can disable any trigger and can set `session_replication_role`: the two ways past append-only that ADR-0014 names, and the bypass ADR-0035 leaves to Phase 5. 5.0 comes first. The plan adds roles and leaves that one to the operator |
| What migrations need | No `CREATE EXTENSION`, no `SECURITY DEFINER`, no role and no grant in any migration of ours. Procrastinate's first file runs `CREATE EXTENSION IF NOT EXISTS plpgsql` | Migrations should run as a plain owner. CI's migrate step proves it, that line included |
| Tests that need privileges | Two migration tests run `ALTER TABLE ... DISABLE TRIGGER USER`; four places `TRUNCATE`; `test_connection_loss.py` ends the worker's sessions with `pg_terminate_backend`; `conftest._lock_waiters` and `test_llm_no_lock_during_call.py` read `pg_stat_activity` | None needs a superuser when the suite and its worker subprocess connect as one role that owns the test database. The suite runs as the owner role, never as the runtime role |
| How the suite runs | `Race.run` starts plain threads, which begin with an empty context. The failure-injection tests start a real worker with the test settings (`tests/support/subprocess_worker.py`). `bootstrap` makes its owner with `create_superuser`, so every journey signs in as a staff superuser | A default scope in the test settings would also be the subprocess worker's, and would hide a job that forgot its own. A scope given to staff would be every journey's. 5.1a gives neither |
| Tenant tables | 60 models. 30 tables extend `OrgScopedModel`, plus two unmanaged view models. 4 extend `ProjectOrOrgModel`. `modelregistry_modelpromotion` has a nullable `org` of its own. `orgs_membership`, `orgs_invitation` and `orgs_apikey` have an `org` (`CASCADE`) without the base. 4 have no `org` column and are scoped through a parent: `decisions_decisioninput`, `datasets_datasetversion`, `datasets_datasetitem` and the conflict-candidates table. `orgs_organization` and 15 others are global | Policies in four shapes. Three of the parent-scoped tables are append-only, and an append-only table takes no backfill, so they cannot gain an `org_id`: their policy reads the parent |
| How tenancy is enforced | `.for_org(org)` and `.visible_to(org)` are queryset methods a selector must remember; the managers return everything. About 15 queries filter by `org=` directly, most of them on the identity tables, which have no such method. `tests/api/test_org_isolation.py` holds 31 cases, through Django's test client and the whole middleware stack | Switching the two methods off proves the paths that use them. The proof of EC1a is the per-table policy tests, which use no selector at all |
| Where the organization becomes known | `OrgContextMiddleware` (the session's user, then `orgs_membership`) and `ApiKeyAuth` (a prefix lookup in `orgs_apikey`, a hash compare, then an `UPDATE` of `last_used_at` on every key request). `me_get`, `me_set_active_org` and the tail of `orgs_create` read memberships of organizations other than the request's | The two membership selectors enter a read-only `auth` scope themselves. The key's `UPDATE` moves after the organization's scope is entered |
| Transactions and the pool | Autocommit, `CONN_MAX_AGE = 0`, a psycopg pool of 1 to 8 per process, no `ATOMIC_REQUESTS`. Three views are async (`batches_events`, `communications_create`, `communications_upload`), and Django refuses `ATOMIC_REQUESTS` with async views. Two helpers hand the connection back mid-request (`core/sse.py::_release` between a stream's reads, `core/db.py::release_connection` while an LLM call waits) | 08's "`SET LOCAL` middleware" cannot work: there is no request transaction to hold it. The scope is a session setting, applied from the thread's scope at every checkout and cleared at every return |
| The worker | 14 tasks, all sync but two, on Django's connection, with entity ids as arguments. Seven are periodic and cross organizations (`sweep_batches`, `close_windows`, `purge_expired_text`, `discover_inbox`, `poll_provider_batches`, `retry_stalled_jobs`, `remove_old_jobs`). `scoring_worker` is a management command that runs the worker in its own process, and Procrastinate copies the caller's context into each job's thread. It also closes old connections before and after every task, so with `CONN_MAX_AGE = 0` a job hands its connection back. Its own pool reads only `procrastinate_*` | A scope the command entered would be every job's. So commands start with none, each task declares its scope through one decorator, and a periodic task uses system scope only to select its work. The pool's layers apply to a job as to a request |
| Views | `decisions_current` and `customer_campaign_status` are plain views | Both get `security_invoker`, and a test holds every later version of them to it |
| Trigger functions | Nine. Five read another table (`intentguard_review_has_audit_event`, `intentguard_human_decision_has_review`, `intentguard_policy_model_active`, `intentguard_model_status_promoted`, `intentguard_calibration_owner`), as their caller, the deferred ones at commit | They read under the session's scope. Each gets a test under an organization's scope, under system scope and at the commit of a transaction |
| Caddy and the admin | The stock `caddy:2`. The Caddyfile caps the request body and sets `X-Request-Id`. No response header, no timeout, no limit. `/internal/*` (the admin) is proxied for any address; 03 and 04 say the proxy restricts it to an allowlist or a VPN. The admin signs in through Django's own form, which no limit covers. 03, 04 and 08 call MFA required for the admin; none is installed | 5.4 |
| The client's address | No `ALLAUTH_TRUSTED_PROXY_COUNT`, no `NINJA_NUM_PROXIES`; uvicorn runs without `--forwarded-allow-ips`. `ACCOUNT_RATE_LIMITS = {"login_failed": "5/5m"}` is read as per address. Behind Caddy every browser has Caddy's address. The web container calls `invitations_lookup` (the signup page) and `system_health` itself, over the internal URL, with no forwarded header | Five failed logins by anyone refuse every login for five minutes, per API process. 09's checklist already says to restart the api container when it trips. A limit per address on the lookup would be one bucket for every visitor. 5.4 fixes the address in all three readers |
| CSP | Django sends `Content-Security-Policy-Report-Only` with no `report-uri`, so nothing is collected. `apps/web/proxy.ts` sets no header and `next.config.ts` has no `headers()`. 06 says "CSP and security headers set in `proxy.ts`". No journey opens the admin or the API docs | The web app has no policy today. 5.4 sets one, corrects 06, and opens both pages in a journey |
| Cookies over TLS | The stack runs `prod.py` with `ALLOW_INSECURE_COOKIES=true`. No journey ever meets the `__Host-ig_session` cookie or the Secure flag. `prod.py` sets HSTS for 30 days with subdomains | A TLS overlay in 5.4, with HSTS kept short: a browser holds it for `localhost` whatever the port |
| Throttles | Per member or key, per process (a LocMem cache). Anonymous endpoints of ours have none. The API runs as one process | Limits per address in 5.4. A cache shared between processes matters only with more than one API process: it waits with the cloud |
| Published ports | `db` publishes Postgres, which the dev loop and the suite use. `mailpit` publishes 8025, whose API `annotation.spec.ts` reads. `otel-lgtm` publishes three ports. Every service is on Compose's default network, with a route out. The main worker fetches the zero-shot model from the Hub on first start | An `internal` network cannot publish a port. 5.7 starts with a spike and gives the publishing services a second network |
| CI | Jobs `api`, `web`, `contract`, `docker`, `e2e`, `security` (gitleaks, pip-audit, npm audit). No image scan, no SBOM, no nightly workflow, no release workflow, no `permissions:` block, no `CODEOWNERS` (Phase 0 and 06 list one). Actions are pinned by tag. `axllent/mailpit` and `grafana/otel-lgtm` have no tag at all. `renovate.json` exists, and the repository has no pull request and no issue: Renovate has never run. The repository is private, so Actions minutes and package storage are metered. A run takes 18 to 32 minutes of wall clock | 5.5 and 5.6. Every slice says what it adds to CI. Nothing is scheduled without the owner's word. Publishing an image waits |
| Versions and releases | No git tag. `0.1.0` in the root `pyproject.toml`, `apps/api/pyproject.toml` and two `package.json` files; `/health` reports it. 06 names release-please; nothing is configured. `packages/sdk-python/` is a line in 04. The OpenAPI document has 127 operations: 4 take multipart, 3 answer `text/csv`, 1 answers `text/event-stream` | 5.13a, 5.13b |
| Backups | None. `just reset` deletes the database and object volumes. The laptop's `pg_dump` is 15.19 and refuses an 18 server | The dump runs inside the `db` container |
| Model bundles | A registered bundle lives in the object store (`models/<owner>/<id>/bundle.zip`) and in the worker's cache. The copy as built is in `var/artifacts/`, which git ignores: six files, 1.1 GB, two of 479 MB. On this laptop the object store is those six bundles again. A run records its bundle's SHA-256, and training again does not promise the same bytes | The thesis's trained models exist on this laptop only. They are copied before 5.0 touches anything (question 2). 5.3 stores each once, by its hash. CI cannot repeat a trained model's runs without them |
| `just reproduce` | Flags `--list` and `--export`. A model it cannot load counts as not matched. At Phase 4's close it matched 27 of 27 runs over 18 configs | 5.6 adds a way to repeat what a machine holds without hiding a difference |
| LocalStack | The pinned Pro image is not on the laptop; an image of that family is 1.8 GB here, and it checks a licence at start | No slice needs it. S3 goes through moto |
| Observability | The `observability` profile runs `grafana/otel-lgtm` with one dashboard. Eight instruments, with task, queue, status and outcome only. No alert rule. The image is not on the laptop (2.5 GB by the justfile's note) | 5.10 pulls it once, last, if the disk allows |
| The shadow comparison | `experiments.selectors.compare(Scope)`: SQL aggregates over a period, with Wilson intervals, computed when the page asks. Nothing stores a series | Drift needs a stored check per period |
| Decision writers | Four `Decision.objects.create` sites (`record_decision`, `write_version`, `record_human_decision`, `recompute`), each under the effective customer's lock. `connect_merge_receiver` and the shadow deferral's savepoint are the patterns for a hook. No webhook code exists | 5.8b |
| Egress today | `domain.egress` (allowlist, URL rules, a pinned endpoint), `core.secrets.SecretBox` (Fernet over `CREDENTIALS_KEYS`), sealed transports with `trust_env=False`. The keys reach `api` and `llm-worker` only (CI asserts it) | The allowlist lives in the application only: 5.7. Webhook secrets get keys of their own, so those two services stay the only holders: 5.8a |
| allauth | 65.21.0 with the `headless` extra: `allauth.socialaccount` and `allauth.mfa` are not installed. `allauth.urls` is mounted at `/api/auth/accounts/`, and `HEADLESS_FRONTEND_URLS` already names `socialaccount_login_error`. Signup is by invitation only (`AccountAdapter`) | 5.9 installs the social account app. MFA is question 13 |
| LLM follow-ups | `LlmScorerDialog` is mounted only in `credentials-card.tsx`, which lists credentials (`credentials.manage`: owners and admins). `llm_scorers_create` asks `research.manage`. A researcher holds the permission and has no screen. Single calls read the cap unlocked (`communications/services/llm.py` says a day can end over it by the worker's concurrency); provider batches hold it under `llm.cap:<credential>` | 5.7 |
| Erasure | Organizations are never deleted (ADR-0016). `customers_customer` holds `full_name`, `address` and `attributes`; identifiers hold raw and normalized values. A communication's `interaction_ref`, `idempotency_key` and `metadata` are the client's own and are never purged (09's notes on 2.8, the retention runbook). Append-only rows hold free text (`reviews_review.note`, annotation and adjudication notes, `customers_customermerge.note`), a member's email (`audit_auditevent.actor_display`) and `contacts_contactattempt.agent_ref`. A revoked credential's secret is already emptied. `trg_modelversion_pinned` pins nine columns, so a new column may still be set | 5.11. Free text in append-only rows is question 15 |
| The opt-out | ADR-0035: it holds inside its window and lapses when new evidence opens a later one; in a per-communication campaign, at the next communication | Question 1, and 5.12. Until question 16 is answered, 5.11 does not erase a customer who opted out |
| This laptop | 9.3 to 9.7 GiB free on 2026-11-24. Docker holds 8.2 GB of images and 8.8 to 10.2 GB of build cache (2.1 to 3.4 GB reclaimable). The api image is 1.21 GB | The plan counts on 6 to 9 GiB free. The disk rule, and the table under it |
| Phase 4 | Complete at `e8cab47`: the 4.12 row and the phase row are in the progress log (5,550 API tests, 2,181 web tests, 24 journeys) | 5.0 can start |

04 lists two Phase 5 paths, `packages/sdk-python/` and `infra/terraform/`.
The first arrives in 5.13a. The second waits.

## Slices

| Slice | Name | Goal | Depends on | Days |
|---|---|---|---|---|
| 5.0 | Database roles | Nothing that runs day to day connects as a superuser. A schema owner migrates; the runtime role holds data privileges only, and a runtime process refuses any role that bypasses row security | 4.12 | 2 |
| 5.1a | Tenancy scope, with one pilot table | Every process starts with no scope. A request, a job and a command each declare theirs; the session carries it and the pool never hands it on. One table, the one every path touches, is under a forced policy | 5.0 | 2.5 |
| 5.1b | Row security on every organization table | Forced policies on the other 29 `OrgScopedModel` tables; the two views read as their caller; the proof for these tables | 5.1a | 1.5 |
| 5.2 | Row security, the rest, and the cost | Policies on the registries, the parent-scoped tables and the identity tables. EC1a closes. The cost is measured | 5.1b | 2 |
| 5.3 | Backups and a rehearsed restore | A backup of the database, the object store and the bundles as built, each blob once. A restore rehearsed, timed and recorded | 5.2 | 2 |
| 5.4 | The edge | The real client address in every reader; limits per address and per account in the application; security headers and a CSP; the admin fenced and signed in through allauth; a TLS overlay with production cookies | 5.0 | 2.5 |
| 5.5 | Scanning and pinning in CI | Trivy on every image built, gated by the kind of run; an SBOM; actions and images pinned by digest; least-privilege workflow tokens | 5.4 | 1.5 |
| 5.6 | Nightly workflow | The committed runs repeated where CI holds the models, and the full scan gate; run by hand until the owner turns the schedule on | 5.5 | 1 |
| 5.7 | Egress in the network, and the LLM follow-ups | After a spike: internal networks and one forward proxy. The request cap held per call. Researchers register an LLM scorer from the web | 5.1b, 5.4 | 2.5 |
| 5.8a | Webhook endpoints and signed delivery | Endpoints, sealed secrets under their own keys, signing, a delivery worker with retries; proven with a test event | 5.1b, 5.7 | 2 |
| 5.8b | The decision hook | A changed outcome becomes one event, in the writer's transaction, in a savepoint; a failing hook never touches a decision | 5.8a | 1.5 |
| 5.9 | OIDC single sign-on | Sign-in through an OpenID Connect provider for invited people; an organization may require it; a stub provider for tests | 5.4, 5.7 | 2.5 |
| 5.10 | Drift monitoring and alerts | A stored daily check per campaign and model; alerts in the product, by email and in Grafana | 5.1b, 5.8a | 2.5 |
| 5.11 | Erasure | One customer on request; an organization at offboarding: text, master data, models, credentials, consents | 5.2, 5.3, 5.8b | 2.5 |
| 5.12 | Standing opt-out | Only if question 1 is answered yes: an opt-out that holds for the pair until a person lifts it | 5.8b | 2.5 |
| 5.13a | The Python SDK | A client generated from the operations an API key may call; it installs from a wheel and runs its quickstart | 5.8a | 1.5 |
| 5.13b | Releases, the installation guide and the runbooks | A version every part reports, a release made from a tag, the guide and the missing runbooks | 5.5, 5.13a | 1.5 |
| 5.14 | Close, and the local half of H4 | The traceability table checked, the harness run again on the final configuration, the auth review packet, the on-call notes, what is ready for the cloud | 5.0-5.13b | 1 |
| | Total | | | 32.5, or 35 with 5.12 |

Why this order:
- 5.0 to 5.2 come first. They change how every query reaches the database, so
  they carry the most risk, and every later slice adds tenant tables that
  should be born with a policy.
- 5.1 is two slices. 5.1a builds the scope and proves it on one table that
  every request, job and periodic task touches, so a missing scope shows at
  once. 5.1b then adds the other policies, which is mechanical.
- 5.3 follows because a dump behaves differently once policies are forced,
  and because 5.11 destroys data: a rehearsed restore must exist first.
- 5.4 to 5.6 need nothing from the row-security chain. They follow 5.0 only
  because it changes the Compose files and the CI jobs they edit. A second
  engineer can take them in parallel, as 05 foresaw for this phase.
- 5.7 comes before 5.8a and 5.9 because both add outbound calls, which should
  be born behind the proxy.
- 5.8 is two slices. 5.8a builds everything that sends, and proves it with a
  test event. 5.8b then touches the scoring transaction, alone.
- 5.10 follows 5.8a so an alert can also be a webhook event. 5.11 follows
  5.8b because an erasure deletes what the hook keeps about a pair.
- 5.12 touches what decides. It waits for an answer and is dropped on a no.
- 5.13a is late because the SDK should be generated once the API has its
  Phase 5 endpoints. 5.13b releases what 5.13a built.

## Rules for every slice

Every rule in 09's, 10's and 11's "Rules for every slice" still holds:
tenancy, writes, audit, endpoints, permissions, privacy, property tests, jobs,
research hygiene and the web rules. Phase 5 adds these:

- **No cloud, no money.** A slice that would need a cloud account, a paid
  call, a licence check or `terraform init` stops and moves that part to
  group (b). LocalStack is never required. No workflow gains a schedule, and
  CI gains no download source but Trivy's database, without the owner's
  answer to question 8.
- **Layers after Phase 5.** Three apps join above the slices they read:

  `cli > api | worker > monitoring | erasure > exports | reviews | experiments | webhooks > dashboard > decisions | datasets > communications | contacts > customers | catalog > modelregistry > orgs > accounts > audit > core > scoring > domain`

  `webhooks` arrives in 5.8a, `monitoring` in 5.10, `erasure` in 5.11. Both
  import-linter contracts and the layers line in CLAUDE.md change in those
  slices. `core/tenancy.py` is in `core`; `domain` gains `drift.py` and
  `webhooks.py`, both pure.
- **Tenancy from 5.1a on.**
  - The default scope is none in every process. No setting and no environment
    variable changes it.
  - A task carries the scope decorator. A management command that needs every
    row says so in a class attribute. Both lists are held by tests.
  - A periodic task uses system scope only to select its work. Each unit of
    work runs in its organization's scope.
  - The admin's system scope needs the path `/internal/admin/` and a staff
    user, never the user alone.
  - A new tenant table ships its policy, with `FORCE`, in the migration that
    creates it. `tests/integration/test_rls_catalog.py` fails for a table
    with an `org` column and no policy.
  - A selector still starts with `.for_org(org)` or `.visible_to(org)`.
  - A view is created `WITH (security_invoker = true)`.
- **Roles from 5.0 on.** No migration names a role: grants come from default
  privileges set by the role script. No code path needs a superuser. A test
  connects as the runtime role.
- **Outbound calls.** A new outbound call (a webhook, an identity provider)
  goes through an explicit client with `trust_env=False`, no redirects, a
  capped body and a deadline; through the proxy when one is configured; with
  no lock and no transaction held while it waits; and it records fixed codes,
  never the other side's words (ADR-0015, ADR-0036). Its host is on a list an
  operator keeps.
- **Secrets.** A new secret is sealed by `SecretBox` or comes from the
  environment. It is shown once, and is in no response, log, span, audit
  payload or URL. It reaches only the services that use it, and the `docker`
  job asserts that on the rendered Compose files.
- **Jobs.** The rules of 10 and 11 hold and the priorities do not change.
  Webhook deliveries run on a new queue, `webhooks`, in a worker of their
  own. A periodic task holds a lock and a queueing lock and takes `now` as a
  parameter.
- **Metrics.** Attributes stay task, queue, status and outcome. Never an
  organization, an endpoint, a host or a customer.
- **Disk.** `df -h /` before an image pull or build, and stop below 5 GiB.
  Every slice rebuilds the images for its journeys, which replaces about
  1.7 GB of layers: prune the build cache first (2 to 3.4 GB were reclaimable
  on 2026-11-24). What a slice adds beyond that:

  | Slice | Free before it starts | Why |
  |---|---|---|
  | 5.3 | 6.3 GiB on the backup's disk, or another disk | Two sets are about 1.3 GB here; the command refuses a destination it would leave under 5 GiB |
  | 5.7 | 5.3 GiB | Squid, about 0.25 GiB |
  | 5.10 | 7.5 GiB | `grafana/otel-lgtm`, 2.5 GB, pulled last and removed after. Without the room, the live check is reported as not run |
  | 5.13a | 5.2 GiB | Throwaway environments |
  | every other slice | 5 GiB | Nothing new on disk |

- **CI minutes.** The repository is private and its minutes are metered; the
  plan assumes nothing about what is left of the allowance. A slice that adds
  a job or a step says how many minutes, and SBOM artifacts are kept 7 days.
- **Current documentation.** A slice that depends on a fact of Postgres,
  Django, allauth, psycopg, Caddy or Docker reads the current page at its
  pre-flight and notes any difference from this plan in the slice memory.
- **API.** `/api/v1` still only grows additively.
- **Review.** Every slice gets a review subagent before its commit. 5.1a,
  5.1b, 5.2, 5.7, 5.8a, 5.8b, 5.9, 5.11 and 5.12 also get a security review.
  5.0 to 5.2 also get a database review.

## 5.0 Database roles

**Goal.** Nothing that runs day to day connects as a superuser. A schema owner
runs migrations. The API and the workers connect as a role that can read and
write rows and nothing else: it cannot alter a table, disable a trigger, set
`session_replication_role` or truncate. A runtime process refuses to start as
a role that bypasses row security. ADR-0014's two ways past append-only close
for the runtime, and row security has a role it can bind.

**Exit criteria.** The ground for EC1a. No criterion closes here.

**Before the slice.** The six bundles in `var/artifacts/` are copied, with
their checksums, to a place outside the working tree (question 2). The local
database is dumped with the `db` container's `pg_dump`. Both take minutes and
neither is undone by anything the slice does.

**Roles.**

| Role | Attributes | Used by | Owns |
|---|---|---|---|
| `intentguard` | The bootstrap superuser, as today | The operator only: the role script, `pg_dump`, a restore | Nothing in `public` after the slice |
| `intentguard_owner` | `LOGIN`, not a superuser, no `BYPASSRLS`, no `CREATEROLE`; `CREATEDB` where tests run | `migrate`, the test suite | Every table, view, sequence, function and type in `public` |
| `intentguard_app` | `LOGIN`, not a superuser, no `BYPASSRLS`, no `CREATEDB`, no `CREATEROLE` | The api, the three workers, the dev loop, commands run in the stack | Nothing. `SELECT`, `INSERT`, `UPDATE`, `DELETE` on tables, `USAGE` on sequences, `EXECUTE` on functions; no `TRUNCATE`, no `REFERENCES`, no `TRIGGER`, no `CREATE` on the schema |

**How they are made** (`infra/postgres/roles.sql`, run by the superuser,
idempotent).
- It creates the two roles if they are missing. Passwords are read from the
  environment with psql's `\getenv`, so none is in the file or on a command
  line.
- In a database made before the slice it gives each table, view, sequence,
  function and type of `public` to the owner role with its own `ALTER ...
  OWNER TO`. `REASSIGN OWNED` cannot do it: today's owner is the bootstrap
  superuser, which also owns the system's objects.
- `public` belongs to `pg_database_owner` and gives nobody `CREATE`. The
  script grants the owner role `CREATE` and `USAGE` on it, and the runtime
  role `USAGE` only.
- It grants the runtime role its privileges on what exists, and sets default
  privileges for what the owner creates later. A later migration therefore
  needs no grant, and no migration ever names a role: a database without the
  roles still migrates. Grants and default privileges are per database, so
  the script runs in each database that holds the schema.
- A new volume runs it from `/docker-entrypoint-initdb.d/`. An existing one
  runs it with `just db-roles`. CI runs it in the Postgres service container
  before the tests.
- **The test database.** pytest creates it as the owner role, which then owns
  it and may create in `public`. The runtime role's grants there are made by
  a session fixture that runs the script's grants as the owner, for the tests
  that connect as the runtime role.
- A test database that `--reuse-db` kept from before the slice belongs to the
  superuser. The first run after the slice passes `--create-db`; the suite's
  refusal message says so.

**Who connects as what.**

| Process | Role | Setting |
|---|---|---|
| The Compose `migrate` service, `just migrate` | owner | `OWNER_DATABASE_URL` |
| api, worker, shadow-worker, llm-worker, `just dev-*`, commands run through `compose exec api` | runtime | `DATABASE_URL` |
| The test suite and its worker subprocess | owner | `OWNER_DATABASE_URL` |
| The role script, a dump, a restore | superuser | By hand, inside the `db` container |

- `config/env.py` gains `owner_database_url`, and `settings/test.py` reads it.
- **The host's `.env` changes by two lines.** `DATABASE_URL` names
  `intentguard_app`, and a new `OWNER_DATABASE_URL` names `intentguard_owner`.
  `.env.example` shows both, and `just db-roles` prints them.
- The suite is the owner because it creates its database and runs the
  migrations, two migration tests disable a table's own triggers, and four
  places truncate. From 5.1a on the policies are forced, so the owner is
  bound by them like anyone.
- The suite's worker subprocess connects as the same role, so
  `test_connection_loss.py` may still end its sessions.

**A runtime process refuses a role that bypasses.**
- `manage.py check_database_role` exits non-zero when `current_user` is a
  superuser or holds `BYPASSRLS`. Each runtime service runs it before it
  serves: the API's start command, `scoring_worker` itself, and the `dev-*`
  recipes.
- `/ready` gains a `role` check with the same rule, so a process that slipped
  past is never ready.
- The check reads those two attributes only. It does not refuse the owner
  role, which the suite and `migrate` use and which forced policies bind.
  `migrate` does not run it, so a restore can migrate as the superuser.
- With an old `.env` the dev loop stops at start, with a message that names
  the two lines to change.

**Tests.**
- `tests/conftest.py`: a session check that the suite's role is neither a
  superuser nor `BYPASSRLS`. It fails with one clear line, so a run as
  `intentguard` can never pass for a run that tested row security.
- `tests/integration/test_database_roles.py`, on a second connection as
  `intentguard_app`: `CREATE TABLE`, `ALTER TABLE`, `DROP`, `TRUNCATE`,
  `ALTER TABLE ... DISABLE TRIGGER` and `SET session_replication_role` are
  each refused; an append-only table still refuses `UPDATE` and `DELETE`;
  reads and writes on an ordinary table work.
- `tests/integration/test_role_check.py`: the command and `/ready` accept the
  owner and the runtime role, and refuse a role reported as a superuser or as
  `BYPASSRLS`.
- CI's "migrations apply and roll back on an empty database" step runs as the
  owner role: no migration, Procrastinate's included, needs a superuser.
- The `docker` job asserts on the rendered Compose files that `migrate` names
  the owner, every other service the runtime role, and none the superuser. It
  also starts the api's check with the superuser's URL and expects it to
  fail.
- The `e2e` job runs the stack as the runtime role: every journey passing is
  the proof that the product needs data privileges only.
- `test_append_only.py`, `test_connection_loss.py` and `test_worker_kill.py`
  pass without edits.

**Disk.** None: no image, no model. **CI.** About one minute.

**ADR-0038** "Database roles": three roles, grants outside migrations, the
suite as the owner, the start-up check. Runbook
`docs/runbooks/database-roles.md`: the script, moving an existing database,
rotating a password, what each role may do. `.env.example`, the README's
setup, the commands block in CLAUDE.md and 06's lines on the CI database
change with it.

**Open questions.** 2.

**As built** (2026-11-24; ADR-0038 and `docs/runbooks/database-roles.md` have the detail).
What differs from the text above, and why:
- **The first run needs a one-time drop, not `--create-db`.** The suite's database made before the
  slice belongs to the superuser, and the owner role can neither use it nor drop it ("must be owner
  of database"), so `--create-db` cannot recreate it. The gate's refusal names the command
  (`just drop-test-db`).
- **`grants.sql` is a second file**, plain SQL that `roles.sql` includes inside a transaction: the
  suite's fixture runs it through the driver as the owner, which psql commands cannot do.
- **The new-volume hook is `infra/postgres/initdb.sql`**, not a shell script (a mounted `.sh` failed
  with "bad interpreter: Permission denied" on Docker Desktop). Compose mounts `infra/postgres` at
  `/etc/intentguard/postgres` and the hook into `/docker-entrypoint-initdb.d/`.
- **`DATABASE_ROLE=owner`** (default `runtime`) is how `just migrate`, Compose's `migrate` and CI's
  migration step use `OWNER_DATABASE_URL`; the `migrate` service holds no `DATABASE_URL`.
- **The conftest gate** is a non-autouse session fixture that an overridden `django_db_setup` depends
  on, so every route to the database passes through it. It reads the cluster through a connection of
  its own before anything is created, and also refuses a test database made by another role and a role
  that cannot create it. The runtime connection of the role tests always logs in as `intentguard_app`
  (only the password comes from `DATABASE_URL`) and is checked before a test sees it.
- **`tests/support/subprocess_worker.py` sets `OWNER_DATABASE_URL`** to the test database for the
  worker subprocess (the test settings read that variable); `IG_TEST_DB=container` makes the two roles
  in its container.
- **The script asserts more than the plan listed:** `MAINTAIN` (PostgreSQL 17+) is revoked from the
  runtime role; PUBLIC loses its privileges on tables, sequences, routines (and the default of
  executing a new function) and `TEMPORARY` on the database; views are `SELECT` only; stored role
  settings and memberships are reset; the grants run in one transaction. Passwords must be URL-safe
  (Compose builds URLs from them as written), and `-v set_passwords=off` and `-v owner_createdb=off`
  (case-insensitive) serve a deployment.
- **Left for 5.1a** (ADR-0038): five trigger functions that read a table unqualified get a fixed
  `search_path`; `check_database_role` also requires `row_security = on`; the `tenancy_refused`
  handler matches the policy message, not every 42501. The runtime check still accepts the owner
  role, on purpose: the suite's worker subprocess runs as it.
- **Added to CI:** the upgrade path (a database migrated as the superuser, the script run twice,
  owners and ACLs equal, nothing left to the superuser, `bootstrap` as the runtime role) and the
  runtime role's `bootstrap` on the migrated database. Postgres is published on the loopback only
  and the `db` healthcheck uses TCP.

## 5.1a Tenancy scope, with one pilot table

**Goal.** Every process knows whose work it does, or knows that it does
nobody's. A request, a job and a command each declare their scope; the session
carries it; the pool never hands it on. One table is put under a forced
policy to prove it: `communications_communication`, which every ingest,
scoring, list and maintenance path touches.

**Exit criteria.** The ground for EC1a. No criterion closes here.

**What it protects, and what it does not.** It catches a query without its
filter, a join that crosses organizations, a raw statement that forgot the
organization, and a write to another organization's id. It does not stop
someone who can run arbitrary SQL as the runtime role: that role sets its own
scope. A role per tenant would, and is not planned.

**The scope** (`core/tenancy.py`).
- A thread works in one scope at a time, held in a context variable:

  | Scope | Sees | Writes |
  |---|---|---|
  | none (the default, in every process) | No tenant row | Nothing |
  | `org`, with an id | That organization's rows, and the project's rows of the registries (5.2) | That organization's rows |
  | `auth` | The identity tables only (5.2), for the lookups that find the organization | Nothing |
  | `system`, with a reason | Every row | Every row, the project's included |

- The session carries it as two settings, `app.org_id` and `app.scope`, set
  with one statement: `SELECT set_config('app.org_id', %s, false),
  set_config('app.scope', %s, false)`.
- **Why a session setting.** `SET LOCAL` lasts one transaction, and Django
  runs each query outside `atomic()` in a transaction of its own. A request
  cannot be wrapped in one: three views are async, and Django refuses
  `ATOMIC_REQUESTS` with async views. So the setting is per session, and the
  pool must never hand a session on with it.
- **Four layers keep the session and the thread in step.**
  1. Every checkout applies the scope the thread is in, none included. Django
     sends `connection_created` on every `connect()`, and with a pool that is
     a checkout. A connection handed back mid-request (a stream's read, an
     LLM call's wait) comes back with the right scope, and one that carried
     someone else's starts clean. In the worker the same holds per job:
     Procrastinate's Django app calls `close_old_connections()` before and
     after every task, in the task's thread, so with `CONN_MAX_AGE = 0` a job
     hands its connection back and its first query is a checkout.
  2. Entering a scope applies it at once; leaving restores the one before.
  3. The pool's `reset` callback clears both settings when a connection
     returns, and discards a connection it cannot clear.
  4. Before every statement, an `execute_wrapper` compares the scope last
     applied to the connection with the thread's, and applies it again when
     they differ. The comparison is in Python and costs no round trip. In the
     suite a difference fails the test instead.
- **A `SET` that a rollback undid.** Postgres undoes a `SET` made in a
  transaction or savepoint that rolls back, and Python's record of what was
  applied does not know. So a scope applied inside a transaction is recorded
  with that transaction's depth, and once the transaction or savepoint has
  ended the wrapper treats the record as unknown and applies the scope again.

**Where a scope is entered.** This is the whole list. `test_scope_reach.py`
holds the `auth` and `system` rows to it.

| Where | Scope |
|---|---|
| `OrgContextMiddleware`: the request, once the membership is found; left in `finally` | `org` |
| `orgs.selectors.memberships_for_user` and `membership_for`, themselves. The middleware's lookup, `me_get`, `me_set_active_org` and the tail of `orgs_create` all read memberships of organizations other than the request's | `auth` |
| `ApiKeyAuth`: the key lookup, then the request, the `last_used_at` update included | `auth`, then `org` |
| A stream's reads and its access re-check (`core/sse.py`): they run after the middleware has returned | `org`, per read |
| Invitation lookups by token (`invitations_lookup`, `invitations_accept`) and `AccountAdapter` | `auth`, then `org` for the accept |
| Creating an organization: none exists yet | `system` |
| The admin: a request whose path starts with `/internal/admin/`, from a signed-in staff user. Never the user alone: a staff user's `/api/v1/*` request runs in its organization's scope like anyone's | `system` |
| A job for one entity: one read of the entity's `org_id` in system scope, then the body in that organization's scope | `system` for one read, then `org` |
| A periodic task: system scope for the query that selects its work, and each unit of work in its organization's scope | `system` to select, `org` to work |
| A task that touches no tenant table (`remove_old_jobs`, `core.ping`) | none |
| A management command whose class says `tenancy_scope = "system"`: `migrate` (a subclass of Django's, since data migrations read tenant rows), `bootstrap`, `seed_demo`, `purge_expired`, the research and registry commands. `test_scope_reach.py` lists them | `system` |
| `scoring_worker`, `llm_stub` and every later long-running command; `shell`; a command that says nothing | none |
| A test's body: an autouse fixture enters `system` for it. The test settings set nothing | `system`, for the body only |

- **Why a command starts with none.** `scoring_worker` is a management command
  that runs the worker in its own process, and Procrastinate copies the
  caller's context into each job's thread. A scope the command entered would
  be every job's scope, and a job that forgot its own would read every
  tenant.
- **Why the test settings set nothing.** The failure-injection tests start a
  real worker with those settings. With a default there, that worker would
  hide exactly the job that forgot its scope. `Race.run` copies the calling
  context into its threads, so racing calls keep the scope of the test that
  made them.

**The job decorator.** One decorator on every task declares its scope:
`per_entity(model, argument)`, `per_org(argument)`, `selects_work(reason)` or
`no_tenant_data()`. `tests/unit/test_task_scopes.py` parses the source and
fails for an `@app.task` without it.

**Periodic tasks select in system scope and work per organization.**

| Task | Selects, in system scope | Works, in the organization's scope |
|---|---|---|
| `sweep_batches` | The batches to complete or expire | One batch |
| `close_windows` | The due windows, and the communications its guard pass retries | One window, one communication |
| `purge_expired_text` | The organizations with something past its window | One organization's batch of 500 |
| `discover_inbox` | The organizations whose inbox is on | Nothing: it queues one `discover_inbox_org` job each |
| `poll_provider_batches` | The backfills with a batch at a provider | One backfill |
| `retry_stalled_jobs` | Nothing of a tenant: Procrastinate's tables | Settling one abandoned job's record or communication |
| `remove_old_jobs` | Nothing of a tenant | Nothing |

A statement that touched several organizations at once becomes one per
organization. 5.2 measures what that costs.

**Migrations.**
- `core/0001_tenancy`, the app's first, holds two functions, so the rule is
  written once:

  ```sql
  CREATE FUNCTION intentguard_org() RETURNS uuid LANGUAGE sql STABLE AS
  $$ SELECT NULLIF(current_setting('app.org_id', true), '')::uuid $$;
  CREATE FUNCTION intentguard_scope() RETURNS text LANGUAGE sql STABLE AS
  $$ SELECT COALESCE(current_setting('app.scope', true), '') $$;
  ```

- `communications/0018_rls_pilot`, with a reverse:

  ```sql
  ALTER TABLE communications_communication ENABLE ROW LEVEL SECURITY;
  ALTER TABLE communications_communication FORCE ROW LEVEL SECURITY;
  CREATE POLICY tenant ON communications_communication
      USING (org_id = (SELECT intentguard_org())
             OR (SELECT intentguard_scope()) = 'system')
      WITH CHECK (org_id = (SELECT intentguard_org())
                  OR (SELECT intentguard_scope()) = 'system');
  ```

  The scalar subqueries make each function run once per statement, not once
  per row. `FORCE` binds the owner too, so the suite, which is the owner,
  meets the policy. No policy names a role.

  These two blocks are what `core/0001` and `communications/0018` hold. The
  review round changed both in migrations of their own (`core/0002`,
  `communications/0019`; "As built", below), and the policy 5.1b copies is
  the later text, given in 5.1b.
- A write a policy refuses is SQLSTATE 42501. It can only be a bug. It
  answers 500 and is logged as `tenancy_refused` with the table's name, which
  is all Postgres's message holds.

**What does not change.** Foreign-key and unique checks bypass row security,
so constraints behave as before. Row locks, advisory locks and `SKIP LOCKED`
are unaffected. The trigger functions run as their caller, in the session's
scope. `core/queue.py` and Procrastinate's pool touch `procrastinate_*` only,
which has no policy.

**First, a spike.** Six things are proven before the rest is written, each
kept as a test:
1. a deferred constraint trigger at commit reads under a scope entered
   inside that transaction;
2. the scope survives `sync_to_async` in the three async views and a stream
   read after the middleware returned, and a job's thread starts with a copy
   of the worker's context;
3. `reset` in `OPTIONS["pool"]`, the checkout signal and Procrastinate's
   cleanup behave as read in the source;
4. a `SET` made inside a transaction or a savepoint that then rolls back,
   while the scope is still entered: the next statement runs in the right
   scope;
5. the `execute_wrapper` check: what it costs per statement, and whether it
   repairs in production or only fails in the suite;
6. the suite's run time with the extra statements, against today's.

**Tests.**
- `tests/integration/test_tenancy_scope.py`: with hypothesis, random programs
  of entering and leaving scopes, transactions, savepoints, rollbacks and
  releases. After each step the session's two settings equal the thread's
  scope. The case of item 4 is a named example, not left to chance.
- `tests/integration/test_tenancy_pool.py`: a connection returned in one
  scope is checked out with none; two threads in two scopes on a pool of one
  never read each other's rows (the `race` fixture); a connection whose
  `reset` fails is discarded.
- `tests/api/test_scope_across_release.py`: `wait` on a create, a batch's
  event stream and a credential's test each keep their scope across a
  released connection.
- `tests/api/test_staff_scope.py`: a staff superuser's `/api/v1/*` request,
  with the pilot's filter switched off, sees its own organization only. The
  same user under `/internal/admin/` sees every organization. A user who is
  not staff gets no scope from that path.
- `tests/integration/test_rls_pilot.py`: through an unfiltered manager,
  organization A's scope counts A's communications, B's scope and no scope
  count none, and inserting a row that names B's id under A's scope is
  refused.
- `tests/integration/test_rls_worker.py`: the subprocess worker, which starts
  with no scope, runs two organizations' jobs side by side (scoring, a batch
  record, the periodic tasks, an inbox scan), and each lands in its own. A
  variant whose job is stripped of its decorator sees no communication at
  all. It is not one job of every task type with work to do: what it leaves
  out is `test_periodic_scopes.py`'s (the review round, below).
- `tests/unit/test_task_scopes.py`: every `@app.task` carries the decorator.
- `tests/integration/test_command_scopes.py`: a command that declares nothing
  reads no communication; `scoring_worker` and `llm_stub` declare nothing.
- `tests/integration/test_scope_reach.py`: a scan of live code for
  `system_scope` and `auth_scope` and for commands that opt in, held to a
  list with reasons, as `test_guard_reach.py` holds the guards.
- `tests/conftest.py`: the autouse fixture, `Race.run`'s context copy, and a
  check that the test settings define no scope.
- The whole suite and every journey, green without edits to their cases. The
  journeys' owner is a staff superuser, so from this slice on they run in
  their organization's scope.

**Disk.** None. **CI.** The suite grows by the tests above, about two minutes.

**ADR-0039** "Row Level Security", begun: what it covers and what it does
not; a session setting rather than `SET LOCAL`; the four layers; the scopes
and their call sites; no default scope in any process. It says a
transaction-mode pooler is incompatible with the design: PgBouncer in that
mode, or RDS Proxy without pinning, hands one client's session settings to
the next. Django's own pool, inside the process, is the only pooler.

**Open questions.** None.

**As built** (2026-11-24; ADR-0039 has the detail). What differs from the text above, and why:
- **The record of an applied scope holds a witness, not a depth.** A depth cannot tell a
  transaction from the next one entered at the same depth. A scope applied inside a transaction
  registers a commit hook that does nothing; Django drops a transaction's hooks when it ends and
  a savepoint's when it rolls back, so a record whose hook is gone is unknown and the scope is
  applied again. A rollback Django's API did not make is seen as the statement that makes it
  (the review round, below), and under manual transaction management no record is trusted.
- **The scope statements go through the driver's cursor**, so a query count in a test sees only
  the code's own queries, and no existing count changed.
- **One setting, and it names no scope:** `TENANCY_FAIL_OUT_OF_STEP` (false; true in the test
  settings) says whether layer 4 repairs a known difference or fails the statement.
- **The trigger functions are three migrations**, one per app that owns them (`reviews/0004`,
  `catalog/0015`, `modelregistry/0010`), not one: a migration that named three apps' migrations
  as dependencies left the migration tests, which walk one app back with every other at its
  head, with no plan to run. 5.1b's and 5.2's migrations take the next numbers (corrected
  below).
- **`intentguard_org()` and `intentguard_scope()` have SQL-standard bodies and are `PARALLEL
  SAFE`.** The bodies are bound when the functions are created, so no `search_path` changes
  what they mean; a function is parallel-unsafe by default, which would have denied a parallel
  plan to every statement on a table under a policy.
- **`per_entity` takes the owning slice's selector, not a model** (`per_entity(selector,
  argument)`): the one read stays in the slice that owns the table, and `core` touches no
  model.
- **An async task only declares.** Its body runs on the event loop, which holds no connection,
  so a scope entered there would reach the thread that runs its queries only as a context copy.
  `retry_stalled_jobs` settles each abandoned job in its entity's organization's scope, inside
  the sync part (`entity_scope`).
- **`ApiKeyAuth` enters the request's scope through a boundary the middleware opens**
  (`request_boundary`, `enter_request_org`): an auth class is not a block around the view.
  Outside a boundary nothing is entered. A request with no organization runs in no scope,
  entered explicitly, whatever its thread held.
- **`AccountAdapter` enters no scope:** it reads no tenant table. Accepting an invitation looks
  the token up in `auth` scope without a lock and reads it again, locked, in the invitation's
  organization's scope: a row lock is a write as far as row security goes.
- **More commands opt into system scope than the list names:** `discover_inbox`,
  `retry_failed_scoring` and `rotate_credentials` read across organizations too (the first two
  then work per organization). `test_scope_reach.py` holds all nineteen, and the four that
  declare nothing.
- **A thread a test starts keeps its starter's scope.** Thirty tests start plain threads, which
  begin with an empty context; with only `Race.run` changed they would have run with no scope
  and seen no row. `tests/conftest.py` gives such a thread a context that holds the scope and
  nothing else (a test holds a thread to the default LLM permit), and `Race.run` does the same
  explicitly. No test case was edited.
- **The test's scope fixture is set up first** (`pytest_collection_modifyitems`), so the other
  fixtures and pytest-django's `check_constraints` at teardown run in it: the deferred triggers
  read under the scope held then.
- **`tenancy_refused` is logged twice for a request:** where the statement failed (the table
  and the scope's kind, in every process) and by the API's handler (the table and the path).
- **`test_rls_worker.py` runs in the subprocess** the tasks that need neither a provider nor a
  bundle (scoring, a batch record, the three sweeps, the purge, discovery, the two
  no-tenant tasks, and two probes, one stripped of its declaration); the backfill tasks run as
  the worker calls them from a thread with no scope, on the fake batch client. A shadow job in
  a subprocess needs the bundle store shared with it, which the suite's worker does not have.

**The review round** (2026-11-24). Three reviews (security, code, database) read the slice
and found no cross-tenant read or write in live code. They found one high (the planner's
estimate under the policy), three mediums and a list of lows; all are fixed here except three
left for 5.1b (the stack-log step's wider list of events, the H4 harness's set-up scope, a
read-only kind for selecting). What changed; each change to the code has a test that was
shown to fail without it:
- **The policy compares inside its subquery** (`communications/0019`, an `ALTER POLICY`).
  `(SELECT intentguard_scope()) = 'system'` made the planner take every scan of the table for
  about fifty times too few rows, which had already tipped an organization's list to a plan
  that reads all its rows; `(SELECT intentguard_scope() = 'system')` is true for the same
  rows and is estimated at about half. `test_rls_estimate.py` holds the estimate within five
  times the count and fails on `0018`'s form. **This is the text 5.1b copies**, so 5.1b's
  `communications` migration is `0020`.
- **`intentguard_org()` is NULL unless the scope's kind is `org`** (`core/0002`, `CREATE OR
  REPLACE`): an id left beside `auth`, no kind or an unknown one opens nothing. The
  application could not produce that state; the database no longer relies on it.
- **Work that crosses organizations starts with no scope, whatever its caller held**
  (`tenancy.starts_unscoped` on `sweep_batches`, `close_windows` and its two other passes,
  `purge_expired`, the provider-batch `poll`, `queue_discovery`, `retry_failed_scoring` and
  `settle_abandoned`). A test's own scope is system, which sees every row, so a unit that
  forgot its organization's scope passed every in-process test. `test_periodic_scopes.py`
  calls each from no scope: an abandoned scoring job, a due window, the adopt pass, the guard
  pass, the batch sweep, the purge and the operator's retry, and each fails when its unit's
  scope is taken away.
- **A unit widened to system scope is seen.** It would change no outcome, so a spy records
  the scope each unit ran in and the scope of every write to a tenant table: its
  organization's, never system (`test_periodic_scopes.py`, and the provider-batch poll in
  `test_rls_worker.py`).
- **One organization's failure no longer stops the purge or the batch sweep.** Each unit is
  tried, a failure is logged by id and type, and the run fails with the first once the rest
  are done. Organizations come in the same order every night, so the first to fail used to
  keep every later one's text past its window.
- **Layer 4 reads a statement for a rollback it was not told of**: the record is forgotten
  after any statement whose text names `ROLLBACK` or `ABORT` anywhere, and after one that is
  not plain text (under a microsecond for a query, 0.1 ms for a 180 kB insert). What it
  cannot see (the driver's own connection, a procedure) live code does not have:
  `tests/unit/test_transaction_control_reach.py` fails for transaction control below
  `atomic()` anywhere under `src/`. ADR-0039 states the limit.
- **A command that declares nothing runs in no scope however it is called**: `call_command`
  from code that holds a scope gives it none.
- **`retry_failed_scoring` selects in system scope itself**, and is on the reach list.
- **The reach scan reads references, not calls**: an alias, an attribute, the name as a
  string, a call at import time, and the parts a scope is made from (`Scope`, `_entered`,
  the variable), which no module but `core/tenancy.py` may name.
- **Threads in live code are a list** (`tests/unit/test_thread_reach.py`: the worker's
  warm-up and the provider exchange's loop). The suite gives every thread its starter's
  scope, so it could not see live code read tenant rows on a thread of its own.
- **Deleted:** `authenticate_api_key` and `organization_of_batch`, which nothing called.
- **Tests for branches that had none:** a scope statement that fails on entering (raised,
  not entered) and on leaving (logged, applied before the next statement); a request's
  scope outside a boundary; a key outside a boundary.
- **What the documents claimed and no test showed** is corrected above and in ADR-0039: the
  subprocess worker does not run "one job of every task type" with work to do.
- **For 5.2:** the per-command recipe for the registries lets an organization adopt a
  project row wherever `org_id` can change, so 5.2 pins `datasets_dataset.org_id` by a
  trigger (5.2, "Policies"). ADR-0039 also says what the policies do not hide: foreign-key
  and unique checks bypass them, so their outcome tells whether an id exists; composite
  `(org_id, id)` foreign keys are the option 5.1b or 5.2 weighs.
- **The numbers after the round:** 5,774 API tests (89 more than before it), coverage 95%.
  The suite took 799 s and, on the final tree, 867 s, on the shared laptop while it was
  swapping; the four new test files take 9 s on their own. 2,181 web tests. The journeys ran
  three times against the rebuilt stack as the runtime role. The first passed with one
  retry: the campaign page's lists were answered 429 by the per-actor rate limit, and the
  journey passed on its first retry. The second was abandoned: other work had the laptop at
  a load of 40, and the database restarted in crash recovery in the middle of it. The third,
  on a quiet machine, passed 24 of 24 with no retry, and the logs of the API and the three
  workers held no `tenancy_refused`, `tenancy_scope_repaired`, `tenancy_scope_out_of_step`,
  `tenancy_scope_not_restored`, `tenancy_request_boundary_missing` and no failed pool reset.
  The database's restart showed the two fail-safe paths at work: the API logged
  `tenancy_scope_not_restored` once and the worker's pool one failed reset, each for a
  connection the restart had cut, and the workers restarted as ADR-0026 says. So a step
  that fails on those two lines (5.1b) will also fail when the database goes away.

The spike, each item kept as a test (`tests/integration/test_tenancy_spike.py`):
1. A deferred constraint trigger reads under the scope the session holds at commit, and a scope
   entered inside the transaction is that scope. Left before the commit, the trigger sees no
   row and refuses it: a scope is left after the transaction it wrote in.
2. The scope survives `sync_to_async` in both async create views; a stream's reads run in the
   context of whoever consumes the stream, so each read enters its organization's scope; a
   job's thread starts with a copy of the worker's context, and nothing it changes comes back.
3. `reset` reaches psycopg's pool through `OPTIONS["pool"]` and runs in a pool worker before
   the connection can be taken again; every checkout sends `connection_created`; Procrastinate
   closes the connection before and after each task.
4. Postgres undoes a `SET` in a transaction or savepoint that rolls back, and keeps it across a
   release and a commit; the next statement runs in the thread's scope.
5. The wrapper's check costs about 1.5 µs a statement against 165 µs for the statement itself
   on the laptop (entering and leaving a scope 0.35 ms, a checkout with its statement 0.23 ms).
   It repairs where the settings say so and fails in the suite.
6. The suite took 684.9 s for 5,610 tests before. With the scope in place and no new test it
   took 708.9 s (3.5% more); with the 75 tests this slice adds, 5,685 in all, four runs took
   719 to 760 s on the shared laptop.

For 5.1b and 5.2 (ADR-0039, "Left for 5.1b and 5.2"): a single `FOR ALL` policy does not fit
the registries or the identity tables (the `FOR SHARE` every decision takes on its model
version's row needs the `UPDATE` policy's `USING`, and a delete is checked by `USING` alone);
two of the five trigger functions fail open once the tables they read are under a policy; and
the policy's `OR` may skew the planner's row estimates.

## 5.1b Row security on every organization table

**Goal.** With a selector's `.for_org(org)` removed, a request still reads and
writes only its own organization's rows in all 30 `OrgScopedModel` tables and
the two views.

**Exit criteria.** EC1a for the organization-scoped tables. 5.2 completes it.

**Migrations** (one per app, `RunSQL` with literal SQL per table as the
append-only migrations have, and a reverse).
- The pilot's three statements for each of the other 29 tables: `audit/0003`,
  `catalog/0016`, `communications/0020`, `contacts/0003`, `customers/0009`,
  `datasets/0010`, `decisions/0013`, `orgs/0014` (consents and credentials)
  and `reviews/0005` (5.1a took `catalog/0015` and `reviews/0004` for the
  trigger functions' `search_path`, and its review round `communications/0019`
  for the pilot policy's expression).
- The policy is the pilot's as `communications/0019` left it, with the system
  arm's comparison **inside** its subquery:

  ```sql
  CREATE POLICY tenant ON <table>
      USING (org_id = (SELECT intentguard_org())
             OR (SELECT intentguard_scope() = 'system'))
      WITH CHECK (org_id = (SELECT intentguard_org())
                  OR (SELECT intentguard_scope() = 'system'));
  ```

  Written as `(SELECT intentguard_scope()) = 'system'` the planner takes the
  arm for 1 row in 200 and every scan of the table for about fifty times too
  few rows (ADR-0039, "The pilot policy"). `test_rls_catalog.py` holds every
  table's policy to this text, and `test_rls_estimate.py` is extended to the
  tables the lists and the status view read.
- `decisions/0014` and `dashboard/0008` set `security_invoker` on
  `decisions_current` and `customer_campaign_status`.

**The proof, and what each part proves.**
- `tests/integration/test_rls_policies.py`, on the fixture
  `test_org_isolation.py` builds: per table, through an unfiltered manager,
  organization A's scope counts its rows, B's scope and no scope count none,
  and inserting a row that names B's id under A's scope is refused. This is
  the proof for these tables: it depends on no selector.
- `tests/api/test_org_isolation_unfiltered.py`: the 31 isolation cases again,
  with `for_org` returning its queryset unchanged while a request is served.
  It shows that the request paths which rely on `for_org` hold without it. It
  says nothing about the queries that filter by `org=` directly.
- `tests/integration/test_rls_catalog.py`: every table whose model extends
  `OrgScopedModel` has row security enabled and forced and exactly the
  `tenant` policy; both views have `security_invoker`. It is driven from the
  model registry, as the data-dictionary test is.
- `tests/integration/test_rls_triggers.py`: each of the five trigger
  functions that read another table, under an organization's scope, under
  system scope, and at commit.
- `test_rls_worker.py`, again, now with every table under its policy.
- **In the stack, as the runtime role** (a step of the `e2e` job, after the
  journeys): each periodic task is deferred once and must end `succeeded`;
  `manage.py purge_expired` runs; a decision is recomputed; an export is
  downloaded; and the Compose log holds no `tenancy_refused` line.

**Disk.** None. **CI.** About two minutes in `api`, one in `e2e`.

**ADR-0039**, continued: `FORCE`, the views, what each test proves.

**Open questions.** None.

## 5.2 Row security, the rest, and the cost

**Goal.** Every table that holds a tenant's data has a policy, the registries'
project rows are written only by the command line as a fact of the database,
and the cost is measured.

**Exit criteria.** EC1a.

**Policies** (migrations `datasets/0011`, `experiments/0004`,
`modelregistry/0011`, `decisions/0015`, `customers/0010`, `orgs/0015`; 5.1a
took `modelregistry/0010`).

| Tables | Read | Write |
|---|---|---|
| `datasets_dataset`, `experiments_experimentrun`, `modelregistry_modelversion`, `modelregistry_calibration`, `modelregistry_modelpromotion` | `org_id` is null, or the scope's organization, or system scope | The scope's organization, or system scope. A project row (`org_id` null) is written in system scope only |
| `decisions_decisioninput`, `customers_identityconflict_candidate_customers` | A parent row the session can see exists (`EXISTS` on `decisions_decision`, `customers_identityconflict`) | The same |
| `datasets_datasetversion`, `datasets_datasetitem` | A dataset the session can see exists | A dataset the session may write exists: its own, or any in system scope |
| `orgs_membership`, `orgs_apikey`, `orgs_invitation` | The scope's organization, system scope, or `auth` scope | The scope's organization, or system scope |
| `orgs_organization` | The scope's own row, system scope, or `auth` scope | The scope's own row, or system scope |

- The parent-scoped tables read through their parent because three of the
  four are append-only: an `org_id` column would need a backfill, which an
  append-only table does not take.
- Writing a project row from a request stops being possible. One path did:
  `modelregistry.services.sync_registry` heals the built-in rows when they
  are missing. It becomes a named system-scope call site.
- **`datasets_dataset.org_id` is pinned by a trigger** (`datasets/0011`, with
  the policies; as `trg_modelversion_pinned` pins a model version's owner).
  The registries need a policy per command (ADR-0039, "Left for 5.1b and
  5.2"): `UPDATE` reads with the wide `USING`, so a project row is visible to
  it, and checks the new row with the strict `WITH CHECK`, which a row naming
  the caller's own organization passes. Where `org_id` can change, an
  organization could therefore adopt a project row: `UPDATE datasets_dataset
  SET org_id = <mine>`, and the dataset's versions and items follow through
  their parent. The other four registries cannot: the model version's owner
  is pinned already and the other three are append-only. `datasets_dataset`
  has no trigger today. `test_rls_registry.py` shows that update refused, in
  an organization's scope and in system scope.
- 16 tables stay without a policy, by a list the catalog test holds as the
  complement: the users and their allauth tables, sessions, the admin log,
  Django's own tables, `django_migrations` and Procrastinate's four. Job
  arguments are ids, and a session's payload names an organization id.

**The proof.**
- `tests/integration/test_rls_identity.py` is the proof for the identity
  tables, which no queryset method guards: under A's scope an unfiltered read
  of memberships, keys and invitations returns A's; `auth` scope reads all
  and writes none; no scope reads none; the user's own organizations are
  still listed after a switch.
- `tests/integration/test_rls_registry.py` and `test_rls_children.py`, the
  same way: a project row is read by both organizations and written by
  neither; a child row follows its parent.
- `test_org_isolation_unfiltered.py` also switches off `visible_to` and
  `owned_by`, for the paths that rely on them.
- `tests/integration/test_rls_app_role.py`, as `intentguard_app`: the role
  cannot disable or un-force row security, drop a policy or create one.
- The stack step of 5.1b, again, with every table under its policy.
- The runbook says how to read a table's policies and how to test a query by
  hand in a scope.

**The cost.**
- `EXPLAIN` for the three plans 2.5 recorded for the status view, the keyset
  lists of communications, decisions and customers, and a decision's inputs.
  On the dev database the comparisons of `uuid`, `timestamptz` and `int4` and
  text equality are leakproof; `numeric` comparisons and `jsonb` equality are
  not. A list that filters or orders by a score or a JSON field is the first
  to read. One that lost its index is fixed or reported.
- The 3.4 harness again (`reads`, `batch`, `dashboard`), with its files in
  `experiments/h4/local/results/` and a section in the README. 06's five
  budgets hold, or the miss is reported as a miss.

**Tests.** `tests/integration/test_rls_identity.py`, `test_rls_registry.py`,
`test_rls_children.py`, `test_rls_app_role.py`; `test_rls_catalog.py` and
`test_org_isolation_unfiltered.py`, extended;
`tests/integration/test_data_dictionary.py`, extended to fail for a policy
the dictionary does not name.

**Disk.** Nothing beyond the rebuild. **CI.** Under a minute.

**ADR-0039**, finished. 04's tenancy section, the data dictionary, the
tenancy rule in CLAUDE.md and 06 change with it: a new tenant table needs its
policy, and a selector still needs its filter.

**Open questions.** None.

## 5.3 Backups and a rehearsed restore

**Goal.** One command copies everything a restore needs. Another puts it
back. A rehearsal proves the copy, and its times are written down.

**Exit criteria.** EC2a.

**What a backup holds** (`just backup <dir>`).

```
<dir>/blobs/<sha256>            every object and every bundle, once
<dir>/sets/<UTC time>/db.dump   pg_dump, custom format
<dir>/sets/<UTC time>/manifest.json
```

1. **The database**: `pg_dump --format=custom`, run inside the `db` container
   as the superuser. The laptop's `pg_dump` is 15 and refuses an 18 server.
   With forced policies a role that cannot bypass them gets an error from
   `pg_dump`, never a partial dump.
2. **The object store**: `manage.py backup_objects` reads every object
   through `core.objects` (`iter_objects`, `read_listed`), so a folder and a
   bucket are backed up by the same code. Raw texts, inbox files and
   registered bundles are all objects.
3. **The bundles as built**: `var/artifacts/*.zip`, where the dev loop keeps
   them.
4. **Blobs are stored by their SHA-256, once.** A bundle in the object store
   and its copy in `var/artifacts/` are one blob, and a second set adds only
   what changed. On this laptop the object store is the six bundles again,
   so the blobs are about 1.1 GB, not 2.2.
5. **A manifest**: the time, the commit and version, Postgres's version, the
   migration heads, a row count per table, a fingerprint per append-only
   table, and each object's key, size and blob.

It does not hold `.env`, `DJANGO_SECRET_KEY` or the sealing keys. Sealed
secrets are useless without the keys, by design; the runbook says to keep the
keys apart. It does not hold the model cache, which is fetched again.

**How many, and how long.**
- The newest two sets are kept.
- A set older than 30 days is deleted whatever the count, except the newest
  one, which stays until a newer one exists. Erased data therefore leaves the
  backups within a known time. `just backup --status` warns when the newest
  set is older than 7 days.
- A blob no remaining set names is deleted.

**Protection.**
- Files and folders are created for their owner only.
- The destination must be an encrypted volume. The guide says so, and on
  this laptop that is FileVault; the command warns when it cannot tell.
- `--encrypt` is optional. It encrypts each file as it is written, in chunks,
  with AES-GCM from `cryptography` and a key from `BACKUP_KEY`. A file of
  several GB never goes through Fernet, which holds the whole of it in
  memory.

**Order.** The dump first, the objects after: the object copy is then a
superset of what the dump points at. A row whose object a purge removed in
between is reported and accepted when the row is past its retention window.
`--quiesce` stops the workers for an exact set.

**Restore** (`just restore <dir>`): `pg_restore` into a new database, the
role script of 5.0, the objects written back through the port, the bundles
put back. Policies and `FORCE` come back with the dump.

**The rehearsal** (`just restore-rehearsal <dir>`, `manage.py verify_restore`).
- It restores into a scratch database and checks: migrations at head; row
  counts and append-only fingerprints equal to the manifest's; every
  communication with a raw object key finds its object; every model
  version's bundle hashes to its recorded `artifact_sha256`; `dataset_verify`
  passes.
- With `--reproduce`, which the recorded local rehearsal uses, it then runs
  `manage.py reproduce` against the restored database: the thesis's numbers
  survive a restore.
- Blobs are verified by hash where they lie, with no second copy.
- It prints the time each step took and the backup's age. Those two numbers
  are the recovery time and the data loss a restore would have meant, and
  the runbook records them with the date.

**After a restore.** A backup still holds what retention purged later and
what an erasure removed later. The runbook says to run `purge_expired` after
any restore and to repeat the erasures made since the backup, from the
reports 5.11 writes to files outside the database.

**Schedule.** By hand, and before anything destructive: `just reset` asks for
one, and 5.11's offboarding refuses without a recent one. A schedule in the
cloud (snapshots, bucket versioning) waits.

**Tests.**
- `tests/unit/test_backup_manifest.py`: the manifest and its checks; a
  changed byte, a missing blob and a wrong count are each caught.
- `tests/unit/test_backup_sets.py`: two sets kept; the age bound, and the
  newest set surviving it; an unnamed blob removed, a shared one kept.
- `tests/integration/test_backup_objects.py`: the object backup and restore
  on the filesystem and on moto S3, hostile keys included (3.3's cases); a
  file encrypted in chunks restores to the same bytes; files are owner-only.
- `tests/integration/test_verify_restore.py`: a restored copy passes; one
  with a missing object, a changed bundle or a missing row fails by name.
- `tests/integration/test_dump_roles.py`: with `row_security` off, as
  `pg_dump` sets it, the owner's read of a forced table is an error, not a
  subset.
- The `e2e` job, after the journeys: a backup of the stack (the real
  `pg_dump`, as the superuser, holding two organizations' rows), a restore
  into a scratch database, the verification. It runs on every push.
- `docs/runbooks/backup-restore.md` holds the first rehearsal's record.

**Disk.** Two sets here are about 1.3 GB: 1.1 GB of blobs and two small
dumps. The command refuses a destination it would leave under 5 GiB. With 9
GiB free that fits on this disk; with 6 it does not, and the backup goes to
another disk (question 2). The rehearsal adds the scratch database only.
**CI.** About two minutes in `e2e`.

**ADR-0040** "Backups and restore".

**Open questions.** 2, 3.

## 5.4 The edge

**Goal.** A browser's request reaches the application with its own address in
every place that reads one, and is limited per address and per account.
Responses carry the security headers. The admin answers only to listed
addresses and signs in through allauth. The production cookie settings are
run.

**Exit criteria.** L1; the local part of EC1b.

**Delivered early, 2026-11-27** (ADR-0040, for the test server; the rest of this slice is
as written below and still open).
- *The client's address*, by another route than the one below. The test server has Coolify's
  Traefik in front of Caddy, and later Cloudflare's tunnel, so Caddy is not the edge. It
  trusts a forwarding header only from a peer with a private address, reads
  `X-Forwarded-For` from the right, and writes the client into `X-Real-IP`, which the API
  reads alone (`TRUSTED_CLIENT_IP_HEADER`, feeding `ALLAUTH_TRUSTED_CLIENT_IP_HEADER`). There
  is no `TRUSTED_PROXY_COUNT`: a count fits one path in, and the stack has two. `core/client.py`
  exists and asks allauth's adapter, and the request log's `ip` comes from it.
  `tests/api/test_client_address.py` covers what `test_client_address.py` and
  `test_login_rate_limit.py` below ask of the address: a count per client, a forged header
  that changes nothing, no header refused.
- *The admin's fence*, wider and stricter than below: everything under `/internal/` but the
  static files, for `ADMIN_ALLOWED_CIDRS` (private ranges by default, so a local stack needs
  no setting), and never for a request a proxy passed on for a private address; a 404. The
  `docker` job checks `caddy adapt`; the `e2e` job runs `infra/edge_check.py` against the
  stack instead of a second Caddy.
- Still open here: `NINJA_NUM_PROXIES` is no longer the way (an `AnonRateThrottle` takes
  `core/client.py`); the web container's own calls need Caddy to give `web` the header too,
  and `lib/api/server.ts` to pass it on; the admin's login behind allauth; the policies;
  the TLS overlay.

**Delivered early, 2026-11-28** (ADR-0040, after the test server went live and showed them).
- *allauth's limits*, as below: `ACCOUNT_RATE_LIMITS` spelled out, failed logins
  `10/m/ip,5/5m/key`, `tests/api/test_login_rate_limit.py`. Two things the text below does
  not say. Every value, `login_failed` included, turned out to be allauth 65.21's own default
  (the `5/5m` it replaces was the deviation), so the test compares the setting with the
  installed defaults. The default cache, where allauth counts, held 300 entries and
  dropped the least recently used when full: two hundred failed logins from other addresses
  reset an account's count. It holds 100,000 now, and a test fails at 300. And allauth keys
  an account's count by the site's domain and the login, which without the sites framework
  is the `Host` header as written: any port, any case or a trailing dot gave five more
  guesses. `AccountAdapter` keys it by the login alone.
- *The e2e overlay raises nothing.* The journeys' one deliberate failure
  (`auth.spec.ts`) guesses at a login no account has, so it counts against no real account
  and once against the runner's address. `infra/edge_check.py` proves both limits against
  the stack, with made-up logins and addresses, where `security.spec.ts` would have proved
  a 429 with a throwaway account. (The refusal is a 400 `too_many_login_attempts`, as
  allauth's headless login answers it, not a 429 with `Retry-After`.)
- *The headers at Caddy, without the content security policy*. Where it differs from
  what is written below, or adds to it:
  - `X-Frame-Options` is `?`, not `>`: Unfold shows a related object's list or form in a
    frame of the admin's own origin and marks those two views `SAMEORIGIN`
    (`tests/api/test_admin_frames.py`). The enforced policy below says
    `frame-ancestors 'none'` for Django's pages; under `/internal/` it will need `'self'`,
    for the same reason.
  - `Strict-Transport-Security` is written on the web app's answers alone, when a private
    peer's `X-Forwarded-Proto` says https (Caddy is not the TLS end on the test server).
    Django's own answers keep Django's header, which is how the edge check still sees
    that Django takes the request for https. `tests/unit/test_edge_headers.py` holds the
    Caddyfile's values to the ones Django sends under production settings.
  - No `Server` and no `X-Powered-By`; `Via: 1.1 Caddy` stays, as a proxy's own header.
  - `read_header 10s` and `read_body 10m` (the whole request: a 50 MiB batch on a line of
    0.7 Mbit/s). Measured: neither cuts an answer still being written.
  - `Permissions-Policy` denies the sensors, the camera, the microphone, geolocation,
    payment and USB to every origin.
- *Not in this slice's text at all: secrets on Coolify.* Every service names the five
  secrets the server sets with a placeholder, so Coolify's `.env` no longer hands each to
  every container (`x-withheld`, `infra/withheld_check.py`, ADR-0040). A later slice's new
  secret (`WEBHOOK_SECRET_KEYS`, for one) takes a Compose-level name and joins that block.
- Still open: our own `AnonRateThrottle` endpoints, the admin's login behind allauth, the
  content security policies and the journeys' violation listener, `/api/v1/docs` behind a
  staff session, the TLS overlay, `security.spec.ts`, ADR-0041.

**The client's address.**
- Caddy is the edge and trusts no proxy before it, so it writes
  `X-Forwarded-For` from the connection and a forged header from a browser is
  replaced.
- One setting, `TRUSTED_PROXY_COUNT` (1 in the stack), feeds
  `ALLAUTH_TRUSTED_PROXY_COUNT` and `NINJA_NUM_PROXIES`, and
  `core/client.py` reads the same hop. Without `NINJA_NUM_PROXIES`, Ninja
  takes the whole header as the caller's identity, which a caller can change
  at will.
- Our `AnonRateThrottle` takes its identity from `core/client.py`, never from
  the raw header.
- **The web container's own calls.** It calls two anonymous endpoints itself,
  over the internal URL, past Caddy: `invitations_lookup` from the signup
  page, and `system_health`. Its server-side client (`lib/api/server.ts`)
  forwards the `X-Forwarded-For` Caddy gave it, so the lookup counts for the
  visitor and not for the web container. `system_health` is not limited.

**Limits, in the application.**
- allauth: `ACCOUNT_RATE_LIMITS` spelled out. Failed logins are limited per
  address and per account (`10/m/ip,5/5m/key`), so one person's mistakes no
  longer lock everyone out. allauth's defaults for signup, password reset and
  email confirmation are kept and listed.
- Ours: `AnonRateThrottle`, per address, on `system_csrf`, `system_ready`,
  `invitations_lookup` and `invitations_accept`. Signing up is therefore
  limited twice per address: the page's lookup, and allauth's `signup`.
- The admin's login: `admin.site.login` is wrapped in allauth's
  `secure_admin_login`. A visitor who is not signed in goes to `/login`, the
  web app's page with allauth's limits, and comes back. Django's own login
  form, which nothing limits, is no longer served.
- **Nothing limits at Caddy itself.** That needs a paid WAF or a Caddy build
  with an unofficial, unreleased module, and waits in group (b) (question 4).
- The e2e overlay raises the per-address limits, because every journey shares
  the runner's address. One low limit of its own proves the 429: failed
  logins for one throwaway account.

**Headers.**
- Caddy sets them with the `>` prefix, which defers them until the response
  is written, so they come after the upstream's own:
  `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`,
  `Permissions-Policy`, `Cross-Origin-Opener-Policy`;
  `Strict-Transport-Security` when the request came over TLS; no `Server`.
- Caddy timeouts for reading a request's headers and body. None for writing:
  it would cut a five-minute event stream.
- **The web app's policy is decided by a measurement**, in this order:
  1. a nonce set in `proxy.ts`. Next.js needs every page rendered per request
     for it, which gives up the prerendered shell of Cache Components. It
     ships if the dashboard's first render stays inside 06's 1.5 s budget
     (449 ms today);
  2. else Next's `experimental.sri`, which keeps static rendering and adds
     integrity hashes at build time. It ships if every journey passes under
     `script-src 'self'` with no violation;
  3. else a fixed policy that allows inline scripts and locks the rest. The
     progress log says which one shipped, and that the third is the weakest.
- In all three: `default-src 'self'`, `object-src 'none'`, `base-uri 'self'`,
  `frame-ancestors 'none'`, `connect-src 'self'`, and `form-action 'self'`
  plus the origins in `CSP_FORM_ACTION_ORIGINS`, empty until 5.9.
- **Django's pages.** `SECURE_CSP` is enforced and strict, with the nonce the
  template context already carries. Under `/internal/` only, scripts also get
  `'unsafe-eval'`: Unfold ships the standard Alpine build, which evaluates
  its `x-` attributes with `new Function`. One override on that URL prefix
  does it, and no other path is loosened.
- The report-only policy goes. It had no `report-uri` and collected nothing,
  and a report endpoint would be one more anonymous write.

**The admin.**
- Caddy serves `/internal/*` only to `ADMIN_ALLOWED_CIDRS`; anything else
  gets a 404. The default is loopback only. A local stack widens it in
  `.env`, and the e2e overlay in its file, to the Docker bridge's range.
- The matcher is `client_ip`, which follows `trusted_proxies`. `remote_ip`
  with the private ranges would let everyone in from behind a load balancer,
  whose own address is private.
- Its system scope needs the path and a staff user (5.1a).
- **MFA.** 03, 04 and 08 call MFA required for the admin. None is installed,
  and the roadmap's Phase 5 list does not name it. ADR-0041 records that as a
  downgrade, with what stands in for it: the address fence, allauth's limits
  on the login, staff only. 5.14's review packet lists it as a known gap
  (question 13).
- `/api/v1/docs` needs a staff session. `/api/v1/openapi.json` stays public:
  the clients are generated from it.

**The TLS overlay** (`infra/compose.tls.yaml`, `just up-tls`). Caddy serves
`https://localhost:8443` with its internal certificate authority, which needs
no network. The API runs without `ALLOW_INSECURE_COOKIES`: the
`__Host-ig_session` cookie and Secure cookies. A new setting keeps HSTS at 60
seconds without subdomains there: a browser holds HSTS for `localhost`
whatever the port, and `prod.py`'s 30 days would follow the developer into
every other local project. Playwright runs `auth.spec.ts` and
`scoring.spec.ts` against it with certificate errors ignored.

**Tests.**
- `tests/unit/test_client_address.py`: one trusted hop; a forged first entry
  is ignored; no header falls back to the peer; allauth, Ninja and
  `core/client.py` name the same address for one request.
- `tests/api/test_login_rate_limit.py`: five failures from one address leave
  another address able to sign in, which fails today; an account's own limit
  holds across addresses.
- `tests/api/test_anon_throttle.py`: a limit per forwarded address on the
  lookup; a forged `X-Forwarded-For` in front of the trusted hop changes
  nothing; the web container's own address is not the bucket.
- `tests/api/test_admin_login.py`: a visitor who is not signed in is sent to
  `/login`; a signed-in user who is not staff is refused; Django's login form
  is not served.
- `tests/api/test_csp_headers.py`: the enforced policy on an API response and
  on the docs page; `'unsafe-eval'` under `/internal/` and nowhere else; no
  report-only header.
- A Vitest case for the server-side client: it forwards the address it was
  given and never invents one.
- `apps/web/e2e/security.spec.ts`: the headers on a page and on an API
  response; as staff, the admin's index, a change list and a change form, and
  the API docs, each with a `securitypolicyviolation` listener; the throwaway
  account's 429 with `Retry-After`; a forged `X-Forwarded-For` from the
  browser does not move a limit.
- The same listener in the journeys' shared fixture, so all 24 journeys fail
  on a violation.
- The `docker` job: `caddy validate`, and `caddy adapt` with a given
  `ADMIN_ALLOWED_CIDRS`, whose JSON must match `client_ip` on exactly those
  ranges for `/internal/*` and answer 404 otherwise.
- The `e2e` job: a second Caddy with the same Caddyfile and
  `ADMIN_ALLOWED_CIDRS=192.0.2.0/24`, a range that excludes the runner:
  `/internal/admin/` answers 404 and `/api/v1/health` 200. The two journeys
  over TLS.

**Disk.** Nothing new: the stock Caddy stays. **CI.** About three minutes.

**ADR-0041** "The edge: client address, limits and headers", with the MFA
downgrade and the parked limit at the proxy. 06's line on `proxy.ts` and 03's
rate-limiting row change; 04's line on the admin's fence becomes true.

**Open questions.** 4, 5, 13.

## 5.5 Scanning and pinning in CI

**Goal.** CI says what is in each image it builds and looks for known
vulnerabilities in it. What a finding blocks depends on the kind of run, so a
base image's new finding does not stop a push that did not touch it. CI runs
only actions and base images pinned to exact content.

**Exit criteria.** The first half of L2.

**Scope.**
- The `docker` job, after each build (api, web): `trivy image`, and a
  CycloneDX SBOM per image, uploaded with `retention-days: 7`.
- **What fails, and when.**

  | Run | Fails on |
  |---|---|
  | A tag, the nightly workflow, a manual run | A high or critical finding that has a fix |
  | A push | A critical finding. A high finding with a fix fails a push only when the push changed a Dockerfile, `uv.lock` or `package-lock.json` |

- `trivy config` on the Dockerfiles and the Compose files, reported.
- `.trivyignore` holds one finding per line with its reason and an `exp:`
  date, which Trivy's format takes. An entry without both fails a test, and
  so does one past its date. A finding that an upgrade in the slice cannot
  fix gets a dated entry, never a silent skip.
- The stock images the stack runs (Postgres, Caddy, Mailpit, Squid,
  `otel-lgtm`) are scanned in the nightly and manual runs and reported, not
  gated: their fix is a newer digest.
- The `security` job stays as it is: gitleaks, pip-audit, npm audit.
- **Pins.** Every `uses:` by full commit SHA, its version in a comment. Every
  Compose image and Dockerfile base by tag and digest; `axllent/mailpit` and
  `grafana/otel-lgtm` have no tag at all today. `permissions: contents: read`
  at the top of every workflow, widened per job only where a job needs more.
- **Updates.** `renovate.json` is in the repository and Renovate has never
  run on it (question 6). Until that is settled, pins move by hand at a
  slice's pre-flight.
- Trivy runs in CI only. Its database is a free download, cached between
  runs. Nothing is downloaded to the laptop.

**Tests.**
- `tests/unit/test_repo_pins.py`: it parses the workflows, the Compose files
  and the Dockerfiles; a `uses:` without a 40-character SHA, an image without
  a digest, a workflow without `permissions:` or an SBOM upload without its
  retention fails.
- `tests/unit/test_trivyignore.py`.
- Once, on a branch: an image with a known vulnerable package fails a manual
  run. The ADR records the run; the branch is not kept.

**Disk.** None. **CI.** About three minutes on a push: two scans, with the
database cached.

**ADR-0042** "Scanning and pinning in CI". 06's CI table and its security
checklist change.

**Open questions.** 6, 7.

## 5.6 Nightly workflow

**Goal.** What every push cannot afford has a workflow: the committed runs
again, and the full scan gate on images that did not change. It runs when
someone starts it. A schedule is recurring spend in a private repository, so
it stays off until the owner turns it on.

**Exit criteria.** The second half of L2.

**The workflow** (`.github/workflows/nightly.yml`: `workflow_dispatch` only,
a read-only token).
1. `import_runs experiments`, then `reproduce --available`. The run summary
   lists each config as matched, different or not run.
2. The parity table in the run summary, as 06 asks, for the models it ran.
3. Trivy with the full gate on images built from `main`, and the stock
   images' report: a vulnerability published since the last push shows up
   here.

Waiting for question 8:
- **A schedule.** The file has no `schedule:` trigger. The runbook gives the
  one line to add once the owner says so.
- Three inputs of the manual run, each off unless the person starting it
  turns it on:
  - **the Hub**: fetching the zero-shot artifact (about 740 MB) from its
    pinned revision into the Actions cache, and with it the tests under
    `IG_TEST_REAL_MODELS=1` and the zero-shot configs;
  - **the training smoke test** (`IG_TEST_TRAINING=1`, the `train` group): on
    Linux, torch brings the CUDA libraries, several GB to download on each
    run that misses the cache;
  - **the trained bundles** from a private release (question 2).

Not here at all: `IG_TEST_LLM_ENDPOINT`, which needs a local model server,
and a live LocalStack, which needs a licence.

**`reproduce --available`.**
- Without the flag nothing changes: a model that cannot be loaded counts as
  not matched, and the command exits non-zero.
- With it, a config whose model is not on the machine (a trained bundle, or
  the zero-shot artifact) is reported as `not run: model absent` and does not
  fail the command. A config that runs and differs still does. It records
  nothing either way.
- From a checkout alone, with nothing fetched, CI repeats the baseline's
  runs: the baseline rows of the parity config and of `h1/builtins-*`,
  `h2/*-baseline` and `hinglish/baseline-v1`.

**The query-count check** that 06 planned for this job runs on every push
instead (`tests/api/test_query_counts.py`): it is fast, and a regression is
cheaper to see at once.

**Tests.**
- `tests/integration/test_reproduce_available.py`: the flag never hides a
  difference; an absent model is named; the default stays strict.
- `tests/api/test_query_counts.py`: the dashboard, the status list and the
  review queue hold a fixed number of queries as rows grow.
- `test_repo_pins.py`, extended: the workflow has no `schedule:` trigger
  until question 8 is answered, and each waiting input defaults to off.

**Disk.** None on the laptop. **CI.** About 10 billed minutes for a run
someone starts, and nothing otherwise.

No ADR. 06's CI table changes: the nightly job exists, is manual, and says
what waits.

**Open questions.** 2, 8.

## 5.7 Egress in the network, and the LLM follow-ups

**Goal.** A container built from our image reaches the outside only through
one proxy that holds the operator's lists, so the allowlist no longer rests
on the application alone. The request cap is exact. A researcher can register
an LLM scorer from the web.

**Exit criteria.** L3; L8 for the cap and the researcher's screen.

**First, a spike of 30 minutes, before any Compose file changes.** A
throwaway Compose file, on this laptop and on a CI runner, answers three
things:
1. a service on an `internal` network alone has no route out;
2. its published port does not answer from the host. Docker's documentation
   says an internal network has no connection to the host's interfaces;
3. a service on an internal network and on a second, ordinary one keeps its
   published port.

The design below assumes those answers and changes with them.

**Networks** (`infra/compose.yaml`).

| Network | Kind | Who is on it |
|---|---|---|
| `inner` | `internal` | Every service |
| `publish` | ordinary, for published ports only | `caddy` (the stack's origin), `db` (the dev loop and the suite connect to its port), `mailpit` (its page and the API `annotation.spec.ts` reads), `otel-lgtm` (Grafana and the OTLP ports) |
| `outside` | ordinary | `egress` only |
| `stubs`, in the e2e overlay | `internal` | `egress` and the stubs: `llm-stub`, later the webhook sink and the identity provider |

- The four services on `publish` are stock images. They keep a route out and
  run none of our code.
- **No service built from our image is on a network with a route out.** The
  `docker` job asserts it on every rendered file: the base and each overlay.
- The stubs are built from our image, so they get an internal network that
  only the proxy shares. A worker reaches a stub through the proxy and no
  other way, and the LLM journey passes through it.
- **The main worker loses its route out.** Its first-start download of the
  zero-shot model becomes `just fetch-models`: the host fetches the pinned
  files and streams them into the model cache, as `model-import-stack`
  streams a bundle. No container of ours needs a route out for it. A worker
  without the files says so, as it does today.
- The dev loop on the host has no proxy and does not change.

**The proxy** (`egress`: Squid, `ubuntu/squid`, pinned by digest).
- It allows CONNECT, and plain HTTP, to listed `host:port` pairs and nothing
  else.
- **It denies a destination in a private, loopback or link-local range**, so
  a listed public name that resolves to an inner address is refused. The one
  exception is an entry the operator wrote as `http://host:port`, which is
  how ADR-0036 marks a host on the operator's own network: a local model, a
  stub.
- It caches nothing, and its log holds a method, a host, a port and a status,
  never a path.
- Its list is a file rendered from the settings the application reads:
  `manage.py egress_acl --write`, and `--check` in CI, so the two lists
  cannot differ. The lists are `LLM_ALLOWED_HOSTS` and, from 5.8a and 5.9,
  `WEBHOOK_ALLOWED_HOSTS` and the identity provider's hosts.

**The clients.** A new setting, `EGRESS_PROXY_URL`, is set in the stack and
empty on the host. `scoring/llm/openai_compatible.py` and `scoring/llm/sdk.py`
hand it to their transports as an explicit proxy. They still read nothing
from the environment, follow no redirect and pin the scheme, host, port and
path. The proxy is a second check, not a replacement.

**The cap, held per call.** A single call reads the cap unlocked today, so
concurrent jobs can pass it together.
- `communications_llmhold` (`OrgScopedModel`, mutable, born with its policy):
  `credential` and `created_at`.
- Before a call, in a short transaction under the advisory lock provider
  batches already take (`llm.cap:<credential>`): refuse at the cap, else
  insert a hold.
- `cap_used_today` counts calls, batch reservations and the holds younger
  than the `llm` queue's stall threshold (150 s). A hold whose worker died
  stops counting by itself.
- The transaction that writes the call's row deletes its hold.
- No lock is held during the call: the advisory lock ends with the short
  transaction. `test_llm_no_lock_during_call.py` stays green without edits.

**Researchers.**
- `llm_credential_choices`: `GET /models/llm/credentials`, `research.manage`,
  session only, throttled. It answers id, label, provider, host, model and
  status: no prefix, no cap, no usage.
- The Models page gains "New LLM scorer" for `research.manage` holders, with
  the existing dialog. Consent stays an owner's: on 409 `consent_missing` the
  dialog says to ask an owner to consent to the host.

**Tests.**
- The spike's three answers, kept as a script the `docker` job runs.
- `tests/unit/test_egress_acl.py`: the rendered list equals the settings'
  pairs; the private-range denial comes before the allowed pairs; an
  `http://` entry allows plain HTTP to itself only; an empty list allows
  nothing.
- `tests/unit/test_llm_proxy_transport.py`: with the setting each transport
  is built with the proxy, without it none is, and no environment variable
  changes either.
- The `e2e` job: from the `llm-worker` a direct connection to an outside
  address fails; through the proxy a host off the list is refused, and so is
  an inner address nobody listed; `e2e/llm.spec.ts` passes through the proxy;
  the published ports still answer.
- The `docker` job's network assertion, and `egress_acl --check`.
- `tests/integration/test_llm_cap_holds.py`: at one below the cap, concurrent
  calls make exactly one request (the `race` fixture); a hold older than the
  threshold does not count; the call row's transaction removes the hold; a
  refused call leaves none.
- `tests/api/test_llm_scorer_choices.py`: roles, the isolation case, no
  secret material in the payload.
- `e2e/llm.spec.ts`, extended: a researcher registers a scorer.

**Disk.** The Squid image, about 0.25 GiB (estimate). **CI.** About a minute.

**ADR-0043** "Egress in the network". ADR-0036 is extended: the hold replaces
the accepted overshoot, and researchers read a credential's public fields.
The runbook `llm-providers.md` and CLAUDE.md's local gotchas (the model
download) change.

**Open questions.** 9.

## 5.8a Webhook endpoints and signed delivery

**Goal.** An organization can register an endpoint, and the system can send
it a signed message and keep trying until it arrives or gives up. Nothing in
this slice reads a decision: it is proven with a test event.

**Exit criteria.** The sending half of L4.

**Data model** (a new app `webhooks`; migration `webhooks/0001`; every table
`OrgScopedModel`, born with its policy).

`webhooks_endpoint` (mutable):

| Column | Notes |
|---|---|
| `label` | Unique per organization |
| `url`, `host` | Checked by `domain.egress` against `WEBHOOK_ALLOWED_HOSTS`, rebuilt from its parts and pinned by a trigger, as a credential's endpoint is. `https` only, unless the operator listed the entry as `http://`. No user info, no query, no fragment: a secret never rides in a URL |
| `campaign` | Null for every campaign |
| `status` | `active`, `paused`, `disabled` (CHECK) |
| `ciphertext`, `key_id` | The signing secret, sealed under `WEBHOOK_SECRET_KEYS` |
| `previous_ciphertext`, `previous_until` | The secret before a rotation, signed with for 24 hours |
| `created_by`, `last_success_at`, `last_error_code`, `consecutive_failures`, `disabled_reason` | |

`webhooks_event` (mutable): `kind` (`webhook.test` now; `decision.changed`
from 5.8b; `drift.detected` from 5.10), `subject_id`, `payload` (ids and
codes only), `created_at`. Its id is the message id.

`webhooks_delivery` (mutable): `event`, `endpoint`, `status` (`pending`,
`delivered`, `failed`, `abandoned`), `attempts`, `next_attempt_at`,
`response_status`, `latency_ms`, `error_code`, `delivered_at`. Unique on event
and endpoint.

Events and deliveries hold no text and no personal data, and a nightly task
deletes them after 30 days.

**Keys of their own.** Webhook secrets are sealed under `WEBHOOK_SECRET_KEYS`,
a second set of Fernet keys behind the same `SecretBox` protocol.
- They reach two services: the `api`, which seals a new secret and shows it
  once, and the `webhook-worker`, which opens it to sign.
- `CREDENTIALS_KEYS` stays where it is, in the `api` and the `llm-worker`. A
  worker that posts to endpoints an organization chose never holds the keys
  to its LLM credentials.
- The `docker` job asserts both sets on every rendered Compose file. Without
  `WEBHOOK_SECRET_KEYS` or `WEBHOOK_ALLOWED_HOSTS` the feature is off: 409
  `webhooks_unavailable`. `manage.py rotate_webhook_keys` seals every secret
  again under a new first key.

**Delivering** (`deliver_webhook`, queue `webhooks`, key `webhook:<delivery
id>`, priority 20).
- A `webhook-worker` of its own (the same image, concurrency 4) runs the
  queue, so a slow endpoint never takes a decision's slot or an LLM call's.
- The call holds no lock and no transaction: short reads, then the request
  under a 10-second deadline, then one transaction that records the outcome.
- The request is a POST of minified JSON through `domain.webhooks` and one
  client: no redirect, `trust_env=False`, through the proxy, the response cut
  at 4 KiB and thrown away.
- **Signed as Standard Webhooks specifies.** Headers `webhook-id`,
  `webhook-timestamp` and `webhook-signature`; the signature is `v1,` and the
  base64 HMAC-SHA256 of `id.timestamp.body` under the endpoint's secret
  (`whsec_`, 32 random bytes, shown once). During a rotation the header
  carries two signatures.
- 2xx is delivered. 410 disables the endpoint at once. Anything else is
  retried after 1 minute, 5, 30, 2 hours, 6 and 24, honouring a capped
  `Retry-After`, then `abandoned`.
- An endpoint whose deliveries have all failed for three days is `disabled`,
  with `webhook_endpoint.disabled` in the audit trail and an email to owners
  and admins.
- An error is a fixed code (`timeout`, `refused`, `tls`, `status_4xx`,
  `status_5xx`, `too_large`, `host_not_allowed`). The receiver's body, the
  URL's path and the signature reach no log, span, error field or audit
  payload.

**API.** Session only, never an API key; throttled; audited; isolation cases.

| Operation | Endpoint | Notes |
|---|---|---|
| `webhook_endpoints_list` | `GET /orgs/current/webhooks` | `webhooks.manage` |
| `webhook_endpoints_create` | `POST /orgs/current/webhooks` | 201. Answers the secret once. 422 `host_not_allowed`; 409 `webhooks_unavailable` |
| `webhook_endpoints_update` | `PATCH /orgs/current/webhooks/{endpoint_id}` | Label, campaign, pause and resume. Never the URL: another URL is another endpoint |
| `webhook_endpoints_delete` | `DELETE /orgs/current/webhooks/{endpoint_id}` | Disables it and empties its secrets; the row stays |
| `webhook_endpoints_rotate` | `POST /orgs/current/webhooks/{endpoint_id}/rotate` | Answers the new secret once |
| `webhook_endpoints_test` | `POST /orgs/current/webhooks/{endpoint_id}/test` | Sends a `webhook.test` event with invented ids |
| `webhook_deliveries_list` | `GET /orgs/current/webhooks/{endpoint_id}/deliveries` | Status, attempts, codes; keyset |
| `webhook_deliveries_retry` | `POST /orgs/current/webhooks/deliveries/{delivery_id}/retry` | For `failed` and `abandoned` |

New permission `webhooks.manage` (owner, admin). Audit: `webhook_endpoint.
created`, `.updated`, `.deleted`, `.rotated`, `.tested`, `.disabled`. Payloads
hold ids, the host and the label, never a secret or a path.

**Web.** Settings gains "Webhooks": the endpoints, "Add endpoint" with the
secret shown once and what a message holds, test, pause, rotate, and a
deliveries table with status pills in neutral tones and a retry.

**Tests.**
- `tests/unit/test_webhook_signing.py`: fixed vectors, checked once at the
  pre-flight against the specification's reference library; a changed body,
  id or timestamp fails; two signatures during a rotation.
- `tests/integration/test_webhook_delivery.py`, with `httpx.MockTransport`:
  2xx, 410, 429 with `Retry-After`, 500, a timeout, a redirect not followed,
  an oversized body cut; the schedule; an endpoint disabled after three days;
  a delivery run twice is recorded once.
- `tests/integration/test_webhook_no_lock.py`: no lock and no open
  transaction while a receiver stalls, by `test_llm_no_lock_during_call.py`'s
  method.
- `tests/integration/test_webhook_leak.py`: a canary in the receiver's body
  and in the URL's path reaches no log line (`rendered_logs`), span, error
  field or audit payload.
- `tests/unit/test_secret_box.py`, extended: the two key sets do not open
  each other's tokens.
- `tests/api/test_webhooks_api.py`: roles, keys refused, the secret in one
  response only, isolation, audit coverage.
- `e2e/webhooks.spec.ts`, against `manage.py webhook_sink` in the e2e
  overlay (on `stubs`, on the list): an owner adds an endpoint and sends the
  test event; the delivery shows `delivered`; the sink verified the
  signature; a rotated secret still verifies.

**Disk.** None: one more container of the same image. **CI.** About two
minutes.

**ADR-0044** "Webhooks", begun. A security review: an endpoint an
organization names is a way to aim the worker at the stack's inner services.

**Open questions.** 10.

## 5.8b The decision hook

**Goal.** When the current decision of a customer and campaign changes its
outcome, every endpoint the organization subscribed is told once. A slow,
broken or hostile endpoint, or a fault in the hook itself, never delays,
changes or loses a decision.

**Exit criteria.** L4.

**What a change is.** The outcome of a pair's current decision (stop,
continue or review) differs from the last one notified for that pair. A new
version with the same outcome is not a change. A version in an older window
that does not become the pair's current decision is not a change. The first
decision of a pair is one.

**Data model** (`webhooks/0002`). `webhooks_pairstate` (`OrgScopedModel`,
mutable, with its policy): the effective `customer`, the `campaign`, the
`outcome` last notified and its `decision`. Unique on the pair. Written only
under the effective customer's lock.

**Recording a change.**
- The four writers of a decision version call receivers that
  `decisions.services.connect_version_receiver` registers, as a merge calls
  its receivers. `webhooks.apps` connects one. `decisions` imports nothing
  from above.
- The receiver runs in the writer's transaction, under the effective
  customer's lock, which every writer already holds. It reads the pair's row
  of `decisions_current`, compares it with the pair's state, and on a change
  writes the state, one event and one delivery per subscribed endpoint, and
  defers each delivery's job through `core/queue.py`.
- An organization with no active endpoint costs one indexed probe and writes
  nothing.
- **It runs in a savepoint**, as the shadow deferral does. Any database error
  in it is logged by type, SQLSTATE and constraint and counted, and the
  decision commits.
- `sweep_webhooks` (every five minutes, locked and keyed, `now` a parameter)
  is the backstop. It selects in system scope the organizations with an
  active endpoint, and in each one's scope compares the current decisions
  written in the last 24 hours with the pairs' state and records what the
  hook missed. It also queues again any due delivery whose job was lost.
- The lock order grows by one at its end: communication, the version's fair
  queue and row, the effective customer, the pending row, the pair's state.

**The payload.**

```json
{"type": "decision.changed", "timestamp": "2026-11-24T10:00:00Z",
 "data": {"decision_id": "...", "campaign_id": "...",
          "outcome": "stop", "previous_outcome": "continue",
          "source": "engine", "review_reason": "", "window_id": "2026-11",
          "version": 3, "supersedes_id": "..."}}
```

It names the decision and the campaign, and no customer: not the MID, and
never a phone, email, name, text, evidence or note. A receiver reads the
decision through the API with its key and finds the customer there. Whether
the MID should be in the message is question 11.

**Tests.**
- `tests/integration/test_webhook_events.py`: each of the four writers; no
  event for an unchanged outcome or an older window's version; a merge; a
  fault in the hook leaves the decision committed and is counted; the sweep
  records what was missed; the decision tables are fingerprint-identical with
  and without an endpoint.
- `tests/integration/test_webhook_leak.py`, extended: a canary name, phone,
  MID and transcript never reach a payload.
- `test_rls_worker.py` and `test_task_scopes.py` cover the two new tasks.
- `e2e/webhooks.spec.ts`, extended: an opt-out call is scored, and its
  `decision.changed` delivery shows `delivered` with a verified signature.

**Disk.** None. **CI.** Under a minute.

**ADR-0044**, finished. A security review: the slice adds code to the scoring
transaction.

**Open questions.** 11.

## 5.9 OIDC single sign-on

**Goal.** A person who was invited signs in through the operator's OpenID
Connect provider instead of a password. An organization can require it. Nobody
the organization did not invite gets in, and a provider that does not vouch
for an email gets nobody in.

**Exit criteria.** L5.

**Settings and data.**
- The dependency becomes `django-allauth[headless,socialaccount]`.
  `allauth.socialaccount` and its `openid_connect` provider join
  `INSTALLED_APPS`. allauth's tables arrive with its migrations and are
  global: a user belongs to no organization. `SOCIALACCOUNT_STORE_TOKENS`
  stays off, so no provider token is kept.
- The provider comes from the environment, never from a database row:
  allauth's `SocialApp` table would keep a client secret in plain text.
  `OIDC_PROVIDER_ID`, `OIDC_PROVIDER_NAME`, `OIDC_SERVER_URL`,
  `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` and `OIDC_EGRESS_HOSTS`. Unset, there
  is no button and nothing else changes. One provider per deployment
  (question 12).
- PKCE is on. The callback is allauth's own, at
  `/api/auth/accounts/oidc/<provider_id>/login/callback/`, under the mount
  `config/urls.py` already has.
- `orgs/0016`: `Organization.sso_required`, off by default.

**Who gets in** (`accounts/adapter.py::SocialAccountAdapter`).
- The provider must say the email is verified. If it does not: refused.
- An existing user with that email is signed in, and the provider account is
  connected to it. allauth's email authentication is on for this provider
  only, because the operator chose it and trusts it.
- A person with a pending invitation for that email is signed up and accepts
  it, through the service an emailed invitation uses.
- Anyone else is refused with a fixed message. No user row is created.
- Single sign-on proves who a person is. Membership and role still come from
  an invitation.

**Requiring it.**
- An owner turns on `sso_required` (`orgs_update`, audited). The change is
  accepted only from a session that itself signed in through the provider:
  nobody requires what they have not just shown to work.
- A membership of such an organization is active only for a session that
  signed in through the provider; allauth keeps the method in the session. A
  password session sees the organization listed with "sign in with <name>",
  and its endpoints answer 403 `sso_required`.
- API keys are unaffected: an integration does not sign in.
- `manage.py sso_required --org <slug> --off --reason "<text>"` is the
  operator's way back in, as the system, audited.

**The server-side calls.** allauth fetches the provider's configuration,
keys, token and user info with `requests`. The adapter gives it a session
with no environment proxies, a deadline, no redirects and the egress proxy.
The hosts are `OIDC_EGRESS_HOSTS`, which join the proxy's list. The
pre-flight confirms the adapter's hook for that session in the installed
version.

**Web.**
- `/login` shows "Continue with <name>" when headless's configuration lists
  the provider. It posts a form to
  `/api/auth/browser/v1/auth/provider/redirect`: headless requires a real
  navigation there, not a fetch.
- **That POST is answered with a redirect to the provider, and Chromium
  applies `form-action` to it.** So the web app's policy lists the provider's
  authorization origin: `CSP_FORM_ACTION_ORIGINS` (5.4) is set from the
  provider's settings. Without it the browser blocks the sign-in.
- `/account/provider/callback`, which `HEADLESS_FRONTEND_URLS` already names,
  reads the session and shows a refusal's message. Settings → Organization
  gains the switch.

**The stub** (`manage.py oidc_stub`, in the e2e overlay on `stubs`, as
`llm_stub` is). It serves discovery, an authorize page with two invented
people, the token endpoint with PKCE, its keys and user info, signs with a
key made at start, and misbehaves on request for the refusal tests. The
browser reaches its authorize page through a route Caddy serves in the
overlay, where Caddy joins `stubs` for that one route; the API reaches its
other endpoints through the proxy. allauth's `openid_configuration_overrides`
names the two sides. No real provider is called by any test.

**Tests.**
- `tests/integration/test_oidc_login.py`: a member signs in; an invited
  person signs up and lands in the organization with the invitation's role; a
  second sign-in finds the same account.
- `tests/integration/test_oidc_refusals.py`: an unverified email, a person
  nobody invited, a wrong audience, an expired token, a bad signature, a
  wrong state, a replayed code. Each is refused, with no user and no session.
- `tests/api/test_sso_required.py`: every pairing of session kind and
  setting; the owner's rule; API keys; the operator's command.
- `tests/integration/test_oidc_leak.py`: a canary subject, email and token
  reach no log line, span or audit payload.
- `tests/api/test_login_rate_limit.py`, extended: the redirect endpoint is
  limited per address.
- `e2e/sso.spec.ts`, under the enforced policy and with the violation
  listener: a sign-in through the stub; an organization that requires it
  refuses a password session and accepts the provider's.

**Disk.** None. **CI.** About two minutes.

**ADR-0045** "OIDC single sign-on" (ADR-0004 left it for later). A security
review of the whole slice.

**Open questions.** 12, 13.

## 5.10 Drift monitoring and alerts

**Goal.** When the scores a model gives a campaign shift, or a shadowed model
stops agreeing with the one that decides, the people who run the campaign are
told once, with the numbers. Too little data says so and raises nothing.

**Exit criteria.** L6.

**Data model** (a new app `monitoring`; `monitoring/0001`; both tables
`OrgScopedModel`, born with their policies).

`monitoring_driftcheck` (append-only: a check is a measurement):

| Column | Notes |
|---|---|
| `campaign`, `model_version`, `prompt_style` | Whose scores |
| `compared_with` | The shadowed model version for `agreement`; null otherwise |
| `metric` | `score_psi`, `label_shift`, `review_rate`, `agreement` (CHECK) |
| `window_start`, `window_end`, `reference_start`, `reference_end` | |
| `n_window`, `n_reference` | Model-judged calls in each period |
| `value`, `low`, `high`, `threshold` | The figure, its interval where it has one, and the threshold in effect |
| `verdict` | `ok`, `drift`, `insufficient` (CHECK) |

`monitoring_driftalert` (mutable): `campaign`, `model_version`, `metric`, the
check that opened it, `status` (`open`, `acknowledged`, `closed`),
`acknowledged_by`. At most one alert that is not closed per campaign, model
and metric.

**Rules** (`domain/drift.py`, pure).
- `score_psi`: the population stability index of the score distribution over
  the dashboard's buckets (`SCORE_BUCKETS`), with a floor on an empty
  bucket's share. Only model-judged calls count: a guard's score is the
  rule's, not the model's. Drift at 0.2 or more.
- `label_shift` and `review_rate`: the largest change in a label's share, and
  the change in the share sent to review. Drift when the change is 10 points
  or more and the interval of the difference excludes zero.
- `agreement`, per enabled shadow rule: the shadowed model's agreement with
  the deciding one over model-judged calls, from the aggregates `compare`
  already computes. Drift when it fell by 10 points or more and the interval
  excludes zero.
- `insufficient` when either period holds fewer than 100 model-judged calls.
- The window is the last 7 days by scoring time. The reference is the 28 days
  before it.

**The job.** `check_drift`, daily, locked and keyed, `now` a parameter. It
selects in system scope the campaigns whose current policy names a model.
For each, in its organization's scope, it reads SQL aggregates through the
owning slices' selectors, never rows in memory, and writes one check per
metric.

**Alerts.**
- A `drift` verdict with no open alert opens one: the alert, `drift.detected`
  in the audit trail (system actor `monitoring`), an email to owners and
  admins, and a `drift.detected` webhook event for endpoints that subscribe.
- The email and the event name the campaign, the model, the metric and the
  figures. They hold no customer data.
- An `ok` verdict closes an open alert (`drift.cleared`). A person can
  acknowledge one.
- Metrics, with no organization: `intentguard.drift.checks` by outcome, and
  the gauge `intentguard.drift.alerts_open`, which reports 0 when none is.

**Grafana** (`infra/grafana/alerting/`, provisioned as the dashboard is).
Rules on the metrics the worker already exports and the two new ones: the
oldest waiting job older than ten minutes; a job failure rate; shadow jobs
given up; an open drift alert; the worker's metrics gone quiet. A contact
point that mails through Mailpit. The "IntentGuard jobs" dashboard gains an
alerts row.

**API and web.**
- `drift_checks_list` (`GET /campaigns/{campaign_id}/drift`,
  `research.manage`), `drift_alerts_list`, `drift_alerts_acknowledge`
  (audited). Session only, throttled, with isolation cases.
- A "Monitoring" card on the campaign page and the model page: the latest
  check per metric with its `n` and interval, "too few calls to tell" where
  that is the verdict, and the open alerts with Acknowledge.

**Tests.**
- `tests/unit/test_drift_rules.py`: worked values; with hypothesis, the index
  is never negative, is zero for equal distributions and is symmetric; equal
  periods never drift; a period under the minimum is `insufficient`.
- `tests/integration/test_drift_checks.py`: seeded histories that are stable,
  shifted and too small; a guard-decided call counts for nothing; a second
  organization's calls count for nothing.
- `tests/integration/test_drift_alerts.py`: one alert per shift, not one per
  day; it closes when the figure returns; the email goes to owners and admins
  only; no canary from a customer or a transcript is in the email, the event
  or the audit payload.
- `tests/unit/test_alert_rules.py`: every metric a rule or a dashboard panel
  names exists in `worker/metrics.py`.
- `tests/integration/test_metrics.py`, extended: no organization attribute;
  the gauge reports 0.

**Disk.** `grafana/otel-lgtm` is about 2.5 GB and is not on the laptop. It is
pulled once, as the slice's last step, to see the rules fire, and removed
after. That needs 7.5 GiB free. Without it, the rules are held by
`test_alert_rules.py` alone and the progress log says the live check was not
run. **CI.** Under a minute.

**ADR-0046** "Drift monitoring".

**Open questions.** 14.

## 5.11 Erasure

**Goal.** A customer's personal data can be removed on request, and a leaving
organization's too, without deleting history. What cannot be emptied, and
what is held back, is counted and shown with the reason.

**Exit criteria.** L7.

**Data model** (`customers/0011`, `orgs/0017`, `modelregistry/0011`).
- `customers_customer.erased_at`.
- `orgs_organization.status`: `active`, `offboarding`, `offboarded` (CHECK),
  and `offboarded_at`.
- `modelregistry_modelversion.bundle_erased_at`. `trg_modelversion_pinned`
  pins nine other columns, so this one may be set.
- No erasure table. The record is the audit trail (`customer.erased`,
  `customer.erasure_refused`, `org.offboarding_started`, `org.offboarded`),
  with counts and ids only, and a report file the operator keeps outside the
  database.

**A customer who opted out is not erased yet.** Erasing the identifiers would
let a later contact reach the same person as a new customer, with the stop
gone. Whether a keyed hash should stay, so the stop still holds, is question
16. Until it is answered:
- an erasure of a customer whose merge group holds an opt-out is refused: 409
  `erasure_blocked_opt_out`, with a fixed message;
- the refusal is audited (`customer.erasure_refused`, ids only);
- the answer's report, and the offboarding report, say how many were held
  back and why.

**Erasing a customer** (a new app `erasure`, services only; `customers_erase`:
`POST /customers/{mid}/erase`; new permission `customers.erase` for owners
and admins; session only; the MID typed again; throttled; audited). Under the
effective customer's lock, over the whole merge group:
1. the group's communications lose their text now: ADR-0024's purge with no
   window (`text`, `evidence_text`, raw objects through the outbox, file
   names, staged batch payloads);
2. the same communications lose what the client chose and the purge leaves
   (09's notes on 2.8): `interaction_ref` and `metadata` are emptied,
   `idempotency_key` is replaced by a random value, since it must stay
   unique, and `error` is emptied;
3. `full_name`, `address` and `attributes` are emptied;
4. the identifiers are deleted, so a later submission with that phone or
   email is a new customer;
5. open identity conflicts that name the customer are closed
   `not_actionable`, and their submitted values are emptied;
6. the pair states webhooks keep for the customer are deleted;
7. `erased_at` is set.

- The row, its MID and its decisions, assessments, attempts and labels stay:
  they hold ids, codes and scores.
- An erased customer refuses a merge, and its page says "erased on <date>".
- The answer reports what stays and cannot be emptied: the counts of review,
  annotation, adjudication and merge notes on the customer's rows (free text
  in append-only rows, question 15), and text hashes.

**Offboarding an organization** (`manage.py offboard_org <slug> --confirm
<slug> [--dry-run] [--report <file>]`, as the system; there is no endpoint).
- It refuses without a backup manifest newer than 24 hours, unless
  `--no-backup "<reason>"` says otherwise.
- `--dry-run` prints the counts and changes nothing.
- Every step can be run again, so a run that stops is finished by the next:
  1. `status = offboarding`. Every request of the organization answers 403
     `org_offboarded`; its keys stop; its inbox is off; discovery and the
     window sweep skip it; open batches and backfills are cancelled and their
     waiting jobs dropped.
  2. API keys are revoked. LLM credentials are revoked, which empties their
     secrets as today. Every consent is revoked by a new row. Webhook
     endpoints are disabled and their secrets emptied.
  3. Every text is purged now, inbox files included.
  4. Every customer is erased, as above, 500 at a time, each batch in the
     organization's scope. Customers who opted out are held back and counted
     while question 16 is open.
  5. Each of the organization's model versions loses its bundle: the object
     is deleted, a job on the main worker removes its cache folder, and
     `bundle_erased_at` is set. The report lists each bundle's SHA-256, for
     the operator's own copies in `var/artifacts/` and in backups.
  6. `status = offboarded`, the event, the report. While any customer is held
     back the organization stays `offboarding`, and a later run finishes it.
- The organization's row, audit trail, decisions and labels stay (ADR-0016).
- A backup made before still holds everything, for at most the 30 days of
  5.3's age bound. The report names that date.

**Tests.**
- `tests/integration/test_customer_erasure.py`, by EC5's canary method: a
  canary name, phone, email, address, transcript, interaction reference,
  idempotency key and metadata value survive in no text, varchar or JSON
  column of any table or view and in no object, on the filesystem and on moto
  S3. Decisions, assessments, attempts and labels are fingerprint-identical.
  A merged group is erased whole. A second run changes nothing. The same
  phone later makes a new customer.
- `tests/integration/test_erasure_opt_out.py`: a customer who opted out is
  refused, nothing of theirs changes, the refusal is in the audit trail, and
  the reports count them.
- `tests/integration/test_offboarding.py`: the same canaries over an
  organization with a trained model, a credential, a consent, an endpoint, an
  inbox file and an open batch. A second organization's tables are
  fingerprint-identical. A run stopped after each step finishes on the next.
  `--dry-run` writes nothing. Without a backup it refuses. With a held
  customer it stays `offboarding`.
- `tests/api/test_erasure_api.py`: roles, keys refused, the typed MID, audit
  coverage, isolation, and 403 `org_offboarded` on every endpoint of an
  offboarded organization.
- `tests/integration/test_retention.py`, green without edits.
- `e2e/governance.spec.ts`, extended: an owner erases a customer; the page
  says so and the transcript is gone.

**Disk.** None; it frees some. **CI.** About a minute.

**ADR-0047** "Erasure and offboarding": ADR-0014 and ADR-0016 left it to this
phase, and ADR-0024's purge is reused. Runbook `docs/runbooks/offboarding.md`,
which is 06's "purge an organization's data".

**Open questions.** 15, 16, 17.

## 5.12 Standing opt-out

**Built only if question 1 is answered yes.** Until then an opt-out holds
inside its window (ADR-0035), the policy form says so beside the window
policy, and the installation guide lists it under "before real use".

**Goal.** Under a policy that asks for it, a customer who opted out of a
campaign stays stopped in every later decision of that pair, until a person
records that the customer asked to be contacted again.

**Exit criteria.** L8, for question 16 of 11.

**Data model** (`catalog/0016`, `decisions/0016`).
- `catalog_policy.opt_out_hold`: `window`, as today, or `pair` (CHECK; `ADD
  COLUMN ... DEFAULT 'window'`, no row version written).
- `decisions_optoutlift` (append-only, `OrgScopedModel`, with its policy):
  the effective `customer`, the `campaign`, the `actor` and a `reason` code
  (`customer_request`, `recorded_in_error`).

**The rule.** It comes before every other rule, fusion's rule 1 included.
Under `pair`, when the pair's merge group holds an opt-out received after the
pair's newest lift, the decision is a stop. The version says
`standing_opt_out`, and an input row names the opt-out's assessment.
- `communications.selectors.standing_opt_out` finds it in SQL.
  `domain.fusion.standing` is its pure specification, and a property test
  holds the SQL to it, as the window's candidates are held.
- Every writer applies it: `record_decision`, `decide_window` (and so the
  cutoff sweep and a merge's re-fusion) and `recompute`.
- The shadow replay answers stop for such a pair, and its property test
  covers it.
- **Recorded numbers do not move.** `opt_out_hold` joins a run's `config_key`
  only when it is not `window`. A test recomputes every committed export's
  keys, as `test_guard_keys.py` does for guard sets.

**Lifting it.** `decisions_opt_out_lift`: `POST
/customers/{mid}/campaigns/{campaign_id}/opt-out-lift`; new permission
`opt_out.lift` for owners and admins; session only; a reason code; audited
`opt_out.lifted`. It writes the lift and decides the pair's newest window
again, which is a decision change that 5.8b notifies. A new opt-out after a
lift stands again.

**Web.** The policy form's choice. On the customer and the communication
pages: "Stopped: opted out on <date>", with "Record that the customer asked
to be contacted again" for those who may. The history shows the lift.

**Tests.**
- `tests/unit/test_fusion_rules.py`, extended: a later window is stopped; a
  lift ends it; a new opt-out after a lift stands.
- `tests/integration/test_standing_opt_out.py`: per-communication and
  windowed campaigns; an opt-out that arrives by a merge; late data; the
  cutoff sweep; recompute; a lift. Under `window` nothing changes: the Phase
  4 suites pass without edits.
- `tests/unit/test_policy_keys.py`: every committed export's keys, unchanged.
- `e2e/channels.spec.ts`, extended.

**Disk.** None. **CI.** Under a minute.

**ADR-0035**, extended. A security review: the slice changes what decides.

**Open questions.** 1, 16.

## 5.13a The Python SDK

**Goal.** An integrator with an API key installs a typed Python client and
runs a working example in minutes.

**Exit criteria.** EC4 (the local part).

**What it is generated from.** Not the whole document: of its 127 operations
most are session only, and a key could never call them.
- `manage.py export_openapi --key-operations --out
  packages/sdk-python/openapi.json` writes a pruned document: the operations
  whose auth accepts an API key and which a key's permissions reach
  (`org.view`, `communications.ingest`, `catalog.manage`, `data.export`),
  with the schemas they use.
- `tests/api/test_sdk_document.py` holds the pruned list to the routers: a
  new key-capable operation that is missing from it fails, and so does a
  session-only one that slipped in.

**The package** (`packages/sdk-python/`, the path 04 reserves).
- Generated by `openapi-python-client`, pinned and run through `uvx` with
  `--meta none`, so the project file is ours. `just gen-sdk`; `gen-sdk-check`
  in the `contract` job, so a stale SDK fails CI as a stale TypeScript client
  does.
- Generated code lives in `src/intentguard_sdk/_generated/` and is never
  edited.
- A thin written layer over it: `Client(base_url, api_key)`; the envelope
  opened into a typed result or an `ApiError` with the problem's code and
  fields; an iterator over keyset pages; `wait` on a created communication; a
  batch upload; and `verify_webhook(secret, headers, body)`, against 5.8a's
  vectors.
- `requires-python` is `>=3.10`: an integrator is not on 3.14. The pre-flight
  checks that the pinned generator's output runs on 3.10, and CI proves it.
- The generator skips the one `text/event-stream` operation. The README says
  so and shows polling.

**The quickstart** (`packages/sdk-python/examples/quickstart.py`): create a
product, send a call and wait for its decision, list decisions, export the
status rows. In the `e2e` job the wheel is built, installed into a clean
environment from a local directory of wheels, on Python 3.10 and on 3.14, and
the quickstart runs against the stack with a key the job mints. That is EC4
without an index.

**Tests.**
- `packages/sdk-python/tests/`: the written layer against
  `httpx.MockTransport`: the envelope, an error, paging, `wait`, a batch,
  `verify_webhook`.
- `tests/api/test_sdk_document.py`.
- The `contract` job: `gen-sdk-check`. The `e2e` job: the two installs and
  the quickstart.

**Disk.** About 0.1 GB of throwaway environments. **CI.** About two minutes
in `contract` and `e2e`.

**ADR-0048** "The Python SDK".

**Open questions.** 19.

## 5.13b Releases, the installation guide and the runbooks

**Goal.** The product has a version that every part reports and a release
made from a tag, and an operator has a guide from nothing to a running,
backed-up stack.

**Exit criteria.** L9.

**Versions and releases.**
- One version for the api, the web app, the TypeScript client and the SDK.
- `just release <version>` checks that the tree is clean and `main`'s CI is
  green, sets the version in the root `pyproject.toml`,
  `apps/api/pyproject.toml`, the two `package.json` files, the SDK and the two
  lock files, writes `CHANGELOG.md`'s section from the conventional commits
  since the last tag, commits `chore(release): v<version>` and tags it.
- `.github/workflows/release.yml`, on a tag: it builds the two images with
  the OCI version, revision and source labels, scans them with the full gate
  (5.5), builds the SDK's wheel and sdist, and creates the release with the
  changelog, the SBOMs, the OpenAPI document, the SDK files and their
  checksums.
- **L9 is proven with a pre-release tag**, `v0.5.0-rc.1`: the workflow runs,
  the release is marked a pre-release, and `/health`, the web app, the client
  and the SDK report the version. The tag `v0.5.0` itself is the owner's to
  push.
- **No image is pushed.** The push step exists and stays off until a registry
  is chosen (group b). An installer builds from the tag.
- 06 names release-please. With commits straight to `main` and two lock
  files that record the version, a tag made by one command is simpler
  (question 18); 06 changes with the slice.

**The installation guide** (`docs/install.md`). Requirements; every variable
of `.env`; the role script; `just up`; the first owner; the first backup, on
an encrypted volume; an upgrade (back up, take the tag, migrate, start) and a
roll back (restore); and "before real use": the guard set, how long an
opt-out holds, consent, retention, masking, the three allowlists, the admin's
addresses and its missing second factor, where the keys are kept. It says
what it does not cover: any cloud.

**Runbooks.** `docs/runbooks/upgrade.md` and `rotate-secrets.md` (the Django
secret key with a fallback, `CREDENTIALS_KEYS`, `WEBHOOK_SECRET_KEYS`, the
database roles' passwords, the identity provider's client secret). With
5.3's and 5.11's, 06's runbook list is complete but for the cloud deploy.

**Tests.**
- `tests/unit/test_release_script.py`: the version lands in every file,
  the root's included, and both lock files stay installable; the changelog
  groups by commit type; a dirty tree is refused.
- `tests/unit/test_install_guide.py`: every `just` recipe and every variable
  the guide names exists.
- The pre-release tag's run.

**Disk.** None. **CI.** The release workflow runs on tags only, about ten
minutes each.

**ADR-0049** "Versions and releases".

**Open questions.** 18.

## 5.14 Close, and the local half of H4

**Goal.** The local subset is checked against its criteria, measured in its
final shape, and handed over with what the cloud step needs.

**Exit criteria.** EC3 (the local half); L10; every criterion checked.

**Scope.**
- **The harness again.** `just h4-local` on the final local configuration:
  the runtime role, forced policies, the proxy, the limits, the webhook hook
  with one endpoint subscribed. New files in
  `experiments/h4/local/results/`, a section in the README beside 3.4's
  numbers, and 06's five budgets marked met or missed. These are the local
  numbers the cloud runs will be compared with.
- **The traceability table** is checked against the test run, and every
  journey passes against the rebuilt stack.
- **The auth review packet** (`docs/security/auth-review.md`): the flows
  (session, key, invitation, single sign-on, the admin), the threat model,
  the tests that hold each claim, and the known gaps. The first gap named is
  the admin without a second factor, which 03, 04 and 08 call required. It is
  ready for a reviewer the product owner names.
- **The on-call notes** (`docs/runbooks/on-call.md`): each alert of 5.10,
  what it means, the first three checks and the runbook to open; what a
  refused start, a `tenancy_refused` line and a disabled endpoint mean. Who
  is paged, and through what, waits in group (b).
- **L10.** `git log` and the CI history are read for the phase: no workflow
  holds a cloud credential or a schedule nobody approved, no test names a
  paid endpoint, and the allowlists in every committed Compose file hold
  stubs only.
- **Ready for the cloud.** Group (b)'s table is checked against what was
  built and kept in this document.
- Docs: 04's tables, the data dictionary, CLAUDE.md (layers, tenancy, roles,
  the commands block, the ADR range) and the Phase 5 rows of 05's progress
  log.

**Disk.** Nothing beyond the rebuild. **CI.** None added.

**Open questions.** 20, 21.

## Exit-criteria traceability

| Criterion | Slice | Proven by |
|---|---|---|
| EC1a Tenants isolated at the database level, against a forgotten filter | 5.0, 5.1a, 5.1b, 5.2 | **Per table, with no selector:** `tests/integration/test_rls_policies.py` (the 30 organization tables), `test_rls_identity.py` (memberships, keys, invitations, organizations), `test_rls_registry.py`, `test_rls_children.py`, and `test_rls_catalog.py` for the list being complete. **The scope:** `test_tenancy_scope.py`, `test_tenancy_pool.py`, `tests/api/test_scope_across_release.py`, `test_staff_scope.py`. **Jobs and commands:** `test_rls_worker.py` (one job of every task type in a worker with no scope, and a stripped job that sees nothing), `tests/unit/test_task_scopes.py`, `test_command_scopes.py`, `test_scope_reach.py`. **In the stack, as the runtime role:** the `e2e` job's step (each periodic task, the purge, a recompute, an export). **The role:** `test_database_roles.py`, `test_role_check.py`, `test_rls_app_role.py`, and the suite's own check that its role is no superuser. `tests/api/test_org_isolation_unfiltered.py` adds the request paths that rely on `for_org`, `visible_to` and `owned_by`; it is not the proof for queries that filter by `org=` directly |
| EC1b HTTPS with authentication, the local part | 5.4 | `auth.spec.ts` and `scoring.spec.ts` against the TLS overlay in the `e2e` job; `apps/web/e2e/security.spec.ts` |
| EC1c Secrets, the local part | 5.0, 5.7, 5.8a, 5.9 | The `docker` job's assertions on every rendered Compose file: which service holds `CREDENTIALS_KEYS`, which `WEBHOOK_SECRET_KEYS`, which database URL, which the provider's client secret. gitleaks, with the test-only values marked. `test_llm_leak.py`, `test_webhook_leak.py`, `test_oidc_leak.py`. Trivy's scan of the images, which also looks for secrets |
| EC2a A restore rehearsed | 5.3 | The `e2e` job's backup and restore step; `tests/integration/test_verify_restore.py`, `test_backup_objects.py`, `test_dump_roles.py`; `tests/unit/test_backup_sets.py`; the rehearsal's record in `docs/runbooks/backup-restore.md` |
| EC3 H4, the local half | 5.2, 5.14 | `experiments/h4/local/results/` and its README |
| EC4 The SDK installs and runs the quickstart, the local part | 5.13a | The `e2e` job's wheel installs and quickstart; `gen-sdk-check`; `packages/sdk-python/tests/`; `tests/api/test_sdk_document.py` |
| L1 The edge | 5.4 | `tests/api/test_login_rate_limit.py`, `test_anon_throttle.py`, `test_admin_login.py`, `test_csp_headers.py`; `tests/unit/test_client_address.py`; `security.spec.ts`, the admin and the docs opened as staff; the violation listener in every journey; `caddy adapt`'s assertion and the second Caddy's 404 |
| L2 Scanning and the nightly | 5.5, 5.6 | The `docker` job's Trivy steps and the recorded failing run; `tests/unit/test_repo_pins.py`, `test_trivyignore.py`; a manual run of `nightly.yml`; `tests/integration/test_reproduce_available.py` |
| L3 No route out | 5.7 | The spike's script and the network assertion in the `docker` job; the `e2e` job's probes from the `llm-worker`; `egress_acl --check`; `tests/unit/test_egress_acl.py`, `test_llm_proxy_transport.py` |
| L4 Webhooks | 5.8a, 5.8b | `tests/integration/test_webhook_delivery.py`, `test_webhook_no_lock.py`, `test_webhook_leak.py`, `test_webhook_events.py`; `tests/unit/test_webhook_signing.py`; `e2e/webhooks.spec.ts` |
| L5 Single sign-on | 5.9 | `tests/integration/test_oidc_login.py`, `test_oidc_refusals.py`; `tests/api/test_sso_required.py`; `e2e/sso.spec.ts` under the enforced policy |
| L6 Drift | 5.10 | `tests/unit/test_drift_rules.py`, `test_alert_rules.py`; `tests/integration/test_drift_checks.py`, `test_drift_alerts.py` |
| L7 Erasure | 5.11 | `tests/integration/test_customer_erasure.py`, `test_erasure_opt_out.py`, `test_offboarding.py`; `tests/api/test_erasure_api.py`; `e2e/governance.spec.ts` |
| L8 The Phase 4 follow-ups | 5.7, 5.12 | `tests/integration/test_llm_cap_holds.py`; `tests/api/test_llm_scorer_choices.py` and `e2e/llm.spec.ts`; L3's row; question 1's answer, and `tests/integration/test_standing_opt_out.py` if it is yes |
| L9 A release | 5.13b | `tests/unit/test_release_script.py`; the run of the pre-release tag `v0.5.0-rc.1`; `/health` reporting the version |
| L10 No cost | every slice | 5.14's check; the `docker` job's assertions that committed allowlists hold stubs only; `test_repo_pins.py`'s check that no workflow has a schedule |
| Phase 1 regression: the published numbers | every slice | `tests/unit/test_benchmark_harness.py`, `test_benchmark_frozen.py`; `reproduce --available` in the nightly workflow |
| Phase 1 regression: no cross-org data | every slice | `tests/api/test_org_isolation.py`, extended per slice |
| Phase 2 regression: retention | 5.8a, 5.11 | `tests/integration/test_retention.py` |
| Phase 3 regression: exactly once, and the single upload | 5.0, 5.1a, 5.8b | `tests/integration/test_worker_kill.py`, `test_connection_loss.py`, `test_job_priority.py`; `e2e/scoring.spec.ts` |
| Phase 4 regression: recorded runs | 5.1a, 5.6, 5.12 | `tests/unit/test_guard_keys.py`, `test_thesis_numbers_index.py`; `just reproduce` |

To close the local subset at the end of 5.14: this table is checked against
the test run, every journey passes against the rebuilt stack with its
overlays, and the harness's files are committed.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| **A path runs without the scope it needs, or with a wider one.** | No process has a scope by default: not the worker, not a command, not the test settings. So a job or command that forgot its scope reads nothing, and that is tested: one job of every task type in a worker that starts with none, a job stripped of its decorator, every task held to the decorator by a source scan, each periodic task run once in the stack as the runtime role. Staff get no scope outside the admin's path. What no test or journey runs is not proven: it fails closed when it runs, and a refused write is logged as `tenancy_refused` |
| **A scope leaks between pool users, or the session and the thread disagree** | Four layers (the checkout, the exit, the pool's reset, the check before each statement), a property test over random programs with the rolled-back `SET` as a named case, a race on a pool of one |
| **A pooler between the application and Postgres** hands one client's session settings to the next | ADR-0039 forbids a transaction-mode pooler. Group (b)'s RDS row repeats it |
| **A process runs as a role that bypasses row security** and every policy is silently off | The API and the workers refuse to start as one, `/ready` fails, the suite refuses to run as one, and the `docker` job tries it |
| **Row security slows a list.** An index is lost to the leakproof rule, the parent probe on decision inputs costs too much, or a periodic task's work per organization does | `EXPLAIN` on the heavy lists and the harness again in 5.2. A missed budget is reported as a miss |
| **A migration needs a superuser after all** | CI's migrate step runs as the owner in 5.0, before any policy exists |
| **The local database is damaged while its ownership moves** | A dump before the slice, the committed run exports, the bundle copy |
| **The trained bundles are lost.** They exist on one laptop, and training again does not promise the same bytes | Copied before 5.0 and backed up in 5.3. Question 2 asks for a second place |
| **Disk.** 6 to 9 GiB free; `otel-lgtm` is 2.5 GB, two backup sets 1.3 GB, every rebuild replaces 1.7 GB of layers | The disk rule and its table. The backup refuses a destination it would leave under 5 GiB. The large pull is its slice's last step, and is skipped and reported when the room is not there |
| **CI minutes.** A private repository, runs of 18 to 32 minutes, more steps | Each slice states what it adds. Nothing is scheduled. The full scan gate runs on tags and by hand, not on every push. SBOM artifacts live 7 days |
| **A scan blocks every push.** A base image carries a finding nobody can fix today | A push fails only on a critical finding, or on a high one when it changed an image's inputs. The rest need a dated, reasoned entry |
| **Compose's internal networks behave differently here.** A published port dies, or a route out survives | A 30-minute spike on the laptop and on a runner before any file changes; its script stays in CI |
| **A content security policy breaks a page.** The admin's Alpine, the provider's redirect | A violation listener in every journey; the admin and the docs opened as staff in one; the sign-on journey under the enforced policy |
| **The admin is reachable more widely than meant.** A fence that trusts every private address, a login nothing limits | Loopback by default, matched on the client address; the login goes through allauth; the fence proven by `caddy adapt` and a second Caddy. The missing second factor is recorded, not hidden |
| **A limit counts the wrong caller.** A forged header, or the web container standing for every visitor | One reader of the address for allauth, Ninja and our throttle; the web container forwards what Caddy gave it; tests with a forged header |
| **A webhook endpoint is aimed at the stack's inner services** | The operator's list, `domain.egress`, a pinned URL, no redirect, the proxy, which denies private destinations, and a security review |
| **The webhook worker holds more than it needs** | Its own keys. `CREDENTIALS_KEYS` stays with the two services that have it today |
| **The webhook hook costs the decision path** | A savepoint, one indexed probe when nobody subscribed, fingerprint tests, a slice of its own, and the harness with an endpoint subscribed in 5.14 |
| **Single sign-on lets the wrong person in.** A provider that does not verify emails | Refused unless the email is verified; no account without an invitation; the refusal tests; a security review |
| **An organization locks itself out by requiring sign-on** | Only a session that came through the provider can require it, and the operator's command turns it off |
| **Drift alerts cry wolf** | A minimum of calls per period, an interval that must exclude zero, one alert per shift, and question 14 |
| **An erasure cannot be undone** | The MID or the slug typed again, a dry run with counts, a backup first, and the command line only for an organization |
| **An erasure removes a stop.** The customer had opted out | Refused until question 16 is answered, audited, and counted in the reports |
| **Erased data lives on in a backup** | Two sets, an age bound of 30 days, and the runbook repeats erasures after a restore |
| **A standing opt-out moves recorded numbers** | It is off for every existing policy version, and a test recomputes every committed export's keys |
| **The SDK drifts from the API, or offers what a key cannot call** | `gen-sdk-check` in the `contract` job, and the pruned document held to the routers |
| **Cost.** A cloud resource, a paid call or a schedule slips in | No slice makes one, a test holds the workflows to no schedule, and 5.14 checks the phase |
| **Scope.** Eighteen slices | Question 20 lists the cuts, and 5.12 is conditional |

## Open questions for the product owner

The plan builds the default in the third column unless the product owner
answers otherwise.

| # | Question | Built meanwhile | Slice |
|---|---|---|---|
| 1 | An opt-out holds inside its window and lapses when new evidence opens a later one (11's question 16; ADR-0035 asks for a decision before any real use). Should it hold for the pair until a person lifts it? | No change, and nothing is built: 5.12 waits for a yes. The policy form and the installation guide state the limit. On a yes it is an option per policy version, and existing versions keep `window` | 5.12 |
| 2 | Where may copies of the six trained bundles (1.1 GB, on this laptop only) and of backups live? | A folder the owner names on this machine or on an external disk. Nothing is uploaded. A private GitHub release would hold the bundles at no cost and let CI repeat the trained models' runs | 5.0, 5.3, 5.6 |
| 3 | How many backups are kept, for how long, and should the tool encrypt them? | Two sets, none older than 30 days but the newest. Owner-only files on a volume that is itself encrypted. `--encrypt` exists and is off | 5.3, 5.11 |
| 4 | A limit at the proxy itself needs a paid WAF, or a Caddy build with `caddy-ratelimit`, which is not an official Caddy repository and has no release. Add one now? | No: it is decided with the load balancer (group b). Limits in the application meet L1: failed logins `10/m` per address and `5/5m` per account, anonymous endpoints per address | 5.4 |
| 5 | The web app's content security policy: a nonce on every page, which gives up the prerendered shell; Next's experimental `sri`, which keeps it; or a fixed policy that allows inline scripts? | The measurement decides, in that order: the nonce if the dashboard stays inside its 1.5 s budget, else `sri` if every journey passes under it, else the fixed policy | 5.4 |
| 6 | `renovate.json` exists and Renovate has never run on the repository. Install the Renovate app, or use GitHub's Dependabot? | Neither: both need the owner's account. Pins move by hand at each pre-flight until one is chosen | 5.5 |
| 7 | What should a scan block? | On a tag, a manual run and the nightly workflow: a high or critical finding that has a fix. On a push: a critical one, and a high one only when the push changed a Dockerfile or a lock file. An accepted finding needs a reason and an expiry date | 5.5 |
| 8 | The nightly workflow costs minutes on every run. Turn on a schedule? May CI fetch the pinned zero-shot model from the Hugging Face Hub (free, no account), run the training smoke test (torch's Linux build brings the CUDA libraries, several GB), and fetch the trained bundles from a private release? | No to all four. The workflow runs when someone starts it, repeats the baseline's runs and reports the rest as not run | 5.6 |
| 9 | The forward proxy is a new image (Squid), and the main worker loses its route out, so the zero-shot model is fetched on the host by `just fetch-models` and no longer on first start. Accept both? | Yes | 5.7 |
| 10 | May an organization send webhooks to any public `https` host, or only to hosts the operator listed? | Only listed hosts (`WEBHOOK_ALLOWED_HOSTS`). An empty list turns the feature off | 5.8a |
| 11 | What is in a webhook, and when is one sent? Should it name the customer by MID? | Only when a pair's current outcome changes. The decision's and the campaign's ids, the outcome and codes. No MID: the receiver reads the customer through the API | 5.8b, 5.10 |
| 12 | Single sign-on: who sets up the provider, who may sign in, and may an organization require it? | The operator sets one provider per deployment. Only a member or an invited person signs in, with an email the provider verified. An owner may require it for the organization. Providers chosen by each organization are not built | 5.9 |
| 13 | 03, 04 and 08 call MFA required for the admin and list it among the auth flows. It is not installed, and the roadmap's Phase 5 list does not name it. Build it now? | No. ADR-0041 records the admin without a second factor as a downgrade, with the fence and the limited login standing in, and the review packet lists it first. A provider's own second factor covers people who sign in through it | 5.4, 5.9, 5.14 |
| 14 | Drift: which thresholds, which periods, and who is told? | An index of 0.2 on scores; a fall of 10 points in agreement or a label's share, with an interval that excludes zero; at least 100 model-judged calls in each period; the last 7 days against the 28 before. Owners and admins by email, the audit trail, a webhook event | 5.10 |
| 15 | An erasure cannot empty free text in append-only rows: review, annotation, adjudication and merge notes. May it blank them, which changes ADR-0014's rule? | No. They stay, and every erasure reports how many there are | 5.11 |
| 16 | When a customer who opted out asks to be erased, should a keyed hash of the identifiers stay, so the stop still holds? And does customer master data need a retention rule of its own (09's question 16)? | Such a customer is not erased until this is answered: the request is refused and audited, and offboarding holds them back and stays unfinished. Otherwise erasure is on request only, with no automatic expiry | 5.11, 5.12 |
| 17 | Offboarding keeps the organization's row, its memberships and its audit trail, which names members by email. Is that right? Is "the operator's command only" right? | Yes to both | 5.11 |
| 18 | 06 names release-please. Keep it, or cut a release from a tag made by `just release`? Which version? | `just release`. The slice pushes `v0.5.0-rc.1`; `v0.5.0` is the owner's to push | 5.13b |
| 19 | The SDK: its name, the oldest Python it supports, its licence? | `intentguard-sdk`, Python 3.10, no licence file until publishing is decided | 5.13a |
| 20 | The plan is about 32.5 engineer-days, and the roadmap gives all of Phase 5 3-4 weeks. Accept it, or cut? Candidates: 5.9, 5.10, the proxy half of 5.7, `sso_required`, the SDK's written layer, 5.12 | Accept | all |
| 21 | Group (b): a region, a spending ceiling, which variant first, how long it lives, a domain, a registry, an index, who is paged, and who reviews the auth slice | Nothing is built until these are answered | after 5.14 |

## What the local subset leaves

- **Everything in group (b)**, with what is ready for it in that table: the
  cloud itself, a limit at the proxy, a paging service, publishing, and the
  nightly workflow's schedule and downloads.
- **A cache shared between API processes.** Throttles and allauth's limits
  count per process. One process runs today; the second one needs it.
- **Budgets in money for LLM providers**, and limits on the provider's side.
  The cap counts requests, now exactly.
- **MFA** (question 13) and **providers chosen by each organization**
  (question 12).
- **Webhooks to any public host** (question 10), and any event beyond the two.
- **Mailbox ingestion** (11's leftover). It needs a third system's stored
  credentials. `SecretBox` and the proxy are ready for it; the roadmap's
  Phase 5 list does not name it.
- **Larger models on rented compute.** `train` does not depend on the
  machine; it is a cost decision.
- **A role per tenant.** Row security here stops a forgotten filter, not
  arbitrary SQL as the runtime role.
- **Free text in append-only rows** (question 15), and the customers an
  erasure holds back (question 16).
- **`CODEOWNERS` and a required second reviewer.** Phase 0 and 06 list them;
  they need a second person.
- **Phase 6**, unchanged.

## Starting a slice

09's checklist applies unchanged: a fresh session per slice, the reads, the
pre-flight against merged `main`, the slice memory before code, tests first,
the build rules, the client, `just ci`, the journeys against the rebuilt
stack, the docs, and logical conventional commits with CI watched to green.
11's additions still hold. Phase 5 adds:

- **Pre-flight.**
  - `df -h /` against the disk table, and prune the build cache before a
    rebuild.
  - For 5.0: Phase 4 is closed at `e8cab47`, so nothing waits. The bundle
    copy exists and its checksums match, and the local database is dumped.
  - After 5.0: the host's `.env` names the runtime role and the owner role,
    and the first suite run passes `--create-db`.
  - From 5.0 on: the dev loop and the suite do not connect as a superuser,
    and say so themselves when they do.
  - For 5.7: the spike, before any Compose file changes.
  - Read the current documentation for the slice's facts (the table in this
    plan names the pages) and note any difference in the slice memory.
  - Migration and ADR numbers in this plan are settled here, as always.
- **No cloud, no paid call, no schedule.** A step that would need one is
  written down for group (b) and skipped. An opt-in run is asked for, never
  assumed.
- **A slice that adds a table** ships its policy in the same migration, its
  place in the data dictionary and its isolation cases.
- **A slice that adds a task or a command** gives the task its scope
  decorator and, where the command needs every row, its class attribute, and
  adds both to the tests that list them.
- **A slice that adds an outbound call** ships its host list, its client, its
  leak test and its line in the proxy's list.
- **A slice that adds a secret** says who holds it, extends the `docker`
  job's assertion and adds its line to the rotation runbook.
- **A slice that adds CI time** says how much in its progress-log row.
- **Journeys.** `just up-e2e` with the overlays the slice touched, and read
  the build output. From 5.4 on a tripped login limit clears by itself and
  no longer needs the api container restarted.
- **Docs.** The layers line when it changes (5.8a, 5.10, 5.11); the ADR range
  and the commands block in CLAUDE.md (`db-roles`, `backup`, `restore`,
  `up-tls`, `fetch-models`, `gen-sdk`, `release`); the tenancy and role rules
  there after 5.0 to 5.2; 04's tables and the data dictionary with every
  migration.
