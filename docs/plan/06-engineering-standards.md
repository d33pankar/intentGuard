# 06 - Engineering Standards

These apply from Phase 0 and are enforced by CI, not by convention. They fold
in the team's global rules: tests first, 80% coverage, immutability, small
files and functions, the security checklist, conventional commits, and no AI
attribution in commits or PRs.

## Definition of done (every PR)

- Tests written before the implementation; unit and integration, plus a
  Playwright journey for user-facing flows; coverage ≥ 80% on the changed
  package; every CI job green.
- Types clean (`mypy --strict`, `tsc --noEmit`), lint clean (ruff, Biome),
  import-linter contracts hold.
- Schema changes ship as a Django migration in the same PR;
  `makemigrations --check` passes; `docs/data-dictionary.md` is updated
  (`tests/integration/test_data_dictionary.py` fails when a table, view,
  trigger or function has no place in it).
- API changes regenerate the TypeScript client; the contract job passes;
  breaking changes are called out.
- Security checklist applied when the PR touches inputs, auth or stored data.
- An ADR when a decision changes an architecture rule.
- Conventional commit title, PR body with summary and test plan, no
  attribution trailers.

## Repository and git

- Trunk-based development: short-lived branches from `main`, squash merges,
  PR and green CI required.
- Conventional commits: `feat`, `fix`, `refactor`, `docs`, `test`, `chore`,
  `perf`, `ci`, with an optional scope (`feat(api): ...`, `fix(web): ...`).
- Releases cut by release-please from commit history; images tagged with the
  version and the commit SHA.
- `CODEOWNERS`: the accounts app, settings and `infra/` require a second
  reviewer.

## Python (`apps/api`)

- `src/` layout, one distribution `intentguard`. Django apps are the vertical
  slices; `domain/` and `scoring/` are framework-free packages and import no
  Django.
- Inside a slice: `api.py` (Ninja router) and `admin.py` are thin;
  `services.py` owns writes and transactions, `selectors.py` owns reads.
  Nothing else touches the ORM. Cross-slice calls go through services and
  selectors; foreign keys reference `"app.Model"` strings. A service write
  that spans rows (an organization and its owner's membership, a customer
  with its MID and identifiers) runs in `transaction.atomic()` and commits or
  rolls back whole. From slice 2.1 every service write does, because it
  writes its audit row in the same transaction: `audit.services.record`
  refuses to run outside one (ADR-0016), takes its actor from
  `orgs.context.audit_actor`, and its payload never holds a customer's
  personal data (`domain.audit.changes_between(..., pii=...)`). An update
  reads its row again under a row lock and computes the change set from that
  read, so overlapping writes never record a stale "before"; an update that
  changes nothing writes nothing and records nothing.
- ruff for formatting, linting and import order. Rule sets: `E F I B UP N
  ASYNC SIM RUF DJ S` (bandit, including `S608` for string-built SQL) and a
  curated `PL` subset. Line length 100. Docstrings on public functions.
- mypy strict with the django-stubs plugin and django-stubs-ext; migrations
  excluded; explicit `QuerySet[Model]` return types on selectors; no `Any` at
  a boundary; ports are `typing.Protocol`.
- Immutability: domain values are frozen dataclasses or Pydantic models with
  `frozen=True`; services return new objects; model instances are mutated only
  inside services. Append-only tables are never updated.
- Functions under 50 lines, files 200-400 lines (800 hard max), nesting no
  deeper than four levels.
- Errors: typed domain exceptions mapped to problem details by Ninja
  exception handlers in one place. No bare `except Exception` without logging
  and re-raising, except where a failure must not replace the outcome; such a
  handler reports the failure, in a log line or in what it returns, and
  carries on: a mail send (`AccountAdapter.send_mail`,
  `orgs/services.py::_send_invitation_email`; a backend's error may name the
  recipient, so the failure is logged by type and reply code, never
  rendered, and the request carries on), best-effort cleanup after a
  rollback (`communications/services.py::_discard_raw_object` logs
  `raw_object_orphaned`), the readiness check and the scorers' warm-up, which
  record the failure in their result (`core/health.py::readiness`,
  `scoring/registry.py::warm`), and resolving a request's route for its log
  line (`core/request_logging.py`), which then withholds the path. Messages never include internals or submitted
  personal data (a phone number, an email address, a name, transcript text).
  A unique-constraint race is caught by constraint name
  (`core/db.py::violated_constraint`) outside the atomic block that failed,
  and answered as the check it slipped past would have answered (resolve
  once more, return the stored row, or refuse with the same 409); it never
  becomes a 500, and any other `IntegrityError` propagates. A check no
  constraint expresses runs under a row lock (the invitation row while it is
  accepted, the organization row while owners are counted and while an
  invitation supersedes the address's pending ones). A lock is `FOR
  NO KEY UPDATE` (`select_for_update(no_key=True)`) when its holder may wait
  on a request that inserts rows referencing the locked one: Django makes
  every foreign key `DEFERRABLE INITIALLY DEFERRED`, and Postgres checks it
  at commit with `FOR KEY SHARE` on the referenced row, which `FOR UPDATE`
  blocks. `allocate_mid` held the organization `FOR UPDATE` while it waited
  on a concurrent identifier add, whose commit waited on the organization: a
  deadlock (SQLSTATE 40P01), answered 500. A `select_for_update()` on a
  queryset with `select_related` names `of=("self",)`: `FOR UPDATE` without
  `OF` locks every joined row too (the worker held a communication's customer
  without meaning to). Every writer of a decision version takes one customer
  lock, the effective customer's, through
  `decisions.services.lock_effective_customer` (ADR-0017).
- Configuration: settings split into base/dev/test/prod, values from the
  environment, required secrets fail at import; `manage.py check --deploy`
  passes against the production settings in CI; `.env.example` maintained.
- Database access: ORM querysets only; `.raw()` and `RunSQL` take parameters,
  never formatted strings; every tenant model uses the org-scoped manager and
  every selector starts with `.for_org(org)`, a convention the manager does
  not enforce, so `tests/api/test_org_isolation.py` checks every list,
  detail and dashboard endpoint over tenant data against a second
  organization (`tests/api/test_org_list_permissions.py` the
  pending-invitation and API-key lists);
  `select_related` / `prefetch_related` reviewed on list endpoints (a
  query-count check on the dashboard endpoints is planned for the nightly
  job, Phase 5).
- Migrations: `makemigrations`, then hand-review. Expand-and-contract for
  breaking changes. Data migrations are `RunPython` with a reverse and are
  idempotent. Views, triggers and trigger functions are `RunSQL` with reverse
  SQL; append-only tables get a row trigger, not a privilege revoke
  (ADR-0014). A merged migration is never edited; squash once a year. CI
  applies all migrations to an empty database, unapplies `orgs` and every
  migration that depends on it (`migrate orgs zero`), and applies them again.
- Async: write paths are synchronous services. `async def` views only for
  long-poll, SSE and outbound fan-out; cross the boundary once per call with
  `sync_to_async`; `CONN_MAX_AGE = 0` under ASGI with psycopg pooling;
  `DJANGO_ALLOW_ASYNC_UNSAFE` is never set.
- Jobs: idempotent, keyed by entity id; retries with backoff; dead-letter
  after exhaustion; periodic tasks hold a queueing lock so runs never
  overlap; a task never caches model state outside the registry.
- Admin: every model registered with `list_display`, search and org filters;
  append-only models read-only, inlines included (the policy versions on a
  campaign's page); data that only a service may write is read-only too,
  and a page never writes it back (customer identifiers, which
  `customers.services` normalizes and positions, show read-only on the
  customer's page; an organization's `mid_sequence`, which only
  `allocate_mid` advances, is read-only, and an existing organization saves
  only the fields staff changed on the page, compared with the values it
  loaded (`show_hidden_initial`), so a setting changed through the API
  meanwhile is kept; memberships, whose roles change only
  through `orgs.services`, are read-only inline and on their own page; a
  customer's MID and organization, a product's organization, a campaign's
  organization and product, an invitation's organization, email, role and
  expiry, and an API key's organization and scopes are read-only, and
  customers, products, campaigns and organizations are never added in the
  admin). Organizations are never deleted: their audit events keep them
  (`PROTECT`, ADR-0016). Admin edits write no audit events; Django's
  `LogEntry` records them. Text fields obey the org's
  masking and retention rules; no admin action triggers scoring or contact.
  Deleting a user or a campaign that history points at shows the admin's
  "Cannot delete" page (`PROTECT`, ADR-0014): deactivate the user or archive
  the campaign instead.
- Logging: structlog with bound ids; never log communication text, raw
  identifiers or secrets. A database error is logged by type, SQLSTATE and
  constraint name with its frames, never by its message, whose `DETAIL` line
  repeats the failing values; `communications_communication.error` stores
  the same fields. Both come from `core/db.py` (`database_error_fields`,
  `database_error_summary`). A mail backend's error may name the recipient
  (smtplib's refusals, Django's address checks, an API provider's reply), so
  a failed email is logged by type and reply code (`core/mail.py::smtp_code`):
  `invitation_email_failed`, and `account_email_failed` from
  `AccountAdapter.send_mail`, which catches whatever the backend raises
  while sending, not while rendering, and lets allauth's request finish as
  if the mail had gone out. The shared formatter
  (`config/logging.py::render_exception`) withholds the message of every
  database and SMTP error (`is_withheld`) in every rendered traceback, for
  every logger that reaches the root handler (Procrastinate,
  `django.request`, and uvicorn's `uvicorn` and `uvicorn.error`, which
  `configure_logging` routes there), so new logging stays on it: no
  `dict_tracebacks`, no rich tracebacks that show local variables. Loggers
  that write values or credentials at DEBUG, `django.db.backends` (every
  statement with its parameters under `DEBUG=True`), `django.template` (a
  failed variable with the whole context) and `botocore` (each signed
  request with its headers, a temporary credential's session token among
  them), stay at INFO, or `LOG_LEVEL` if higher (`VALUE_LOGGERS`).
- The database server's log follows the same rule, since the application
  cannot withhold what Postgres writes. Every Postgres whose log is kept
  runs with `log_error_verbosity=terse` and `log_min_error_statement=panic`,
  so a failed statement is logged by its error line, which names the
  constraint, without `DETAIL` or the statement and its values: Compose's
  `db` today (the `e2e` job uploads its log on every run), the deployed
  database's parameter group in Phase 5. CI's `api` job keeps the defaults
  in its Postgres service container, whose log GitHub's runner prints into
  the job log at teardown; it holds only the suite's synthetic data.
- Request logs: a line about a request carries its method and path, never
  the query string, where a customer search sends a phone, email or name,
  and a secret path parameter (named `token`, `key`, `secret` or
  `password`, or ending in one after an underscore) shows as its name
  (ADR-0015). `core/request_logging.py` rewrites django-structlog's
  `request_started`, `request_finished` and `request_failed` lines, the
  formatter does the same to Django's own 4xx and 5xx lines, and any other
  log field that names a request's path takes `logged_path(request)`. A
  path whose resolution fails other than by matching no route shows as
  `(path withheld)`; one that no route matches is logged as it is, so a
  secret never belongs in a URL. uvicorn's
  access log prints the full target, so it is off (`--no-access-log` in the
  image, Compose and `just dev-api`); `request_finished` already records
  every request with its status. `next dev` prints every request that
  matches a route with its full URL, so `next.config.ts` turns that log off
  too (`logging.incomingRequests: false`); the standalone server in the web
  image logs no requests.
- Traces follow the same rules (`config/telemetry.py`). Its tracer provider
  wraps every SDK tracer and span. When a database or SMTP error is
  anywhere in an exception's chain, the exception event carries the
  traceback `render_exception` logs, and that error's message is replaced
  by its SQLSTATE and constraint, or its reply code, there and in the span
  status. URL attributes (`http.url`, `http.target`, `url.full`) keep the
  path without the query or fragment, `url.query` is dropped, and a secret
  path parameter shows as its name in those and in `url.path`.
  Instrumentation is added in
  `instrument()`, on that provider. Header capture
  (`OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_*`) is not filtered and stays
  off; metrics need the same rules before any is exported.
- Log-leak tests are mandatory, run on every scoring change and cover each
  new code path. Each also asserts that the lines it searches were
  captured, so it cannot pass on empty output; the scoring path's run a
  real job through the worker (`tests/integration/test_worker.py`). They
  capture with the `rendered_logs` fixture (`tests/conftest.py`), which
  renders every record at every level through the configured formatter
  while its exception is still being handled.
  `caplog` cannot vouch for the logs: a structlog record reaches it without
  its exception (the event holds `exc_info=True`), and `caplog.text` renders
  a stdlib logger's traceback the stdlib way, not as `render_exception`
  does. Span tests export to the SDK's `InMemorySpanExporter`
  (`tests/unit/test_span_privacy.py`, and `tests/integration/test_telemetry.py`
  through the real Django and psycopg instrumentation).
- Tests: pytest with pytest-django (`--reuse-db`), real Postgres 18
  (testcontainers locally, service container in CI; the suite connects as
  the schema owner `intentguard_owner`, which `tests/conftest.py` holds to be
  neither a superuser nor `BYPASSRLS`, ADR-0038), factory_boy factories,
  hypothesis for normalizers and extractors, Ninja's test client for API
  tests. No SQLite anywhere. No network in unit tests. Model weights are
  stubbed in unit tests; every run reproduces the baseline's published
  test-split numbers (`tests/unit/test_benchmark_harness.py`). The
  real-model tests are opt-in (`IG_TEST_REAL_MODELS=1`) until the nightly
  job, planned for Phase 5, runs them and the benchmark. Deferred constraint
  triggers (EC4b, ADR-0019) check at commit, and pytest-django's teardown
  runs `check_constraints()`, so a test never inserts a human decision
  version or a review directly: it goes through `record_review`. A test that
  asserts such a refusal runs `SET CONSTRAINTS ALL IMMEDIATE` inside
  `pytest.raises(IntegrityError)` and a `transaction.atomic()` savepoint; a
  hypothesis example that writes rows runs it before it rolls its savepoint
  back, so the database, not only Python, checks each example.
- Research code under `experiments/` imports `intentguard.domain` and
  `intentguard.scoring` only, writes an `experiment_runs` row for every run
  (through a management command), and never tunes on the test split.

## TypeScript (`apps/web`, `packages/api-client`)

- TypeScript strict with `noUncheckedIndexedAccess`; Biome in CI; no `any`;
  npm workspaces with one `package-lock.json`.
- The generated client is the only way to call the API. No hand-written
  `fetch` to `/api`. Server Components go through the `server-only` wrapper;
  client mutations attach the CSRF header automatically in the client
  wrapper.
- Forms use react-hook-form with Zod schemas that mirror the Pydantic ones.
- shadcn components live in `components/ui`; feature components are
  colocated with their route; files under 300 lines; business logic in hooks
  and services, not in components.
- `'use cache'` only for catalogue-type data; user data is fetched per
  request. After a mutation, `invalidateAfter` (`lib/api/invalidate.ts`)
  invalidates every list the write leaves stale; a new kind of write
  registers its lists there. Query keys carry no user or organization, so
  the query cache is cleared when either changes: login, logout, org switch,
  creating an organization, accepting an invitation, removing yourself from
  one.
- Accessibility: Radix primitives, keyboard navigation, axe checks in the
  Playwright suite.
- Security: no `dangerouslySetInnerHTML`; CSP and security headers set in
  `proxy.ts`; no tokens in `localStorage`; cookies are httpOnly.
- Tests: Vitest with Testing Library for components and hooks; Playwright
  journeys against the Compose stack; flaky tests are quarantined and fixed,
  not retried indefinitely.

## API contract

- Prefix `/api/v1`. Only additive changes inside v1; breaking changes open
  `/api/v2` with a deprecation window (Ninja versioned API instances).
- Envelope `{ success, data, error, meta }`; `error` uses RFC 9457 fields with
  a documented, stable set of `code` values.
- Cursor pagination (`core/pagination.py`: keyset on `created_at desc, id
  desc`, opaque base64 cursor, default 50, maximum 200), whitelisted sort
  fields, filters as query parameters. A page is `data.items` plus
  `data.next_cursor` (today `customers_list`, `communications_list`,
  `decisions_list` and `dashboard_results`; the other lists return a plain
  array); `meta.next_cursor` is in the envelope but unused.
- Ninja conventions: non-200 responses return `Status(code, body)`, never a
  `(code, body)` tuple (deprecated in Ninja 1.7). A `Schema` is re-validated
  from its own attributes whenever it is nested or returned, so it must
  validate identically from an ORM row and from a schema instance: expose
  model `@property` accessors (`CustomerIdentifier.value`,
  `IdentityConflict.candidate_mids`) instead of `resolve_*` methods that reach
  into ORM-only attributes, and hand ORM objects to schemas rather than nesting
  already-built schema instances.
- Creates that integrators retry are idempotent through an `idempotency_key`
  body field and natural keys (`interaction_ref` on the channel), not an
  `Idempotency-Key` header. A replay returns the stored record with 200, also
  after the state it was first checked against has changed, and so does a
  concurrent duplicate. `409` for conflicts; `422` for validation with
  `fields[]`; `429` with `Retry-After` and code `rate_limited`. Every
  endpoint added from slice 2.1 on takes
  `throttle=[ActorRateThrottle("read" | "write" | "export")]`
  (`core/throttling.py`): per organization and member or key, at the rates in
  `settings.THROTTLE_RATES`, counted in the per-process `throttle` cache (a
  shared cache is Phase 5). It counts only callers that auth has named; an
  endpoint open to anonymous callers needs a throttle of its own.
- Size limits: an uploaded `.txt` transcript is at most 200 KiB
  (`MAX_UPLOAD_BYTES`) and strict UTF-8, and any transcript, uploaded or sent
  as JSON, at most 200,000 characters (`MAX_TRANSCRIPT_CHARS`). Both are
  fixed constants in `communications/services.py`, the same for every
  organization. Batch uploads (Phase 3): 50 MiB or 10,000 records.
- OpenAPI exported on every build; the contract job fails when the committed
  client is stale. `oasdiff` is not wired in yet; until it is, reviewers
  check that every v1 change is additive.

## Security checklist

For any PR touching inputs, authentication, authorization or stored data:

- [ ] No secrets in code; `.env.example` updated; gitleaks passes
- [ ] Inputs validated at the boundary (Pydantic, Zod); file type, size and
      encoding checked; the admin is read-only for data whose checks live
      in a service (customer identifiers, an organization's MID counter,
      memberships)
- [ ] Queries through the ORM or parameterized; identifiers never interpolated
- [ ] Output escaping (React defaults) and CSP; no raw HTML rendering
- [ ] CSRF: Django middleware on, token header sent by the client wrapper;
      every Ninja view is `csrf_exempt` at the middleware, so session auth
      (`core/auth.py::SessionAuth`) checks CSRF on every request that
      carries the session cookie, whatever else it carries, and steps aside
      without one; the one public write that changes the session,
      `POST /invitations/accept`, checks it itself; API-key requests and the
      read-only public lookup need none, and a new write that accepts API
      keys joins `KEY_WRITES` in `tests/api/test_api_key_csrf.py`
- [ ] Authorization enforced in the service layer with a test per role and
      for API keys; the pending-invitation list requires `members.manage`
      and the API-key list `api_keys.manage`, which no key holds; the member
      list and the other reads are open to every member and to every key of
      the organization whatever its scopes, which gate writes only
      (`org.view` is not enforced on reads; see 09, 2.0's "Left open")
- [ ] Throttling applied to new endpoints
- [ ] Errors do not leak stack traces, SQL, internal identifiers or the
      personal data submitted
- [ ] Secrets (tokens, keys, passwords) travel in request bodies or headers,
      never in a URL's path or query string (ADR-0015)
- [ ] Logs and trace spans free of transcript text, raw identifiers, query
      strings and secrets: new loggers reach the root handler, new
      instrumentation goes through `instrument()`, and the leak test reads
      `rendered_logs` and asserts that the lines it searches were captured
- [ ] `manage.py check --deploy` clean; dependencies scanned (`pip-audit`,
      `npm audit`); images scanned (trivy, once the Phase 5 scan exists)
- [ ] Customer text and model output treated as untrusted data, never as
      instructions

## CI pipeline (GitHub Actions)

| Job | Steps |
|---|---|
| `api` | `uv sync --locked`; the database roles made in the Postgres 18 service container (`infra/postgres/roles.sql`, run twice: it is idempotent; ADR-0038); ruff check and format check; mypy; import-linter; `manage.py makemigrations --check --dry-run`; `manage.py check --deploy` with production settings; pytest-django against the service with the coverage gate, connecting as the schema owner `intentguard_owner` (`OWNER_DATABASE_URL`), never a superuser; migrate an empty database to head, unapply `orgs` and its dependents (`migrate orgs zero`), and migrate again, as the owner (no migration needs a superuser); then the runtime role `intentguard_app` runs `check_database_role` and `bootstrap` on the migrated database |
| `web` | `npm ci`; Biome; `tsc --noEmit`; Vitest; `next build` |
| `contract` | `manage.py export_openapi`, regenerate the client, `git diff --exit-code -- packages/api-client`. No `oasdiff` yet: reviewers check that v1 changes are additive |
| `e2e` | `docker compose up` (db, api, worker, web), the api and the workers connecting as the runtime role, so every journey passing shows the product needs data privileges only; Playwright; the Compose log and the HTML report uploaded on every run, traces and screenshots on failure |
| `docker` | validate both Compose files, and that the LocalStack overlay moves `api` and `worker` to S3; assert on the rendered Compose files that `migrate` names the owner role, the api and the three workers the runtime role, and no service but `db` the superuser; build both images with the GitHub Actions layer cache, without pushing, and run the api image's `check_database_role` against a new `db` volume with the runtime role's URL (it passes) and the superuser's (it fails). Planned for Phase 5, not running yet: a trivy scan of the images |
| `security` | gitleaks, `pip-audit`, `npm audit` |
| `nightly` | Planned for Phase 5; there is no nightly workflow yet. It is to run the real-model scoring test, the benchmark eval on the test split with the numbers posted to the run summary, and a query-count check on the dashboard endpoints |

Required checks on `main`: `api`, `web`, `contract`, `e2e`, `docker`,
`security`.

## Documentation

- ADRs in `docs/adr/` (MADR format), numbered, superseded rather than
  deleted.
- `docs/architecture.md` carries the current Mermaid diagrams.
- `docs/data-dictionary.md` changes in the same PR as the migration.
- `docs/runbooks/`: deploy, roll back, restore a backup, rotate secrets, purge
  an organization's data.
- Three READMEs: root (working stack in five minutes), `apps/api`, `apps/web`.
- `experiments/README.md` explains how to reproduce every number that appears
  in the thesis.

## Performance budgets (measured in Phase 3 load tests)

| Metric | Budget | Measured locally, 2026-11-21 |
|---|---|---|
| Read endpoints, p95 at 50 requests/s on the Compose stack | < 200 ms | 47.7 ms |
| Baseline scoring in the worker, p95 per communication | < 300 ms | 50.3 ms |
| Zero-shot ONNX scoring on 4 vCPU, p95 | < 2 s | 922 ms (worker capped at 4 CPUs) |
| Dashboard first render on the Compose stack | < 1.5 s | 449 ms (slowest of 10) |
| Batch of 1,000 records end to end, one worker, baseline model | < 10 min | 21.8 s |

All five were met on an Apple M4 laptop (one run each, telemetry on, other load on the
host).
`experiments/h4/local/README.md` has the conditions, the per-run files and the
caveats (slice 3.4). The AWS runs of Phase 5 measure the same budgets again.
