# ADR-0015: Privacy in logs, traces and URLs

Status: accepted · Date: 2026-10-31

## Context
Transcript text, phone numbers, email addresses, names, addresses and
secrets must never reach logs or traces (06). Slice 2.0 found that they
did, without any code logging them on purpose, and that the leak tests
could not tell:

- A database error's message repeats the values that failed: Postgres'
  `DETAIL` line quotes the conflicting key or the whole failing row.
  structlog rendered it in every logged traceback, the worker copied it
  into `communications_communication.error`, which the API returns, and the
  OpenTelemetry SDK writes it into a span's exception event and status the
  moment the exception is recorded, before any exporter sees the span.
- An SMTP error names the recipient in its message and args. allauth's
  emails (password reset, email verification) answered 500 when the mail
  transport failed, and the rendered error carried the address into the
  logs. So did an address that Django's SMTP backend refuses before it hands
  the mail to the server: an ASCII control character in a quoted local
  part, which allauth accepts, gets a `ValueError` that repeats the address.
- Request log lines, uvicorn's access log and span URL attributes carried
  the whole request target. A customer search sends a phone, email or name
  in its query string (`GET /api/v1/customers?q=…`), and Phase 1's
  invitation routes carried their token, a credential, in the path. Next's
  dev server printed the web app's URLs whole, the invitation token and
  allauth's keys in the emailed links included.
- uvicorn's loggers had handlers of their own, so an exception that escaped
  the app was printed without the project's formatter.
- Leak tests read `caplog`, which cannot vouch for the logs: a structlog
  record reaches it holding `exc_info=True` instead of the exception, and it
  renders a stdlib traceback the stdlib way. Such a test passes with the
  leak in place.

## Decision
- **A database or SMTP error's message is never rendered.** The formatter on
  the root handler (`config/logging.py::render_exception`) prints a
  traceback as Python does, except that each database error in its chain
  (causes, contexts, members of exception groups) shows its type, SQLSTATE
  and constraint, then `(message withheld)`, and each SMTP error
  (`smtplib.SMTPException`, whose message and args name the recipient) its
  type and reply code (`SMTP reply 550 (message withheld)`). That covers
  every logger that reaches the root handler: ours, Django's,
  django-structlog's, Procrastinate's and uvicorn's (`configure_logging`
  empties the handlers of `uvicorn` and `uvicorn.error` and makes them
  propagate). New logging stays on that handler: no `dict_tracebacks`, no
  rich tracebacks with local variables.
- **Code that logs or stores a database error uses `core/db.py`.** A log
  line carries `database_error_fields` (type, SQLSTATE, constraint) and the
  frames; a stored error carries `database_error_summary`
  (`worker/tasks.py::safe_error` writes `communications_communication.error`).
  Both read the driver error the exception was raised from, never one it was
  raised while handling. A failed email is logged by its type and reply
  code alone, since a mail backend's error may quote the recipient
  (smtplib's refusals, Django's address checks, an API provider's reply):
  `invitation_email_failed` and `account_email_failed` log `error_type` and
  `smtp_code` (`core/mail.py`). allauth sends its emails (password reset,
  the mail to an address no account has, email verification) through
  `accounts/adapter.py::AccountAdapter.send_mail`, which renders them as
  allauth does, catches whatever the mail backend raises while sending, logs
  it that way and lets the request finish as if the mail had gone out. A
  mail that fails to render still fails the request.
- **A request is shown as its method and path, without the query string,
  and a secret path parameter as its name.** A parameter is secret when it
  is named `token`, `key`, `secret` or `password`, or its name ends in one
  of them after an underscore (`reset_token`, but not `api_key_id`). The
  route the path resolves to says which text that is. No route takes a
  secret in its path, because secrets travel in bodies or headers (below);
  the masking guards any route that breaks that rule.
  `core/request_logging.py` rewrites django-structlog's `request_started`,
  `request_finished` and `request_failed` lines (a route taking
  `<share_token>` would log `GET /shares/{share_token}`), the formatter does
  the same to Django's own 4xx and 5xx lines about a resolved route
  (`Not Found: …`), and a log field that names a request's path
  (`unhandled_api_error`'s `path`) takes it from `logged_path(request)`. A
  path whose resolution fails other than by matching no route, or whose
  secret a converter changed, shows as `(path withheld)`. uvicorn's access
  log prints the whole target, so it is off: `--no-access-log` in the image,
  in Compose and in `just dev-api`. `request_finished` records every request
  instead. Next's dev server prints every request that matches a route with
  its full URL, so `next.config.ts` turns that log off too
  (`logging.incomingRequests: false`); the standalone server in the web
  image logs no requests.
- **Spans are redacted before the SDK records them.** The tracer provider
  (`config/telemetry.py::PrivateTracerProvider`) wraps every tracer and span
  through the public API and patches nothing in the SDK or the
  instrumentations. URL attributes (`http.url`, `http.target`, `url.full`)
  keep their path without the query or fragment and show a secret parameter
  by its name, as `url.path` does; `url.query` is dropped. When a database
  or SMTP error is anywhere in an exception's chain, the exception event
  carries the traceback the logs show, and the error's message becomes what
  the database said or the SMTP reply code, there and in the span status.
  Instrumentation is added on that provider, in `instrument()`.
- **Secrets travel in request bodies or headers, never in URLs.** The
  invitation token goes in the body of `POST /api/v1/invitations/lookup` and
  `POST /api/v1/invitations/accept`, and an API key in the `Authorization`
  header. Phase 1's routes with the token in the path are removed, not kept
  deprecated: v1 has no release yet, so no client depends on them. Masking
  is the backstop for a route that breaks this rule, not the rule.
- **Leak tests read what the formatter writes.** The `rendered_logs` fixture
  (`tests/conftest.py`) renders every record, at every level, through the
  configured formatter while its exception is still being handled. A leak
  test also checks that the line it searches was captured, so it cannot
  pass on empty output. Span tests export to the SDK's `InMemorySpanExporter`:
  `tests/unit/test_span_privacy.py`, and `tests/integration/test_telemetry.py`
  through the real Django and psycopg instrumentation.

## Consequences
A database error in a log, a span or a stored error shows its frames,
SQLSTATE and constraint. That is enough to tell a race from a broken
migration, but never shows the values: reproducing one needs the data, not
the log.

A failed email looks sent to whoever asked for it: a password reset, the
mail to an unknown address and a new address's verification get the answer
a delivered mail gets, and only `account_email_failed` or
`invitation_email_failed` (error type and reply code) tells an operator.
The recipient is in the mail server's log, if the mail reached it, not
ours.

The formatter withholds only what the application logs. Postgres writes a
failed statement's `DETAIL` and the statement itself, values included, to
its own log, so every Postgres whose log is kept runs with
`log_error_verbosity=terse` and `log_min_error_statement=panic`, which keep
the error line, the constraint's name included, and drop the rest:
Compose's `db` service now, the deployed database's parameter group in
Phase 5. CI's `api` job keeps the defaults in its Postgres service
container, whose log GitHub's runner prints into the job log at teardown;
it holds only the suite's synthetic data. A value Postgres puts in the
error line itself (`invalid input syntax for type uuid: "…"`) still reaches
its log, one more reason a request's values are validated before they
reach a query. Django's own loggers write values at DEBUG: the debug cursor
logs every statement with its parameters under `DEBUG=True`, and the
template engine logs a variable it fails to resolve with an exception that
repeats the whole context (a password-reset mail's link). botocore logs
each signed request at DEBUG, its canonical form (`botocore.auth`) and its
headers (`botocore.endpoint`), the session token of temporary credentials
among them. `configure_logging` keeps `django.db.backends`,
`django.template` and `botocore` at INFO, or `LOG_LEVEL` if higher
(`config/logging.py::VALUE_LOGGERS`), so `LOG_LEVEL=DEBUG` prints none of
them.

Masking needs a resolved route. A secret in a path that no route matches
(a token sent to `/api/v1/invitations/<token>`, where Phase 1 took it) is
logged as it is, and proxies, CDNs and browser history see whatever URL a
client sends. That is why credentials stay out of URLs altogether. The
invitation email still links to `/signup?token=…`, so the token remains in
the web app's URL, its browser history and the `Referer` of the signup
page's own requests; allauth's verification and password-reset emails do
the same with their key (`/account/verify-email/<key>`,
`/account/password/reset/key/<key>`). Next's dev server would print each of
them with its request line, which is why that log is off (above), but it
still records every request's full URL in its trace file
(`apps/web/.next/dev/trace`, gitignored; deleting `.next` clears it).
Compose's Caddy writes no access log, yet its default logger records a
request's full URI and its `Referer` when it fails to proxy it (a 502 while
`web` or `api` restarts), so `docker compose logs` and CI's `compose.log`
can hold them; a proxy writing combined logs would too.

The rules cover what runs today. Captured headers
(`OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_*`) and metric attributes are
not filtered, so header capture and metrics stay off until they are:
Django's request-duration histogram can carry the raw `http.target` when no
route matched. Under uvicorn the Django instrumentation records no request
spans until `opentelemetry-instrumentation-asgi` is installed, and the
worker starts no telemetry; both would get these rules from the same
provider. Slice 2.0 in `docs/plan/09-phase-2-plan.md` keeps these open.
