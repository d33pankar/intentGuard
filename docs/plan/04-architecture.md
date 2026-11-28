# 04 - Architecture

## System context

```mermaid
flowchart LR
  B[Browser] -->|same origin| P[Reverse proxy<br/>Caddy local · ALB on AWS]
  I[Integrations<br/>SDK, batch drops] -->|API key| P
  P -->|/*| W[Next.js 16<br/>SSR + thin BFF]
  P -->|/api/* and /internal/*| A[Django + Ninja API<br/>+ admin]
  W -->|server-to-server<br/>cookie forwarded| A
  A --> DB[(PostgreSQL 18<br/>data + job queue)]
  A --> OS[(Object storage<br/>S3, LocalStack locally)]
  K[Worker<br/>same Python package] --> DB
  K --> OS
  K --> M[Model artifacts]
  A -.-> O[OTel collector]
  K -.-> O
  W -.-> O
  O --> L[Logfire or Grafana]
```

| Component | Responsibility | Scales by |
|---|---|---|
| `web` | Render pages, forward the session cookie, client interactivity. No database access, no business rules. | Replicas |
| `api` | Django on ASGI: auth, validation, identity resolution, persistence, enqueueing, read models, the internal admin. Stateless. Never loads model weights. | Replicas |
| `worker` | Procrastinate consumer in the same package: scoring, batch parsing, retention purge, rollups. Loads models at start. Runs the periodic scheduler. | Replicas + concurrency |
| `db` | Single source of truth for data and job state. | Vertical, then read replicas |
| object storage | Raw uploads, batch files, model artifacts, eval reports. | - |

One origin in every environment: `/api/*` and `/internal/*` route to Django,
everything else to Next.js. Locally, on the test server and on EC2 that is
Caddy; on ECS it is the ALB. In `next dev`, and only there, `rewrites()` in
`next.config.ts` emulate it: a built web server passes nothing on to the API,
so the proxy is the one way to it. Cookies therefore work without CORS and
the browser never sees the API hostname.

The proxy is also where a request gets its client (ADR-0040,
`infra/docker/Caddyfile`):

- **The client's address.** A forwarding header counts only from a peer with
  a private address (one of our own proxies), and `X-Forwarded-For` is read
  from the right. `TRUSTED_EDGE=cloudflare` reads `CF-Connecting-IP` and
  `CF-Visitor` instead, once Cloudflare's tunnel is the one way in. Caddy
  writes the answer into `X-Real-IP`, over whatever was sent, and the API
  reads that header alone (`TRUSTED_CLIENT_IP_HEADER`, which feeds allauth's
  limits; `core/client.py` for log lines). A request without it is refused
  where an address is needed. Failed logins are limited for that address (ten
  a minute) and for the account (five in five minutes, from anywhere).
- **The admin's fence.** Everything under `/internal/` but the static files
  is served to an address in `ADMIN_ALLOWED_CIDRS` (private ranges by
  default), never to a request a proxy passed on for a private address, and
  to a private client only when it asked for this machine by name. Everyone
  else gets a 404. So the admin answers `localhost` on the machine and
  through an SSH tunnel to Caddy's port, and nothing that came through a
  proxy.
- **Paths.** A request whose path has a `.` or `..` segment or a backslash is
  refused (400): Caddy matches the cleaned path and Django routes the written
  one.
- **Response headers.** Caddy writes `X-Content-Type-Options`,
  `Referrer-Policy`, `Cross-Origin-Opener-Policy` and `Permissions-Policy`
  over every answer, the web app's pages included, in the values Django
  sends, and drops `Server` and `X-Powered-By`. `X-Frame-Options` is set only
  where the upstream gave none (the admin frames two of its own views), and
  `Strict-Transport-Security` on the web app's answers when a proxy of ours
  says the visitor came over https; Django's own answers keep Django's. A
  request has ten seconds for its headers and ten minutes in all; nothing
  limits writing, so an event stream lives. The content security policy is
  still Django's report-only one (slice 5.4).

## Repository layout

```
intentguard/
├── apps/
│   ├── api/                         # Python: Django + Ninja API, worker, management commands; one package, one image
│   │   ├── pyproject.toml
│   │   ├── manage.py
│   │   ├── src/intentguard/
│   │   │   ├── config/              # settings/ (base, dev, test, prod), asgi.py, urls.py, logging, telemetry
│   │   │   ├── domain/              # pure rules, no Django imports: labels, decision policy, identity rules,
│   │   │   │                        #   text normalization, header extraction, speaker turns, signals,
│   │   │   │                        #   emails (`email_text`, `html_text`) and feedback forms (`feedback`)
│   │   │   ├── scoring/             # Scorer protocol, guards, registry, baseline, zeroshot, llm (opt),
│   │   │   │                        #   calibration, artifact store, bundles (tfidf, onnx_classifier);
│   │   │   │                        #   training/ (the `train` group, lazily: tfidf, setfit, finetune);
│   │   │   │                        #   no Django imports
│   │   │   ├── core/                # shared Django app: base models, org-scoped managers, errors, envelope,
│   │   │   │                        #   pagination, auth classes, management commands; the tenancy scope
│   │   │   │                        #   (tenancy.py, task_scope.py, command_scope.py; migrations/0001-0002:
│   │   │   │                        #   the two functions the row-security policies read, ADR-0039)
│   │   │   ├── accounts/  orgs/  catalog/ (products, campaigns, policies)  # Django apps are the vertical
│   │   │   ├── customers/  contacts/  modelregistry/                      #   slices; each has models.py,
│   │   │   ├── communications/ (communications, assessments, batches)  decisions/  reviews/  # admin.py,
│   │   │   ├── dashboard/  datasets/  experiments/  exports/    #   api.py, schemas.py, services.py,
│   │   │   │                        #   selectors.py, migrations/
│   │   │   ├── api/                 # NinjaAPI instance: versioning, auth, error handlers, router registration
│   │   │   ├── cli/                 # management commands (bootstrap, eval, export_openapi, seed_demo, …)
│   │   │   │                        #   and demo/ (invented credit-card calls for `just seed-demo`)
│   │   │   └── worker/              # Procrastinate tasks (tasks.py), periodic schedules; `manage.py scoring_worker`
│   │   └── tests/                   # unit/ integration/ api/  (Postgres via testcontainers or CI service)
│   └── web/                         # Next.js 16
│       ├── src/app/                 # (public)/login · (app)/dashboard, ingest, communications/[id],
│       │                            #   review, customers/[mid], batches, models, settings
│       ├── src/components/          # ui/ (shadcn) and feature components
│       ├── src/lib/api/             # server + client wrappers over the generated client
│       ├── src/lib/env.ts
│       ├── proxy.ts
│       ├── e2e/                     # Playwright
│       └── next.config.ts
├── packages/
│   ├── api-client/                  # generated TypeScript client (hey-api), consumed by apps/web
│   └── sdk-python/                  # Phase 5: generated Python SDK
├── datasets/                        # frozen benchmark, unchanged
├── experiments/                     # research configs, scripts, results, the thesis-number index (thesis_numbers.py)
├── infra/
│   ├── docker/                      # Dockerfiles
│   ├── compose.yaml
│   └── terraform/                   # Phase 5
├── docs/                            # plan/, adr/, architecture.md, data-dictionary.md, runbooks/
├── .github/workflows/
├── pyproject.toml                   # uv workspace root
├── package.json                     # npm workspaces: apps/web, packages/*
├── justfile
└── README.md
```

Layering, enforced by import-linter contracts in CI:

```
domain, scoring   -> nothing internal, and no Django
core              -> domain
<slice app>       -> domain, scoring, core; another slice only through its services/selectors
                     (foreign keys reference models as "app.Model" strings)
api, worker       -> slices
```

Inside a slice: `api.py` (Ninja router) and `admin.py` call `services.py`
(writes) and `selectors.py` (reads); neither touches the ORM directly. This
is the HackSoft-style Django layout and keeps views thin and testable.

`domain` and `scoring` are importable by the research scripts in
`experiments/` without Django settings, which is how the eval command stays
honest: it scores exactly the way the worker does.

## Request flows

### Score one transcript (Phase 1)

```mermaid
sequenceDiagram
  participant UI
  participant API
  participant DB
  participant W as Worker
  UI->>API: POST /api/v1/communications/extract (file)
  API-->>UI: fields found / missing (preview only, nothing stored)
  UI->>API: POST /api/v1/communications?wait=5 (file + fields + model)
  API->>API: check the text (size, encoding, content)
  API->>DB: look up a replay by idempotency_key, interaction_ref or derived key (found -> 200, stored record)
  API->>API: check campaign, model, event time and the org's validation policy
  API->>DB: resolve or create customer (conflict -> 409 + review item)
  API->>DB: insert communication, raw object and score_communication(id) job in one transaction
  W->>DB: claim job
  W->>W: guards -> scorer -> evidence
  W->>DB: insert assessment, evaluate policy, insert decision version
  API-->>UI: 201 {communication, assessment, decision} if scored within wait, else 202 with the pending communication
  UI->>API: GET /api/v1/communications/{id} (poll)
```

The API never scores. The write path is one synchronous service call,
`communications.services.ingest`, in this order (slice 2.0):

1. Checks that read only the request: text size, encoding and content, and
   the channel.
2. The replay lookup. A stored `idempotency_key`, the same `interaction_ref`
   on the channel, or the same derived key (channel, customer, campaign and
   text hash) returns the stored record with 200 and writes nothing. The
   derived key needs the campaign and a customer who is already known, and
   both are read without writing: the customer through
   `customers.selectors.identify`, the read-only lookup that identity
   resolution itself runs. Replays are found before the checks on
   state that may have changed, so a paused campaign, an archived product or
   a stricter validation policy never refuses one.
3. Checks on current state: the campaign is active and its product is not
   archived, the model, the event time, and the organization's validation
   policy.
4. Identity resolution. A conflict is recorded for review in its own
   transaction and refused with 409; nothing else is written.
5. One transaction writes the communication, its raw object and its scoring
   job. If it fails, the raw object is deleted before the error propagates. A
   process that dies between the write and the commit can leave one object
   behind; that is accepted.

Two identical submissions that race both miss the lookup. The loser's insert
violates `uniq_communication_org_idempotency` or
`uniq_communication_org_channel_ref`; `ingest` catches the violation by
constraint name (`core/db.py::violated_constraint`) after its transaction has
rolled back, and returns the winner's row with 200. Identity resolution
handles its own race the same way (`uniq_identifier_org_kind_value`: resolve
once more, which matches or records a conflict). So does every other write
that looks before it inserts, answering as its lookup would have:
`create_organization`, `create_product` and `create_campaign` refuse a
slug, code or name taken after their check (`orgs_organization_slug_key`,
`uniq_product_org_code`, `uniq_campaign_org_product_name`) with the same
409, and so does `update_campaign` for a rename to a name that another
campaign of the product took after its check; `add_identifier` looks once
more after `uniq_identifier_org_kind_value` and refuses with the same 409;
and `accept_invitation`, when another invitation's accept created the
account first (`accounts_user_email_key`), accepts once more as that
existing account. `add_identifier` also locks the customer row, so adds to
one customer read its free identifier positions one at a time; each new
value takes the lowest free position.
`violated_constraint` reads only the psycopg error an exception was raised
from (`__cause__`), so an error raised while handling a violation is never
mistaken for that violation.

Row locks cover the checks no constraint expresses. `accept_invitation`
locks its invitation's row, so a token joins once: a concurrent accept,
revoke or superseding invitation either commits first, and the accept is
refused as for a used token, or waits and finds the invitation accepted.
Revoking and superseding update pending invitations only.
`change_member_role` and `remove_member` count owners under a lock on the
organization row, so two such changes run one after the other and the
organization keeps at least one owner. `invite_member` takes the same lock
before it supersedes the address's pending invitations, so two invitations
to one address run one after the other and leave the later one pending: no
constraint makes a pending (organization, email) unique. That lock and
`allocate_mid`'s are `FOR NO KEY UPDATE`: Django creates every foreign key
`DEFERRABLE INITIALLY DEFERRED`, Postgres checks it at commit with `FOR KEY
SHARE` on the referenced row, and `FOR UPDATE` blocks that check, so a
customer created while its phone was being added to another one deadlocked
(SQLSTATE 40P01, a 500) while `allocate_mid` took `FOR UPDATE`. An accept's
membership insert is checked that way too, so an invitation that waits for
the invitation row an accept holds lets that accept commit instead of
deadlocking with it.

The `wait` long-poll is an async view that sleeps and re-reads with the async
ORM. `wait` gives the
"immediate result" experience the V1 contract asks for (the baseline
completes in well under a second), while the batch path in Phase 3 reuses the
same job. Workers warm their models at start, so first-request latency is not
paid by a user.

### Dashboard

Read-only `GET` endpoints over SQL views. No inference, no writes. Next.js
caches the page shell with `'use cache'`; data is fetched per request with the
caller's cookie.

### Batches (Phase 3, ADR-0025)

A batch stages its records (JSON from the API, or the records of a `.jsonl`,
`.csv` or `.zip` file) in `communications_batchrecord`; a record that cannot
be read alone is staged `rejected` at once. Finalizing defers one
`ingest_batch_record` job per pending record (queue `batches`, priority 10).
The job calls `communications.services.ingest` as the batch's creator, the
same service a single upload uses: the `created` outcome commits in its write
transaction, every other outcome (`duplicate`, `rejected`,
`identity_conflict`, `failed` after the last retry) after it, so a re-run is a
no-op or a replay. A batch's communications are scored at priority 50, below
single uploads (100). `finish_batch_if_done` runs after every record outcome
and every scoring run of a batch communication, probes two partial indexes
and, once nothing is pending, completes the batch under its row lock with a
`batch.completed` event carrying the summary; the minute `sweep_batches` task
completes what a dead worker left and expires batches left open for 24 hours.

### Job reliability (Phase 3, slice 3.2)

Every job is keyed and idempotent (ADR-0026), so running one again is safe.
- **Stalled jobs.** Workers beat every 10 seconds. Every minute,
  `retry_stalled_jobs` (priority 200, a queueing lock and no lock) runs again,
  job by job, the running jobs of workers silent for
  `WORKER_STALLED_AFTER_SECONDS` (60, or longer with a longer graceful
  shutdown).
  - A stalled run whose successor already waits under its key ends `failed`.
  - A job that already used its runs is given up, its record or communication
    settled `failed` first.
- **Graceful stop.** SIGTERM lets running jobs finish for
  `WORKER_SHUTDOWN_TIMEOUT`.
- **Cut connections.** They fail the jobs using them, which retry, and the
  pool reconnects.
- **Retries.** `batches_retry` and `manage.py retry_failed_scoring` queue
  failed work again through `core.queue.defer_missing`.
- **Cleanup.** `remove_old_jobs` keeps a week of finished jobs and a month of
  failed ones.

### Inbox pickup (Phase 3, slice 3.3)

Files dropped under an organization's `inbox/<org id>/` prefix in the object
store are ingested once per version (ADR-0027):
- **When.** `discover_inbox`, on `DISCOVERY_CRON` (hourly), queues one
  `discover_inbox_org` job per enabled organization, keyed `inbox:<org id>`.
  `inbox_scan` queues the same job at once.
- **Which files.**
  - A scan lists the prefix (`core/objects.list_objects`) and leaves files
    changed in the last minute, dot files and `__MACOSX/` alone.
  - It compares the rest with the `communications_ingestedfile` manifest by
    key hash and etag.
- **Batches.**
  - Each new `.jsonl`, `.csv` or `.zip` becomes a batch, and loose `.txt` files
    share batches of up to 10,000.
  - Other types and files over 50 MiB are recorded `skipped`. A file that
    cannot be read becomes a `failed` batch with its reason.
  - A file's manifest row commits in its batch's transaction, so a scan that
    loses a race commits nothing.
- **Acting as the system.** Discovery and its batches' jobs act as the system
  actor `discovery` (`orgs.context.SystemActor`: `org.view` and
  `communications.ingest` only), and its audit rows name it.
- **Retention.** Retention deletes inbox files past the window, aged from when
  discovery first saw them, and empties the manifest's names. Discovery never
  moves or deletes a file.
- **Emails** (slice 4.6, ADR-0034). Loose `.eml` files share the loose `.txt`
  files' batches; each is staged as its extracted text, sender, date and
  Message-ID hash, and names its product, when the batch names none, in its
  subject only.

### Emails and feedback forms (Phase 4, slice 4.6, ADR-0034)

Every channel comes through `communications.services.ingest`; only what the
customer wrote is a communication (an outbound email is a contact attempt):
- **A `.eml`** (`communications_upload`, a zip's member, an inbox file) is read
  by `domain/email_text.parse_eml`: at most 1 MiB and 100,000 lines before the
  standard library's parser runs; while it runs, a counting message factory and its
  part class refuse, as each part is built, the 101st part, the 1,001st header, a
  `Content-*` header over 4,096 characters, nesting past 10 and an RFC 2231
  boundary charset no mail names, so the parse is linear; every header read is at
  most 4,096 characters before it is decoded; every text decoded strictly with the
  charset it names, a charset Python does not know refused; an HTML part at most
  256 KiB (100,000 parser events); attachments counted, never read; a `Date` before
  1990 refused. The scored text is the reply (`domain/email_reply`: a `>` quote and
  the attribution that introduces it dropped, the sender's lines around them kept;
  a forwarded or original message and a signature cut), with `Subject:` first
  unless the subject is a reply's or a forward's, every turn label's colon made
  RATIO. The sender is the email identifier unless the request names an identity;
  `Date` the event time unless one is given; `interaction_ref` `msgid:` and 32 hex
  of the SHA-256 of the sender and the Message-ID, so a resent email is a replay (a
  hit must be the same customer's, 409 otherwise) and an email with a reference is
  never a replay by its words. The raw object is the extracted text, never the MIME
  file; `metadata` is `{"email": {"attachments": n, "quoted_lines": k}}`. A batch's
  or the inbox's email names its product in its subject only.
- **Email text** (JSON, CSV, JSONL, a `.txt` on the `email` channel) keeps its
  sender's words alone too (`email_words`: normalized, the reply, labels made
  inert; idempotent); a reply that is only a quote is a 422.
- **A form** (`communications_create` with `form` in place of `text`) is
  rendered by `domain/feedback.render` as turns, each question an `Agent:` line
  and each answer and the comment a `Customer:` line with no turn label left in
  it, so the speaker scope scores the customer's words alone. The rating is a
  number in `metadata` (`{"form": {"rating", "max_rating", "answers"}}`); a form
  with no words is a 422.

### Windows and fusion (Phase 4, slice 4.7, ADR-0035)

A campaign's `window_policy` (set at creation; a trigger refuses a change) says how the
scoring job decides once the assessment is recorded, in the same write transaction:
- **`per_communication`** (every product's default campaign): `record_decision`, as
  before, a version per communication in window `default`; from 4.7 it names the
  window's current version as `supersedes` and its own communication
  (`scored_communication_id`).
- **`monthly`, `rolling_30d`**: `decisions.services.evaluate_window` locks the effective
  customer and decides each window the communication reaches (`decide_window`): the UTC
  month of its event time or the 30 days up to the pair's newest event, and, for an
  opt-out (effective on receipt), the month it was received in; a rolling window holds
  an opt-out received after its start. The candidates are chosen in SQL
  (`communications.selectors.window_assessments`): each channel's newest usable scored
  communication (at most 20 under `mean`; a bare reply or an inactive model's score only
  when nothing else) and one opt-out witness. `domain/fusion.py` fuses them (opt-out, no
  valid input, conflict, then the band through `engine_decision`); a version is written
  only when the inputs (or, for the engine's own version, the policy, outcome or score)
  changed, so a policy change never supersedes a verdict; new evidence that disagrees
  with a person's verdict goes back to review (`verdict_contested`).
- **A merge** fuses again, in its own transaction under both customers' locks, the
  windows holding a merged-away customer's communication (`fuse_again_after_merge`,
  connected by `decisions.apps`).
- The lock order is the per-communication path's: communication, the scoring version's
  fair queue and row, the effective customer; the merge holds the customers and takes
  nothing else; the window's other rows are read, never locked. `decisions_current` v5
  keeps one row per pair, ranking a month by `window_end`, a `default` version by
  `created_at` and a rolling one by `GREATEST(window_end, created_at)`.

### Learned fusion and fusion runs (Phase 4, slice 4.9, ADR-0035)

- **`learned`** fuses with the numbers in `catalog_policy.config["learned"]` (schema 1:
  the intercept and a score and a presence coefficient per named channel, validated at
  creation by `domain.fusion.learned_problem`; 422 `learned_config_invalid`): the sigmoid
  of the intercept plus each named channel's terms, an absent channel entering as 0.5 with
  presence 0, a channel the numbers do not name `unweighted`. The rules of 4.7 come first;
  the band reads the learned score; the version records `fusion_method` `learned`
  (`decisions/0012`) and its raw-scale aggregate is the learned function of the raw
  scores. A `learned` version from before 4.9, with no numbers, fuses as `average`.
- **Fusion runs** (`kind = "fusion"`): `run_config` scores a `multichannel` version's
  train and val texts once (the val entry, a selection) or its test texts once (the
  `--final` entry), masks each case to its seven patterns, and computes the block in
  `scoring/fusion_runs.py` with the engine's `fuse` (`fusion_cases.py`): `weighted`'s
  grid weights and `learned`'s fit (`scoring/fusion_fit.py`, scikit-learn lazily, on the
  train rows that reach rule 4) chosen by the val loss (`fusion_choices.py`); on test the
  frozen choices with per-pattern figures (the `all` row's accuracy a bootstrap over
  cases) and the paired difference to `average`. The block (`metrics.fusion`: texts,
  choices with every candidate's numbers, figures, rows per case, pattern and method) is
  computed again on record and on import by `rules.fusion_block_again`, an import's refit
  accepted within 3e-6 and the rest computed from the recorded numbers; the run has no
  item rows. A policy version naming the run (`source_run_id`) carries its model, score
  kind, band, `latest`, review on conflict and its fusion's numbers
  (`catalog.services.policy_rules`). Text-level configs refuse a multichannel version.

### Readiness, cutoff and late data (Phase 4, slice 4.8, ADR-0035)

- **Readiness.** A policy version's `min_channels` (1 to 4, default 1) and `cutoff_hours`
  (1 to 720, default 72), read only by a windowed campaign. A window with no version (a
  month; the rolling series before its first version or after 30 days with nothing in its
  window) waits until `min_channels` channels count (an input with a usable score and a
  weight above 0: a bare reply, an inactive model's score or a channel weighed 0 never
  releases the wait); an opt-out, by its event time or its receipt, never waits (rule 1
  comes first). With the defaults every window is ready at its first assessment, as in
  4.7. Once a window has a version, every assessment in it makes the next one.
- **Pending state** is a row of `decisions_pendingwindow` per (effective customer,
  campaign, window), not a flag on the communications: written and deleted only under
  the effective customer's lock, so no writer ever updates another communication's row
  under that lock (the trap a `decision_pending` column would set: two jobs of one pair,
  each holding its own communication, deadlocking on each other's). Its `cutoff_at` is
  `cutoff_hours` after the window's first communication was received, fixed when it
  first waits and never later; a merge moves the merged customers' rows to the survivor
  and keeps the earlier cutoff. A communication whose scoring fails for good
  (`decisions.services.fail_scoring`, the stalled recovery's `settle_abandoned`) first
  meets the opt-out guard alone (`scoring.pipeline.opt_out_guard`): an opt-out is
  recorded and decided, never lost (a guard that could not run leaves the error code
  `unguarded: `, which the sweep's guard pass retries); anything else, and a skipped one,
  settles as before and makes its window wait, with the job's order (its row, then the
  customer, no version held).
- **`close_windows`** (every five minutes, priority 200, a lock and a queueing lock, the
  `default` queue) reads the due rows in batches of 500 (`ix_pendingwindow_cutoff`) and
  decides each in its own transaction through `decide_window(force=True)`: the policy's
  model held (shared queue, row `FOR SHARE`), then the customer, the pending row read
  again under it. No communication is locked; a window decided meanwhile is skipped; a
  window with no assessment at all is a review with no inputs, the score 0.5 and the
  version's own code `no_valid_input`. A backstop pass first adopts a failed or skipped
  communication of the last 744 hours whose window has neither a pending row nor a
  version (`ix_comm_unscored_recent`, `communications/0010`), so no window waits forever,
  after a guard pass over `unguarded` failures (`ix_comm_unguarded_recent`,
  `communications/0011`). Both reach back 744 hours.
  No audit event; counted by outcome (`intentguard.windows.closed`).
- **Recompute** (`decisions.services.recompute`, `catalog.manage`): the policy's model
  held, then the customer; the window's current version decided again with the current
  policy and the stored scores (a per-communication version from its one input); a new
  engine version only when something differs, with `decision.recomputed` (naming the
  window). Refused (409) over a verdict that holds the window, while the window waits
  (`window_waiting`), and for a `default` version of a windowed campaign
  (`legacy_decision`).
- **Status.** `customer_campaign_status` (`dashboard/0006`, `0007`) reads the pending
  rows: a waiting window above the pair's current decision makes it `awaiting_decision`,
  unless the decision is in review or stops (a stop is never hidden);
  `decisions_current` still shows the older window's version.

## Data model

```mermaid
erDiagram
  organizations ||--o{ memberships : has
  users ||--o{ memberships : has
  users ||--o{ sessions : has
  organizations ||--o{ api_keys : has
  organizations ||--o{ products : owns
  products ||--o{ campaigns : has
  campaigns ||--o{ policies : versions
  organizations ||--o{ customers : owns
  customers ||--o{ customer_identifiers : has
  customers ||--o{ contact_attempts : has
  campaigns ||--o{ contact_attempts : has
  customers ||--o{ communications : has
  campaigns ||--o{ communications : has
  communications ||--o{ assessments : scored_by
  model_versions ||--o{ assessments : produces
  customers ||--o{ decisions : has
  campaigns ||--o{ decisions : has
  policies ||--o{ decisions : governs
  decisions ||--o{ decision_inputs : uses
  assessments ||--o{ decision_inputs : contributes
  decisions ||--o{ reviews : reviewed_by
  communications ||--o{ labeled_examples : labels
  annotation_tasks ||--o{ annotation_items : holds
  communications ||--o{ annotation_items : read_in
  annotation_items ||--o{ annotations : read_by
  annotation_items ||--o| adjudications : settled_by
  annotation_items ||--o| labeled_examples : writes
  datasets ||--o{ dataset_versions : versions
  dataset_versions ||--o{ dataset_items : holds
  dataset_versions ||--o{ experiment_runs : read_by
  model_versions ||--o{ experiment_runs : scored_in
  model_versions ||--o{ model_promotions : changed_by
  model_versions |o--o{ policies : scores_for
  organizations ||--o{ batches : runs
  batches ||--o{ communications : contains
```

Key tables and the columns that matter. Every column, constraint, index and
trigger of the tables that exist is in
[`docs/data-dictionary.md`](../data-dictionary.md); rows marked with a later
phase are planned.

| Table | Key columns | Notes |
|---|---|---|
| `orgs_organization` | `id`, `slug`, `name`, `default_region` (ISO 3166-1 alpha-2 for phone numbers), `validation_policy` (`standard`/`strict`), `retention_days` (null keeps text), `mid_sequence`, `review_sla_hours` (null disables the SLA), `training_consent`, `data_origin` (`real`/`synthetic`) | Tenant. Its settings are typed columns; the `settings` jsonb column is unused. `mask_pii` (slice 2.8, ADR-0024: forward-only masking of phones and emails in new text) and a 90-day `retention_days` default for new organizations. `inbox_enabled` and `inbox_scanned_at` (slice 3.3, ADR-0027: discovery reads `inbox/<id>/` while on). `mid_sequence` changes only through `allocate_mid`: the admin shows it read-only and saves only the fields staff changed on the page |
| `accounts_user`, `orgs_membership`, `orgs_invitation`, `orgs_apikey` | `accounts_user` is a custom `AbstractUser` (email login, no username); `orgs_membership.role` in `owner/admin/analyst/reviewer/researcher`; `orgs_invitation.token_hash`, `expires_at`; `orgs_apikey.key_hash`, `prefix`, `scopes`; sessions are Django's `django_session` | Secrets and tokens are stored hashed only; users are deactivated, never deleted (ADR-0014); memberships change only through `orgs.services` (the admin shows them read-only); one pending invitation per address and organization, kept by `invite_member` under the organization row's lock |
| `catalog_product` | `org_id`, `code`, `name` · unique `(org_id, code)` | Catalogue; `is_archived` hides it from lists; archived, never deleted |
| `catalog_campaign` | `org_id`, `product_id`, `name`, `status`, `window_policy`, `is_default` | One `Default` campaign per product, created with the product; archived (`status`), never deleted (ADR-0014) |
| `catalog_policy` | `org_id`, `campaign_id`, `version`, `threshold`, `review_low`, `review_high`, `cost_false_stop`, `cost_false_continue`, `fusion` (4.7: `average`/`weighted` read by a windowed campaign; 4.9: `learned`, with its numbers), `config` (4.9: `config.learned`, a learned fusion's numbers, validated at creation), `note`, `created_by`, `model_version_id` (4.2: null for the default model), `score_kind` (4.3: `raw`/`calibrated`, default `raw`, `catalog/0005` by `ADD COLUMN ... DEFAULT`), `cost_review` (4.5: 0 or more, default 0) and `source_run_id` (4.5: the `threshold` run its numbers came from, a plain uuid, null when stated by hand; both `catalog/0007` by `ADD COLUMN ... DEFAULT`), `channel_weights` (jsonb object, default `{}`: equal weights; each 0 or 1e-6 to 1e6, `catalog/0011`'s strict check), `expected_channels` (jsonb array, default `[]`), `within_channel` (`latest`/`mean`) and `review_on_conflict` (default true; 4.7, `catalog/0009` by `ADD COLUMN ... DEFAULT`), `min_channels` (1 to 4, default 1) and `cutoff_hours` (1 to 720, default 72; 4.8, `catalog/0012` by `ADD COLUMN ... DEFAULT`, `ck_policy_min_channels`, `ck_policy_cutoff_hours`) · unique `(campaign_id, version)` · check `0 ≤ low ≤ threshold ≤ high ≤ 1`, `ck_policy_score_kind`, `ck_policy_cost_review`, the three costs finite and 0 or more (`catalog/0008`), `ck_policy_within_channel` and the two jsonb shape checks (`catalog/0009`) | Append-only: a trigger rejects UPDATE/DELETE (ADR-0008, ADR-0014); `campaign_id` and `created_by` are `PROTECT`; v1 is created with the campaign; a deferred constraint trigger holds a campaign's newest version to no model, or an active one the project's or the campaign's organization's (`catalog/0004`, ADR-0030); a version on `calibrated` scores names its model and needs that model's calibration for its prompt style (422 otherwise, ADR-0031); a version naming a run carries one of that run's choices (threshold, band, costs, score kind), its model and the model's default style, read through the experiments slice's connected reader (422 `policy_run_mismatch` otherwise; ADR-0033), or for a `fusion` run its model, score kind and the weights or learned numbers of its fusion (4.9); the engine reads no cost |
| `catalog_shadowrule` | `org_id`, `campaign_id`, `model_version_id`, `prompt_style` (the model's own default when none was named), `sample_percent` (1-100), `enabled`, `created_by`, `stopped_at` · unique `(campaign_id, model_version_id, prompt_style)` where enabled · checks on the sample and on `enabled` iff not stopped | Slice 4.4 (ADR-0032): mutable; a stop keeps the row; at most three enabled per campaign, counted under the campaign's lock (`FOR NO KEY UPDATE`); `shadow.started`, `shadow.stopped`; read by the scoring transaction without a lock |
| `customers_customer` | `org_id`, `mid`, `full_name`, `address`, `attributes`, `merged_into_id`, `merged_at` · unique `(org_id, mid)` · checks: never merged into itself, `merged_at` set exactly when `merged_into_id` is | MID from a per-org sequence, assigned in the same transaction. A merge (slice 2.6, ADR-0017) sets `merged_into`, kept flat: the customer's rows stay where they are, its identifiers resolve to the survivor, `customers_list` hides it and `decisions_current` keys its pair by the survivor |
| `customers_customeridentifier` | `kind` (phone/email), `value_normalized` (phones in E.164 read against the org's `default_region`, emails lowercased), `value_raw`, `position` (1-5), `created_at` · unique `(org_id, kind, value_normalized)`, unique `(customer_id, kind, position)` | Max five per kind enforced by a check on `position`; a new value takes the lowest free position. Identifiers change only through `customers.services`: the admin shows them read-only |
| `customers_identityconflict` | `submitted` (jsonb), `candidate_customers` (many-to-many, table `customers_identityconflict_candidate_customers`), `status` (open/resolved), `resolution`, `resolved_by`, `resolved_at`, `fingerprint` (SHA-256 of org, normalized phone and email, sorted effective candidates; at most one open conflict per fingerprint), `source` (communication/contact_attempt/customer_form: the first sighting), `verdict` (same_customer/different_customers/not_actionable), `survivor_id` | A repeat of an open conflict, or of one resolved as `different_customers` or `same_customer`, reuses it and writes nothing (ADR-0020, ADR-0022); open conflicts are the conflict queue; resolved by a review (`reviews_create`, kind `conflict`) or by the merge that collapses them; `submitted_redacted_at` and `submitted = {"redacted": true}` once retention scrubbed a resolved conflict (2.8) |
| `customers_customermerge` | `survivor_id`, `merged_id`, `conflict_id`, `actor_id`, `note`, `flattened_ids` (jsonb) · unique `(org_id, merged_id)` | Append-only (trigger); every FK `PROTECT`; the record of `merge_customers`, which sets `merged_into` on the merged customer and re-points its group (ADR-0022) |
| `contacts_contactattempt` | `event_id` (the source's id), `customer_id` (effective at write time), `campaign_id`, `channel`, `outcome`, `occurred_at`, `duration_seconds`, `agent_ref`, `source` (api/import), `import_id` · unique `(org_id, event_id)` · CHECKs on the channel and outcome vocabularies | Append-only (trigger); every FK `PROTECT`; a known event id is a `duplicate` or an `event_conflict` and writes nothing; only `connected` counts as contact; metrics are rebuilt from the rows per campaign over the merge group (ADR-0020) |
| `communications_communication` | `customer_id`, `campaign_id`, `channel` (call/email/chat/form), `interaction_ref` (an email's: `msgid:` and 32 hex of the hash of its sender and Message-ID, 4.6), `idempotency_key` (client key or `derived:` hash of channel, customer, campaign and text), `event_time` (timestamptz), `event_date_only` (the source gave a date of call without a time; `event_time` is midnight UTC of that day and the web shows the date alone), `source` (ui/api/batch), `text` (nullable under retention), `text_sha256`, `raw_object_key`, `requested_model`, `requested_prompt_style`, `status` (pending/scored/failed/skipped), `error` · unique `(org_id, idempotency_key)`, unique `(org_id, channel, interaction_ref)` when set; `origin` (real/synthetic: the organization's `data_origin` at ingest, stamped once, ADR-0029); `requested_model_version_id` (the model version ingest settled, which the worker scores with exactly, failing the job once it is no longer active; null before slice 4.2, ADR-0030) | From 2.8 also `evidence_text` (jsonb, the evidence quotes and excerpts keyed by assessment id), `text_purged_at`, `raw_object_pending_delete` (the outbox for the raw object's delete) and `masked`. Text, evidence text and the raw object are purged; hash and metadata stay (ADR-0024). From 4.6 (ADR-0034) an email's subject and reply and a form's answers are its `text`, an email's raw object is that text, and `metadata` holds counts only: `{"email": {"attachments": n, "quoted_lines": k}}` or `{"form": {"rating", "max_rating", "answers"}}`, which `CommunicationOut` shows as `email_attachments`, `email_quoted_lines`, `form_rating` and `form_max_rating` |
| `communications_assessment` | `communication_id`, `model_version_id`, `policy_id`, `label` (from the band on the score the policy's `score_kind` names), `score`, `calibrated_score` (4.3: written whenever the scoring version has a calibration for its prompt style; null for a guard's score), `scored_scope`, `prompt_style`, `guard` (opt_out/bare_reply), `insufficient_signal`, `opt_out_detected`, `evidence` (jsonb, `schema_version`; from 2.8 schema 2 holds the structure only, model field `evidence_structure`, and the text lives on the communication), `latency_ms` | Append-only (trigger); every FK `PROTECT` |
| `communications_shadowassessment` | `communication_id`, `model_version_id`, `policy_id` (the band the decision read), `primary_id` (the assessment it shadows), `prompt_style`, `scored_scope`, `label`, `score`, `calibrated_score`, `score_kind`, `calibration_missing`, `guard`, `insufficient_signal`, `opt_out_detected`, `evidence` (the structure; its text in the communication's `evidence_text` under `shadow:<id>`), `latency_ms` · unique `(communication_id, model_version_id, prompt_style)` · index `(org_id, model_version_id, created_at DESC)` | Slice 4.4 (ADR-0032): append-only (trigger), every FK `PROTECT`; written only by the `shadow_score` job; no decision reads it (`decisions_decisioninput.assessment_id` names `communications_assessment` only) |
| `decisions_decision` | `customer_id`, `campaign_id`, `window_id`, `version`, `status`, `engine_resolution`, `to_stop`, `aggregate_score` (the raw model scale always, 4.3; a window's fused raw score, 4.7), `policy_id`, `reason`, `source` (engine/review/override), `created_by_id`, `supersedes_id` (from 4.7 every engine version's too), `window_start`, `window_end` (4.7, `decisions/0007` by `ADD COLUMN`; null in `default`), `scored_communication_id` (the communication whose job wrote it, a plain uuid; null for a merge's re-fusion) and `fusion_method` (the fusion applied; both `decisions/0008` by `ADD COLUMN`), `review_reason` (4.8: `no_valid_input` on a window decided at its cutoff with no assessment, which has no input row to carry it; `decisions/0011` by `ADD COLUMN`, `ck_decision_review_reason`) · unique `(customer_id, campaign_id, window_id, version)` · checks `ck_decision_source`, `ck_decision_status`, `ck_decision_provenance` (engine rows have no author, other rows name what they supersede), `ck_decision_resolution_vocabulary` (`Not contacted` is unstorable), `ck_decision_window_bounds` (`default` without bounds, any other window with both, in order) | Append-only (trigger); every FK `PROTECT`; a per-communication campaign uses `window_id = 'default'`, a monthly one `YYYY-MM`, a rolling one `rolling_30d` (ADR-0035); versions are numbered per decided customer and window under the effective customer's row lock (ADR-0017); a human verdict is a new version (ADR-0018); the view `decisions_current` (v5) holds one row per pair, its newest window's current version (a month by `window_end`, `default` by `created_at`, rolling by `GREATEST` of the two) |
| `decisions_decisioninput` | `decision_id`, `assessment_id`, `channel`, `score_used`, `score_kind` (4.3: `raw`/`calibrated`, which score `score_used` is), `review_reason` (4.3: `calibration_missing` when a calibrated policy met a version with no calibration and sent the call to review; both by `decisions/0006`, `ADD COLUMN ... DEFAULT`), `weight_used` (4.7: the renormalized weight; a version's `present` inputs sum to 1), `availability` (4.7: `present`, `no_signal`, `unweighted`, `model_inactive` or `opt_out`; a check from `decisions/0008`) | Exactly which evidence contributed, one row per fused input (4.7), at most 81 a version; append-only; no `org_id` (scoped through its decision) |
| `decisions_pendingwindow` | `org_id`, `customer_id` (the effective customer), `campaign_id`, `window_id` (a month or `rolling_30d`), `window_start`, `window_end` (its last evaluation's bounds), `cutoff_at`, `created_at`, `updated_at` · unique `(customer_id, campaign_id, window_id)` · check `ck_pendingwindow_window` · index `ix_pendingwindow_cutoff` (`cutoff_at`, `id`) | 4.8, `decisions/0010`: a windowed campaign's window that waits (no version, not ready, or every communication failed or was skipped). Mutable state, ids and times only; written and deleted only under the effective customer's lock (`decisions.services.pending`); deleted with the window's first version; read by `close_windows`, `customer_campaign_status` and the communication and status payloads |
| `customer_campaign_status` (view) | one row per (effective customer, campaign) pair seen in attempts or communications: the contact metrics, the communications (total, last time and status), the current decision (the newest window's, `dashboard/0003`, 4.7) and the derived `status` (`needs_review`, `interested`, `not_interested`, `awaiting_decision`, `contacted`, `not_contacted`) and `resolution`; `created_at`/`updated_at` are first and last activity | `dashboard/0001`, unmanaged model `dashboard.CustomerCampaignStatus`; built over base tables (it repeats `decisions_current`'s latest-version SQL, kept in step by a test); `Not contacted` exists only here, never stored (ADR-0021) |
| `reviews_review` | `kind` (decide/override/conflict), `decision_id` (reviewed), `resulting_decision_id` (one-to-one), `conflict_id` (2.6), `labeled_example_id` (one-to-one), `reviewer_id`, `reviewer_role`, `verdict`, `label`, `note` (≤ 2,000 chars), `survivor_id` (2.6) · checks on shape, the decide's label and the override's reason | Append-only (trigger); every FK `PROTECT`; written only by `reviews.services.record_review`; a deferred constraint trigger requires its audit event at commit, and another requires a review for every `decisions_decision` row with `source <> 'engine'` (ADR-0019) |
| `reviews_reviewassignment` | `subject_kind` (decision/conflict), `customer_id` (effective), `campaign_id`, `window_id`, `conflict_id`, `assignee_id` (membership, `CASCADE`), `assigned_by_id` · partial unique on the pair and on the conflict | The only mutable review state; keyed by the pair, so it survives new versions; removed by a verdict |
| `datasets_labeledexample` | `communication_id`, `assessment_id`, `label`, `source` (review/override/annotation/synthetic), `annotator_id`, `annotator_role`, `origin`, `consent` (snapshots of the organization's `data_origin` and `training_consent`), `text_sha256`, `model_version_id`, `model_label`, `model_score`, `policy_id`; from 4.1 `annotation_item_id` (one example per item), `scenario`, `style`, `agreement` (unanimous/adjudicated, blank for a review's), `scope` (communication/case), `case_key` | Append-only (trigger); never the text; written by a review that carried a label, and by an annotation item's agreement or adjudication (4.1, ADR-0029); the 4.1 columns were added by `ADD COLUMN ... DEFAULT`, so no row was updated; read with `research.manage` (Phase 4 training data) |
| `datasets_annotationtask` | `name`, `kind` (communication/case, 4.9), `label_rule`, `instructions` (≤ 4,000 chars), `status` (open/closed), `selection` (the filter, the seed, matched and chosen counts; `{}` for a case task), `created_by_id`, `closed_at` | Slice 4.1 (ADR-0029): org-scoped, mutable; a seeded sample of at most 5,000 communications with text, or (4.9) created empty to take cases one by one; closes once no item is disputed |
| `datasets_annotationitem` | `task_id`, `communication_id` (unique together; null for a case), `kind` (communication/case), from 4.9 a case's `customer_id` (effective when added), `campaign_id` (windowed), `window_id`, `window_start`, `window_end` (`ck_annotationitem_kind_shape`; unique per task), `added_by_id` and `order_key` (`datasets/0009`), `position` (the seed's order, or the order cases were added, unique per task), `state` (open/agreed/disputed/adjudicated/unavailable) · index `(task_id, state, position)`, partial `(campaign_id, customer_id)` for cases | Slice 4.1: mutable; locked `FOR NO KEY UPDATE` after its communication (a case's: after its communications in id order, 4.9) while a reading is counted; a purge of its text (any of its case's) makes an open or disputed item unavailable (`text_purged`) |
| `datasets_annotation` | `item_id`, `annotator_id` (unique together), `annotator_role`, `label`, `scenario` (the benchmark's, or a case's `wts-multichannel` scenario, 4.9), `style`, `note` (≤ 1,000 chars, masked while masking is on), `texts_digest` (a case's reading: the digest of the texts shown, 4.9, `datasets/0008`; also on `datasets_adjudication`) | Slice 4.1: append-only (trigger); two per item, blind until the item has two; notes never in logs or audit payloads |
| `datasets_adjudication` | `item_id` (one-to-one), `adjudicator_id`, `adjudicator_role`, `label`, `scenario`, `style`, `note` | Slice 4.1: append-only (trigger); settles a disputed item; any `research.manage` holder, the annotators included |
| `modelregistry_modelversion` | `org_id` (null for the built-ins), `name`, `version`, `kind` (sklearn/onnx/hf/llm/linear), `family` (baseline/zeroshot/tfidf/onnx_classifier/llm), `label`, `prompt_styles`, `default_prompt_style`, `artifact_uri` (`models/<org id>/<id>/bundle.zip`), `artifact_sha256`, `artifact_size`, `base_model`, `config`, `metrics`, `status` (candidate/active/disabled), `is_default` (one, the project's), `created_by` · unique `(org_id, name, version)` NULLS NOT DISTINCT, one active version per `(org_id, name)` · CHECKs on the family, the status, the default and the built-ins being the project's, and a bundle exactly for the bundle families · from 4.10 `credential_id` (`orgs_providercredential`, `PROTECT`): exactly the `llm` versions have one, and they are an organization's (`ck_modelversion_llm_credential`) | Slice 4.2 (ADR-0030): `ProjectOrOrgModel`; the built-ins are mirrored from `scoring.registry` by `manage.py sync_models`; an organization's version is registered from a checksummed bundle (`manage.py model_import`, `seed_demo --candidate`) as a `candidate`, which never decides; its status changes only with a promotion row, which a deferred constraint trigger requires (`modelregistry/0005`); its id, owner, name, version, family and bundle never change (`trg_modelversion_pinned`, `modelregistry/0006`; from 4.10 its `credential_id` too, `modelregistry/0009`); from slice 4.3 (ADR-0031) `manage.py train --register` registers `tfidf` and `onnx_classifier` candidates with the train run that measured their bytes: the project's (`org_id` null; a model trained on a project dataset is the project's, starts as a candidate under `modelregistry/0008` and is never promoted) or, with `--org`, an organization's; every writer first joins its fair queue (a transaction-level advisory lock): a policy version and a scoring job's decision shared, then the row `FOR SHARE`, a status change exclusive, then `FOR NO KEY UPDATE`, so decisions never starve a demotion; the admin is read-only |
| `modelregistry_modelpromotion` | `org_id` (the version's owner), `model_version_id`, `action` (promote/demote/disable/enable), `from_status`, `to_status`, `actor_id` (null for the system), `reason` (10-500 characters), `evidence_run_ids` (jsonb, at most 20, at least one for a promotion), `created_at` (the database's statement time) · CHECKs on each action's moves, the reason, an actor for promote and demote, and the evidence | Slice 4.2 (ADR-0030, EC3): append-only (trigger); every FK `PROTECT`; written under the version's row lock with its status and, for an organization's version, `model.promoted`, `model.demoted`, `model.disabled` or `model.enabled`; the reason is staff's free text, masked while the organization masks, never in a log or an audit payload, and withheld (empty) from the API on a built-in's rows |
| `modelregistry_calibration` | `org_id` (the version's owner), `model_version_id`, `prompt_style` (`''` for none), `method` (isotonic/platt), `params` (the knots, or `a` and `b`), `fit` (dataset, version, checksum, split, `n`, folds, seed, left out), `metrics` (Brier and ECE before and after with intervals, the reliability tables), `run_id` · unique `(model_version_id, prompt_style)` · CHECKs on the method and the params' shape | Slice 4.3 (ADR-0031): append-only (trigger), never replaced; a trigger holds its owner to its version's (a built-in's is the project's); written only by the command line (`run_experiment` on a `calibrate` config, and `import_runs` from a project run's export), as the system, `model.calibrated` for an organization's; read without a lock by the worker and by a new policy version |
| `orgs_providercredential` | `org_id`, `provider` (`openai_compatible`, `anthropic`, `google`; CHECK, widened by `orgs/0012` in slice 4.11), `label` (unique per organization), `base_url` (rebuilt from its checked parts), `host` (`host:port` as the allowlist and consent name it), `model` (the provider's model id), `ciphertext` and `key_id` (the secret sealed by `core.secrets`, Fernet under `CREDENTIALS_KEYS`; blank for an endpoint that takes no key, and emptied by a revocation), `secret_prefix` (at most 8 characters, at most a quarter of the secret), `status` (active/revoked), `daily_request_cap` (1 to 100,000, default 200), `created_by`, `revoked_at`, `last_used_at`, `last_error_code` · CHECKs on the provider, status, cap, `revoked_at` and the sealed pair | Slice 4.10 (ADR-0036): `orgs/0009_llm`; the endpoint is checked once, at creation, by `domain.egress` against `LLM_ALLOWED_HOSTS`; `trg_providercredential_pinned` refuses a change to its owner, provider, endpoint, model, prefix or creator, an un-revoke and any DELETE; the secret is in no response, log, span, audit payload or error |
| `orgs_egressconsent` | `org_id`, `host`, `provider` (the same three), `action` (granted/revoked), `statement_version`, `actor_id` (`PROTECT`), `created_at` (statement time) · index `(org_id, host, created_at DESC)` | Slice 4.10 (ADR-0036): append-only (trigger); the newest row per organization and host is the state; written by an owner (`egress.consent`), who types the organization's slug; 4.11: statement version 4 (`orgs/0013`) says what a provider keeps of a batch |
| `communications_llmcall` | `org_id`, `credential_id`, `model_version_id` and `communication_id` (both null exactly for a `test` call), `purpose` (scoring/shadow/backfill/backfill_batch/test: `backfill_batch` is one row per request of a provider batch, written when the provider **accepts** the batch, slice 4.11; until then the requests are held on their backfill, counted by the cap, under the credential's advisory lock), `outcome` (ok/invalid_output/refused/rate_limited/auth/timeout/error), `status_code`, `input_tokens`, `output_tokens`, `latency_ms` · index `(credential_id, created_at)` | Slice 4.10 (ADR-0036): `communications/0012_llm_calls`, append-only (trigger), every FK `PROTECT`; one row per request made, whatever its outcome (a refusal before the call writes none); no text and no key; the daily cap counts rows per credential and UTC day |
| `communications_backfill` | `org_id`, `model_version_id`, `campaign_id`, `prompt_style`, `range_from`, `range_to`, `limit` (1-10,000), `mode` (jobs/provider_batch), `status` (running/completed/cancelled/failed), `provider_batch_id`, `submitting_until` (a submission's lease), `upload_started_at` (the upload began: set with no batch id it is an upload of unknown outcome, never repeated), `reserved_requests` and `reserved_at` (the batch's hold against the credential's daily cap), `submitted_at`, `last_polled_at`, `total`, `done`, `failed`, `error_code` (a fixed code), `created_by_id`, `completed_at` · unique `(org_id, campaign_id, model_version_id, prompt_style)` where `completed_at IS NULL` · index `(org_id, model_version_id, created_at DESC)`, a partial one for the poller | Slice 4.11 (ADR-0036): `communications/0013_backfills`, `0014_backfill_items` (`upload_started_at`) and `0015_backfill_reservation` (the hold), mutable (its counts, status and batch change), every FK `PROTECT`; a model version scoring a campaign's past communications as shadow assessments and nothing else; progress counted over its items; written by `backfills.start`, `cancel`, `backfill_items` and `provider_batches` / `batch_poll` |
| `communications_backfillitem` | `org_id`, `backfill_id`, `communication_id` (unique together), `status` (pending/sent/done/failed/skipped), `error_code` (a fixed code, `failed` only) · index `(backfill_id, status)` | Slice 4.11 (ADR-0036), fix round 1: `communications/0014_backfill_items`, mutable (its status moves once), every FK `PROTECT`; one row per communication a backfill covers, written when it starts: a job run twice counts once, the backfill is over when none is open, and a provider batch's result is stored only for an item sent in it; written by `backfill_items` |
| `communications_batch` | `source` (api/upload/discovery), `format` (json/jsonl/csv/zip/txt), `status` (open/processing/completed/cancelled/expired/failed), `name`, `source_name`, `defaults` (jsonb), `record_count`, `error`, `created_by_id`, `api_key_id`, `actor_display`, `finalized_at`, `completed_at`, `cancelled_at` · CHECKs on the three vocabularies | Slice 3.0 (ADR-0025): communications submitted together; mutable; `PROTECT` from its records and communications; the jobs act as its creator; completed when every record is settled and none of its communications is pending |
| `communications_batchrecord` | `batch_id`, `position` (unique per batch), `line`, `member`, `payload` (jsonb, the record until settled), `outcome` (pending/created/duplicate/rejected/identity_conflict/failed/cancelled), `communication_id`, `conflict_id`, `error_code`, `errors`, `error`, `attempts`, `finished_at` · partial unique `(communication_id)` where `created`; CHECKs tie `communication_id`, `conflict_id` and the empty payload to the outcome | Slice 3.0 (ADR-0025): one staged record and its outcome; the `created` outcome commits in `ingest`'s write transaction; retryable outcomes keep the payload until retry or retention; `communications_communication.batch_id` names the batch that created a communication |
| `communications_ingestedfile` | `key_sha256`, `etag` (unique per organization together), `name` (masked; emptied by retention), `size`, `modified_at`, `status` (ingested/failed/skipped), `reason`, `batch_id` (none when skipped) · `created_at` is when the version was first seen | Slice 3.3 (ADR-0027): the inbox manifest, one row per version of a file; `ingested` and `failed` rows commit with their batch |
| `audit_auditevent` | `org_id`, `action` (catalogue `domain.audit.AuditAction`), `subject_type`, `subject_id`, `subject_label`, `actor_kind` (member/api_key/system), `actor_user_id`, `actor_api_key_id`, `actor_display`, `actor_role`, `request_id`, `job_id`, `changes`, `context` | Append-only (trigger), written by `audit.services.record` in the transaction of the change it records; no customer personal data; the actor is a snapshot with ids and no foreign keys (ADR-0016). The admin's own `LogEntry` covers staff edits |
| `datasets_dataset` | `org_id` (null for the project's), `name` (unique per owner, `NULLS NOT DISTINCT`), `task` (intent/multichannel), `label_rule` (`wts-label-rule-1` is `datasets/README.md`'s), `case_label_rule` (a multichannel dataset's, `wts-case-rule-1`; 4.9), `description` | Slice 4.0 (ADR-0028): `ProjectOrOrgModel`, mutable; the frozen benchmark is the project's `wts-synthetic`; an organization's are created by `datasets_create` (4.1) and versioned by `dataset_versions_create`; written by `manage.py dataset_register` (and on demand by `run_experiment` and `eval --save`), read with `research.manage` |
| `datasets_datasetversion` | `dataset_id`, `version` (unique per dataset), `source` (files/annotation), `source_path`, `file_checksums`, `manifest` (rule, seed, counts), `manifest_sha256`, `content_sha256` (over each item's key, text hash, label and split, in key order), `item_count`, `provisional`, `provenance`, `leakage_report`, `parent_id` | Slice 4.0: append-only (trigger); a folder whose bytes differ from its registered version is refused; `manage.py dataset_verify` hashes every registered folder again |
| `datasets_datasetitem` | `version_id`, `key` (unique per version), `split`, `label` (blank for a case's text with no label of its own, 4.9), `scenario`, `style`, `channel`, `case_key`, `case_label` and `order` (a multichannel text's, 4.9), `group_key`, `text_sha256`, `communication_id` and `example_id` (4.1) · index `(version_id, split)` | Slice 4.0: append-only (trigger); never the text; a multichannel version holds one row per text of each case (4.9) |
| `experiments_experimentrun` | `org_id` (null for the project's), `name`, `kind` (eval/train/calibrate/threshold/fusion), `purpose` (selection/final/reproduction), `split`, the Phase 1 labels (`model_name`, `model_version`, `prompt_style`, `dataset`, `dataset_version`), `params`, `metrics` (with `intervals`), `rows`, `config_path`, `config_sha256`, `config`, `config_key` and `method_key` (what defines the scores, with and without the dataset version), `split_sha256` (the items of the split read), `commit`, `dirty`, `data_version_id`, `data_sha256`, `registered_model_id`, `selected_by_id`, `seed`, `environment` (with `code_fingerprint`), `duration_ms`, `artifacts`, `reproduced` · CHECKs: a test run is final or a reproduction and they read only test, a final run names its data, items, selection, config and a clean commit · partial unique, per owner (`NULLS NOT DISTINCT`), `(org_id, data_version_id, config_key)` and `(org_id, split_sha256, method_key)` where final | Slice 4.0 (ADR-0028): `ProjectOrOrgModel`, append-only (trigger); written by `manage.py run_experiment` (with a JSON export beside the config) and `eval --save` (selection runs only); `export_runs` and `import_runs` carry project runs across databases, ids kept; a `train` run (4.3, ADR-0031) is a selection run on val written by `manage.py train`, the project's (exported) or, with `--register --org`, the organization's, with the training block, the probe and the export's checks in `artifacts`, and one the probe refused holds no rows and only `metrics.not_run`; an `eval` entry names a trained model by name and `version`, the project's or with `run_experiment --org` the organization's (its run then the organization's, not exported), and records the verified bundle's checksum; a `threshold` run (4.5, ADR-0033) is a selection on val that reads the rows of a clean `eval` val run with this build's `eval` key for the model (`metrics.threshold.source_run_id`, `source_config_key`; never a test run) and holds each chosen threshold and band by cost ratio and objective in `metrics.threshold`, or a final run and reproductions on test that score with what their selection froze (`selected_by`) and add the paired comparisons; a `fusion` run (4.9) has no item rows and holds `metrics.fusion`: on val (reading train and val) the weights and learned numbers chosen, on test their figures per method and pattern and the paired differences to `average`, recomputed from its texts on record and on import |

Conventions:

- Primary keys are UUIDv7, generated in Python by `uuid.uuid7` (Python 3.14)
  as the field default (`core.models.UUIDv7Model`): time-ordered, index
  friendly. The database has no default for them, so a row inserted outside
  Django must supply its id. The many-to-many tables Django creates keep a
  `bigint` identity key. MID is the human key, separate column, per-org
  sequence.
- `timestamptz` everywhere (`USE_TZ = True`); the API accepts and returns
  RFC 3339 with offset.
- Every tenant table carries `org_id` (`core.models.OrgScopedModel`, FK
  `PROTECT`); its unique constraints include `org_id` or a parent row that
  belongs to one organization (a policy's campaign, a decision's customer).
  `decisions_decisioninput` and the conflict-candidates table are scoped
  through their parent rows. `OrgScopedManager` adds `.for_org(org)`, and
  selectors start every query with it. That is a convention, not something
  the manager enforces: an unscoped query still runs, so
  `tests/api/test_org_isolation.py` checks every list, detail and dashboard
  endpoint over tenant data against a second organization, except the
  pending-invitation and API-key lists, which
  `tests/api/test_org_list_permissions.py` checks.
- Row Level Security is the second line (ADR-0039, Phase 5). From slice 5.1a
  `communications_communication` is under a forced policy, `tenant`
  (`communications/0018`, its expression `0019`'s): a session sees and writes
  the rows of the organization it works for, every row in system scope, and
  none with no scope. The policy reads two session settings, `app.org_id` and
  `app.scope`, through `intentguard_org()` (NULL unless the scope's kind is
  `org`) and `intentguard_scope()` (`core/0001`, `core/0002`), and `FORCE`
  binds the table's owner too. The other organization tables follow in
  5.1b, the registries, the parent-scoped and the identity tables in 5.2. A
  statement a policy refuses is SQLSTATE 42501 (`tenancy_refused`, a 500): it
  can only be a bug.
- Append-only tables (`catalog_policy`, `communications_assessment`,
  `decisions_decision`, `decisions_decisioninput`, the Phase 2 tables
  listed in `09-phase-2-plan.md`, and from Phase 4 the research registry's,
  the annotations, `modelregistry_modelpromotion`, `modelregistry_calibration` and
  `communications_shadowassessment`) carry a `BEFORE UPDATE OR DELETE` row
  trigger that calls `intentguard_forbid_change()`, created by a `RunSQL`
  migration with reverse SQL. No migration revokes anything (ADR-0014 amends
  ADR-0008); that the runtime role cannot disable the trigger, truncate or
  set `session_replication_role` comes from table ownership and grants kept
  outside the migrations (ADR-0038).
  Every FK from these tables is `PROTECT`, so deleting a row that history
  points at fails in the ORM before a statement reaches the trigger: users
  are deactivated and campaigns archived, never deleted. Their admin pages
  are read-only.
- Current state is a view. `decisions_current` (v5, 4.7: one row per effective
  customer and campaign, the current version of the pair's newest window; inside a
  window the newest decision version across the merge group, following `merged_into`;
  `customer_id` is the survivor and `decided_customer_id` the row's own
  customer) feeds the dashboard and `current_decision_for`;
  `customer_campaign_status` (latest decision per customer and campaign, or
  `Not contacted` when no qualifying contact attempt or communication exists)
  arrives in slice 2.5. The dashboard's activity and score-distribution
  figures are aggregated from base tables per request. Views are created by
  migrations and mapped to unmanaged models for the ORM.
- `communications_assessment.evidence` carries a `schema_version` and is read
  and written through the Pydantic `Evidence` model. The other JSONB columns
  (`config`, `metadata`, `attributes`, `params`, `metrics`) are free-form
  objects without a schema version, and `orgs_organization.settings` is
  unused.
- No runtime DDL. Adding a product, campaign or model is a row. Every schema
  change is a Django migration; `makemigrations --check` runs in CI.

## API surface (v1)

Conventions: a `NinjaAPI` mounted at `/api/v1`; response envelope
`{ "success", "data", "error", "meta" }` per the team standard, produced by a
custom renderer; `error` follows RFC 9457 fields (`code`, `title`, `detail`,
`fields[]`, and `instance`: the path of the record the problem is about, such
as the identity conflict a refused submission was recorded as) through Ninja
exception handlers and never contains stack traces or SQL; keyset cursor pagination on `customers_list`, `communications_list`,
`decisions_list`, `dashboard_results`, `reviews_queue_decisions` (oldest first, keyed on `created_at` ascending; a cursor from another ordering is refused with 422), `reviews_list`, `labeled_examples_list`, `experiment_runs_list`, `datasets_list`, `dataset_versions_list`, `annotation_tasks_list`, `annotation_items_list` (in the task's order, keyed on `created_at` ascending), `contact_attempts_list` (keyed on `occurred_at`) and `customer_status_list` (keyed on `updated_at`), whose `data` is a page
(`data.items` and `data.next_cursor`), while every other list returns
`data` as a plain array (`meta.next_cursor` exists in the envelope but is
always null); idempotent ingest through the `idempotency_key` body field and
natural keys (`interaction_ref` on the channel, else a key derived from
channel, customer, campaign and text), with no `Idempotency-Key` header;
`X-Request-Id` echoed; auth by session cookie (with
CSRF) or `Authorization: Bearer ig_...`. Auth flows themselves are served by
allauth headless under `/api/auth/*`.

| Module | Endpoints (Phase) |
|---|---|
| auth (allauth headless) | login, logout, session, signup by invitation, email verification, password reset, MFA (1) · OIDC providers (5) |
| me, orgs | `GET /me` (`me_get`), `POST /me/active-org` (`me_set_active_org`), `POST /orgs` (`orgs_create`), `GET/PATCH /orgs/current` (`orgs_current`, `orgs_update`: from slice 2.3 also `review_sla_hours`, `training_consent`, `data_origin`; from 2.8 `mask_pii`; from 3.3 `inbox_enabled`, with `inbox_prefix` and `inbox_scanned_at` in `OrgOut`), `POST /orgs/current/inbox/scan` (`inbox_scan`, 3.3: owners and admins, session only, 202 `{queued}`, 409 `inbox_disabled`, audited `inbox.scan_requested`) and `GET /orgs/current/inbox/files` (`inbox_files_list`, 3.3: the manifest, keyset pages), both served by the communications slice, `GET /orgs/current/members` (`members_list`), `PATCH/DELETE /orgs/current/members/{membership_id}` (`members_set_role`, `members_remove`) (1) · `GET /orgs/current/audit-events` (`audit_events_list`: owners and admins, `audit.view`; session only; filters `action`, `subject_type`, `subject_id`, `actor_kind`, `actor_user_id`; keyset pages; throttled per caller) (2) |
| invitations, API keys | `GET/POST /orgs/current/invitations` (`invitations_list`, `invitations_create`), `DELETE /orgs/current/invitations/{invitation_id}` (`invitations_revoke`), `POST /invitations/lookup` (`invitations_lookup`), `POST /invitations/accept` (`invitations_accept`), `GET/POST /orgs/current/api-keys` (`api_keys_list`, `api_keys_create`), `DELETE /orgs/current/api-keys/{api_key_id}` (`api_keys_revoke`) (1); the two DELETEs revoke and keep the row. The two lists require what their writes require, `members.manage` and `api_keys.manage` (owners and admins); no API key holds either, so other roles and every key get 403. Lookup and accept are public and take the token in the request body, never in the URL (ADR-0015); accept signs the browser in, so it checks CSRF itself |
| products, campaigns, policies | `GET/POST /products` (`products_list`, `products_create`), `GET/PATCH /products/{product_id}` (`products_get`, `products_update`), `GET/POST /campaigns` (`campaigns_list`, `campaigns_create`), `GET/PATCH /campaigns/{campaign_id}` (`campaigns_get`, `campaigns_update`), `GET/POST /campaigns/{campaign_id}/policies` (`policies_list`, `policies_create`: a new version), `GET /campaigns/{campaign_id}/policies/current` (`policies_current`) (1); no DELETE: products and campaigns are archived (ADR-0014) |
| customers | `GET /customers?q=` (`customers_list`), `POST /customers` (`customers_resolve`: resolve or create from a phone or email; 201 new, 200 matched, 409 conflict), `GET /customers/{mid}` (`customers_get`, with `merged_into_mid`; the list hides merged customers), `PATCH /customers/{mid}` (`customers_update`), `POST /customers/{mid}/identifiers` (`customers_add_identifier`), `GET /identity-conflicts?status=` (`identity_conflicts_list`, open conflicts by default) (1) · `GET /identity-conflicts/{conflict_id}` (`identity_conflicts_get`; a 409 `identity_conflict` names it as `error.instance`; from 2.6 with `verdict`, `survivor_mid`, `resolved_at` and `candidates`), `POST /customers/{mid}/merge` (`customers_merge`: `{mid}` is the survivor; body `merged_mid`, `conflict_id`, `note`; `customers.merge`, session only; 409 `conflict_not_resolved`, `already_merged`; the planned `GET /customers/{mid}/timeline` was dropped in 2.5) (2) |
| contacts | `POST /contact-attempts` (`contact_attempts_create`: `{attempts: [1..1000]}`, a report per record), `POST /contact-attempts/import` (`contact_attempts_import`: multipart `.csv`/`.jsonl` in import format v1, up to 10,000 rows and 10 MiB; 422 for a file that cannot be read), `GET /contact-attempts?customer=&campaign_id=&channel=&outcome=` (`contact_attempts_list`, newest `occurred_at` first; `customer` covers the merge group), `GET /contact-attempts/summary?customer=&campaign_id=` (`contact_attempts_summary`: per-campaign metrics), `GET /contact-attempts/{attempt_id}` (`contact_attempts_get`) (2); session or API key, throttled; writes need `communications.ingest` |
| communications | `POST /communications/extract` (`communications_extract`), `POST /communications` (`communications_create`, JSON) and `POST /communications/upload` (`communications_upload`, multipart), both with `?wait=` (201 scored, 202 queued, 200 replay), `GET /communications/{communication_id}` (`communications_get`), `GET /communications?customer=&campaign_id=&status=` (`communications_list`) (1); `batch_id` filter and field (3) · from 4.6 (ADR-0034): `communications_upload` takes a `.eml` (at most 1 MiB; channel `email`; a channel named beside it must be `email`; 409 `email_stored_for_another_customer` for a resend naming another customer), `communications_extract` previews one (`ExtractOut.email`: `sender`, `sent_at`, `reply_chars`, `subject_scored`, `attachments`, `quoted_lines`, `has_message_id`, null for a `.txt`; the sender and `Date` fill `customer_email` and `date_of_call`, a product the subject names `product_id`), both check `communications.ingest` before reading the file and are throttled (`write`), `communications_create` takes `CommunicationCreateIn` (`text`, or a `form`: `rating`, `max_rating` 1-100, up to 20 `answers` of `question` and `answer`, `comment`; channel `form`, implied), `communications_list` takes `channel`, and `CommunicationOut` carries `form_rating`, `form_max_rating`, `email_attachments` and `email_quoted_lines` |
| assessments, decisions | `GET /communications/{communication_id}/assessments` (`assessments_list`), `GET /decisions/{decision_id}` (`decisions_get`), `GET /decisions?customer=&campaign_id=` (`decisions_list`; `customer` covers the merge group) (1); decisions carry `source`, `author_display`, `supersedes_id` and `policy_version` (2) · `DecisionOut` gains `window_start`, `window_end`, `missing_channels` (the policy's expected channels without an input) and `fusion` (the fusion applied: `average`/`weighted`; null in `default`), `DecisionInputOut` gains `communication_id`, `CurrentDecisionOut` and `ResultOut` gain the bounds; `communications_get`'s `decision` is the version that covers the communication (the one it produced, else its window's current one) (4.7, ADR-0035) · `POST /decisions/{decision_id}/recompute` (`decisions_recompute`, 4.8: `catalog.manage`, session only, the `write` throttle; 201 with the new engine version; 409 `no_change`, `decision_superseded`, `human_verdict_current`, `window_waiting`, `legacy_decision`, `model_inactive`, listed in its 409 schema `RecomputeProblemOut.code`) · `DecisionOut` gains `review_reason` (`no_valid_input`) and `CommunicationDetailOut` (`communications_get`, `communications_create`, `communications_upload`) gains `waiting` (the communication's waiting window: `window_id`, bounds, `cutoff_at`; null once decided); a failed or skipped communication of a windowed campaign shows its window's current version as its `decision` (4.8) |
| reviews | `GET /reviews/queue/decisions` (`reviews_queue_decisions`: current decisions in review, oldest first; filters `assignee` any/me/unassigned, `campaign_id`, `overdue`, `q`), `GET /reviews/queue/conflicts` (`reviews_queue_conflicts`: open identity conflicts, oldest first; `assignee`, `overdue`, `q` over candidate MIDs and names), `GET /reviews/summary` (`reviews_summary`, with the conflict counts), `PUT /reviews/assignments` (`reviews_assign`: `subject_kind` decision with `decision_id`, or conflict with `conflict_id`), `DELETE /reviews/assignments/{assignment_id}` (`reviews_unassign`), `POST /reviews` (`reviews_create`: decide or override on a decision, or a conflict verdict `same_customer` with `survivor_mid`, `different_customers` or `not_actionable`; 409 `decision_superseded`, `not_in_review`, `no_change`, `opt_out_locked`, `conflict_already_resolved`), `GET /reviews?decision_id=&communication_id=&customer=&reviewer=me&kind=` (`reviews_list`), `GET /reviews/{review_id}` (`reviews_get`) (2); session only, throttled; writes need `reviews.decide` |
| dashboard | `GET /dashboard/summary` (`dashboard_summary`; from slice 2.5 also `not_contacted`, `contacted`, `awaiting_decision`), `/results` (`dashboard_results`), `/activity?days=` (`dashboard_activity`), `/score-distribution` (`dashboard_score_distribution`), all with `?campaign_id=` (1); summary and results read the `decisions_current` view, so a merged pair counts once and shows under its survivor; results carry the decision provenance fields (2) |
| customer status | `GET /customer-status?campaign_id=&product_id=&status=&customer=` (`customer_status_list`: the `customer_campaign_status` rows, newest activity first, keyed on `updated_at`; `customer` covers the merge group), `GET /customer-status/summary?campaign_id=` (`customer_status_summary`: pairs per status) (2); any member or key, throttled · `CustomerStatusOut` gains `waiting` (the pair's waiting windows, soonest cutoff first; a waiting window above the current decision makes the status `awaiting_decision`) (4.8) |
| batches | `POST /batches` (`batches_create`: `name`, `defaults`, 0-1,000 `records` as `CommunicationIn`, `finalize`; 201), `POST /batches/{batch_id}/records` (`batches_records_add`: 1-1,000; 409 `batch_not_open`, 422 `batch_too_large` past 10,000), `POST /batches/{batch_id}/finalize` (`batches_finalize`: idempotent; 422 `batch_empty`), `POST /batches/upload` (`batches_upload`: multipart `.jsonl`, `.csv` or `.zip` of `.txt` (and from 4.6 `.eml`, ADR-0034), at most 50 MiB and 10,000 records, the defaults as form fields; 202; 422 for a file that cannot be read, nothing stored), `GET /batches?status=&source=` (`batches_list`, newest first), `GET /batches/{batch_id}` (`batches_get`, with progress: records by outcome, its communications by scoring status), `GET /batches/{batch_id}/records?outcome=` (`batches_records_list`, file order) (3); session or key, throttled; writes need `communications.ingest`; `communications_list` gains `batch_id` (ADR-0025) · `GET /batches/{batch_id}/events` (`batches_events`: server-sent `progress` and `end` events with whole `BatchOut` snapshots, `core/sse.py`; five minutes per stream, 10 open streams per member or key), `POST /batches/{batch_id}/cancel` (`batches_cancel`; 409 `batch_finished`) (3.1) · `POST /batches/{batch_id}/retry` (`batches_retry`: failed and conflicting records that still hold their text back to pending with new jobs, failed scoring again; answers `BatchRetryOut` (`records` and `scoring` queued, both 0 when nothing could be, and the batch); audited `batch.retried`; 409 `batch_not_retryable`) (3.2) · a default `prompt_style` the model its defaults settle cannot take (the named model, else the campaign's current policy's, else any active model with no campaign) is 422 at creation (4.2) |
| models | `GET /models` (`models_list`) (1) · from 4.2 (ADR-0030) session only and throttled: `GET /models` (`models_list`: the built-ins and the organization's own, with `family`, `owned`, `artifact_sha256`, `calibrated`), `GET /models/{model_id}` (`models_get`: the configuration, the headline metrics, the size, the base model, who registered it; from 4.3 `calibrations`, one per prompt style, with method, params, fit and metrics), `GET /models/{model_id}/promotions` (`model_promotions_list`: a keyset page, newest first; `reason` empty on a built-in's rows), `POST /models/{model_id}/promote` (`models_promote`: `reason`, `evidence_run_ids`, runs that scored the version's bytes; 409 `model_not_candidate`, `model_not_evaluated`, `model_name_active`, `artifact_mismatch`) and `POST /models/{model_id}/demote` (`models_demote`: `reason`; 409 `model_in_use`, `model_not_active`), both `models.promote` (owners, admins) and answering with the version; a built-in or another organization's version is not found for a write (4) · `policies_create` takes `model_version_id` (an active model the organization may use; 422 otherwise), `PolicyOut` and `CampaignOut` carry `model_version` (null: the default), `campaigns_list` takes `model_version_id` (4.2) · `policies_create` takes `score_kind` (`raw`/`calibrated`; `calibrated` needs `model_version_id` and that model's calibration, 422 `score_kind` otherwise), `PolicyOut` carries it, `DecisionInputOut` carries `score_kind` and `review_reason` (`calibration_missing`, `calibration_missing_for_style`), and the review queue item (`reviews_queue_decisions`) carries `review_reason` too; `models_list`'s `calibrated` means a calibration for the version's default prompt style (4.3, ADR-0031) · `policies_create` takes `cost_review` (0 or more) and `source_run_id` (a `threshold` run the organization may read that holds the version's threshold, band, costs, score kind and model; 422 `policy_run_mismatch` otherwise), and `PolicyOut` carries both; `policy.version_created` names the run in its context (4.5, ADR-0033) · `policies_create` takes `channel_weights` (0, or 1e-6 to 1e6, per channel, not all 0; a channel not named weighs 1), `expected_channels` (each once), `within_channel` (`latest`/`mean`) and `review_on_conflict`, `fusion` is `average` or `weighted` (422 otherwise), and `PolicyOut` carries all four; none is part of a run's match (4.7, ADR-0035) · `fusion` may be `learned` with its numbers in `config.learned` (422 `learned_config_invalid`, field `config.learned`), `PolicyOut.learned` shows them (`schema_version`), and a `source_run_id` may name a `fusion` run, whose model, score kind and weights or learned numbers the version must carry (4.9) · `models_compare`'s `fused_not_replayed`: a windowed campaign's fused decisions are not replayed (4.7) |
| shadow scoring | From 4.4 (ADR-0032), `research.manage`, session only, throttled (`read`, `write`): `GET /campaigns/{campaign_id}/shadow-rules` (`shadow_rules_list`: enabled first, then the newest), `POST /campaigns/{campaign_id}/shadow-rules` (`shadow_rules_create`: `model_version_id` a candidate or an active version the organization may read, `prompt_style` blank for the model's own default, `sample_percent` 1-100; 201; 409 `shadow_limit` (three enabled), `shadow_rule_exists`; 422 `model_version_id` with one answer for a disabled model, another organization's or none; `shadow.started`), `DELETE /campaigns/{campaign_id}/shadow-rules/{rule_id}` (`shadow_rules_stop`: keeps the row; `shadow.stopped`; a second stop writes nothing), `GET /communications/{communication_id}/shadow-assessments` (`shadow_assessments_list`: with `primary_id`, `score_kind`, `score_used`, `calibration_missing` and the evidence), and, served by the experiments slice under `/models` (`comparison_router`), `GET /models/{model_id}/comparison?campaign_id=&from=&to=&prompt_style=&active_model_id=` (`models_compare`: the last 30 days by default, 422 on `to` when 30 days before it underflow; calls the shadowed version decided itself left out (`self_scored`); `active_models` with what each decided and had shadowed; coverage; agreement with its Wilson interval and the 3×3 confusion over model-judged calls (`guard_decided` apart); the six decision transitions continue to stop first with `replayed` and `unchanged`; accuracy against people per source (annotation, review, override) with `n` and an exact McNemar test; and per scenario and per style) and `GET /models/{model_id}/comparison/disagreements?...&active_model_id=&active_label=&candidate_label=` (`models_compare_disagreements`: a keyset page of ids, the active model's id, both labels and scores, never text) |
| LLM providers | From 4.10 (ADR-0036; 4.11 adds the `anthropic` and `google` providers: both need a `secret`, and `orgs.models.DEFAULT_BASE_URLS` is where a form starts), session only (every one refuses API keys), throttled (`read`, `write`): `GET /orgs/current/llm-credentials` (`llm_credentials_list`: label, provider, `base_url`, `host`, model, `secret_prefix`, status, `daily_request_cap`, `calls_today` (since midnight UTC), `consent_granted`, `last_used_at`, `last_error_code`), `POST /orgs/current/llm-credentials` (`llm_credentials_create`: `label`, `provider`, `base_url`, `model`, `secret` (write-only), `daily_request_cap`; 201; 422 `host_not_allowed`, `endpoint_invalid`; 409 `llm_unavailable`, `credential_label_taken`; `llm_credential.created`), `DELETE /orgs/current/llm-credentials/{credential_id}` (`llm_credentials_revoke`: keeps the row, empties the sealed secret, answers it; `llm_credential.revoked`), `POST /orgs/current/llm-credentials/{credential_id}/test` (`llm_credentials_test`: one fixed, invented sentence, no consent needed; `outcome`, `latency_ms`, `status_code`, `llm_call_id`; 409 `credential_revoked`, `llm_daily_cap_reached`; 422 `host_not_allowed`; `llm_credential.tested`), all `credentials.manage` (owners, admins) and served by the communications slice, which records the calls; `GET /orgs/current/egress-consents` (`egress_consents_list`: `credentials.manage`; each host's newest row, `statement_version`, `allowed_hosts`), `POST /orgs/current/egress-consents` (`egress_consents_grant`: `host`, `slug`; 422 `slug_mismatch`, `host_not_allowed`; granting what is granted writes nothing) and `POST /orgs/current/egress-consents/revoke` (`egress_consents_revoke`: `host`; answers the state, null when none), both `egress.consent` (owners); `POST /models/llm` (`llm_scorers_create`: `credential_id`, `name`, `version`, `label`, `description`; `research.manage`; 201 with the candidate; 409 `consent_missing`, `credential_revoked`, `model_version_taken`); `ModelVersionOut.llm` (provider, host, model, prompt version, credential id; null for other families); an assessment's `evidence.llm` (schema 3) holds the provider's model id, prompt version, the model's own label and probabilities, `grounded`, `quote_count`, `dropped_quotes`, `truncated`, the rationale and the quotes (empty once purged) · `policies_create` and `shadow_rules_create` answer 409 `consent_missing` for an LLM model without consent; ingest never does (the job refuses the call, so an opt-out is still stored and decided) · fix round 1: `egress_consents_list` also returns `statement` (the consent dialog's text) and each item's `stands` (granted under the current `statement_version`, 3 from fix round 2: the statement says plainly that masking is best-effort) |
| backfills | From 4.11 (ADR-0036), `research.manage`, session only (API keys get 401), throttled (`read`, `write`), served by the communications slice: `POST /models/{model_id}/backfills/estimate` (`backfills_estimate`: `campaign_id`, `range_from`, `range_to`, `limit` 1-10,000, `mode` jobs/provider_batch, `prompt_style`; answers `count`, `requests`, `characters` (an upper bound from stored lengths) and `characters_sampled` (true for a remote version when the count is not 0), `request_bytes`, `cap_remaining`, `consent_granted`, `batch_supported`, `fits_one_batch`, `count_token`; writes nothing; 404 for a model the organization may not shadow or a campaign that is not its own; 422 `backfill_mode_unsupported`), `POST /models/{model_id}/backfills` (`backfills_create`: the same body and `count_token` (64 hex characters, else 422 on the field); 201 `BackfillOut`; 422 `backfill_changed`, `backfill_empty`, `backfill_too_large_for_batch`; 409 `consent_missing`, `llm_daily_cap_reached`, `backfill_in_progress`; `backfill.started`), `GET /models/{model_id}/backfills` (`backfills_list`: a cursor page, newest first), `GET /backfills/{backfill_id}` (`backfills_get`: `status`, `total`, `done`, `failed`, `error_code`, `submitted`, `submitted_at`, `last_polled_at`, `created_by`, `completed_at`) and `POST /backfills/{backfill_id}/cancel` (`backfills_cancel`: 409 `backfill_not_running`; `backfill.cancelled`) |
| datasets, experiments | `GET /labeled-examples?label=&source=` (`labeled_examples_list`: `research.manage`, session only) (2) · `GET /experiments/runs?name=&kind=&split=&purpose=&model=` (`experiment_runs_list`: the project's runs and the organization's own, newest first), `GET /experiments/runs/{run_id}` (`experiment_runs_get`: provenance, metrics with intervals, the per-item rows with ids, labels and scores, never text; every run carries `test_looks`, its owner's reads of the test split of its dataset version; from 4.3 a `calibrate` run's `calibration`: method, settings, params, `n`, what was left out, and the figures with the reliability tables; from 4.5 a `threshold` run's `threshold`: stage, settings, score kind and calibration, source run, counts, the choices with their figures and, on test, the comparisons with their verdicts; from 4.9 a `fusion` run's `fusion` (`RunFusionOut`): stage, settings, costs, score kind, texts, choices, figures per method and pattern, rows per case, pattern and method, comparisons and `selection_run_id`), `GET /experiments/hypotheses` (`experiments_hypotheses`, 4.12: H1, H2 and H3 as their protocols read them, per dataset version the tally and each verdict with its primary figure, 95% interval, `n` and the runs behind it, and `provisional` where the version is; the project's data, the same for every organization, from the summary files in `experiments/hypotheses/` (in the package, since the image carries no `experiments/` folder), written by `experiments/thesis_numbers.py` from the run exports and held to them by `test_thesis_numbers_index.py`; `research.manage`, session only, the `read` throttle), `GET /datasets` (`datasets_list`), `GET /datasets/{dataset_id}/versions` (`dataset_versions_list`), `GET /datasets/versions/{version_id}` (`dataset_versions_get`: the manifest, counts and checksums), all read-only, `research.manage`, session only, the `read` throttle (4.0, ADR-0028) · `POST /datasets` (`datasets_create`: the organization's dataset, `intent` or (4.9) `multichannel` with its `case_label_rule`; 409 `dataset_name_taken`), `POST /datasets/{dataset_id}/versions` (`dataset_versions_create`: task ids, an optional period of review examples read in UTC, a seed and a note; 201; 409 `task_not_closed`, 422 `dataset_empty`, `dataset_too_large` (over 20,000 communications), `dataset_leakage` naming checks and item keys; earlier versions pin their items, registered-test and baseline-probe copies stay in test, baseline training-line copies in train (a copy needs five tokens), texts the organization's other datasets train or validate on stay out of test, of unpinned items joining items settled in two splits some are left out (`bridge`: each joined to two splits, then those joined to the split fewer of them reach, sound but not always the fewest; 4.3) before any pinned one, a cut that leaves a split empty is refused (422 `dataset_split_empty`), and one that strands more than a quarter of its items (texts in a registered test split an earlier version trained or validated on; `provenance.stranded` reports them below that) is refused (422 `dataset_stranded`) (4.3), earlier versions decide a component's split before text pins, only the items pinned elsewhere are listed in `provenance.excluded`, and contained texts in two splits are reported in `leakage_report.reported`, never refused; one organization's cuts take turns; the project's datasets 404), `POST /datasets/{dataset_id}/versions/preview` (`dataset_versions_preview`, 4.3: the same body, a dry run written nowhere: the counts, `excluded`, `stranded`, the leakage report and the `refusal` the cut would meet, or null), `GET /annotation-tasks?status=` (`annotation_tasks_list`, with progress by state and raw agreement), `POST /annotation-tasks` (`annotation_tasks_create`: name, instructions, label rule, `kind` (`communication`, the default, or `case`, 4.9) and, for a communication task, a selection of campaign, event period, channel, "in no other task", sample size ≤ 5,000 and seed; 201; 422 `task_empty`; a case task takes no selection and by default the label rule `wts-case-rule-1`; the other kind's rule is refused (422)), `POST /annotation-tasks/{task_id}/items` (`annotation_items_create`, 4.9: `{kind: "case", customer_id, campaign_id, window_id, window_end?}`, a month for a monthly campaign or `rolling_30d` with its end; 201 with the item; 404 for another organization's task, customer or campaign; 422 `case_not_windowed`, `case_empty`, `task_kind_mismatch`; 409 `case_too_large` (over 50 texts), `item_unavailable`, `case_in_task`, `task_full` (2,000 cases), `task_closed`; `annotation_item.created` with the task, the item, the window's id and the count of texts; cases are served in a secret order (`order_key`, an HMAC keyed from `SECRET_KEY`), shown as `position` ranks; the list shows a case's `added_by_display` and withholds its times), `GET /annotation-tasks/{task_id}` (`annotation_tasks_get`), `POST /annotation-tasks/{task_id}/close` (`annotation_tasks_close`; 409 `task_has_disputes`, `task_closed`), `GET /annotation-tasks/{task_id}/next` (`annotation_items_next`; 204 when none), `GET /annotation-tasks/{task_id}/items?state=` (`annotation_items_list`: both annotations once an item has two), `GET /annotation-tasks/{task_id}/items/{item_id}` (`annotation_items_get`: the text, or a case's `case` (its window, its texts by event time or receipt in event-time order, each channel, event time and text alone, and their `texts_digest`), and the caller's own annotation; both and the adjudication from two on for `research.manage`), `POST .../items/{item_id}/annotations` (`annotations_create`; 201; 409 `already_annotated`, `item_complete`, `task_closed`, `item_unavailable`; a case's sends the `texts_digest` it was shown, 422 without it, 409 `case_changed` when the texts changed since, `case_too_large` once it grew past 50, `adder_not_blind` for the member who added it), `POST .../items/{item_id}/adjudication` (`adjudications_create`; 201; 409 `not_disputed`; a case's with its digest, as an annotation), `GET /annotation-tasks/{task_id}/agreement` (`annotation_tasks_agreement`: raw agreement, kappa per pair, alpha, the confusion, each with its `n`): session only, throttled, `research.manage` except the task list and detail, `next`, the item detail and `annotations_create`, which take `datasets.annotate`; no payload of the annotate view carries another person's label before two, the model's output, a seeded `expected` or the communication's id; agreement covers every item holding two annotations, whatever its state (4.1, ADR-0029) |
| exports | `GET /exports/decisions?format=&campaign_id=&from=&to=&current_only=` (`exports_decisions`: every version oldest first, or the current one per pair; `mid` effective, `decided_mid` the row's own, `communication_id` the producing communication, a fused version's newest input; from 4.7 `window_start` and `window_end` as the last columns), `GET /exports/customer-status?format=&campaign_id=&product_id=&status=` (`exports_customer_status`: the status view's rows, names included), `GET /exports/contact-attempts?format=&campaign_id=&from=&to=` (`exports_contact_attempts`: import format v1 with `mid` = effective customer and phone/email/name empty, so it re-imports as duplicates) (2); CSV (default, formula-guarded) or JSONL (lossless) as an attachment, built in memory under a 50,000-row cap (422 `export_too_large`); `data.export` (owners, admins, analysts; keys by explicit scope), session or key; the `export` throttle (10/hour); one `export.downloaded` audit row per download, none for a refusal (ADR-0023) |
| system | `GET /health` (`system_health`), `GET /ready` (`system_ready`) (0) · `GET /csrf` (`system_csrf`, primes the CSRF cookie) (1) |
| internal | `/internal/admin/` Django admin, staff-only (0) |

OpenAPI is exported in CI (`manage.py export_openapi > openapi.json`); the
TypeScript client in `packages/api-client` is regenerated from it, and the
build fails if the committed client is stale.

## Auth

- **Web sessions.** Django's DB-backed sessions with a `__Host-` cookie
  (httpOnly, Secure, SameSite=Lax, Path=/). Login, logout, email
  verification, password reset and MFA go through allauth headless in
  browser-client mode (`/api/auth/browser/v1/*`, its OpenAPI document feeds
  the generated client). Open signup is closed; accounts come from
  invitations (an `orgs` feature: `POST /orgs/current/invitations` emails a
  single-use link to `/signup?token=…`; the signup page looks the token up
  from the server with `POST /invitations/lookup` (a 404 or 422 refuses the
  link; any other failure asks the invitee to try again), and its form's
  `POST /invitations/accept`, sent from the browser with the CSRF header,
  creates the verified account, membership and session, both with the token
  in the request body) or from the `bootstrap` command. Sessions expire and
  can be revoked instantly from the admin.
- **CSRF.** Django's CSRF middleware. The CSRF cookie is readable by the
  Next.js client, which sends `X-CSRFToken` on every mutating request;
  because the app's pages are rendered by Next.js, the browser client primes
  the cookie through `GET /api/v1/csrf` before its first mutation.
  `CSRF_TRUSTED_ORIGINS` names the single app origin. Ninja exempts its
  views from the middleware and checks CSRF in session auth:
  `core/auth.py::SessionAuth` checks it whenever the request carries the
  session cookie, whatever else it carries, and steps aside without one, so
  a cookie-less API-key request reaches key auth and needs no token. Ninja's
  own class checks CSRF before it reads its cookie and raises a 403, and
  Ninja's auth loop stops at the first auth class that raises, so with it
  every API-key write sent without a CSRF token was refused.
  `POST /invitations/accept` checks it itself (`ninja.utils.check_csrf`,
  refused with session auth's 403): it signs the browser in, and its router
  has no auth class, so without the check a cross-site form could sign a
  visitor into an account the attacker invited. `POST /invitations/lookup`
  needs none: it writes nothing, and the signup page's Server Component
  calls it without a token. Server Components forward the session cookie
  for reads only.
- **API keys.** `ig_<prefix>_<secret>`; only a hash is stored; scopes, and a
  per-key throttle from slice 2.1 (no throttle exists yet); shown once at
  creation. A Ninja `APIKeyHeader` auth class resolves them. Key requests
  need no CSRF token; one that also carries the session cookie is
  CSRF-checked and, with a valid session, acts as the member
  (`orgs/context.py::current_actor`), so integrators send no cookies. A new
  write that accepts keys joins `KEY_WRITES` in
  `tests/api/test_api_key_csrf.py`. Scopes gate writes only: every read but
  the pending-invitation and API-key lists is open to every key of the
  organization (`org.view` is not checked; `09-phase-2-plan.md`, 2.0's
  "Left open").
- **RBAC.** Roles per organization live in `memberships`; a permission
  matrix in `domain/auth` is checked in the service layer with a test for
  every (role, action) pair. Django's `is_staff` / `is_superuser` gate only
  the internal admin.
- **Admin.** `/internal/admin/`, staff-only, MFA required, behind the
  proxy's fence (above; ADR-0040); every model registered; append-only tables
  read-only, the policy versions on a campaign's page included; customer
  identifiers shown read-only on the customer's page, because only
  `customers.services` normalizes them and keeps their positions; an
  organization's `mid_sequence` shown read-only and an existing
  organization saved with only the fields staff changed on the page
  (compared with the values it loaded), so `allocate_mid` stays the
  counter's only writer and a setting changed through the API meanwhile is
  kept; memberships read-only, on
  the organization's page and on their own, because they change only
  through `orgs.services` (`change_member_role` and `remove_member` count
  owners under the organization's lock); Procrastinate job pages included.
  Fields a service owns are read-only and rows only a service creates are
  not added here (slice 2.1): a customer's MID and organization, a product's
  organization, a campaign's organization and product, an invitation's
  organization, email, role and expiry, an API key's organization and
  scopes; customers, products, campaigns and organizations are never added
  in the admin, and identity conflicts and audit events are read-only.
  Organizations are never deleted: their audit events keep them (`PROTECT`,
  ADR-0016), and offboarding is a Phase 5 procedure. Admin edits write no
  audit events.
- **Next.js.** `proxy.ts` redirects unauthenticated routes to `/login` by
  checking the cookie's presence (cheap; Django remains the authority), and
  forwards the requested path and query in an `x-ig-path` request header so
  `requireSession()` can send an expired session back to the same page after
  login. Every `next` is limited to same-origin paths by `lib/safe-next.ts`.
  Server Components call the API through a server-only wrapper that forwards
  `cookies()`. Client code calls same-origin `/api/v1/*` through the generated
  client.
- **Org context.** Middleware resolves the active organization from the
  session or API key once per request and passes it explicitly to every
  service and selector call. Selectors scope every query with
  `.for_org(org)` by convention; the manager does not refuse a query without
  it, and the org-isolation tests check every list, detail and dashboard
  endpoint over tenant data.
- **Tenancy scope** (ADR-0039, `core/tenancy.py`). Every process starts with
  no scope: no setting names one. A thread works in none, one organization's
  (`org`), the identity lookups' (`auth`, read-only) or every row's (`system`,
  with a reason), held in a context variable and carried by the database
  session as two settings. Four layers keep the session and the thread in
  step, because the pool hands a session from one request or job to the next:
  every checkout applies the thread's scope (`connection_created`), entering
  and leaving apply at once, the pool's `reset` clears a returned connection
  (`OPTIONS["pool"]`), and an `execute_wrapper` compares the two before every
  statement and applies again when they differ (a known difference is repaired
  and logged in a deployment, and fails in the suite). A scope applied inside
  a transaction is recorded with a witness among its commit hooks, so a
  rollback that undid the `SET` leaves the record unknown; a rollback Django's
  API did not make is read off the statement that makes it, which is why live
  code has no transaction control but `atomic()`
  (`tests/unit/test_transaction_control_reach.py`). The services that cross
  organizations start with no scope whatever their caller held
  (`starts_unscoped`), select in `system` and work per organization.

  | Where | Scope |
  |---|---|
  | `OrgContextMiddleware`, a member's request | `org`, until the request ends |
  | `ApiKeyAuth`: the key lookup, then the request | `auth`, then `org` (left by the middleware's boundary) |
  | The lookups that find the organization (`memberships_for_user`, `membership_for`, `api_key_by_prefix`, `invitation_by_token`) | `auth` |
  | A stream's reads (`core/sse.in_org`), after the middleware returned | `org`, per read |
  | Creating an organization; the admin (`/internal/admin/` and a staff user, never the user alone) | `system` |
  | A task (`core/task_scope.py`, one declaration each): `per_entity`, `per_org`, `selects_work`, `no_tenant_data` | one read in `system` then `org`; `org`; `system` to select and `org` to work; none |
  | A management command (`core/command_scope.py`): none unless its class says `tenancy_scope = "system"` (`migrate` is a subclass of Django's), whatever scope its caller held | none, or `system` |
  | A test (an autouse fixture) | `system` |

  A transaction-mode pooler (PgBouncer in that mode, RDS Proxy without pinning)
  is incompatible: it would hand one client's session settings to the next.
  Django's own pool, inside the process, is the only pooler.

## Scoring pipeline (worker)

```
communication
  -> normalize (unicode, whitespace)            domain/text
  -> strip header block                         domain/extraction
  -> split speaker turns, pick scope            domain/speakers
  -> guards: opt-out, bare reply                domain/signals   (deterministic, model-independent)
  -> scorer.score(text, context)                scoring/<model>  (returns label, score, evidence parts)
  -> calibration (4.3: the version's, if any)   scoring/calibration (plain arithmetic)
  -> label by the policy band on the score its `score_kind` names
  -> assessment row (score, calibrated_score)
  -> decision engine (policy version, inputs)   domain/decisions (pure function)
  -> decision row + inputs
```

- `Scorer` is a protocol: `name`, `version`, `kind`, `load()`, `score()`.
  The registry maps `model_versions` rows to builders; weights load once per
  worker process and are warmed at start-up. From 4.2 (ADR-0030) `get_scorer`
  takes a `ScorerRef`: the built-ins as before, and a bundle model (the `tfidf`
  family, scored in plain Python from numbers in JSON) from its bundle, which the
  worker downloads once into `MODEL_CACHE_DIR/bundles/<sha256>/` and verifies
  before every first use; at most four bundle scorers stay loaded. The model that
  scores a communication is settled at ingest: the request's, else the one its
  campaign's current policy version names, else the default. From 4.3 (ADR-0031)
  the `onnx_classifier` family runs a trained encoder on onnxruntime and its
  tokenizer on `tokenizers` (both loaded in `Scorer.load()`), with a head of numbers
  applied in plain arithmetic; `manage.py train` (the `train` group, never the
  worker's image) trains and exports it.
- From 4.10 (ADR-0036) a `Scorer` says whether it is `remote`: only the `llm` family,
  an OpenAI-compatible endpoint named by the organization's credential, is. The
  pipeline never calls a remote scorer once a guard has decided (an opt-out takes the
  cap, 0.15; a bare reply calls no model); local scorers keep ADR-0012's `min(model
  score, 0.15)`. A remote version's scoring and shadow jobs that will call the provider
  run on the `llm` queue, in the `llm-worker` alone (`--queues llm --concurrency 4`, a
  120 s graceful shutdown), so a slow provider never holds a decision's slot; an opt-out
  or a bare reply, which the guards decide with no call, is queued on `scoring` at ingest
  whatever the version (`pipeline.needs_model`, asked at ingest alone), so a stop never
  waits for a provider; a job queued again (sweep, retries) goes to `llm` by SQL alone. Only a job of the `llm` queue, and a credential's test in the
  API, hold the permit to call (`communications.services.llm.remote_calls`; the default
  is no). Its call
  (`communications.services.llm.call`, the one way out, under a 90 s wall-clock
  deadline) runs before the scoring job's write transaction, holding no lock: short reads check the
  credential, the allowlist, the owner's consent, the version and the day's cap; the
  customer's turns go out masked (always) and cut at 12,000 characters between
  delimiters the text cannot forge; one `communications_llmcall` row is written in its
  own transaction; then the write transaction holds the version active (`hold_active`)
  as for any model and reads the credential and the consent again, so a demotion never
  waits for a provider, and a version disabled or a credential or consent revoked during
  the call fails the job with the answer discarded. The answer is validated (`scoring/llm/schema.py`), its
  score is `p_interested + 0.5 * p_uncertain`, and its quotes are kept only when they
  occur word for word in the text sent (evidence schema 3).
- The decision engine is a pure function of (assessments, policy, channel
  availability, window) so Phase 4 fusion and cost-sensitive thresholds slot in
  without touching persistence. The spec's §13 decision tests are its test
  suite.
- Evidence is a versioned Pydantic model: verdict, prompt (for NLI), cue hits
  with speaker and quote, weak cues, excerpt, and for the LLM scorer a grounded
  rationale with quoted spans. Stored as JSONB, rendered by the UI.
- Every assessment records `model_version_id`, `prompt_style`, `scored_scope`,
  latency and the guard that fired, so benchmark runs and production rows are
  comparable.
- **Shadow scoring** (4.4, ADR-0032). The decision's write transaction queues, through
  `core.queue`, one `shadow_score` job per model version an enabled rule of the
  campaign samples the call into (queue `shadow`, priority 5, key
  `shadow:<communication id>:<model version id>`; a failure to queue is logged and
  never fails the decision). The job runs the same pipeline with the version by its
  id (`serving.shadow_scorer`: a candidate or an active one, never a disabled one),
  under the policy the decision read, and inserts a `communications_shadowassessment`
  row and its evidence text in one short transaction that takes none of the decision
  path's locks, never for the version and style that decided the call. No decision,
  batch, sweep or stalled-job recovery waits for it or settles anything by it. The
  stack runs the `shadow` queue in a `shadow-worker` of its own (concurrency 1) and
  every other queue in `worker`; in any one process shadow jobs load bundles into a
  pool of their own (`registry.SHADOWS`), which never evicts or locks out the
  decisions' (`registry.DECISIONS`).

## Observability

- Logs: structlog, JSON in production, with `request_id`, `org_id`, actor,
  `job_id` bound per context. Two tests run a real scoring job through the
  worker, one scored and one whose scorer fails, and assert that the lines
  they search were captured, as the configured formatter renders them (the
  `rendered_logs` fixture in `tests/conftest.py`), before asserting that no
  transcript text is in them (`tests/integration/test_worker.py`:
  `test_a_scored_call_leaves_no_transcript_text_in_the_logs` and
  `test_a_call_whose_scorer_fails_leaves_no_transcript_text_in_the_logs_or_the_call`).
- Database errors are logged by type, SQLSTATE and constraint name, with
  their stack frames, and never with their message: Postgres' `DETAIL` line
  repeats the failing values (phones, emails, whole rows). The API's
  unhandled-error handler (`api/handlers.py::log_unhandled`) and the worker
  (`worker/tasks.py::log_scoring_failure`) log them that way;
  `communications_communication.error` stores the same fields
  (`safe_error`). The fields come from `core/db.py`, which labels an error
  with the SQLSTATE and constraint of the driver error it was raised from,
  never of one it was raised while handling. The shared log formatter
  (`config/logging.py::render_exception`) withholds the message of every
  database error and every SMTP error (`smtplib.SMTPException`, whose
  message names the recipient) anywhere in a rendered traceback's chain
  (`is_withheld`), whichever logger wrote it, as long as that logger reaches
  the root handler. Procrastinate, `django.request` and uvicorn's `uvicorn`
  and `uvicorn.error` do: uvicorn configures its loggers before it imports
  the app, and `configure_logging` then empties their handlers and makes
  them propagate.
- A failed email is logged by type and reply code (`core/mail.py::smtp_code`):
  `invitation_email_failed` for an invitation, and `account_email_failed`,
  with allauth's template, from `accounts/adapter.py::AccountAdapter.send_mail`,
  which renders the mail as allauth does, catches whatever the mail backend
  raises while sending (smtplib's refusals, Django's address checks and an
  API provider's reply may all name the recipient), and lets a
  password-reset or verification request finish as if the mail had gone
  out; a mail that fails to render still fails the request.
- The database server and Django's debug loggers follow the same rule.
  Postgres writes a failed statement's `DETAIL` and the statement with its
  values to its own log, so Compose's `db` runs with
  `log_error_verbosity=terse` and `log_min_error_statement=panic` and keeps
  the error line, which names the constraint, alone. `configure_logging`
  keeps `django.db.backends`, `django.template` and `botocore` at INFO, or
  `LOG_LEVEL` if higher (`VALUE_LOGGERS`): at DEBUG the first logs every
  statement with its parameters (under `DEBUG=True`), the second a template
  variable it fails to resolve with an exception that repeats the whole
  context (a password-reset mail's link), and the third each signed request
  to S3 with its canonical form and headers, the session token of temporary
  credentials among them.
- Request logs carry no query string, where a customer search sends a phone,
  email or name (`GET /api/v1/customers?q=…`), and no secret path
  parameter (ADR-0015). `core/request_logging.py` rewrites the `request`
  field of django-structlog's `request_started`, `request_finished` and
  `request_failed` lines to the method and the path, with each secret
  parameter (named `token`, `key`, `secret` or `password`, or ending in one
  after an underscore) shown as its name, `{share_token}` for a
  `<share_token>` segment. No route takes a secret in its path, since
  secrets travel in bodies or headers; the masking guards any route that
  would. The route the path resolves to says which text is secret, so a
  path no route matches is logged as it is, and one whose resolution fails
  otherwise, or whose secret a converter changed, shows as
  `(path withheld)`. The formatter shows Django's own 4xx and 5xx lines
  (`Not Found: …`) the same way, and other code that logs a request's path
  (`unhandled_api_error`'s `path`) uses `logged_path(request)`. uvicorn's
  access log prints the full target, so uvicorn runs with `--no-access-log`
  (the image, Compose and `just dev-api`), and `uvicorn.access` stays off
  the root handler: joining it would switch the access log back on, query
  strings included. `request_finished` already records every request. In
  `next dev`, which prints every request that matches a route with its full
  URL (`/signup?token=…` among them), `next.config.ts` turns the request log
  off (`logging.incomingRequests: false`); the standalone server in the web
  image logs no requests.
- Traces: with `OTEL_ENABLED`, the API process (`config/asgi.py`) exports
  spans over OTLP/HTTP from the Django and psycopg instrumentations. Under
  uvicorn the Django instrumentation records no request spans, because
  `opentelemetry-instrumentation-asgi` is not installed, so only psycopg's
  client spans leave the process, each as a root span. From slice 3.4 the
  worker (`manage.py scoring_worker`) sets up the same telemetry, with the
  service name `intentguard-worker`. Planned: request spans, worker spans,
  httpx, manual spans around guards, scorer and policy, and the enqueueing
  request's trace context stored on the job so a worker span links back.
- Metrics (slice 3.4): the worker exports `intentguard.jobs` (queue depth by
  queue and status, 0 when empty), `intentguard.jobs.oldest_age`,
  `intentguard.job.duration` (seconds, by task and outcome, from a
  Procrastinate worker middleware), `intentguard.job.outcomes` and
  `intentguard.batch.records`. No attribute names an organization, a
  customer or a file. `infra/grafana/` provisions the "IntentGuard jobs"
  dashboard in the `observability` profile's `otel-lgtm` container
  (`just up-observability`).
- Spans follow the logging rules (ADR-0015). The provider in
  `config/telemetry.py` (`PrivateTracerProvider`) wraps every SDK tracer
  and span through the public API and patches nothing. When a database or
  SMTP error is anywhere in an exception's chain, the exception event
  carries the traceback `render_exception` logs, and that error's message
  becomes its SQLSTATE and constraint, or its reply code, there and in the
  span status. URL
  attributes (`http.url`, `http.target`, `url.full`) lose their query and
  fragment, and `url.query` is dropped. A secret path parameter shows as its
  name in those and in `url.path`, as in the request lines. The provider
  resolves the path (decoded, without the script prefix) to find it: a path
  no route matches is kept, and one whose resolution fails otherwise is
  withheld. Captured headers (`OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_*`)
  are not filtered, so header capture stays off.
- Metrics: HTTP latency by route, queue depth and oldest-job age, job failures
  by task, scoring latency by model version, review rate, decisions by
  resolution, ingestion counts, model load time. None is exported yet: no
  `MeterProvider` is configured. Metric attributes need the same rules
  first, because Django's request-duration histogram can carry the raw
  `http.target` when no route matched.
- Health: `/health` (process), `/ready` (database reachable, connected as a
  role that is neither a superuser nor `BYPASSRLS` (ADR-0038) with
  `row_security` on (ADR-0039), migrations applied, queue table reachable).
  Workers write a heartbeat row.

## Storage and retention

- `ObjectStore` port (`core/objects.py`, Django's `objects` storage alias)
  with a filesystem implementation and an S3 implementation
  (`django-storages`) for AWS, run locally against LocalStack (ADR-0013). One
  contract suite checks both; S3 runs through moto in CI.
- Retention is an org setting (days). A nightly job nulls
  `communications.text`, deletes the raw object, and keeps hash, metadata,
  assessments and decisions. Scoring reads the text again under the row
  lock, so a purge that commits while a model runs leaves the communication
  `skipped` (`text purged by retention`) with no assessment or decision built
  from the purged text. Evidence quotes on assessments outlive the purge
  until slice 2.8 moves them off the append-only row.
- Ingest writes the raw object inside its transaction and deletes it if the
  transaction fails; a process crash between the write and the commit can
  still leave one object behind, which is accepted.
- Optional masking replaces phones and emails in
  stored text after identifiers have been extracted. The admin shows text
  under the same rules.
- An email is stored as its extracted text, and its raw object is that text
  (masked when masking is on), never the MIME file, so no header, encoded part
  or attachment outlives what the purge empties (ADR-0034).

## Deployment topologies

| Environment | Shape |
|---|---|
| Local | `infra/compose.yaml`: `db`, `migrate`, `api`, `worker`, `shadow-worker` (4.4: the `shadow` queue alone), `llm-worker` (4.10: the `llm` queue alone, the only worker that calls an LLM provider; it and the `api` alone hold `CREDENTIALS_KEYS`), `web`, `caddy`, `mailpit`. Every published port is on the loopback (`BIND_ADDRESS`). `infra/compose.localstack.yaml` adds LocalStack and moves raw objects to S3; `infra/compose.e2e.yaml` adds the `llm-stub` and lists it for the api and the workers (ADR-0036); `infra/compose.observability.yaml` adds `otel-lgtm` |
| Test server (ADR-0040) | The same `infra/compose.yaml`, deployed by Coolify Cloud to one Hetzner CAX11 (ARM64) with the server's variables (`docs/runbooks/test-server.md`). Coolify's Traefik terminates TLS in front of Caddy; later Cloudflare's tunnel does. Coolify hands every variable to every container, so each service names the five secrets as `withheld` and gets the ones it uses under the name its process reads (`infra/withheld_check.py`). Mail stops in Mailpit, behind a password. No backups |
| EC2 (thesis experiments) | One VM, the same Compose file with Caddy TLS; Postgres as RDS or local container (configurable, for the cost comparison); S3; CloudWatch agent. Terraform module |
| ECS Fargate (growth) | Services `api`, `worker`, `shadow-worker`, `llm-worker`, `web`; ALB; RDS; S3; Secrets Manager; OTel sidecar |

Two application images: `intentguard-api` (API via `uvicorn
intentguard.config.asgi`, worker via `manage.py procrastinate worker`, and
management commands share it; Compose builds it once, in `migrate`) and
`intentguard-web` (Next.js standalone). Three more carry what a deployment
without a checkout cannot mount: `intentguard-caddy` (the Caddyfile),
`intentguard-postgres` (the role scripts) and `intentguard-mailpit` (a
start-up check). `manage.py migrate` runs as a one-off task before the API
starts.

## Frontend structure

- Route groups `(public)` and `(app)`; the app layout owns navigation and the
  organization switcher.
- Reads in Server Components through the server-only API wrapper; `'use
  cache'` with `cacheLife('minutes')` only for catalogue-type data.
- Mutations and live lists through TanStack Query hooks generated by hey-api;
  mutations carry the CSRF header. After a write, `invalidateAfter` in
  `lib/api/invalidate.ts` marks every list it leaves stale, including lists
  only other screens read, with partial keys `[{ _id: "xxxList" }]` that
  cover every filter and page. A communication's detail page marks the
  `ingest` entry stale once, when its polling sees a pending call finish,
  because lists stay fresh for 30 s. Query keys carry no user or
  organization, so the whole cache is cleared (`queryClient.clear()`)
  whenever they change: on login, on logout once the server confirms it, on
  an org switch, and after creating an organization, accepting an invitation
  or removing yourself from one. The app shell remounts its page on an org
  switch. Changing your own role refreshes the page (`router.refresh()`), so
  the permission flags its Server Components derive render again. A screen
  requests a list only for a role that holds the permission the API
  requires for it: the members screen asks for pending invitations only
  with `members.manage` (and stops at once when you demote yourself), and
  the API keys screen asks for keys only with `api_keys.manage` and tells
  other roles that owners and admins manage keys.
- Forms with react-hook-form and Zod schemas that mirror the API's Pydantic
  schemas field for field.
- Error and loading boundaries per route; tables with server-side pagination
  and URL-synced filters.
- Tests: Vitest for components and hooks; Playwright journeys: login, upload
  to result to dashboard, review a decision, create an API key, import
  contact attempts and read the customer's contact history, resolve an
  identity conflict and merge, export the status rows and re-import an
  exported contact file, turn masking on in a fresh organization and read a
  masked transcript.
