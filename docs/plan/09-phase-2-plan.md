# 09 - Phase 2 plan: contact history, review workflow, governance

Status: plan for review · Date: 2026-10-30 · Base: `main` at `80477a3` · Scope and exit criteria: `05-roadmap.md`, Phase 2

## Overview

Phase 2 makes `Not contacted` real, gives reviewers a place to work, and keeps an audit trail. It ships as nine slices. Each slice takes one session and can ship on its own: migrations, API, regenerated client, UI, tests including org-isolation cases, docs and a green CI.

The first three slices lay foundations that every later write depends on:
- 2.0 fixes the Phase 1 defects that Phase 2 would build on.
- 2.1 makes every state change write an append-only, PII-free audit row in the same transaction.
- 2.2 adds provenance to decisions and makes `decisions_current` merge-aware, so the view is rewritten only once.

The rest of the phase follows:
- Reviewers get the decision queue early, fed by the demo data (2.3).
- Contact attempts (2.4) and the `customer_campaign_status` view (2.5) make `Not contacted` real.
- Identity conflicts join the queue, and confirmed duplicates merge by redirection (2.6).
- Exports round-trip through the contact importer (2.7).
- Retention removes every copy of transcript text while decisions remain, and masking becomes optional (2.8).

Three rules run through the plan:
- **History never moves.** Merges redirect through `Customer.merged_into`, human verdicts are new decision versions, and evidence snippets leave the append-only assessment row.
- **The database enforces the exit-criterion invariants where it can.** Append-only triggers, deferred constraint triggers for audit rows, and a CHECK that keeps `Not contacted` out of `decisions_decision`.
- **`/api/v1` only grows additively.**

The estimate is about 17 engineer-days against the roadmap's two weeks. Question 21 lists what to cut if two weeks is firm.

Exit criteria from 05, with the labels used below:
- **EC1**: replaying the same contact events twice changes nothing.
- **EC2**: unanswered and declined attempts count as failed; only connected attempts update first/last contacted.
- **EC3**: `Not contacted` appears only for customer-campaign pairs with no qualifying contact and no communication.
- **EC4a**: the reviewer journey passes end to end.
- **EC4b**: every review and override has an audit row.
- **EC4c**: exports round-trip through the importer.
- **EC5**: after the retention window, text and raw objects are gone and decisions remain.

## Before 2.0

The defects in 2.0 were verified at `80477a3`. This work landed on `main` after that, on 2026-10-30 (`f525fe4` to `06c806c`), and 2.0 starts from there:
- `Communication.event_date_only`, migration `communications/0003_event_date_only`, `_resolve_event_time` returning `(datetime, bool)`, and `CommunicationOut.event_date_only`. Phase 2 communications migrations therefore start at `0004`.
- Sentence-level evidence quotes in `domain/signals.py` and `domain/speakers.py`.
- `manage.py seed_demo` with `cli/demo/credit_cards.jsonl`:
  - six cards: HDFC Bank Regalia Gold, HDFC Bank Millennia, Axis Bank Magnus, Axis Bank ACE, Amazon Pay ICICI Bank, SBI Card SimplyCLICK;
  - 36 invented customers with `example.com` emails and phone numbers from the unallocated `+91 50` range, and 42 invented calls;
  - `just seed-demo`, `just seed-demo-stack` and `just reset`.

  This is the credit-card demo data the user asked for. Phase 2 extends this command (2.3, 2.4, 2.6) and does not write a second seed.
- Web changes to communications, dashboard, auth, session and `proxy.ts`.

Versions this plan relies on (from `uv.lock`):
- Django 6.1.2
- Django Ninja 1.7.3: built-in throttles; the operation itself adds `Retry-After`
- Procrastinate 3.10.0
- pytest-django 4.14.0
- psycopg 3.3.6
- hypothesis 6.170
- moto 5.2.5
- phonenumbers 9.0.42

## Slices

| Slice | Name | Goal | Depends on | Days |
|---|---|---|---|---|
| 2.0 | Phase 1 hardening | Fix the verified Phase 1 defects that Phase 2 builds on; write the data dictionary | in-flight work committed | 1.5 |
| 2.1 | Audit trail | Every service mutation writes append-only, PII-free audit rows in its own transaction | 2.0 | 2 |
| 2.2 | Decision provenance and merge-aware current state | Decisions carry source, author and `supersedes`; current state follows `merged_into` | 2.1 | 1 |
| 2.3 | Decision review queue | Assign, decide with label and note, override with reason; each verdict is a decision version, an audit row and a labelled example | 2.1, 2.2 | 2.5 |
| 2.4 | Contact attempts | Replay-safe API and CSV/JSONL import; only connected attempts count as contact | 2.1, 2.2 | 2.5 |
| 2.5 | Customer-campaign status | `customer_campaign_status` view; `Not contacted` derived from history only | 2.3, 2.4 | 1.5 |
| 2.6 | Identity conflicts and merge | Conflicts in the queue; resolve, then merge by redirection | 2.3, 2.4, 2.5 | 2 |
| 2.7 | Exports | Decisions, status and attempts as CSV/JSONL; the contact export re-imports unchanged | 2.4, 2.5 | 1.5 |
| 2.8 | Retention and masking | No transcript text survives the window; decisions remain; optional phone and email masking | 2.3, 2.7 | 2.5 |
| | Total | | | 17 |

2.3 and 2.4 do not depend on each other, so a second engineer can take one of them in parallel.

## Rules for every slice

- **Layers after Phase 2.** Both import-linter contracts in `apps/api/pyproject.toml`, and the layers line in CLAUDE.md, change in the slice that adds each app:

  `cli > api | worker > exports | reviews > dashboard > decisions | datasets > communications | contacts > modelregistry | customers | catalog | experiments > orgs > accounts > audit > core > scoring > domain`

  - The new apps (`audit`, `datasets`, `reviews`, `contacts`, `exports`) also join the ADR-0006 model-runtime forbidden contract.
  - Cross-slice model references are `"app.Model"` strings and point only downward in the layers.
- **New append-only tables.** These are `audit_auditevent`, `reviews_review`, `datasets_labeledexample`, `contacts_contactattempt` and `customers_customermerge`. Each one gets:
  - a `BEFORE UPDATE OR DELETE` row trigger calling `intentguard_forbid_change()`, in a migration that depends on `("catalog", "0002_policy_append_only")`, with reverse SQL `DROP TRIGGER IF EXISTS`;
  - `PROTECT` on every FK;
  - a read-only admin.

  The generic tests from 2.0 find these tables through `pg_trigger`.
- **Views.**
  - They are `RunSQL` with an explicit column list and reverse SQL. They read base tables only (no view on a view), so changing one view never forces another to be dropped.
  - Each is mapped to an unmanaged model. Django's autodetector writes a `CreateModel` without FKs for a new unmanaged model and ignores later field changes. `tests/integration/test_view_models_match_views.py` (added in 2.2) therefore compares every unmanaged model's columns with `information_schema.columns`.
- **Tenancy.**
  - New tenant models extend `OrgScopedModel`, composite unique constraints include `org`, and selectors start with `.for_org(org)`.
  - Every new list or detail endpoint gets a case in `tests/api/test_org_isolation.py`.
  - A write aimed at another org returns 404, with a test.
- **Writes.**
  - Services call `require(actor, Permission.X)`, run inside `transaction.atomic()`, write their audit rows in that transaction, and raise `DomainError` subclasses.
  - A unique-constraint race is caught by constraint name (`core/db.py::violated_constraint`, from 2.0) and never becomes a 500. A row lock whose holder may wait on inserts that reference the locked row, such as one on the organization, is `FOR NO KEY UPDATE` (06).
  - Every new mutating operation gets an entry in `tests/api/test_audit_coverage.py` (from 2.1).
- **Endpoints.**
  - An operation id on every endpoint, and `Status(code, body)` for non-200 responses.
  - A throttle from `core/throttling.py` (from 2.1).
  - Keyset pagination, with the cursor in `data.next_cursor`.
  - Session-only writes use `current_membership`.
  - A write that accepts API keys joins `KEY_WRITES` in `tests/api/test_api_key_csrf.py` (from 2.0), which sends it with a key and no cookies or CSRF token.
- **Permissions.** A new permission goes into `domain/auth.py`: `Permission`, `ROLE_PERMISSIONS`, and `KEY_ALLOWED_PERMISSIONS` if keys may hold it. It is mirrored in `apps/web/src/lib/permissions.ts` and tested for every role in `tests/unit/test_permissions.py` and `permissions.test.ts`.
- **Privacy** (ADR-0015, from 2.0). No transcript text, phone, email, name, address or secret may appear in logs, trace spans, problem details or audit payloads. Request lines and span URLs keep the path without the query string and show a secret path parameter by its name; secrets travel in request bodies or headers, never in URLs. Each slice extends the log-leak test to its new code paths, reading the `rendered_logs` fixture and asserting that the lines it searches were captured.
- **Database property tests (hypothesis).**
  - Roll back each example in a savepoint.
  - Suppress the function-scoped-fixture health check on purpose.
  - Keep `max_examples` modest, so the suite stays fast under `--reuse-db`.
- **Web.**
  - The generated client is the only way to call the API (ADR-0005).
  - After a mutation, invalidate every list another screen reads. A partial key `[{ _id: "xxxList" }]` covers all variants.
  - Use Palette 2 tokens; emerald, red and amber appear only on decision pills.
  - Playwright codes, names and phones are unique per run.

## 2.0 Phase 1 hardening

**Goal.** Fix the defects Phase 1 left behind that Phase 2 would build on; this covers the "fix bugs" request. Also write the missing data dictionary. At pre-flight, drop any item the in-flight work has already fixed.

**Exit criteria.** None directly. This slice is a prerequisite for EC1, because races must not return 500, and for EC5, because the purge race must be closed.

**Scope.** Each item was verified at `80477a3`.
1. **`create_organization` is not atomic.** `@transaction.atomic` at `orgs/services.py:55` decorates `_check_region`, so `orgs_create` writes the org and the owner membership in two separate autocommits.
   - Move the decorator to `create_organization`.
   - Also wrap `update_organization` and `customers.services.update_customer`: from 2.1 on, every audited write runs in a transaction.
2. **Unique-constraint races return 500.**
   - When two requests see the same new phone or email at once, both decide `NEW` and the second insert hits `uniq_identifier_org_kind_value`. Fix: `resolve_customer` catches that constraint outside its atomic block and resolves once more, which yields matched or conflict. The MID increment rolls back with the failed transaction.
   - When two identical ingests arrive at once, both pass `_existing` and the second hits `uniq_communication_org_idempotency` or `uniq_communication_org_channel_ref`. Fix: `ingest` catches those two constraints and returns the stored row (`created=False`, HTTP 200).
   - Add `core/db.py::violated_constraint(exc)`, which reads the constraint name from psycopg's diagnostics.
3. **Identifiers leak into logs.**
   - `api/handlers.py:58` calls `log.exception`. structlog's `format_exc_info` renders the exception message, and a unique violation's message includes Postgres' `DETAIL: Key (...)=(...)` line, which holds the phone or email.
   - Fix: for `django.db.Error`, log only the exception type, SQLSTATE and constraint name.
   - Apply the same fix in `worker/tasks.py`: `log.exception("scoring_failed")`, and `safe_error`, which copies `str(exc)[:200]` into `Communication.error`.
4. **`add_identifier` echoes input.** Its 422 message (`f"{value!r} is not a valid {kind}"`) repeats the submitted value. Drop the value from the message.
5. **Policy foreign keys conflict with the trigger.** `Policy.created_by` is `SET_NULL` and `Policy.campaign` is `CASCADE`. Deleting the author or the campaign therefore becomes an UPDATE or DELETE on `catalog_policy`, which the trigger rejects with a 500.
   - Make both `PROTECT`.
   - New rule: users are deactivated and campaigns archived; neither is deleted.
6. **Raw objects can be orphaned.** `ingest` writes the raw object inside its transaction, so a later failure leaves the object behind. Delete the object before re-raising. A process crash between the write and the commit can still orphan one object; this is accepted.
7. **Purge and scoring can race.** `process_communication` reads `text` before it takes the row lock, and under the lock it re-checks only `status`. A purge that commits in between leaves an assessment quoting purged text. Fix: under the lock, a null `text` marks the communication `skipped` and nothing is written.
8. **The web cache crosses orgs.** Query keys carry no org or user, nothing clears the cache, and `OrgSwitcher` only calls `router.refresh()`. Another org's lists therefore survive a switch. Call `queryClient.clear()` on org switch, login and logout.
9. **Missing web invalidations.**

   | Action | Lists to invalidate |
   |---|---|
   | Transcript upload succeeds | `communicationsList`, `customersList`, `decisionsList`, dashboard queries |
   | Customer update or add identifier | `customersList` |
   | Campaign status change | `campaignsList` |

10. **Replays into a paused campaign are refused.** `ingest` checks the campaign's status, an archived product and the validation policy before its idempotency lookup. An integrator who replays an `interaction_ref` after its campaign was paused therefore gets a refusal instead of the stored record (`seed_demo` works around this by looking stored calls up first). Do the idempotency lookup first and return the stored row (`created=False`). Found by the 2026-10-30 review.
11. **Docs.**
    - Write `docs/data-dictionary.md` for every table and view; it is a Phase 1 deliverable that was never written.
    - Fix drift between 04/06 and the code:
      - append-only is enforced by triggers, not REVOKE (ADR-0014);
      - the cursor is in `data.next_cursor`; `meta.next_cursor` is unused;
      - idempotency uses the `idempotency_key` body field and natural keys; there is no `Idempotency-Key` header;
      - UUIDv7 ids are generated in Python, with no database default;
      - org settings are typed columns, and the `settings` JSON is unused;
      - `for_org` is a convention, not enforced;
      - `identity_conflicts` uses an M2M `candidate_customers` and has `resolved_at`;
      - 04's API table lacks `POST /customers`, `PATCH /customers/{mid}`, `POST /customers/{mid}/identifiers` and `GET /identity-conflicts`;
      - 06 says the contract job runs `oasdiff`. It only runs `git diff --exit-code`, so until `oasdiff` is wired in, reviewers check that v1 changes are additive.

**Scope grew during implementation.** Reviews of the work in progress found more defects of the same kinds, and the slice took them in:
- **Request-log and telemetry privacy** (ADR-0015). The root log formatter withholds database error messages for every logger, not only at the two call sites of item 3. Request lines and span URLs drop the query string and show a secret path parameter by its name. `PrivateTracerProvider` redacts exceptions and URLs on spans. An SMTP failure is logged by type and reply code, since its message names the recipient. Leak tests read the `rendered_logs` fixture instead of caplog.
- **uvicorn logging.** The access log is off (`--no-access-log` in the image, Compose and `just dev-api`), and `uvicorn` and `uvicorn.error` log through the root formatter.
- **The web dev server's request log.** `next dev` prints every request that matches a route with its full URL, so `just dev-web` printed `/signup?token=<invitation token>`, `/account/verify-email/<key>` and `/account/password/reset/key/<key>`. `next.config.ts` sets `logging.incomingRequests: false`, the counterpart of uvicorn's `--no-access-log`; the standalone server the web image runs logs no requests.
- **The org-slug and identifier races.** `create_organization` (`orgs_organization_slug_key`) and `add_identifier` (`uniq_identifier_org_kind_value`) answer a lost race with the 409 their check gives; `add_identifier` holds the customer's row lock.
- **Invitation tokens out of URLs.** `POST /invitations/lookup` and `POST /invitations/accept` take the token in the body, and the web app calls only them. The path routes are removed: v1 has no release, so no client depends on them, and keeping them would have left a credential in URLs, against ADR-0015, and given 2.1 one more route to audit.
- **CSRF on accepting an invitation.** `POST /invitations/accept` signs the browser in, and the invitations router has no auth class, while Ninja checks CSRF only in session auth; a cross-site form could therefore sign a victim's browser into an account the attacker invited (login CSRF). The view now calls `ninja.utils.check_csrf` first and refuses a failed check with session auth's 403 (`CSRF check Failed`). The web app is unchanged, because the browser client already sends `X-CSRFToken`; lookup stays CSRF-free, because it writes nothing and the signup page calls it from the server without a token.
- **The unhandled-error log's path.** `api/handlers.py::log_unhandled` logged `request.path`; it logs `logged_path(request)`, so a secret path parameter shows by its name there too, as ADR-0015 requires of every logged path.
- **Least-privilege lists.** `invitations_list` requires `members.manage` and `api_keys_list` requires `api_keys.manage`, which no API key holds; the settings screens request each list only for roles that hold its permission.
- **Identifier positions and the read-only inline.** A new identifier takes the lowest free position, so a gap no longer ends in a 500, and the admin's identifier inline is read-only (brought forward from 2.1).
- **API-key writes and CSRF.** Ninja's `SessionAuth` checks CSRF before it reads its cookie and raises a 403, and Ninja's auth loop stops at the first auth class that raises, so `communications_create`, `communications_upload` and `communications_extract` refused every cookie-less integrator with 403 `CSRF check Failed` before `api_key_auth` ran; Django's test client skips CSRF, which hid it. `core/auth.py::SessionAuth` steps aside when the request carries no session cookie (`SESSION_COOKIE_NAME`, read per request; production's is `__Host-ig_session`) and checks CSRF as before when it does, whatever else the request carries. Running `api_key_auth` first was rejected: an invalid key would get the CSRF 403 instead of 401, and a session cookie beside any valid key would skip CSRF while the request acted as the member. ADR-0004 gains a note.
- **Lost races never answer 500** (completing item 2). `allocate_mid` locks the organization row `FOR NO KEY UPDATE`: under `FOR UPDATE`, creating a customer while its phone was being added to another one deadlocked (SQLSTATE 40P01), because every deferred foreign-key check takes `FOR KEY SHARE` on the organization at commit. `create_product` and `create_campaign` catch `uniq_product_org_code` and `uniq_campaign_org_product_name` as `create_organization` does. A campaign renamed to a name that another campaign of its product already had got a 500: `update_campaign` refuses it with the create's 409, leaving the campaign itself out of the check, and catches the constraint when another request takes the name after the check. `accept_invitation` locks the invitation row and re-checks it, so a token joins once, and accepts once more as an existing account when another invitation's accept created the account first (`accounts_user_email_key`). Revoking and superseding change only pending invitations, and an invitation supersedes the pending ones under the organization row's `FOR NO KEY UPDATE` lock, before it checks membership: two invitations for one address at once both stayed pending, because no constraint makes a pending (organization, email) unique and the second supersede read a snapshot taken before the first invitation's insert committed. That lock does not conflict with the `FOR KEY SHARE` an accept's membership insert takes on the organization at commit, so an invitation cannot deadlock with an accept. `change_member_role` and `remove_member` count owners under the same lock, so two owners demoting or removing each other leave one.
- **SMTP failures.** allauth's emails (password reset, the mail to an unknown address, email verification) answered 500 when the transport failed and logged the exception, which names the recipient. `AccountAdapter.send_mail` logs `account_email_failed` (template, error type, reply code) and lets the request finish as if the mail had gone out. As a backstop for any other path, the root formatter and the tracer provider withhold every `smtplib.SMTPException` message as they withhold database errors (`SMTP reply 550 (message withheld)`). `smtp_code` moved to `core/mail.py`, which accounts and orgs share.
- **allauth's sends.** `AccountAdapter.send_mail` caught only `OSError`, and Django's SMTP backend refuses an address with an ASCII control character in a quoted local part, which allauth's `EmailField` accepts, with a `ValueError` naming it before it hands the mail to the server: the anonymous password-reset endpoint answered 500 with the address in two ERROR lines. The adapter now renders the mail as allauth 65.21's `send_mail` does and catches anything `message.send()` raises, since a backend's error may name the recipient; a mail that fails to render still fails the request. The invitation mail keeps its catch-all around the send, and 06's rule against a bare `except Exception` names both.
- **The database server's log and DEBUG logging.** The app cannot withhold what Postgres writes to its own log: a failed statement's `DETAIL`, and the statement with its values. Compose's `db` runs with `log_error_verbosity=terse` and `log_min_error_statement=panic`, so its log names the constraint and drops the rest. `configure_logging` keeps `django.db.backends`, `django.template` and `botocore` at INFO, or `LOG_LEVEL` if higher (`VALUE_LOGGERS`): with `LOG_LEVEL=DEBUG` the first printed every statement with its parameters under `DEBUG=True`, the second a template variable it failed to resolve with an exception that repeats the whole context, a password-reset link included, and the third each signed request's canonical form (`botocore.auth`), whose headers include the `X-Amz-Security-Token` of temporary credentials (a deployment's task role), and each prepared request with its headers (`botocore.endpoint`). The decision named `django.db.backends`; `django.template` and `botocore` joined it for the same reason.
- **Leak tests on the worker path.** The transcript leak tests run a real scoring job through the worker, one scored and one whose scorer fails, and assert that the lines they search were captured before asserting the marker is absent (ADR-0015). `test_processing.py::test_no_transcript_text_reaches_the_logs` is gone: `process_communication` logs nothing, so the test had no line of its own to find and passed with the capture switched off.
- **The campaign page's policy inline.** It left a policy version's organization editable, and saving a change answered 500 when the append-only trigger refused the UPDATE. It is read-only now, like the identifier inline.
- **Admin pages that wrote back what a service owns.** `OrganizationAdmin` posted `mid_sequence` as the page had loaded it and saved every column, so a staff save while customers were being created moved the counter back, and every new customer of that organization then failed on `uniq_customer_org_mid` with a 500; the membership inline wrote back stale roles the same way, undoing a demotion made through the API. The counter is read-only, and an existing organization saves only the fields staff changed on the page (`update_fields=[*form.changed_data, "updated_at"]`, with each field's loaded value posted beside it, `show_hidden_initial`: read-only alone still writes back a counter read before a MID was allocated, `update_fields` alone counts the posted counter as changed, and compared with the row as read again at save time a setting the owner changed through the API meanwhile counted as changed and was reverted); `MembershipInline` and `MembershipAdmin` are read-only, so memberships change only through the services. Deleting an organization in the admin, one or in bulk, goes through `orgs.services.delete_organizations`, which locks the organization rows `FOR NO KEY UPDATE` and then their invitations before Django deletes the memberships, invitations and API keys: a member change or an invitation, which lock the organization first too, runs before or after the delete instead of deadlocking with it (SQLSTATE 40P01), and an accept in flight, whose commit-time `FOR KEY SHARE` on the organization that lock allows, commits first and its membership is deleted with the rest (under `FOR UPDATE` the accept and the delete deadlocked). An invitation that waited for a delete is refused with 404 (`Organization not found`) instead of failing its foreign key at commit.
- **Isolation coverage.** `tests/api/test_org_isolation.py` adds the current policy, the dashboard's activity and score distribution, every figure of its summary, and the member list. Its fixture adds an opt-out and an identity conflict, and the summary's (`full_summary`) a call sent to review, one left pending and one failed, so every figure is above zero for organization A, and the outsider's whole summary must be every count 0 with no average score. Every check first shows organization A's owner the data, so the outsider's empty answer cannot pass on a fixture that produced nothing, as the conflicts list did.
- **Lookup failures on the signup page.** `lookupInvitation` returned null for every failure, so the page called a link invalid when the API could not answer. It now returns `found`, `refused` (404 or 422) or `unavailable` (anything else: no response, a 429 or 5xx, a reply without the invitation), and for `unavailable` the page asks the invitee to try again. A repeated `token` parameter, which Next passes as an array, counts as no token, and nothing is looked up.
- **Tests that could pass on nothing.** The identifier-race API test asserts that its request's own `request_finished` line was captured before it checks that the phone is absent, and the DEBUG test for SQL statements first requires Procrastinate's DEBUG line `About to defer 1 job`, so it cannot pass with the root logger above DEBUG. The span-status test for a database error unpacks exactly two spans. The accept-form test loads its modules afresh per test against a fake API that refuses a write without the current CSRF token, so a token cached by an earlier test no longer hides a client that sends a write before its token is primed.
- **The test settings' object directory.** `config/settings/test.py` names a fresh directory that the first stored object creates (mode 0700) and interpreter exit removes. Importing the settings creates nothing, because mypy loads them through django-stubs and ends with `os._exit`, which runs no `atexit` handler.
- **Doc corrections.** Pagination covers four lists (ADR-0010's note, 04); `decisions_current` keeps its 14 columns from being dropped or retyped, while a column added later drops freely; an append-only row's `updated_at` is set at insert, microseconds after `created_at`; `mark_skipped` runs at once or under the row lock; 03's migrations row has no privilege revokes; 06's least-privilege rule says what the code enforces.

**Data model.** `catalog/0003_policy_fks_protect` contains two state-only `AlterField`s; Django emulates `on_delete`, so no SQL runs. No new tables.

**API.** Planned as no contract change; the grown scope made one. `POST /invitations/lookup` and `POST /invitations/accept` are new, and two routes are removed on the wire, `GET /invitations/{token}` and `POST /invitations/{token}/accept`. Removing them is acceptable before any release: no client outside this repository calls v1 yet. `POST /invitations/accept` refuses a request without a valid CSRF token with 403. Against `main`, the generated client's `invitationsLookup` and `invitationsAccept` keep their names but take the token in the body instead of the path (`InvitationTokenIn`, and a required `token` on `InvitationAcceptIn`); `invitationsLookup` is now a POST, so `invitationsLookupOptions` and `invitationsLookupQueryKey` gave way to `invitationsLookupMutation`. The two list operations describe the permission they require. Session auth stepping aside without its cookie (above) changes no schema, since the class keeps the name of the `SessionAuth` security scheme; on the wire, a write with neither the session cookie nor a valid key now gets 401 instead of 403.

**UI.** The cache clearing and invalidations listed above. From the grown scope: the signup page and the accept form send the token in the body, the signup page asks the invitee to try again when the lookup gets no verdict instead of calling the link invalid and treats a repeated token as none, and the settings screens request pending invitations and API keys only for roles that may list them.

**Tests**
- `tests/integration/test_orgs.py::test_create_organization_is_atomic`: patch the membership insert to fail; no org row remains.
- `tests/integration/test_identity_resolution.py::test_identifier_race_resolves_instead_of_500`: patch the owner lookup to miss once. Add a `transaction=True` variant that uses two threads.
- `tests/integration/test_ingest.py`:
  - `::test_concurrent_duplicate_returns_stored_row`: patch `_existing` to miss once.
  - `::test_failed_ingest_deletes_the_raw_object`.
  - `::test_replay_into_a_paused_campaign_returns_the_stored_row`.
- `tests/integration/test_processing.py::test_text_purged_during_scoring_is_skipped`.
- `tests/api/test_error_handlers.py::test_database_errors_log_no_values`: force a unique violation carrying a canary phone; the canary must be absent from the captured logs.
- `tests/integration/test_append_only.py`:
  - `::test_every_append_only_table_rejects_update_and_delete` finds the tables from `pg_trigger` names matching `trg_%_append_only`;
  - `::test_foreign_keys_from_append_only_models_protect`;
  - `::test_deleting_a_policy_author_is_protected` expects `ProtectedError`, not a trigger `IntegrityError`.
- `tests/integration/test_data_dictionary.py`: every model's `db_table`, managed or unmanaged, has a section in the dictionary.
- Vitest:
  - `org-switcher.test.tsx`, `login-form.test.tsx` and `logout-button.test.tsx` check that the cache is cleared;
  - `ingest-form.test.tsx` checks the invalidations.
- The four existing Playwright journeys stay green.
- For the grown scope:
  - `tests/unit/test_logging.py` (the formatter, uvicorn's loggers), `tests/integration/test_database_errors.py` (`core/db.py`), `tests/api/test_request_logging.py` (query strings and secret path parameters), and `tests/unit/test_span_privacy.py` with `tests/integration/test_telemetry.py` (spans);
  - `tests/api/test_invitation_flow.py` (body routes, the path routes gone, accept checks CSRF and lookup does not, no token in the logs), `tests/api/test_error_handlers.py` (the unhandled-error log's path), `tests/api/test_org_list_permissions.py`, `tests/api/test_customer_admin.py`, and the position-gap cases in `tests/integration/test_identity_resolution.py`;
  - Vitest: `invitations.test.ts`, `accept-invitation-form.test.tsx`, `api-keys-panel.test.tsx`, `members-panel.test.tsx` and the API-key and organization settings page tests.
  - API keys and CSRF: `tests/api/test_api_key_csrf.py` sends every write that accepts keys with a key and no cookies or token, over WSGI and ASGI, and with a missing, unknown or revoked key, which gets 401 over both; a session cookie is CSRF-checked beside a valid key; the cookie's name is read per request; and `test_every_write_that_accepts_api_keys_is_listed` keeps `KEY_WRITES` complete. `test_csrf.py::test_a_signed_in_write_needs_the_csrf_header` and `test_communications_api.py::test_permissions_and_api_keys` use strict-CSRF clients.
  - Races forced on two threads, each with its own connection: `test_identity_resolution.py::test_a_customer_created_while_its_phone_is_added_to_another_does_not_deadlock` (both orders); in `tests/integration/test_catalog_races.py`, the two creates and a create against a rename to one campaign name (both orders); in `test_invitations.py`, one token accepted twice, an accept against a revoke and against a superseding invitation, two invitations for one new address accepted at once, and two invitations for one address issued at once (`test_two_invitations_for_one_address_at_once_leave_one_pending`, with and without an earlier pending one); in `test_members.py`, two owners removing or demoting each other; in `tests/api/test_organization_admin.py`, a MID allocated while the organization's page is saved, and an admin delete against a member change and against an accept (each order) and an invitation waiting for an admin delete (slice 2.1 removed these three with the admin delete); and `test_invitation_flow.py::test_one_token_posted_twice_at_once_joins_and_signs_in_once`. Those in `test_invitations.py`, `test_members.py`, `test_organization_admin.py` and `test_invitation_flow.py` share one harness, the `race` fixture in `tests/conftest.py`: the patched step calls `race.hold()`, `race.run(...)` returns each call's result or exception, and the test asserts on `race.held` and `race.lock_waits`. Over the API, `test_catalog.py::test_a_product_code_taken_after_the_check_is_the_same_409_not_a_500`, its campaign twin and the rename's (`test_a_campaign_name_taken_after_a_renames_check_is_the_same_409_not_a_500`) make the check miss once, and `test_renaming_a_campaign_to_a_name_its_product_has_is_the_creates_409` covers the rename's check.
  - Mail and DEBUG logging: `tests/api/test_account_emails.py` (allauth's mails through Django's SMTP backend against a fake server: refusals, an unreachable server, an address the backend refuses, an API backend's error, render failures that still answer 500, and each mail compared with allauth's own), the SMTP cases in `tests/unit/test_logging.py` and `tests/unit/test_span_privacy.py`, `test_logging.py::test_botocore_writes_no_debug_lines_under_debug`, and `tests/integration/test_debug_logging.py` (with the root logger at DEBUG and a DEBUG line captured first: no statement's values under `DEBUG=True`, no template context, and no S3 session token).
  - The worker-path leak tests: `tests/integration/test_worker.py::test_a_scored_call_leaves_no_transcript_text_in_the_logs` and `::test_a_call_whose_scorer_fails_leaves_no_transcript_text_in_the_logs_or_the_call`.
  - `tests/api/test_campaign_admin.py` (the read-only policy inline), `tests/api/test_organization_admin.py` (stale pages leave the counter, roles and settings alone, an unchanged page writes nothing, memberships are read-only, an organization's delete takes its memberships and still needs the permission to delete them, until slice 2.1 refused organization deletes) and the new cases in `tests/api/test_org_isolation.py`.
  - Vitest: `signup/page.test.tsx` (a repeated token included), the `refused` and `unavailable` cases in `invitations.test.ts`, and `next-config.test.ts` (`next dev` prints no request line for the three credential URLs).

**ADRs.**
- ADR-0014, "Append-only enforcement", amends ADR-0008:
  - row triggers replace REVOKE;
  - FKs from append-only tables are `PROTECT`;
  - users are deactivated and campaigns archived, never deleted.
- ADR-0015, "Privacy in logs, traces and URLs", from the grown scope:
  - the root formatter withholds database and SMTP error messages for every logger that reaches it, uvicorn's included, and uvicorn's access log and `next dev`'s request log are off;
  - stored errors and log fields come from `core/db.py`, and a failed email, allauth's included, is logged by type and reply code (`core/mail.py`), whatever the mail backend raised while sending;
  - request lines and span URLs keep the path without the query string and show secret path parameters by name;
  - the tracer provider wraps tracers and spans, so exceptions and URLs are redacted before export;
  - secrets travel in request bodies or headers, not URLs (invitation tokens);
  - leak tests capture through the configured formatter (`rendered_logs`) and check that the lines they search were captured;
  - in its consequences, Postgres's own log runs terse, and the loggers that write values or credentials at DEBUG (Django's database and template loggers, botocore) stay at INFO.

  It takes the number the later slices' ADRs were planned from, so theirs moved up by one (2.1's "Audit events" is ADR-0016).
- ADR-0004 gains a note (2026-11-01): session auth checks CSRF only on requests that carry the session cookie, so API-key requests need no CSRF token.

**Risks**
- With `PROTECT`, deleting a user or campaign in the admin shows a refusal page. This is intended and documented.
- The in-flight work edits `ingest-form.tsx`, `login-form.tsx` and `session.ts`. Check each item against the merged code before changing it.
- The threaded race tests use `transaction=True`, which flushes migration-seeded rows. The model registry rebuilds itself (`resolve_model`).

**Left open.** The telemetry items belong with Phase 5's OTel export (05); the emailed links are a follow-up any slice can take; each item after them names the slice or phase that takes it.
- Request spans under uvicorn need `opentelemetry-instrumentation-asgi`. Without it the Django instrumentation records none, and only psycopg's client spans leave the API, each as a root span. Once it is installed, its attributes pass through `PrivateTracerProvider` like the others.
- The worker does not start telemetry: `setup_telemetry()` runs only from `config/asgi.py`, so scoring exports no spans and a job carries no trace context back to the request that enqueued it.
- Header capture (`OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_*`) and metrics need the same rules before either is switched on. Captured headers are not filtered, and Django's request-duration histogram can carry the raw `http.target` when no route matched; no `MeterProvider` is configured yet.
- The invitation email still links to `/signup?token=…`, so the token sits in the web app's URL, browser history and the `Referer` of the signup page's own requests. A fragment (`#token=…`) read by the page in the browser would keep it off servers; the link (`orgs/services.py::invitation_link`) and the signup page would change together. allauth's verification and password-reset emails put their key in the web app's path the same way (`HEADLESS_FRONTEND_URLS`). Two local logs hold these URLs meanwhile: `next dev`'s trace file (`apps/web/.next/dev/trace`) and Compose's Caddy, whose default logger records a request's full URI and `Referer` when it fails to proxy it (a 502 while `web` or `api` restarts).
- Every read but the pending-invitation and API-key lists is open to every API key of the organization whatever its scopes, the member list with members' emails included: `org.view` is a default key scope, but no read checks it, and `communications_extract` checks nothing. Whether reads require `org.view` is a product decision; any slice can enforce it once it is made.
- Thirteen functions reach another slice's models instead of its services or selectors:
  - `decisions/services.py`: `process_communication` locks the `Communication` row and `record_decision` the `Customer` row (2.2, which rewrites `record_decision`'s locking rule);
  - `customers/services.py::allocate_mid` writes `orgs.Organization` (any slice);
  - ingest's `_find_campaign` and `_resolve_product` read catalog models (2.4, which extracts `catalog.selectors.campaign_for` from them);
  - the dashboard's selectors `_decisions`, `_communications`, `_assessments` and `results` read `decisions.CurrentDecision`, `communications.Communication`, `communications.Assessment` and `decisions.DecisionInput` (2.5, which adds the dashboard's status selectors);
  - `decisions/api.py::_wait_for_scoring`, the `wait` long-poll, reads a communication's status from an `api.py`, which should not touch the ORM at all (any slice);
  - `communications/services.py::purge_expired` reads `orgs.Organization` for the retention windows (2.8, which reworks the purge);
  - `orgs/services.py::_accept_invitation` and `bootstrap` read and create `accounts.User`, whose app has no services or selectors yet (2.3, which gives `bootstrap` a reviewer account). allauth's `EmailAddress`, which both also write, is a library model, not a slice.
- The API-key create, member invite, organization and password-reset forms are not on react-hook-form, zod and `Field` yet (any slice).
- Signing out refreshes the app shell before it leaves it, so its links prefetch their routes once more without a session; the proxy sends each prefetch to `/login?next=…`, which answers it with 404. Nothing shows, but the browser console lists one error per link; a full navigation to `/login` would avoid it (any slice).
- `log_scoring_failure` logs an error that is not a database error with its whole traceback, so the messages of the causes chained to it are printed; the formatter withholds only database and SMTP errors (any slice).
- When the CSRF cookie is gone, `ensureCsrfToken` (`apps/web/src/lib/api/client.ts`) sends the token it cached from `GET /api/v1/csrf` instead of priming again, so the write carries a token without its cookie and is refused with 403. It does not share a priming request in flight either, so two writes started together can each prime, and the one whose cookie the other's priming replaced gets 403; and when priming fails, it sends the write without `X-CSRFToken` (any slice).
- `accept_invitation` answers 500 when another account holds a verified `EmailAddress` for the invited address: creating the invitee's verified address violates allauth's `unique_verified_email`, and only `accounts_user_email_key` is retried (any slice).
- The deployed database's parameter group needs `log_error_verbosity=terse` and `log_min_error_statement=panic` too (Phase 5). CI's `api` job keeps Postgres's defaults in its service container, and GitHub's runner prints each service container's log into the job log at teardown, so that log, failed statements' `DETAIL` and values included, is in the job log; it holds only the suite's synthetic data. Terse logging still keeps an error's primary message, which for a malformed literal repeats the input (`invalid input syntax for type uuid: "…"`); the API validates a request's values before they reach a query.

## 2.1 Audit trail

**Goal.** From this slice on, every state change made through a service writes append-only audit rows in its own transaction. Each row names a member, an API key or the system as the actor, and carries no customer PII.

**Exit criteria.** EC4b in part: this slice provides the table, the actor model, the same-transaction rule and the coverage test that 2.3 and 2.6 rely on.

**Scope**
- **New app `intentguard.audit`** with models, services, selectors and a read-only admin, but no `api.py`.
  - It sits at `accounts > audit > core`, so `orgs` and every slice above can write events.
  - It imports `Organization` only under `TYPE_CHECKING`; the import-linter config ignores such imports.
- **`domain/audit.py`**, with no framework imports:
  - `AuditAction`: a `StrEnum` catalogue of dotted action names.
  - `ActorKind` (`member`, `api_key`, `system`) and a frozen `AuditActor(kind, user_id, api_key_id, display, role)`, plus `AuditActor.system(name)`.
  - `changes_between(before, after, *, pii)`: returns `{field: {"before": ..., "after": ...}}`. PII fields (customer name, address, identifier values, conflict submissions, review notes) are recorded only as `{"changed": true}`.
- **`orgs.context.audit_actor(actor)`** maps a `Membership` to `member` (user id, email, role). It maps an `ApiKeyActor`, whose `user` is `None`, to `api_key`, displayed as "name (ig_prefix)".
- **`audit.services.record(*, org, actor, action, subject_type, subject_id, subject_label="", changes=None, context=None)`:**
  - raises unless `connection.in_atomic_block`;
  - binds `request_id` and `job_id` from structlog contextvars;
  - never logs payloads.
- **Instrument every existing mutation** (table below).
  - A duplicate ingest writes nothing.
  - `resolve_customer` writes `identity_conflict.recorded` inside the conflict's own transaction, so the event survives the 409.
- **Not audited** (listed in ADR-0016):
  - `communications_extract`, which is a preview;
  - `invitations_lookup`, a POST only so that the token travels in the body (2.0); it writes nothing;
  - `me_set_active_org`, a session preference;
  - allauth's `/api/auth` flows;
  - `ApiKey.last_used_at`;
  - the worker's own outputs (assessments, engine decisions, status transitions), which are already history.
- **Admin hardening.** Admin edits bypass services and audit; Django's `LogEntry` still records staff edits.
  - `CustomerAdmin.mid` and `CustomerAdmin.org` become read-only. Both are editable at HEAD: an edited MID bypasses `allocate_mid`, and a changed org moves the customer away from its identifiers, communications and decisions, which keep the old one.
  - `CustomerAdmin` refuses to add customers (`has_add_permission` returns False). An admin add takes a typed MID instead of `allocate_mid`'s and skips identity resolution, which creates a customer only from a phone, normalized to E.164 against the org's region, or an email.
  - `IdentifierInline` is read-only already: 2.0 brought it forward, because identifiers added in the admin skipped normalization and a removed or renumbered one broke positions.
  - `IdentityConflictAdmin` becomes read-only.
  - `ProductAdmin.org`, `CampaignAdmin.org` and `CampaignAdmin.product` become read-only. All three are editable at HEAD: a changed org moves a product away from its campaigns, or a campaign away from its policies, communications and decisions, which keep the old one, and a campaign's product select lists every organization's products.
  - `ProductAdmin` and `CampaignAdmin` refuse to add. An admin add skips `create_product` and `create_campaign`, leaving a product without its Default campaign or a campaign without policy version 1.
  - `OrganizationAdmin` refuses to add: an organization added there has no owner, because the add skips `create_organization`, which writes the owner's membership in the same transaction. 2.0 made its MID counter read-only (`mid_sequence`, which only `allocate_mid` advances) and its saves write only the fields staff changed on the page, and made memberships read-only, inline and in `MembershipAdmin`.
  - `InvitationAdmin`'s `org`, `email`, `role` and `expires_at`, and `ApiKeyAdmin`'s `org` and `scopes`, become read-only. All are editable at HEAD, so staff can change whom an invitation admits and with which role, or what a key may do, past the checks in `orgs.services` (only an owner invites an owner; a key's scopes come from `KEY_ALLOWED_PERMISSIONS`).
- **`core/throttling.py`.** Every endpoint added from this slice on uses it.
  - `ActorRateThrottle` is a Ninja `SimpleRateThrottle` keyed by org plus member or key id.
  - It has separate read, write and export rates, taken from settings.
  - A `Throttled` handler returns 429 with code `rate_limited`; Ninja's operation adds `Retry-After` to that response.
  - The cache is the default per-process LocMem cache, because there is no `CACHES` setting. A shared cache is Phase 5.

| Operation | Expected events |
|---|---|
| `orgs_create`; `bootstrap` (system actor) | `org.created` |
| `orgs_update` | `org.updated` |
| `members_set_role`, `members_remove` | `member.role_changed`, `member.removed` |
| `invitations_create`, `invitations_revoke`, `invitations_accept` | `invitation.created`, `invitation.revoked`, `invitation.accepted` |
| `api_keys_create`, `api_keys_revoke` | `api_key.created`, `api_key.revoked` |
| `products_create`, `products_update` | `product.created`, `product.updated` |
| `campaigns_create`, `campaigns_update` | `campaign.created`, `campaign.updated` |
| `policies_create` | `policy.version_created` |
| `customers_resolve` (new customer only), `customers_update`, `customers_add_identifier` | `customer.created`, `customer.updated`, `identifier.added` |
| identity conflict refused with 409 | `identity_conflict.recorded` |
| `communications_create`, `communications_upload` (created only) | `communication.ingested`, plus `customer.created` when ingest created the customer |

**Data model**
- `audit.AuditEvent(OrgScopedModel)`, table `audit_auditevent`, append-only:

  | Fields | Notes |
  |---|---|
  | `action` (64), `subject_type` (32), `subject_id` (UUID, null) | |
  | `subject_label` (120) | A non-PII handle: MID, product code, campaign name or key prefix |
  | `actor_kind` (16), `actor_user_id`, `actor_api_key_id` | The two ids are UUIDs without FKs, so deleting a user or key never touches history |
  | `actor_display` (200), `actor_role` (16) | Snapshots taken at write time |
  | `request_id` (64), `job_id` (64) | |
  | `changes` (JSONB) | |
  | `context` (JSONB) | Counts, related ids and reason codes; never PII |

  - CHECK `ck_auditevent_actor_shape`: `member` requires a user id, `api_key` requires a key id, `system` has neither.
  - Indexes: `(org, -created_at)`, `(org, subject_type, subject_id)`, `(org, action, -created_at)`.
- Migrations: `audit/0001_initial` and `audit/0002_auditevent_append_only`.
- An `org.created` event belongs to the new org.

**API**

| Method | Path | Operation id | Permission | Notes |
|---|---|---|---|---|
| GET | `/api/v1/orgs/current/audit-events` | `audit_events_list` | new `audit.view` (owner, admin); session only; not a key scope | Filters `action`, `subject_type`, `subject_id`, `actor_kind`, `actor_user_id`; keyset pagination; the router lives in `orgs/api.py` and calls `audit.selectors` |

No other contract changes.

**UI**
- Settings gets an Audit log tab at `/settings/audit`, shown to holders of `audit.view`.
  - Columns: time, actor, action, subject link, change summary.
  - Filters: action and subject type.
  - It uses `auditEventsListInfiniteOptions` with `initialPageParam: { query: {} }`.
- A `SubjectHistory` card on product, campaign and customer detail pages, shown to `audit.view` holders.
- `permissions.ts` gains `audit.view`.

**Tests**
- `tests/unit/test_audit_rules.py`:
  - hypothesis canaries placed in PII fields never appear in `changes_between` output;
  - catalogue names are unique and dotted;
  - actor display is correct for each actor kind.
- `tests/integration/test_audit_atomicity.py`: an exception after `record()` rolls back both the change and the event; `record()` outside a transaction raises.
- `tests/api/test_audit_coverage.py`:
  - collects every POST, PATCH, PUT and DELETE operation id from `api.get_openapi_schema()`;
  - each id must appear in `AUDITED` (with its expected events) or `NOT_AUDITED` (with a reason);
  - one parametrized scenario per audited operation asserts exactly the expected events, actor kind and subject;
  - an unmapped new endpoint fails CI. Every later slice extends both maps.
- `tests/api/test_audit_api.py`:
  - owner and admin get 200;
  - analyst, reviewer and researcher get 403;
  - an API key is refused;
  - filters and pagination.
- `tests/api/test_org_isolation.py::test_audit_log_is_scoped`:
  - the outsider sees exactly its own `org.created` event, because its fixture creates the org through `create_organization`, and none of org A's subjects;
  - this endpoint is not added to `LIST_ENDPOINTS`, which expects empty lists.
- `tests/integration/test_audit_leak.py`: events from a customer update, an identifier add, a conflict and an ingest contain none of the submitted name, address, phone, email or transcript.
- Vitest: `audit-log-panel.test.tsx`.
- Playwright: `catalog.spec.ts` finds `product.created` for its own product in the audit log.

**ADRs.** ADR-0016, "Audit events":
- rows are append-only and written in the caller's transaction;
- payloads are PII-free;
- the actor is a snapshot with no FKs;
- the action catalogue;
- the list of what is not audited;
- the app's place in the layers.

**Risks**
- Audit rows can never be deleted, which conflicts with 06's planned runbook "purge an organization's data". Offboarding needs a maintenance procedure in Phase 5, not runtime DDL.
- Payloads cannot be redacted later. Every PR that writes `changes` needs review; the leak test is the guard.
- Ingest gains one insert; the Phase 3 load test measures it.
- The coverage test needs about twenty scenarios now, and every slice adds more. That cost is deliberate.

**As built (2026-11-01).** Deviations from the plan above:
- **Organizations are never deleted.** Every organization owns its `org.created` event, and `PROTECT` keeps an organization that any audit row references, so the admin's organization delete could no longer succeed. `OrganizationAdmin` refuses to delete as well as to add, and slice 2.0's `orgs.services.delete_organizations`, whose locking only ordered deletes that can no longer happen, is gone with its race tests; so is 2.0's "Left open" item about inserts racing an admin delete. Offboarding is a Phase 5 procedure (ADR-0016, Consequences).
- **`member.added`** joins the catalogue for `bootstrap`'s other path, which makes an existing organization's owner of the bootstrap user (system actor). `org.created` names the new owner, or the system for `bootstrap`.
- **Updates that change nothing record nothing**, and write nothing: an organization, product, campaign or customer update, and a role change to the same role. A revoke of an invitation that is no longer pending, or of a key already revoked, records nothing either.
- `KEY_PREFIX` moved from `orgs.services` to `orgs.models`, so `orgs.context.audit_actor` can show a key as "name (ig_prefix)" without importing the services.
- `THROTTLE_RATES` defaults to read 300/min, write 60/min and export 10/hour per caller; the test settings raise every rate, and the throttle test lowers its own.
- **Change sets from locked reads.** Each update reads its row again under `FOR NO KEY UPDATE` and computes `changes` from that read, `add_policy_version_for` takes the campaign lock before it reads the version it follows, and `revoke_api_key_for` revokes with one UPDATE filtered on active keys: a review found that overlapping writes recorded a stale "before", a phantom change or a second revoke.
- **Admin details.** A product's organization and a campaign's organization and product show as disabled fields offering only their value, not read-only ones, so the form still checks the unique constraints that include them (a duplicate code or name is a form error, not a 500); `InvitationAdmin` and `ApiKeyAdmin` refuse to add, since their rows hold hashes only the services make.
- **Throttle details.** Counts live in a `throttle` cache of their own (`CACHES`, 100,000 entries), which the default cache's 300-entry culling cannot reset, and a check keeps its state in locals, because one throttle instance serves every request of its route.
- A policy's numbers must be finite (`allow_inf_nan=False`): an infinite cost could be stored but not in the version's event.
- `seed_demo` acts as the organization's first owner, and its events say so; `org.created` names the new owner in `context`.
- Tests as named above, plus `tests/api/test_admin_read_only.py` for the admin hardening, `tests/integration/test_audit_races.py` for overlapping writes, `tests/unit/test_throttling.py`, and, in `test_audit_coverage.py`, a refused conflict that keeps its event and a replayed ingest that writes none.

## 2.2 Decision provenance and merge-aware current state

**Goal.** Before any human decision or merge exists, give every decision version a source and an author, and make current state resolve customers through merges. `decisions_current` is then rewritten only once in Phase 2.

**Exit criteria.** EC3 in part: `Not contacted` can never be stored. This slice is also a prerequisite for EC4b.

**Scope**
- **New `Decision` columns:**
  - `source`: `engine`, `review` or `override`, with database default `engine`; the engine writes `engine`;
  - `created_by`: FK to user, `PROTECT`, null;
  - `supersedes`: FK to self, `PROTECT`, null.
- **CHECKs on `decisions_decision`:**
  - `ck_decision_source`;
  - `ck_decision_status`: `DECIDED` or `REQUIRES_REVIEW`;
  - `ck_decision_provenance`: engine rows have no author; non-engine rows have `supersedes` set;
  - `ck_decision_resolution_vocabulary`: `engine_resolution` is null, `Interested` or `Not interested`, so `Not contacted` can never be stored.

  Adding columns and CHECKs issues no UPDATE, so the append-only trigger does not fire. Existing rows satisfy all four CHECKs.
- **New `Customer` columns:**
  - `merged_into`: FK to self, `PROTECT`, null, `related_name="merged_customers"`;
  - `merged_at`;
  - CHECK `merged_into_id <> id`.

  Merges stay flat: a survivor is never itself merged (the 2.6 service enforces this). The effective customer is therefore always `COALESCE(merged_into_id, id)`. There is no merge API yet.
- **`decisions_current` v2:**
  - explicit column list;
  - one row per (effective customer, campaign, window), choosing the newest row by `created_at`, then `version`, then `id`;
  - `customer_id` is the effective customer and `decided_customer_id` is the row's own customer.

  On unmerged data, v2 returns the same rows as v1. Each series' versions are allocated under that customer's row lock, and `created_at` is set after the lock is taken.
- **Locking rule.** Every writer of a decision version locks the effective customer row, re-reads `merged_into`, and retries once if it changed.
  - `record_decision` switches to this rule; today it locks `communication.customer_id`.
  - Versions are still numbered per decided customer, so `uniq_decision_customer_campaign_window_version` is unchanged.
  - The decided customer stays the communication's customer, so the chain decision → input → assessment → communication stays consistent.
- **Merge-aware selectors in `customers.selectors`:**
  - new `effective_customer(org, mid)` and `merge_group_ids(customer)`;
  - `owner_of_identifier` returns the effective owner;
  - `customers_of` hides merged customers; `customer_or_404` still returns them;
  - ingest with `mid=` attaches to the effective customer;
  - `communications_of(customer_mid=)` and `decisions_of(customer_mid=)` cover the whole merge group.
- **Dead code.** Replace `decisions.selectors.current_decision` (raw ids, no org, no callers) with `current_decision_for(org, customer, campaign, window)`, which reads the view.
- **Schemas.**
  - `DecisionOut` and the dashboard's `ResultOut` gain `source`, `author_display` (a model property: "Engine" or the author's email) and `supersedes_id`.
  - `CustomerOut` gains `merged_into_mid`, also a model property.
- **Admin.** `CustomerAdmin` shows `merged_into` and `merged_at` read-only.

**Data model**
- `customers/0003_customer_merged_into` adds the columns above plus an index on `(org, merged_into)`.
- `decisions/0005_decision_provenance`, which depends on `customers/0003`, runs three steps:
  1. `RunSQL("DROP VIEW decisions_current")`. Its reverse recreates v1 with an explicit column list equal to the HEAD `SELECT *` expansion.
  2. Three `AddField`s and four `AddConstraint`s.
  3. `RunSQL` creating v2, with reverse `DROP VIEW`.

  Rollback works either way, because Django unapplies operations in reverse order: drop v2, remove the fields, recreate v1. The explicit column list only makes the definition deterministic.
- The unmanaged `CurrentDecision` model gains `decided_customer` (FK, `DO_NOTHING`), `source`, `created_by` and `supersedes`. No migration is needed (see "Views" under "Rules for every slice").

**API.** No new endpoints.
- `decisions_list`, `decisions_get` and `dashboard_results` gain the provenance fields.
- `customers_get` gains `merged_into_mid`.
- `customers_list` hides merged customers; none exist before 2.6.

**UI.** Communication detail gains a "Decision history" card listing every version for the pair, through `decisionsListOptions` with `customer` and `campaign_id`.
- Each row shows the version, the decision pill, a source badge (`Engine` for now; `Reviewed` and `Overridden` from 2.3), the reason, the policy version and the time.
- The demo's follow-up calls already produce multi-version histories.

**Tests**
- `tests/integration/test_current_decision_view.py`:
  - on unmerged data, v2 picks the highest version in each series;
  - with `merged_into` set directly, two customers' rows collapse into one row keyed by the survivor and holding the newest decision;
  - the dashboard summary counts the pair once.
- `tests/integration/test_effective_customer.py`:
  - identifier lookup and ingest by the merged customer's MID, phone or email reach the survivor;
  - `communications_of` and `decisions_of` cover the merge group;
  - `customers_list` hides merged customers;
  - detail shows `merged_into_mid`.
- `tests/integration/test_decision_constraints.py`: the CHECKs reject an engine row with an author and a review row without `supersedes`; plus `::test_not_contacted_is_never_stored`.
- `tests/integration/test_view_models_match_views.py`.
- API tests check the new fields; the existing isolation cases still pass.
- Vitest: `decision-history.test.tsx`.

**ADRs**
- ADR-0017, "Customer merge by redirection":
  - `merged_into`, kept flat;
  - history, identifiers and contact attempts never move;
  - the effective-customer rule and the locking rule.
- ADR-0018, "Human decisions are new versions":
  - `source`, `created_by` and `supersedes`;
  - a human version is allocated on the reviewed decision's own customer row, with copied inputs;
  - the current decision is the newest by `created_at` across the merge group;
  - `Not contacted` is never stored.

**Risks**
- Within one series, the row lock orders writes. Across a merge group, ordering by `created_at` assumes the API and worker clocks agree, because Python sets `created_at`. Clock skew larger than the gap between two writes could misorder a merged pair.
- After 2.6, any selector that filters by `customer_id` and ignores the merge group shows partial history. The guards are the shared selectors and a merged-customer case in each list test.
- In-flight work edits `decisions/schemas.py`; rebase first.

**As built (2026-11-01).** Deviations from the plan above:
- **Locks.** `lock_effective_customer` takes the effective customer `FOR NO KEY UPDATE`, not `FOR UPDATE` (06's lock rule): it still excludes other writers and a merge's UPDATE, and never blocks the `FOR KEY SHARE` an ingest takes on the customer at commit. It reads `merged_into` before the lock and again under it, follows one change and refuses a second with `MergeInProgressError` (409 `merge_in_progress`; the worker retries); each attempt runs in a savepoint, so the stale row's lock goes with the rollback and a writer holds one customer row at a time. `process_communication`'s lock on the communication became `select_for_update(of=("self",))`: `FOR UPDATE` without `OF` also locked the joined customer row, so a writer held two customer rows, which the "a merge locks two rows, a writer one" argument of 2.6 depends on it not doing. The locking tests (`tests/integration/test_decision_locking.py`) found it.
- **The view picks in two steps.** The highest `version` of each series first, then the newest across the merge group by `created_at`: `created_at` comes from the writing host's clock, and a review found that one step by `created_at` let two worker hosts with skewed clocks make an older version current. Both `DISTINCT ON` keys start with `org_id`: same rows (a customer has one organization), and the tenant and campaign filters push down into the view. Reversing 0005 refuses while a human version exists, and `tests/integration/test_provenance_migration.py` runs the migration both ways over existing rows.
- **No `(org, merged_into)` index.** Django's own index on `merged_into_id` serves `merge_group_ids`; a second index on the column would only cost writes.
- **One more CHECK**, `ck_customer_merged_at_with_merged_into`: `merged_at` is set exactly when `merged_into` is.
- **`policy_version`** joins `DecisionOut` and `ResultOut` beside `source`, `author_display` and `supersedes_id`: the history card shows the policy version, and `policy_id` alone is not displayable. Payload selectors load `policy` and `created_by` with the row.
- `DecisionSource` lives in `domain/labels.py` with the rest of the vocabulary; `author_display` is "Engine", the author's email, or "" for a non-engine row without an author (the CHECK allows one; the service never writes one).
- `customers.selectors` gained `effective_customer_id(customer_id)` (a fresh read, for the lock) and `merge_group_ids_of(org, mid)` (an unknown MID is an empty group, so a list filter matches nothing) beside the planned `effective_customer` and `merge_group_ids`. The replay lookup (`_known_customer`) resolves a MID the same way as ingest, and `_resubmission` tries the derived key of every member of the merge group, so a transcript stored for a customer before it was merged is found again under any identity of the group: 2.6's "Ingest dedupe across the merge group" is done here.
- **Web.** Beside the Decision history card (`decision-history.tsx`, newest first, source badge, policy version, author, a merged customer's MID when a version was decided for another member of the group, a note when older versions exist), a merged customer's page says which survivor it was merged into (`merged-notice`). The scoring journey checks the card.
- Tests as named above, plus `tests/integration/test_decision_locking.py` (which row a writer locks, the followed merge, the refused one) and the provenance assertions in the API tests.

## 2.3 Decision review queue

**Goal.** Reviewers work a queue of current `REQUIRES_REVIEW` decisions, with an SLA. They record a verdict with a label and note, and can override any current decision with a reason. At commit, the database requires every verdict to come with a new decision version and an audit row. Every verdict that carries a label also writes a labelled example with provenance; decide always carries one, override optionally.

**Exit criteria.** EC4a (decide and override part) and EC4b. Also the scope item "reviews stored as labelled examples with provenance".

**Scope**
- **New apps.** `intentguard.reviews` sits above `dashboard`; `intentguard.datasets` is a sibling of `decisions`. The Django app `datasets` has nothing to do with the frozen repo folder `datasets/`, which is never written.
- **`domain/reviews.py`** (pure):
  - Verdict mapping:

    | Verdict | Status | Resolution | `to_stop` |
    |---|---|---|---|
    | `interested` | `DECIDED` | `Interested` | `false` |
    | `not_interested` | `DECIDED` | `Not interested` | `true` |

  - **Decide** requires a label (`INTERESTED`, `UNCERTAIN` or `DISENGAGED`) and takes an optional note.
  - **Override** requires a reason of 10 to 1,000 characters and takes an optional label.
  - No verdict ever yields `Not contacted`.
  - Opt-out lock: an override may not turn a decision whose assessment guard is `opt_out` into "continue" (409 `opt_out_locked`, ADR-0012; question 6).
- **The queue is derived from current state; there is no queue table.**
  - Items are the merge-aware `decisions_current` rows with status `REQUIRES_REVIEW`.
  - An item leaves the queue when a human version or a newer engine version becomes current. A newer engine version that again needs review puts the pair back.
  - `entered_at` is the current version's `created_at`, and `due_at = entered_at + org.review_sla_hours`.
- **Assignment is the only mutable review state.**
  - Assignments are keyed by pair (effective customer, campaign, window), so they survive new versions.
  - The assignee must hold `reviews.decide`. Removing a member removes their assignments.
  - Assignment only coordinates work: any `reviews.decide` holder may decide any item.
- **`decisions.services.record_human_decision(*, reviewed, verdict, author, source)`:**
  - locks the effective customer row;
  - returns 409 `decision_superseded` unless `reviewed` is the pair's current row, 409 `not_in_review` when deciding a `DECIDED` row, and 409 `no_change` when an override keeps the resolution;
  - allocates the next version on the reviewed decision's own customer row;
  - copies `policy`, `aggregate_score` and the `DecisionInput` rows. `decision_for_communication`, which orders by `-version` within that customer's series, and the dashboard results subquery therefore need no change;
  - sets `source`, `created_by` and `supersedes`.
- **`reviews.services.record_review(...)`** does everything in one transaction:
  1. writes the human decision;
  2. writes a labelled example through `datasets.services.record_example`, when a label is given;
  3. writes the `Review`;
  4. deletes the pair's assignment;
  5. writes the audit event: `review.recorded` for decide or `decision.overridden` for override, with before and after status, resolution and `to_stop`.
- **Labelled examples.**
  - One per communication behind the reviewed decision; there is exactly one today.
  - Provenance:
    - source (`review` or `override`);
    - annotator and their role;
    - origin, a snapshot of the org's `data_origin`;
    - consent, a snapshot of `training_consent`;
    - `text_sha256`;
    - the assessment, model version, model label and score;
    - the policy.
  - Text is never copied.
- **Org settings.** New fields, editable through `orgs_update` with `org.update` and audited:
  - `review_sla_hours`: default 48; null disables the SLA;
  - `training_consent`: default false;
  - `data_origin`: `real` or `synthetic`, default `real`.

  `seed_demo` sets `data_origin=synthetic` on the org it seeds, acting as the owner, so the change is audited.
- **First enforcement** of `reviews.decide` (writes) and `research.manage` (reading labelled examples).
- **Paginator.** `core.pagination.paginate` gains `key` and `descending` (defaults: `created_at`, descending).
  - The cursor records its key and direction, and a cursor from another ordering returns 422.
  - Old cursors still decode as `created_at` descending.
- **Reviewer account.** `bootstrap` gains `--reviewer-email` and `--reviewer-password`, creating an idempotent reviewer with a verified email in the same org. `just bootstrap`, `just bootstrap-stack` and CI's e2e step pass `e2e-reviewer@intentguard.local`.
- **Deferred constraint triggers** (`reviews/0003`):
  - a `reviews_review` row commits only if an `audit_auditevent` row with `subject_type='review'` and its id exists;
  - a `decisions_decision` row with `source <> 'engine'` commits only if a review has it as `resulting_decision`.

  pytest-django 4.14 wraps `django_db` tests in Django's `TestCase`, whose teardown runs `connection.check_constraints()` (`SET CONSTRAINTS ALL IMMEDIATE`). A missing audit row therefore fails whichever test creates it. A test that asserts the failure runs `SET CONSTRAINTS ALL IMMEDIATE` inside `pytest.raises(IntegrityError)` and a `transaction.atomic()` savepoint.
- **shadcn components.** Add `tabs`, `dialog` and `radio-group` through the CLI.

**Data model**
- `orgs/0006_review_settings`.
- `datasets/0001_initial`: `LabeledExample(OrgScopedModel)`, append-only.
  - Fields:
    - `communication` (FK, `PROTECT`);
    - `assessment` (FK, `PROTECT`, null);
    - `label` (CHECK: the three labels);
    - `source` (CHECK: `review`, `override`, `annotation` or `synthetic`; Phase 2 writes `review` and `override`);
    - `annotator` (FK user, `PROTECT`), `annotator_role`;
    - `origin` (`real` or `synthetic`), `consent` (`granted` or `not_granted`);
    - `text_sha256`;
    - `model_version` (FK, `PROTECT`, null), `model_label`, `model_score`;
    - `policy` (FK, `PROTECT`, null).
  - Index: `(org, label, -created_at)`.
  - It has no FK to reviews; the review points down to it.
- `datasets/0002_labeledexample_append_only`.
- `reviews/0001_initial`:
  - `Review(OrgScopedModel)`, append-only:
    - `kind`: `decide`, `override` or `conflict`;
    - `decision`: FK, `PROTECT`, null; the version that was reviewed;
    - `resulting_decision`: one-to-one, `PROTECT`, null;
    - `conflict`: FK to `customers.IdentityConflict`, `PROTECT`, null; written from 2.6;
    - `labeled_example`: one-to-one to `datasets.LabeledExample`, `PROTECT`, null;
    - `reviewer` (FK user, `PROTECT`), `reviewer_role` (16);
    - `verdict` (24), `label` (16, blank allowed), `note` (at most 2,000 characters);
    - `survivor`: FK customer, `PROTECT`, null; written from 2.6;
    - CHECKs: decide and override need `decision` and `resulting_decision` and no `conflict`; decide needs a label; override needs a note of at least 10 characters; conflict needs `conflict` and no `decision`;
    - indexes: `(org, -created_at)`, `(org, decision)`, `(org, conflict)`.
  - `ReviewAssignment(OrgScopedModel)`, mutable:
    - `subject_kind`: `decision` or `conflict`;
    - `customer` (FK, `PROTECT`, null), `campaign` (FK, `PROTECT`, null), `window_id`;
    - `conflict` (FK, `PROTECT`, null);
    - `assignee`: FK to `orgs.Membership`, `CASCADE`;
    - `assigned_by`: FK to `Membership`, `SET_NULL`;
    - partial unique constraints `(org, customer, campaign, window_id)` where `subject_kind='decision'`, and `(org, conflict)` where `subject_kind='conflict'`.
- `reviews/0002_review_append_only`.
- `reviews/0003_audit_invariants`: the two functions and the `CREATE CONSTRAINT TRIGGER … DEFERRABLE INITIALLY DEFERRED` statements; the reverse drops them. It depends on `audit/0001` and `decisions/0005`.

**API.** All endpoints are throttled.

| Method | Path | Operation id | Permission | Notes |
|---|---|---|---|---|
| GET | `/api/v1/reviews/queue/decisions` | `reviews_queue_decisions` | any member; session | Oldest first. Filters: `assignee` (`me`, `unassigned`, `any`), `campaign_id`, `overdue`, `q` (MID or name). Each item has the decision, customer, campaign, `communication_id`, the assessment's label, score and guard, `entered_at`, `due_at`, `overdue` and the assignee |
| GET | `/api/v1/reviews/summary` | `reviews_summary` | any member; session | Counts: open, unassigned, mine, overdue |
| PUT | `/api/v1/reviews/assignments` | `reviews_assign` | `reviews.decide`; session | Body `{subject_kind, decision_id or conflict_id, assignee_membership_id}`, where a null assignee means "me"; 422 if the assignee lacks `reviews.decide` |
| DELETE | `/api/v1/reviews/assignments/{assignment_id}` | `reviews_unassign` | `reviews.decide`; session | 204 |
| POST | `/api/v1/reviews` | `reviews_create` | `reviews.decide`; session | Body `{kind: decide or override, decision_id, verdict, label, note}`. Returns 201 `Envelope[ReviewOut]` with the resulting decision; 409 `decision_superseded`, `not_in_review`, `opt_out_locked` or `no_change`; 422 when the label is missing or the reason too short |
| GET | `/api/v1/reviews` | `reviews_list` | any member; session | Filters `decision_id`, `communication_id`, `customer`, `reviewer`, `kind` |
| GET | `/api/v1/reviews/{review_id}` | `reviews_get` | any member; session | |
| GET | `/api/v1/labeled-examples` | `labeled_examples_list` | `research.manage`; session | Filters `label`, `source` |
| PATCH | `/api/v1/orgs/current` | `orgs_update` | `org.update` | Gains `review_sla_hours`, `training_consent`, `data_origin` |

**UI**
- A "Review" sidebar item with an open and overdue badge from `reviews_summary`, drawn in brand tokens.
- `/review`:
  - tabs "Decisions" (now) and "Identity conflicts" (from 2.6);
  - filters for assignee, campaign, overdue and name;
  - age and SLA badges.
- `/review/decisions/[decisionId]`, a full page:
  - the transcript and `EvidenceView`, the assessment, and the decision history card from 2.2;
  - "Assign to me" and "Unassign" buttons;
  - the verdict form (react-hook-form, zod and `Field`): a verdict radio, a label select defaulting from the verdict, and a note;
  - a 409 `decision_superseded` shows "This decision changed; reload".
- Communication detail:
  - an "Override decision" dialog for `reviews.decide` holders, offered only on the current version: verdict, reason, optional label;
  - pills read "Reviewed by …" or "Overridden by …".
- Settings → Organization gains SLA hours, training consent and data origin. Note fields warn against pasting contact details.
- After a review or override, invalidate `reviewsQueueDecisions`, `reviewsSummary`, `reviewsList`, `decisionsList`, `communicationsGet`, `communicationsList`, the dashboard queries and `auditEventsList`.

**Tests**
- `tests/unit/test_review_rules.py`: verdict mapping, the reason rule, the opt-out lock, and that no verdict yields `Not contacted`.
- `tests/integration/test_reviews.py`:
  - Deciding creates version n+1 with `source=review`, the author, `supersedes` = n, the same policy and score, and copied inputs. That version becomes current, leaves the queue, and is returned by `decision_for_communication` and the dashboard results.
  - Deciding a superseded version returns 409.
  - Two reviewers deciding at once (`transaction=True`, two threads): one gets 201, the other 409.
  - Overriding a `DECIDED` engine decision works.
  - A newer engine version supersedes a human one, and re-enters the queue when it needs review.
  - Labelled-example provenance is complete.
  - A failure after the `Review` insert rolls back the decision, the example and the audit row.
- `tests/integration/test_review_audit_invariant.py`: a review without its audit row, and a non-engine decision without a review, both fail at `SET CONSTRAINTS ALL IMMEDIATE`.
- `tests/api/test_reviews_api.py`:
  - `::test_every_review_and_override_has_one_audit_row`: hypothesis runs random sequences of decide, override and rejected attempts. The set of review ids must equal the set of subjects of review audit rows, one row per review.
  - Permission matrix: owner, admin and reviewer allowed; analyst and researcher 403; API key 401.
  - `labeled_examples_list` needs `research.manage`.
- `tests/integration/test_pagination.py`: keyed ascending pages; a cursor from another ordering returns 422; legacy cursors decode.
- Org isolation:
  - `LIST_ENDPOINTS` gains `/reviews/queue/decisions`, `/reviews` and `/labeled-examples`;
  - `detail_urls` gains `/reviews/{id}`;
  - the outsider's summary is all zeros;
  - deciding org A's decision from org B returns 404.
- Audit coverage: `reviews_assign` → `review.assigned`; `reviews_unassign` → `review.unassigned`; `reviews_create` → `review.recorded` or `decision.overridden`; `orgs_update` covers the new fields.
- `tests/integration/test_bootstrap_command.py`: the reviewer is created idempotently.
- Vitest: the queue table; the review form (label required to decide, reason required to override, superseded notice); the override dialog.
- `apps/web/e2e/review.spec.ts`, part 1:
  1. The owner context uploads `Customer: Yes.` with a run-unique name and phone. The bare-reply guard routes it to `REQUIRES_REVIEW`.
  2. The reviewer context finds it in `/review`, assigns it, and decides Not interested with label `DISENGAGED` and a note.
  3. The item leaves the queue, and the communication shows "Not interested — stop" with the Reviewed badge.
  4. The reviewer overrides a separate interested upload with a reason.
  5. The owner sees `review.recorded` and `decision.overridden` in the audit log.

**ADRs.** ADR-0019, "Review workflow and labelled examples":
- the queue is derived from current state;
- assignment is the only mutable review state;
- verdicts are new versions;
- labelled examples carry provenance;
- the opt-out lock;
- audit rows are enforced by deferred constraint triggers.

**Risks**
- This is the largest UI slice; keep the review screen a plain page.
- The opt-out lock and "the latest version wins" need product-owner confirmation (questions 6 and 7).
- Notes are free text in an append-only table and can never be purged. The form warns against contact details, and 2.8 masks notes while masking is on.
- `entered_at` resets when a new uncertain version arrives, so the SLA measures the current version, not the whole streak.
- `decisions_current` uses `DISTINCT ON` and scans the decisions on every queue read. That is fine at thesis scale; Phase 3 load tests decide on an index on `(customer, campaign, window_id, created_at)`.

**As built (2026-11-01).** Deviations from the plan above:
- **Assignments.** `AssignIn` pins `subject_kind` to `decision` and has no `conflict_id` until 2.6 adds conflict items; assigning the pair to its current assignee again changes nothing and records nothing; reassigning records both assignees. The upsert and `unassign` lock with `select_for_update(of=("self",))`: Postgres refuses `FOR UPDATE` on the nullable side of an outer join, which the assignment's customer join is.
- **The queue item's `communication_id`** comes from the newest assessment behind the decision (loaded for the page anyway), not from a view annotation; `queue_items` loads the assessments and the assignments of a page in two queries.
- **`reviews_list`** filters `reviewer=me` instead of a user id (no ids of people in URLs); `decision_id` matches a review by its reviewed or its resulting version.
- **The opt-out lock** applies to every human verdict, not only overrides: a decide cannot reach an opt-out (it is `DECIDED`), so the rule is one function, `override_allowed`, checked by `record_human_decision` against the guard of the newest assessment behind the decision.
- **`no_change`** is checked for decides too (never true today, since a decide meets a `REQUIRES_REVIEW` row); the human version's `reason` reads `reviewed as <resolution> (version <n>)` or `overridden as …`.
- **`record_example`** snapshots `data_origin` and `training_consent` from the member's loaded organization and keeps the model's own label beside the reviewer's (`model_label`); `labeled_examples_list` loads `annotator` and `model_version` with the row. The vocabularies `ExampleSource` and `Consent` are the app's `TextChoices`; `ReviewKind`, `Verdict` and the rules live in `domain/reviews.py`, whose `OPT_OUT_GUARD` a unit test pins to `scoring.pipeline.GUARD_OPT_OUT`.
- **`ck_review_override_has_reason`** uses `note__length__gte`, so `reviews/models.py` registers Django's `Length` lookup on `CharField` at import.
- **The deferred triggers changed 2.2's tests.** The tests that inserted human versions directly (`test_decision_selectors.py`, `test_communications_api.py`, `test_provenance_migration.py`) go through `record_review`, or write the override with its review and audit event through historic models at head; `test_provenance_migration` also keeps `orgs` at its head in its "before" state, since the historic organization must know the review settings. The append-only `history` fixture decides a bare reply, so every append-only table holds a row.
- **Pagination.** `decode_cursor` returns a `Cursor` (value, id, key, direction); legacy cursors decode as `created_at` descending; `paginate(..., key=, descending=)`.
- **Bootstrap.** `--reviewer-email` and `--reviewer-password` go together (a `CommandError` otherwise); the reviewer is a plain user (not staff) with a verified email and a `reviewer` membership, audited as `member.added` by the system; `just bootstrap`, `just bootstrap-stack` and CI's e2e step pass `e2e-reviewer@intentguard.local`.
- **Org settings.** `review_sla_hours` accepts 0..720 with 0 disabling the SLA (as `retention_days` does), `data_origin` is `real` or `synthetic`, and all three join `_org_settings`, so `org.updated` records them; `seed_demo` marks its organization `synthetic` through `update_organization` as the owner. The admin shows the three read-only: the API path audits them, and every example snapshots two of them. `record_example` reads the two columns inside the review's transaction, not from the organization the request loaded.
- **After the review round** (a code-review subagent, approve with four medium findings, all fixed test-first): `assign` runs under the effective customer's lock and refuses a pair that is no longer current (`decision_superseded`) or not in review (`not_in_review`), so an assignment never lands on a pair a verdict just closed (`test_reviews_concurrency.py` holds a verdict and assigns against it); the reverse of `reviews/0003`, `reviews/0001`, `datasets/0002` and `datasets/0001` refuses while rows exist, so `migrate decisions 0004` stops before it drops the review history (the migration test asserts the review and the triggers survive the refusal); the review trigger's lookup carries `org_id`; a reason of spaces is no reason (`len(note.strip())`, and the note is stored trimmed); the summary is one aggregate; "the newest assessment behind a decision" is one selector (`decisions.selectors.assessment_behind`); `_next_version` takes the window; `reviews_create` documents `merge_in_progress`. The hypothesis property now runs `SET CONSTRAINTS ALL IMMEDIATE` before it rolls back, covers three pairs (in review, decided, opted out), assignments and new engine versions, and checks that refusals leave nothing and that labelled reviews are the labelled examples. New tests also cover a merged customer's item, provenance snapshots, paging and filters through the API, permissions on assignments, the per-version opt-out lock, and a review-note canary in `test_audit_leak.py`.
- **Web (built by an implementation subagent from a brief; verified by the lead).** Routes `/review` (any member reads; `reviews.decide` holders get the controls) and `/review/decisions/[decisionId]?communication=<id>` (the queue link carries the communication's id, an id not a secret; without it the page shows the history and the verdict form and says the transcript is unavailable). The item page loads the decision through `decisionsGet`, so the history card works without the communication; the Assessment, Evidence and Transcript cards moved to `communication-cards.tsx` and serve both pages. A `decision-author` badge ("Reviewed by …" / "Overridden by …") sits by the pill when `source` is not `engine`. `lib/audit.ts` gained the four actions and the `review` and `review_assignment` subject types, and a review event in the audit log links to its communication. Invalidations: `reviewRecorded` also covers `labeledExamplesList`; the queue and its counts are also marked stale after an ingest, a member change, an organization update and a customer update. shadcn `tabs`, `dialog`, `radio-group` and `checkbox` came from the project's own shadcn CLI. The review settings live in a second card of the organization settings page (`review-settings-form.tsx`). Test ids: `review-open-count`, `review-summary`, `review-queue-table`, `review-queue-empty`, `sla-badge` (`data-state` none/due/overdue), `review-form`, `review-assignment`, `review-result`, `superseded-notice`, `override-dialog`, `decision-author`, `transcript`, `review-settings-form`. `e2e/review.spec.ts` runs the five steps with two browser contexts (owner and reviewer) and `test.slow()`.

## 2.4 Contact attempts

**Goal.** Integrators and analysts push contact attempts by API or file. Each event is stored once, keyed by its event id, and replaying anything changes nothing. Only connected attempts count as contact.

**Exit criteria.** EC1 and EC2.

**Scope**
- **New app `intentguard.contacts`**, a sibling of `communications` (`communications | contacts`).
- **`domain/contacts.py`** (pure):
  - `ContactChannel`: `call`, `email`, `sms`, `chat`, `visit`.
  - `ContactOutcome`: `connected`, `no_answer`, `busy`, `declined`, `voicemail`, `unreachable`, `wrong_number`.
  - `SUCCESSFUL_OUTCOMES = {connected}`, meaning a two-way exchange on any channel (question 1), with `is_successful()`.
  - Record validation:
    - event id matches `^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$`;
    - `occurred_at` has an explicit UTC offset and is at most 5 minutes in the future;
    - duration is 0 to 86,400 seconds;
    - channel and outcome come from the vocabularies above.
  - `same_event(stored, incoming)` compares resolved fields.
  - `summarize(attempts)` computes the metrics and serves as the test oracle.
- **`core/tabular.py`**, the CSV/JSONL codec shared with 2.7:
  - UTF-8 with an optional BOM; header required; unknown columns rejected; row numbers in errors;
  - caps of 10,000 rows and 10 MiB;
  - formula guard: the writer prefixes text cells starting with `=`, `+`, `-`, `@`, tab or CR with `'`, and the reader strips that prefix. Numeric columns are never touched.
- **Import format v1** (columns): `event_id, occurred_at, channel, outcome, mid, phone, email, full_name, product_code, campaign_id, duration_seconds, agent_ref`.
  - A row gives `mid`, or a phone and/or email.
  - A row gives `product_code`, or `campaign_id`; if both are given they must agree.
- **Campaign lookup.** `catalog.selectors.campaign_for(org, *, campaign_id=None, product_id=None, product_code=None, allow_paused=False)` is extracted from `communications.services._find_campaign`, `_resolve_product` and `_check_campaign_open` (2.0 split `_resolve_campaign` so that replays are found before the open check), and communications switches to it. Attempts accept active and paused campaigns and reject archived campaigns and archived products (question 4).
- **`customers.services.resolve_many(actor, refs)`**, the batched form of `resolve_customer`:
  - one query per identifier kind, and MIDs allocated under a single org-row lock;
  - customers and identifiers are bulk-created; each conflict is recorded in its own transaction;
  - never called inside an outer transaction;
  - the same `decide_match` rules over effective owners, with the 2.0 race recovery.
- **Conflict dedupe**, applied to `resolve_customer` as well:
  - `IdentityConflict.fingerprint` is a sha256 over the org, the normalized phone and email, and the sorted effective candidate ids;
  - at most one open conflict per fingerprint (partial unique index);
  - a repeat reuses the open conflict and writes nothing. There are no counters, so a replay changes no row;
  - a concurrent duplicate insert re-reads the open conflict;
  - `source` records the first sighting: `communication`, `contact_attempt` or `customer_form`.
- **Conflict link in 409s.** Responses with code `identity_conflict` carry `error.instance = /api/v1/identity-conflicts/{id}`. This uses a new optional `ProblemOut.instance` (the RFC 9457 member) and `DomainError.instance`.
  - New endpoint `GET /identity-conflicts/{conflict_id}` returns basic detail; 2.6 enriches it.
  - `identity_conflicts_list` is unchanged, because `customers-panel.tsx` reads it as an array.
- **`contacts.services.record_attempts(*, actor, records, source) -> ImportReport`:**
  1. `require(actor, COMMUNICATIONS_INGEST)`. Validate every record and resolve its campaign. Rejected rows never reach identity resolution, so they create nothing.
  2. Look up existing event ids in one query. For a known id, resolve the record's customer read-only (MID or identifier lookup to the effective customer), then compare effective customer, campaign, channel, outcome, `occurred_at`, duration and `agent_ref`:
     - all equal: `duplicate`;
     - anything different, including an identifier that resolves to no customer: `event_conflict`.

     Nothing is written in either case.
  3. For new ids, call `resolve_many`, which may create customers or reuse conflicts:
     - a conflict rejects the record with `identity_conflict` and the conflict id;
     - an unknown or other-org MID gives `not_found`.
  4. In one transaction: `bulk_create(ignore_conflicts=True)`; re-read ids that lost a race and classify them as `duplicate` or `event_conflict`; write one `contact_attempts.recorded` audit row (counts, import id), only if something was created.
- **Transcripts** never create attempts and never move first or last contacted. The communications slice is untouched.
- **Metrics.** `contacts.selectors.metrics_of(org, *, customer, campaign_id=None)` aggregates per campaign over the merge group:
  - `attempts_total`, `attempts_successful`, `attempts_failed`;
  - `first_contacted_at` and `last_contacted_at`, over connected attempts only;
  - `last_attempt_at`, `last_outcome`.

  There is no rollup table, so the metrics can always be rebuilt from history.
- **Lists** use `paginate(key="occurred_at")`.
- **`seed_demo` extension:**
  - deterministic event ids derived from the call ids;
  - a connected attempt before each seeded call, and failed attempts before some;
  - several customer-card pairs with only `no_answer`, `busy` or `declined` attempts, which show as `Not contacted` once 2.5 lands;
  - reruns create nothing.

**Data model**
- `contacts/0001_initial`: `ContactAttempt(OrgScopedModel)`, append-only.
  - Fields:
    - `event_id` (128);
    - `customer`: FK, `PROTECT`; the effective customer at write time;
    - `campaign` (FK, `PROTECT`), `channel` (16), `outcome` (16), `occurred_at`;
    - `duration_seconds` (null), `agent_ref` (64, blank allowed);
    - `source` (`api` or `import`), `import_id` (UUID, indexed).
  - Constraints: unique `(org, event_id)` as `uniq_contactattempt_org_event`; CHECKs on the channel and outcome vocabularies.
  - Indexes: `(org, customer, campaign, occurred_at)`, `(org, campaign, occurred_at)`, `(org, -occurred_at, -id)`.
- `contacts/0002_contactattempt_append_only`.
- `customers/0004_conflict_fingerprint`: `fingerprint` (64, null), `source` (24, blank allowed), and a partial unique constraint `(org, fingerprint)` where `status='open'`.
- `customers/0005_backfill_conflict_fingerprints`: an idempotent `RunPython` whose reverse sets the column back to null. It fingerprints only the newest open conflict per fingerprint, so existing duplicates do not violate the new index.

**API**

| Method | Path | Operation id | Permission | Notes |
|---|---|---|---|---|
| POST | `/api/v1/contact-attempts` | `contact_attempts_create` | `communications.ingest`; session or API key | Body `{attempts: [1..1000]}`. Returns 200 `Envelope[ContactImportOut]`; 422 for a malformed envelope; 429 |
| POST | `/api/v1/contact-attempts/import` | `contact_attempts_import` | `communications.ingest`; session or API key | Multipart `file` (`.csv` or `.jsonl`). Returns 200 `ContactImportOut`; 422 for a wrong type, size or header |
| GET | `/api/v1/contact-attempts` | `contact_attempts_list` | any member or key of the org | Filters `customer` (MID, merge group), `campaign_id`, `channel`, `outcome`; newest `occurred_at` first |
| GET | `/api/v1/contact-attempts/summary` | `contact_attempts_summary` | any member or key | `customer` is required, `campaign_id` optional. Returns per-campaign metrics. Declared before the detail route |
| GET | `/api/v1/contact-attempts/{attempt_id}` | `contact_attempts_get` | any member or key | |
| GET | `/api/v1/identity-conflicts/{conflict_id}` | `identity_conflicts_get` | any member or key | Submitted values, candidate MIDs, status |

`ContactImportOut` contains `import_id`, `total`, `created`, `duplicates`, `event_conflicts`, `identity_conflicts`, `rejected`, and `results`. Each result has the row or index, `event_id`, `status`, and optionally `attempt_id`, `customer_mid`, `conflict_id` and `error` (a `ProblemOut`). A JSON request lists every record. A file import lists only rows that were neither created nor duplicates, at most 1,000, with a `results_truncated` flag. `ProblemOut.instance` is the one additive change to existing schemas.

**UI**
- A "Contacts" sidebar item opens `/contacts`: the attempts table with outcome badges in neutral tones, filters, and an Import button for `communications.ingest` holders.
- `/contacts/import`: a file picker, a downloadable CSV template, and the report with each row's status. Identity conflicts show their id; the link to the queue arrives in 2.6.
- Customer detail gains a "Contact history" card with per-campaign metrics and recent attempts.
- The ingest form's 409 notice shows the conflict id.
- After an import, invalidate `contactAttemptsList`, `contactAttemptsSummary`, `customersList`, `customersGet` and `identityConflictsList`.

**Tests**
- `tests/unit/test_contact_rules.py`: outcome classification; event-id and timestamp rules (hypothesis); `same_event`; `summarize` is unchanged when attempts are permuted or duplicated.
- `tests/unit/test_tabular.py`: BOM; commas, quotes and newlines; row numbers; unknown and missing columns; caps; the formula guard round trip (`'=HYPERLINK(…)` reads back as `=HYPERLINK(…)`, and an unquoted `+91 98…` reads back unchanged).
- `tests/integration/test_resolve_many.py`: hypothesis checks that `resolve_many(records)` yields the same customers, identifiers and conflicts as sequential `resolve_customer` calls.
- `tests/integration/test_contact_replay.py::test_replaying_events_changes_nothing` (EC1):
  1. Import a mixed file: new phones, known MIDs, one conflicting record and one invalid row.
  2. Snapshot the contents of these tables with `tests/support/db.py::db_fingerprint`, an md5 of ordered rows per table with identifiers composed through `psycopg.sql.Identifier`: `contacts_contactattempt`, `customers_customer`, `customers_customeridentifier`, `customers_identityconflict` and its M2M table, `audit_auditevent`, `orgs_organization`.
  3. Replay the same records as CSV twice, as JSONL twice, and through the JSON endpoint.
  4. Every snapshot is identical. Each replay reports created 0 and duplicates N, and the conflicting record returns the same conflict id.

  Siblings in the same file:
  - `::test_replay_by_mid_of_events_imported_by_phone_is_duplicate`;
  - `::test_same_event_id_with_new_outcome_is_event_conflict_and_writes_nothing`;
  - `::test_rejected_rows_create_no_customers`.
- `tests/integration/test_contact_metrics.py::test_only_connected_attempts_move_first_and_last_contacted` (EC2):
  - attempts `no_answer` at t1, `declined` t2, `connected` t3, `busy` t4, `connected` t5, `voicemail` t6 give failed 4, successful 2, first contacted t3, last contacted t5, last attempt t6;
  - a pair with only failed attempts has null first and last contacted;
  - a transcript for the pair changes no metric.

  Also `::test_metrics_rebuild_from_history`: hypothesis checks that the selector equals `summarize()`.
- `tests/integration/test_contact_concurrency.py` (`transaction=True`):
  - two concurrent imports of the same new events give one row per event and no 500;
  - two requests seeing the same phone first create one customer.
- `tests/integration/test_contact_leak.py`: canary phones, emails and names in valid and invalid rows never appear in logs, problem details or audit rows.
- `tests/api/test_contacts_api.py`:
  - report shapes;
  - 422 for 1,001 JSON records, a wrong file type, more than 10,000 rows, more than 10 MiB, or a bad header;
  - permission matrix: owner, admin and analyst 200; reviewer and researcher 403; a default-scope key 200; a key scoped to `org.view` only 403;
  - 429 with `Retry-After` at a low test rate;
  - the 409 envelope carries `instance`.
- Org isolation:
  - `LIST_ENDPOINTS` gains `/contact-attempts`;
  - `detail_urls` gains `/contact-attempts/{id}` and `/identity-conflicts/{id}`;
  - the summary for org A's MID requested from org B returns 404;
  - an import from org B that references org A's MID gives `not_found` and writes nothing.
- Audit coverage: both endpoints map to `contact_attempts.recorded`, and a replay writes nothing.
- `tests/integration/test_seed_demo_command.py` is extended: attempts are seeded and a rerun creates nothing.
- Vitest: the import form and report; the contact history card.
- `apps/web/e2e/contacts.spec.ts`:
  1. Upload a 4-row CSV with run-unique event ids and phone: `no_answer`, `declined`, `connected`, `busy`. The report shows created 4.
  2. Upload it again: duplicates 4.
  3. The customer page shows last contacted at the connected attempt, with 3 failed.

**ADRs.** ADR-0020, "Contact attempts":
- the vocabulary and the qualifying outcome;
- event-id identity and replay semantics (`duplicate` versus `event_conflict`);
- identity resolution and conflict dedupe;
- transcripts never create attempts;
- `communications.ingest` is reused, so default key scopes do not change;
- natural keys replace the `Idempotency-Key` header;
- the CSV/JSONL format v1.

**Risks**
- The outcome vocabulary and the CSV header become a public contract. Get product-owner sign-off (question 1) and version the header.
- A first import of 10,000 unknown phones creates 10,000 customers in one request. Batching keeps that to seconds; larger files belong to Phase 3 batches.
- Rejecting timestamps without an offset may break dialers that export local time (question 4).
- `resolve_many` repeats identity logic; the equivalence property test guards it.
- Extracting the campaign lookup touches `communications/services.py`, which in-flight work also edits; rebase first.

**As built (2026-11-01).** Deviations from the plan above:
- **Replays before status checks.** `record_attempts` resolves a record's campaign for the comparison, classifies known event ids against the stored events, and only then checks that a new event's campaign still takes attempts (`require_open`, paused allowed): a dialer resending its file after a card was archived gets duplicates, not refusals, as ingest's replays do.
- **Rejected statuses.** A MID nobody holds, an invalid identifier, an unknown product or campaign, an archived one and every field rule all come back as `rejected` with the field at fault (`mid: no customer holds this MID`); there is no separate `not_found` status. An identity conflict is its own status with the `conflict_id`. An `event_conflict` names the facts that differ (`already recorded with another outcome`), never their values.
- **Vocabularies are lenient in case and whitespace** (`Connected`, ` call ` read as `connected`, `call`); event ids are trimmed; the domain pattern is strict otherwise. `normalized_identifiers` now attaches a field error (`phone`/`email`), which both the 422 of `customers_resolve` and the report use.
- **Hostile values are per-row rejections, not 500s** (found in review): every text field is bounded by its column's width and refuses control characters (`domain.contacts._text_problems`), `normalize_email` refuses an email wider than the identifier column, `occurred_at` has a floor at the epoch and arrives as text on the JSON endpoint too (a number is not an instant), and `duration_seconds` is range-checked per record rather than by the request schema. The codec caps a cell at 10,000 characters, reads CSV in strict mode and turns `csv.Error`, oversized JSON numbers and deep nesting into 422s that name the row; a header error repeats only words that look like column names, so a file without a header never echoes its first data row. `guard`/`unguard` are inverses for every text (a leading `'` is guarded too).
- **An event id repeated in one batch** resolves one identity: the first copy is the event, later copies are classified against it once written (rounds, so a copy whose predecessor was kept out becomes the event). New rows are inserted in event-id order. `resolve_many` retries the identifier race up to three passes. A duplicate row reports the effective customer's MID.
- **`campaign_for(org, *, campaign_id, product_id, product_code)`** keeps ingest's precedence (a campaign id wins over any product named beside it; a regression test pins it) and has no `allow_paused`: `require_open(campaign, allow_paused=)` is the separate status check, because both ingest and attempts look replays up first. The agreement rule of import format v1 lives in `contacts.services._looked_up`.
- **The permission is checked in the API before an upload is read**, so a role without `communications.ingest` gets 403, not a parse error, and never makes the server parse 10 MiB.
- **`contacts/0001_initial`** carries the 2.3 reverse guard (`refuse_to_drop_history`).
- **`resolve_many`** returns `RefOutcome(status, customer, conflict, error)` per `CustomerRef(mid, phone, email, full_name, address)`; a batch's planned customers get their UUIDv7 ids and identifiers in memory, so later refs of the batch match them, and conflicts with them are recorded after the one transaction that creates them. It refuses nothing about transactions (pytest wraps every test in one); the rule that callers do not wrap it is documented, not enforced. `allocate_mid` is `allocate_mids(org, 1)`; the organization's row lock is held until the customers' creation commits (the MID allocation is nested in it, as for one customer), so a 10,000-customer first import holds it for a few seconds.
- **`OwnerIndex`** (`customers.selectors.owner_index`) is the read-only batch lookup both `resolve_many` and the replay classification use; `IdentityConflictError.instance` is built from `core.errors.API_ROOT`.
- **The report** lists results problems-first only in the sense the plan gives: a JSON request lists every record in order; a file lists the rows that were neither created nor duplicates, in order, capped at 1,000 with `results_truncated`. `customer_mid` is set on created and duplicate rows.
- **`CustomerBriefOut` and `CampaignBriefOut`** moved to `customers/schemas.py` and `catalog/schemas.py` (the decisions, reviews and dashboard schemas import them from there), so the contacts schemas can nest them without reaching up the layers.
- **The seed** records each call's history in the hours before the call's stored time (the stored `event_time` is midnight UTC of a date-only call, so "before" means the evening before): zero to two tries and the connected attempt, plus three tries about the next card in the catalogue for the first four customers of the data file; all ids and times derive from the stored calls, so a rerun reports `attempts: 0 created, N existing`.
- **Web (built by an implementation subagent from a brief; verified by the lead).** See the commit for the screens: a Contacts sidebar item, `/contacts` (filters, outcome badges in neutral tones, Import button for `communications.ingest` holders), `/contacts/import` (file picker, a static CSV template under `public/`, the report), a Contact history card on the customer page, the conflict id in the ingest form's 409 notice (`problemInstanceId`), the `contactAttemptsRecorded` invalidation entry, the `contact_attempts.recorded` audit label, `e2e/contacts.spec.ts`.

## 2.5 Customer-campaign status

**Goal.** Give every customer-campaign pair seen in contact history or communications one current-state row. `Not contacted` is derived only from that history.

**Exit criteria.** EC3, plus EC2 at status level.

**Scope**
- **`domain/status.py`** (pure): `derive_status(*, attempts_total, attempts_successful, communications_total, decision)` returns `(status, resolution)`. Rules, in precedence order:
  1. A current decision exists: `REQUIRES_REVIEW` gives `needs_review`; `Interested` gives `interested`; `Not interested` gives `not_interested`.
  2. Any communication exists, including pending, failed or skipped scoring: `awaiting_decision`.
  3. Any connected attempt exists: `contacted`.
  4. Otherwise, with only failed attempts: `not_contacted`.

  `resolution` is the decision's resolution, `Not contacted` only for `not_contacted`, and null otherwise.
- **Which pairs appear:**
  - the union of (effective customer, campaign) pairs from attempts and from communications;
  - pairs with no history do not appear; Phase 2 has no target lists (question 2);
  - window `default` only.
- **View `customer_campaign_status`**, owned by the dashboard app:
  - built from base tables: `contacts_contactattempt`, `communications_communication`, `decisions_decision`, `customers_customer` and `catalog_campaign`;
  - explicit columns;
  - it repeats the merge-aware "latest decision" ordering from `decisions_current`, and consistency tests keep the two in step;
  - written with subqueries (or `NOT MATERIALIZED` CTEs) so org and campaign filters push down.
- **Selectors.** `dashboard.selectors.customer_status_of(org, *, campaign_id, product_id, status, customer)` and `status_summary(org, campaign_id)`. The dashboard summary gains `not_contacted`, `contacted` and `awaiting_decision`.
- **`dashboard_results` is unchanged**, keeping v1 additive; the status list is the new table.
- **Docs.** 04's `GET /customers/{mid}/timeline` is dropped: the customer page composes communications, decision versions, attempts and status rows from existing lists.
- **Review page.** The 2.3 review page gains the pair's status row.

**Data model**
- `dashboard/0001_customer_campaign_status_view`: `RunSQL` `CREATE VIEW` with reverse `DROP VIEW`. It depends on `contacts/0001`, `decisions/0005`, `customers/0003`, the latest communications migration and `catalog/0002`.
- View columns:

  | Group | Columns |
  |---|---|
  | Identity | `id` (`md5(org || ':' || customer || ':' || campaign)::uuid`), `org_id`, `customer_id` (effective), `campaign_id`, `product_id` |
  | Contact | `attempts_total`, `attempts_successful`, `attempts_failed`, `first_contacted_at`, `last_contacted_at`, `last_attempt_at`, `last_outcome` |
  | Communications | `communications_total`, `last_communication_at`, `last_communication_status` |
  | Decision | `decision_id`, `decision_version`, `decision_status`, `decision_source`, `engine_resolution`, `to_stop`, `aggregate_score`, `decided_at` |
  | Derived | `status`, `resolution` |
  | Timestamps | `created_at` (first activity), `updated_at` (last activity) |

- `dashboard/0002_customercampaignstatus`: the generated `CreateModel` for the unmanaged model.
- The view is read-only; nothing is stored.

**API**

| Method | Path | Operation id | Permission | Notes |
|---|---|---|---|---|
| GET | `/api/v1/customer-status` | `customer_status_list` | any member or key of the org | Filters `campaign_id`, `product_id`, `status`, `customer` (MID, merge group). Newest activity first (`paginate(key="updated_at")`) |
| GET | `/api/v1/customer-status/summary` | `customer_status_summary` | any member or key | Counts per status; optional `campaign_id` |
| GET | `/api/v1/dashboard/summary` | `dashboard_summary` | unchanged | Gains `not_contacted`, `contacted`, `awaiting_decision` |

**UI**
- A "Customer status" sidebar item opens `/status`:
  - filters: product or campaign, and status;
  - table: MID, name, campaign, status pill, successful and failed attempts, last contacted, and the last decision with a link;
  - infinite scrolling.
- Pills: `interested`, `not_interested` and `needs_review` use the decision-pill colours; `not_contacted`, `contacted` and `awaiting_decision` use neutral Palette 2 tokens.
- The dashboard gains "Not contacted" and "Awaiting decision" KPI tiles.
- Customer detail shows the status for each campaign, through `customer_status_list` with `customer`.
- After contact imports, ingests, reviews and overrides, invalidate `customerStatusList`, `customerStatusSummary` and `dashboardSummary`.

**Tests**
- `tests/unit/test_status_rules.py`: the truth table.
- `tests/integration/test_customer_status.py::test_not_contacted_scenarios` (EC3), table-driven:

  | Pair history | Expected |
  |---|---|
  | Only failed attempts | `not_contacted`, resolution `Not contacted` |
  | One connected attempt | `contacted` |
  | Failed attempts plus a pending communication | `awaiting_decision` |
  | Scoring failed (`mark_failed`) | `awaiting_decision`, never `Not contacted` |
  | Text purged before scoring (skipped) | `awaiting_decision` |
  | A communication with no attempts | present in the view |
  | A `REQUIRES_REVIEW` decision | `needs_review` |
  | A human verdict | that verdict's resolution |
  | A later failed communication on a decided pair | the decision still wins |
  | No history | no row |
  | Merged customers | one row, on the survivor |
  | Another campaign of the same product | its own, independent row |

- `tests/integration/test_customer_status_property.py::test_view_matches_derive_status`: hypothesis generates random histories; every view row equals `derive_status`; `not_contacted` holds exactly when there is at least one attempt, none connected, and no communication.
- In the same file:
  - `::test_attempt_columns_match_contact_metrics`;
  - `::test_decision_columns_match_decisions_current`.
- `test_view_models_match_views` covers the new model.
- API:
  - filters, pagination and summary counts;
  - a `django_assert_max_num_queries` bound on the list.
- Org isolation: `LIST_ENDPOINTS` gains `/customer-status`; the outsider's summary counts are zero.
- Vitest: the status table, pills and KPI tiles.
- Playwright, extending `contacts.spec.ts`:
  - a new phone with only failed attempts shows Not contacted on `/status`;
  - after a transcript is uploaded for that customer and product, the row shows the decision.
- In the PR, record `EXPLAIN` output for 100,000 synthetic attempts.

**ADRs.** ADR-0021, "`customer_campaign_status`":
- which pairs appear;
- the status precedence;
- `Not contacted` comes only from history and is never stored;
- window `default` until Phase 4;
- views are built over base tables.

**Risks**
- Aggregates run on every read. That is fine at thesis scale; Phase 3 load tests decide whether to materialize.
- Without target lists, customers who were never attempted are invisible rather than `Not contacted` (question 2).
- The repeated latest-decision SQL must stay in step with `decisions_current`; the consistency test guards it. Phase 4 windows must revisit both views.
- In-flight `event_date_only` stores date-only calls at midnight UTC, which shapes `last_communication_at`. In-flight work also edits `dashboard-panel.tsx`; rebase first.

**As built (2026-11-01).** Deviations from the plan above:
- **The view's timestamps** are activity times, not record times: `created_at` is the earliest attempt or communication (`occurred_at`/`event_time`), `updated_at` the latest attempt, communication or current decision (`LEAST`/`GREATEST`, which ignore nulls), so the list's "newest activity first" is keyset-safe and a late-arriving transcript for an old date does not jump to the top.
- **`derive_status` takes `CurrentDecisionFacts(status, engine_resolution)`** rather than a decision row, and raises for a pair with no history (such a pair is not a row). Nothing writes a decided version without a resolution (the constraints would allow the shape), and both the Python and the SQL fall through to the history rules for it, so they stay equal whatever the data; the unit truth table pins that row.
- **Casts in the view.** `last_outcome`, `last_communication_status`, `status` and `resolution` are cast to `varchar(n)` because `array_agg(...)[1]` and CASE literals lose the typmod, and `test_view_models_match_views` compares lengths. The aggregates are `NOT MATERIALIZED` CTEs, as the plan allowed.
- **The `customer` filter** goes through `customers.selectors.merge_group_ids_of`, so any MID of a merge group finds the survivor's row; `status` is validated by a query pattern (422 for an unknown word). The summary is a separate dataclass (`StatusSummary`) with `total`; `dashboard.selectors.summary` reads it for the three new figures.
- **The routers.** `customer_status_list` and `customer_status_summary` live on a second router of the dashboard app, mounted at `/customer-status`; no new app, so the layers line is unchanged.
- **EXPLAIN under volume** (`tests/integration/test_customer_status_explain.py`, opt-in with `IG_TEST_EXPLAIN=1`; 100,000 attempts over 10,000 customers and 10 campaigns, one attempt per pair, no communications; first page of 50 rows): one campaign 88 ms (the campaign and organization filters reach `contacts_contactattempt` through its campaign index, 10,000 of the 100,000 rows read), the whole organization 904 ms (all 100,000 pairs aggregated and top-N sorted), one customer 73 ms (the `customer` filter is evaluated after the aggregation, as `product_id` and `status` are). Accepted at this scale, as the plan says; Phase 3's load test decides on a rollup. Without statistics (rows bulk-inserted in the same transaction, never analysed) the planner took every table for empty and the same query ran for minutes in nested loops, which is why the test runs `ANALYZE` first and why that load test should watch autovacuum on `contacts_contactattempt`.
- **Review fixes** (Sonnet reviewer, no critical or high findings): the page query reads the view alone and loads customer, campaign and product with `prefetch_related` after the page (joined in, the planner hashed whole shared tables before the sort and limit); every join to `customers_customer` in the view carries the organization; the latest attempt's outcome breaks ties by event id, as `summarize` does; the `Not interested` branches (an opt-out, a human `not_interested` verdict, an override), a merged pair's decision (the newest across the group, checked against `decisions_current`) and the counts against the generated history are now tested.
- **The isolation summary test** gained a tries-only pair and a reached pair, so every dashboard figure is above zero for organization A and the outsider's zeros prove something.
- **Web (built by an implementation subagent from a brief; verified by the lead).** See the commit for the screens: a Customer status sidebar item, `/status` (status and campaign filters, pills, the attempts and last-decision columns), the two dashboard tiles, a Campaign status card on the customer page, the pair's status line on the review page, the invalidation entries, and the two steps added to `e2e/contacts.spec.ts`.

## 2.6 Identity conflicts and merge

**Goal.** Identity conflicts become queue items that reviewers resolve. Once a conflict is resolved as the same person, an owner or admin merges the two customers by redirection, without rewriting any history.

**Exit criteria.** EC4a (conflict and merge part) and EC4b for conflict reviews. Also the scope item "merge customers after a resolved conflict".

**Scope**
- **Conflict verdicts**, submitted through `reviews_create` with `kind=conflict`:
  - `same_customer`, which requires a survivor among the candidates;
  - `different_customers`;
  - `not_actionable`.
- **Resolution.** `customers.services.resolve_conflict(...)`, called from `reviews.services.record_conflict_review(...)`, does in one transaction:
  - sets the conflict's `status=resolved`, `resolution` (from the note), `resolved_by`, `resolved_at`, `verdict` and `survivor`;
  - writes a `Review` of kind `conflict`;
  - writes the audit event `identity_conflict.resolved`, whose subject is the review, as 2.3's deferred trigger requires.
- **`different_customers` is remembered.** A later submission with the same fingerprint gets a 409 naming the resolved conflict, and writes nothing.
- **`customers.services.merge_customers(*, actor, survivor_mid, merged_mid, conflict_id, note)`:**
  - requires the new permission `customers.merge` (owner and admin; question 8);
  - requires the conflict to be resolved as `same_customer`, naming both customers and this survivor, with neither customer already merged;
  - locks both customer rows in primary-key order;
  - sets `merged_into` and `merged_at`;
  - re-points customers already merged into the merged one, so merges stay flat;
  - resolves other open conflicts whose candidates now share one effective customer (verdict `same_customer`, resolution "resolved by merge into MID-…"), each audited as `identity_conflict.auto_resolved`;
  - writes a `CustomerMerge` row and the audit event `customer.merged`.
- **Why merge stays in the customers slice:**
  - it writes only customers tables; communications, assessments, decisions, decision inputs and contact attempts never move;
  - identifiers stay on their own rows and resolve through `merged_into`, so the five-per-kind cap cannot overflow;
  - views and selectors already follow `merged_into` (2.2);
  - assignments keyed on the merged customer resolve to the survivor at read time.

  Merge locks two customer rows, while decision writers lock one (the effective row), so the locks cannot form a cycle.
- **Ingest dedupe across the merge group.** Derived keys embed the customer pk, so `_existing` also checks the derived key computed for every member of the effective customer's group. Resubmitting an old transcript after a merge returns the stored row (200).
- **Schema additions.**
  - `identity_conflicts_get` gains `verdict`, `survivor_mid` and candidate details (MID, name, identifiers, `merged_into_mid`); the web adds each candidate's status rows from `customer_status_list`.
  - `CustomerBriefOut` and `CustomerOut` gain `merged_into_mid`; `CustomerOut` also gains `merged_mids`.
- **Admin.** A new read-only `CustomerMergeAdmin`.
- **`seed_demo` extension.** Two deliberate conflicts, each one customer's phone paired with another's email, leave open items in the queue. Reruns reuse them through the fingerprint.

**Data model**
- `customers/0006_conflict_resolution_and_merge`:
  - `IdentityConflict.verdict` (24, blank allowed) and `IdentityConflict.survivor` (FK customer, `PROTECT`, null);
  - `CustomerMerge(OrgScopedModel)`, append-only:
    - `survivor` (FK, `PROTECT`) and `merged` (FK, `PROTECT`);
    - `conflict` (FK, `PROTECT`);
    - `actor` (FK user, `PROTECT`);
    - `note` (at most 1,000 characters);
    - `flattened_ids` (JSON);
    - unique `(org, merged)`.
- `customers/0007_customermerge_append_only`.
- No other history table changes.

**API**

| Method | Path | Operation id | Permission | Notes |
|---|---|---|---|---|
| GET | `/api/v1/reviews/queue/conflicts` | `reviews_queue_conflicts` | any member; session | Open conflicts, oldest first; filters `assignee`, `q`; due and overdue from the SLA |
| POST | `/api/v1/reviews` | `reviews_create` | `reviews.decide`; session | Kind `conflict`: body `{conflict_id, verdict, survivor_mid, note}`. Returns 201; 409 `conflict_already_resolved`; 422 when the survivor is not a candidate |
| POST | `/api/v1/customers/{mid}/merge` | `customers_merge` | `customers.merge`; session | `{mid}` is the survivor. Body `{merged_mid, conflict_id, note}`. Returns 200 `Envelope[CustomerOut]`; 409 `conflict_not_resolved` or `already_merged`; 404 across orgs |
| GET | `/api/v1/identity-conflicts/{conflict_id}` | `identity_conflicts_get` | any member or key | Gains `verdict`, `survivor_mid`, candidate details |
| GET | `/api/v1/identity-conflicts` | `identity_conflicts_list` | unchanged | Still an unpaginated list (v1 additive) |

`reviews_summary` gains conflict counts, and `reviews_assign` accepts `conflict_id`.

**UI**
- The `/review` page gains its "Identity conflicts" tab.
- `/review/conflicts/[conflictId]`:
  - the submitted identifiers beside each candidate: MID, name, identifiers and status rows;
  - verdict buttons, a survivor choice and a note;
  - after `same_customer`, a "Merge MID-B into MID-A" confirmation dialog, shown to `customers.merge` holders.
- The ingest form's 409 notice and the import report link to `/review/conflicts/{id}`.
- Customer detail:
  - a merged customer shows a "Merged into MID-…" banner with a link;
  - the survivor lists the merged MIDs and shows the whole group's history.
- The conflicts card on the customers page links to the conflicts tab.
- After a resolution or merge, invalidate:
  - `identityConflictsList`, `identityConflictsGet`;
  - `reviewsQueueConflicts`, `reviewsSummary`;
  - `customersList`, `customersGet`;
  - `customerStatusList`, `customerStatusSummary`, the dashboard queries;
  - `communicationsList`, `decisionsList`, `contactAttemptsList`;
  - `auditEventsList`.

**Tests**
- `tests/unit/test_merge_rules.py`: a truth table for `can_merge`; the flattening map.
- `tests/integration/test_merge.py`:
  - a merge leaves the `db_fingerprint` of communications, assessments, decisions, decision inputs, contact attempts and identifiers unchanged;
  - `decisions_current` and `customer_campaign_status` collapse onto the survivor;
  - later ingests and attempts that use either customer's phone, email or MID attach to the survivor;
  - merging A into B and then B into C leaves A pointing at C;
  - merging without a `same_customer` resolution returns 409;
  - two concurrent merges of one pair (`transaction=True`): exactly one succeeds;
  - the merge and its audit row roll back together;
  - resubmitting an old transcript after a merge returns 200 duplicate.
- `tests/integration/test_conflict_reviews.py`:
  - a resolution writes the review and the audit row, satisfying the deferred trigger;
  - `different_customers` suppresses identical future conflicts;
  - collapsed conflicts are auto-resolved.
- API:
  - permission matrices: resolving needs `reviews.decide`; merging needs `customers.merge`, so a reviewer gets 403;
  - `test_every_review_and_override_has_one_audit_row` is extended to conflict reviews;
  - audit coverage: `customers_merge` maps to `customer.merged`.
- Org isolation:
  - `LIST_ENDPOINTS` gains `/reviews/queue/conflicts`;
  - merging org A's MIDs from org B returns 404;
  - resolving org A's conflict from org B returns 404.
- `tests/integration/test_seed_demo_command.py`: two open conflicts exist, and a rerun reuses them.
- Vitest: the conflict screen (a survivor is required for `same_customer`); the merge dialog.
- `apps/web/e2e/review.spec.ts`, part 2:
  1. Upload with a phone only (customer A), then with an email only (customer B), then with both. The third upload shows the conflict notice with a link.
  2. The reviewer resolves the conflict as the same customer, with A as survivor.
  3. The owner merges B into A.
  4. B shows "Merged into A", A shows both communications, and `/status` shows one row per campaign for A.

**ADRs.** ADR-0022, "Identity conflict lifecycle":
- dedupe by fingerprint;
- the 409 carries the conflict as RFC 9457 `instance`;
- resolve first, then merge;
- `different_customers` is remembered;
- the `customers.merge` permission;
- the 04 table gains `/reviews/queue/conflicts`.

**Risks**
- Phase 2 ships no unmerge or split (question 10). Because a merge moves no history, a later unmerge only needs to clear `merged_into` and write an audited record. Until then a wrong merge needs an operator procedure.
- A submission refused with 409 is not stored, so the integrator must resubmit after resolution (question 9).
- Assignments keyed on the merged customer and on the survivor for the same campaign can coexist; the read side picks the newest.
- The e2e journey needs run-unique phones and emails, so parallel workers do not create conflicts with each other.

**As built (2026-11-01).** Deviations from the plan above:
- **A settled disagreement is remembered for two verdicts**, not one: a repeat of a fingerprint resolved as `different_customers` or as `same_customer` (the merge being the next step) is answered with that conflict and writes nothing; `not_actionable` leaves the next repeat free to open a new conflict. After a merge the candidates collapse and the fingerprint changes, so the repeat is just the one customer.
- **Conflict notes are capped at 500 characters** (they become `IdentityConflict.resolution`); decision reviews keep 2,000. A survivor is named exactly for `same_customer` (422 otherwise) and must be a candidate. The rules live in `domain/merge.py` (`conflict_review_problems`, `merge_refusal` instead of a boolean `can_merge`: each refusal is the API's code, `flattening_map`).
- **One endpoint, dispatched by kind.** `reviews_create` takes `kind=conflict` with `conflict_id`, `verdict`, `survivor_mid` and `note` (the `decision_id` becomes optional and is required for decide and override, 422 otherwise); `reviews_assign` takes `subject_kind=conflict` with `conflict_id`. The queue is `GET /reviews/queue/conflicts` with `assignee`, `overdue` and `q` (candidate MIDs and names), keyed on `created_at` ascending like the decision queue; `reviews_summary` gains `conflicts_open`, `conflicts_unassigned`, `conflicts_mine`, `conflicts_overdue`.
- **The merge resolves collapsed conflicts without touching their assignments.** `customers.services.merge_customers` cannot reach `reviews_reviewassignment` (customers sits below reviews), so an assignment on a conflict the merge resolved stays as a row; the queue, the counts and the items read open conflicts only, so it shows nowhere. A reviewer's own verdict removes the assignment as before.
- **`merge_customers` returns the survivor** re-read with its merged customers; `CustomerOut.merged_mids` and `CustomerBriefOut.merged_into_mid` are model properties, and every selector that nests a brief loads `customer__merged_into` (decisions, communications, contacts, dashboard results and status rows, the review queue and history), so no list pays a query per row.
- **The seed's two conflicts** pair the first two data-file customers that have an email (the email side) with the next two (the phone side); a rerun meets them again by fingerprint, and once one is resolved as the same customer and merged, that pair records nothing (`conflicts: 1 open for review`).
- **Review fixes** (Sonnet reviewer, no critical or high findings): the merge locks the conflicts it collapses and resolves only those still open, so a verdict committed first stands; a verdict and a merge judge candidates by their effective customer (a candidate merged since names its survivor, so a conflict left over from an earlier merge is still actionable); `IdentityConflict.resolution` is a fixed summary and the reviewer's note stays on the session-only review (conflict rows are key-readable); a decision assignment made before a merge follows it at read time (queue, counts, clean-up); each customer row is checked as soon as it is locked so merges never wait in a cycle; `ix_identityconflict_fprint` backs the remembered-verdict lookup and the dedupe lookups prefetch nothing; the 409 says when the conflict was already reviewed; a read-only `CustomerMergeAdmin`; the leak test covers conflict and merge notes.
- **Web (built by an implementation subagent from a brief; verified by the lead).** See the commit for the screens: the Identity conflicts tab with its counts and assignment controls, `/review/conflicts/[conflictId]` with the candidates' identifiers and status rows, the verdict form and the merge dialog for `customers.merge` holders, links from the ingest notice, the import report and the customers page, the merged banner and merged MIDs on the customer page, the `conflictResolved` and `customersMerged` invalidation entries, and part 2 of `e2e/review.spec.ts`.

## 2.7 Exports

**Goal.** Analysts and integrators export decisions, customer status and contact attempts as CSV or JSONL. The contact-attempt export re-imports through the 2.4 importer with no changes, and every export parses back losslessly through the same codec.

**Exit criteria.** EC4c, plus EC1 again (re-importing an export).

**Scope**
- **New app `intentguard.exports`** (selectors and api only), a sibling of `reviews` directly below `api | worker`.
- **Each export is built in memory with a 50,000-row cap** (422 `export_too_large` above it) and returned as a plain `HttpResponse` with `Content-Disposition: attachment`. It is not a `StreamingHttpResponse`, because:
  - under uvicorn (ASGI), Django drains a sync iterator into a list before sending and emits a Warning, so it would not stream anyway;
  - an async iterator would need an `async def` view, which 06 reserves for long-poll, SSE and fan-out, and an async test client.

  Larger exports become Phase 3 jobs that write to object storage.
- **Format details:**
  - `?format=csv` or `?format=jsonl`;
  - deterministic order;
  - RFC 3339 UTC timestamps;
  - in CSV a null is an empty cell; JSONL is the lossless format;
  - CSV text cells are guarded as in 2.4.
- **Columns:**

  | Export | Columns and filters |
  |---|---|
  | Decisions | `decision_id`, `mid` (effective), `decided_mid`, `product_code`, `campaign_id`, `campaign_name`, `window_id`, `version`, `status`, `resolution`, `to_stop`, `aggregate_score`, `policy_version`, `source`, `author`, `reason`, `communication_id`, `decided_at`. Filters `campaign_id`, `from`, `to`, `current_only` |
  | Customer status | `mid`, `full_name`, `product_code`, `campaign_id`, `campaign_name`, `status`, `resolution`, `attempts_total`, `attempts_successful`, `attempts_failed`, `first_contacted_at`, `last_contacted_at`, `last_attempt_at`, `communications_total`, `decision_version`, `decided_at` |
  | Contact attempts | Exactly the import header, with `mid` set to the effective customer and `phone`, `email`, `full_name` empty |

- **Content limits.** Exports never contain phones, emails, transcript text or review notes. `full_name` is dropped while masking is on; 2.8 wires that flag.
- **New permission `data.export`**: owner, admin and analyst. API keys may hold it, but it is not in the default scopes.
- **Audit and throttling.** Each export writes one `export.downloaded` audit row (kind, format, filters, row count) before the response is returned. Exports use the export throttle rate.
- **OpenAPI** declares `text/csv` and `application/jsonl` 200 responses as binary strings. The web calls the generated SDK function with `parseAs: "blob"` and saves the result through an object URL, with no hand-written fetch (ADR-0005).
- **Round-trip definition** (question 11): the contact-attempt export re-imports with zero changes, and the decision and status exports parse back losslessly. There is no importer for decisions or status, because decisions come only from the engine and from reviewers.

**Data model.** None.

**API**

| Method | Path | Operation id | Permission | Notes |
|---|---|---|---|---|
| GET | `/api/v1/exports/decisions` | `exports_decisions` | `data.export`; session or key | `format`, `campaign_id`, `from`, `to`, `current_only` |
| GET | `/api/v1/exports/customer-status` | `exports_customer_status` | `data.export`; session or key | `format`, `campaign_id`, `product_id`, `status` |
| GET | `/api/v1/exports/contact-attempts` | `exports_contact_attempts` | `data.export`; session or key | `format`, `campaign_id`, `from`, `to` |

**UI.** An Export menu (CSV or JSONL) on `/status`, on the dashboard results table (decisions) and on `/contacts`. It carries the current filters and is shown to `data.export` holders.

**Tests**
- `tests/integration/test_export_roundtrip.py::test_contact_export_reimports_unchanged` (EC4c):
  1. Import a fixture that mixes phone and MID references across two campaigns.
  2. Export the attempts as CSV and as JSONL.
  3. Re-import both through `record_attempts`: created 0, duplicates N, no conflicts.
  4. The `db_fingerprint` of attempts, customers, identifiers, conflicts and every audit row except `export.downloaded` is unchanged.
  5. The exported rows parse back to the stored events, field by field.
  6. A merged customer (`merged_into` set) exports under the survivor's MID and still re-imports as duplicates.
- `tests/integration/test_export_codecs.py`: the decision and status exports, in CSV and JSONL, parse back to the selector output. Cases: unicode names; commas, quotes and newlines; nulls; a name starting with `=`.
- `tests/api/test_exports_api.py`:
  - content types, filenames and filters;
  - permission matrix: analyst 200; reviewer and researcher 403; a key with `data.export` 200; a default key 403;
  - one audit row per export;
  - 429 when throttled; 422 above the cap.
- Org isolation: the outsider's CSV contains only the header, and its JSONL is empty.
- Vitest: the export menu calls the SDK with `parseAs: "blob"` and the current filters.
- `apps/web/e2e/exports.spec.ts`:
  - on `/status`, Export CSV produces a download that contains the run's MID;
  - export the contact attempts, then import that file on `/contacts/import`: 0 created.

**ADRs.** ADR-0023, "Exports":
- built in memory with a row cap;
- one tabular codec shared with the importer, including the formula guard;
- the round-trip definition;
- the `data.export` permission;
- exports are audited reads;
- no identifiers or text in exports.

**Risks**
- The roadmap's "round-trip through the importer" is ambiguous for decisions and status (question 11).
- Holding up to 50,000 rows in memory costs tens of MB per request; the cap and the throttle bound it.
- A status export with names takes PII out of the system; the permission, the throttle and the audit rows bound it.

**As built (2026-11-01).** Deviations from the plan above:
- **A small `services.py` after all.** The plan said selectors and api only; the one write an export makes, its `export.downloaded` row, lives in `exports.services.download`, which checks `data.export` before any read, builds the rows, renders them and commits the audit row in its own transaction, so `api.py` stays thin and no view writes.
- **The cap is probed before any row loads.** `_capped` reads one primary key past 50,000 (a `values_list` slice: no joins, no annotation) and refuses with 422 `export_too_large` before hydrating anything; the rows within the cap stream through `.iterator(chunk_size=2000)`, so at most a chunk of ORM instances is alive beside the plain rows. The reviewer measured about 190 MB and some twenty seconds to hydrate 50,000 decision versions at once; the plan's "tens of MB" is the size of the rows and the file, not of the build.
- **Window semantics.** `from` is inclusive and `to` exclusive (on `decided_at` for decisions, `occurred_at` for attempts); a time without an offset is read as UTC; an offset that puts the instant outside the years 1 to 9999 is a 422 `invalid_input` (it overflowed to a 500 before the review). Files go out with `Cache-Control: private, no-store`.
- **`decisions.selectors.producing_communication()` and `versions_with_communication()`** share the DecisionInput subquery with `dashboard.selectors.results`; a human version copies the inputs of the version it judged, so its row names the same communication.
- **A JSONL row is a `\n` line.** `write_jsonl` escapes U+2028, U+2029 and U+0085 (a contact `agent_ref` may hold them, and `str.splitlines` cut a line there, which broke the re-import of a JSONL export) and `_read_jsonl` splits on `\n` only, tolerating CRLF.
- **Column values as stored.** The decision export's `resolution` is the stored `engine_resolution` label (`Interested`, `Not interested`) and `status` the decision status (`DECIDED`, `REQUIRES_REVIEW`, …), as `decisions_list` shows them; `author` on a human version is the reviewer's email, as `DecisionOut.author_display` already shows every reader, so "no email in an export" means no customer email.
- **OpenAPI.** `openapi_extra` keys the 200 as the integer `200` (Ninja sorts status keys, and a string beside integers broke `export_openapi`); hey-api types the result as `Blob | File` and the web passes `parseAs: "blob"`.
- **Review fixes** (Sonnet reviewer, no critical or high findings): the separators, the cap probe, the out-of-range windows, the cache header and the wording above, plus test gaps closed: `current_only` proven with a two-version pair, the inclusive `from` boundary, `product_id` on the status export (selector, API, audit context), the outsider passing the owner's campaign and product ids (header only, no existence signal), a customer email in the codecs world, separator cells in both formats, CRLF JSONL.
- **Web (built by an implementation subagent from a brief; verified by the lead).** `lib/exports.ts` (per-kind filter types from the generated query types, `downloadExport` on the shared client with `parseAs: "blob"`, `exportProblem` reading `Retry-After` for a 429), `lib/download.ts` (`saveBlob`, `filenameFrom` parsing RFC 6266), `components/exports/export-menu.tsx` (a `useMutation`, never refetched or retried; CSV and JSONL items, optional variants; `invalidateAfter(qc, "exportDownloaded")` for the audit trail), a shadcn dropdown menu copied from the registry (`components/ui/dropdown-menu.tsx`, on Base UI's Menu, no new dependency), the menu on `/status` (status and campaign filters), on the dashboard results card ("Current decisions" and "All versions", each as CSV or JSONL, with the campaign filter) and on `/contacts`, which gained a Campaign select (the list filters by it too) so the export's one filter is visible; `data.export` in `permissions.ts`, `export.downloaded` and the `Export` subject in `audit.ts`; `e2e/exports.spec.ts` (phone prefix 2; a fresh product per run; the status CSV holds the run's MID, name and code; the attempts CSV re-imports as two duplicates and holds no digits or name).

## 2.8 Retention and masking

**Goal.** After an organization's retention window, the transcript text, every snippet of it and the raw objects are gone. Hashes, metadata, assessments, decisions, reviews, labelled examples and contact history remain. Organizations can opt in to masking phones and emails in stored text.

**Exit criteria.** EC5, plus the scope item "retention purge job and optional PII masking".

**Scope**
- **Evidence text moves off the append-only row.**
  - New assessments store only the evidence structure on `Assessment` (schema version 2: verdict, guard, prompt, and cues with cue, speaker and strength; no quote and no excerpt).
  - The snippets go into a new mutable column, `Communication.evidence_text`: JSONB keyed by assessment id, holding the excerpt and the quotes in cue order.
  - `domain/signals.py` gains pure `split_evidence` and `join_evidence`.
  - `AssessmentOut.evidence` keeps its shape, built through a model property that joins the two parts. After a purge, `quote` and `excerpt` are empty strings and `Evidence` gains `redacted: bool` (additive).
  - The admin and `Evidence.text()` read the joined form.
- **Rows written before 2.8 keep their quotes** inside append-only evidence. No production data exists; the runbook says `just reset`. If the product owner requires pre-2.8 rows to be covered (question 13), the fallback is a guarded redaction trigger on `communications_assessment`. It would allow an UPDATE only when:
  - every column other than `evidence` and `updated_at` is unchanged, and
  - `NEW.evidence = intentguard_redact_evidence(OLD.evidence)`, computed in SQL.

  It is never gated by a session flag.
- **Purge as a transactional outbox**, in batches of 500 rows per org (`SELECT … FOR UPDATE SKIP LOCKED`):
  1. In one transaction:
     - null `text` and `evidence_text`;
     - move `raw_object_key` into `raw_object_pending_delete`;
     - clear `raw_filename`, since filenames can carry names;
     - set `text_purged_at`;
     - write one `retention.purged` audit row (system actor, count, cutoff).
  2. After commit, delete the pending objects and clear each pending key on success. Failures stay pending for the next run.

  The purge is idempotent and cumulative, so a run catches up ticks that Procrastinate skipped for being more than 600 seconds late.
- **Conflict submissions.** Resolved identity conflicts older than the window lose their submitted values: `submitted` becomes `{"redacted": true}` and `submitted_redacted_at` is set. Open conflicts are kept for review, and the fingerprint keeps dedupe working.
- **Retention default.** New orgs get `retention_days = 90`, as decided in 07 Q7; existing orgs are unchanged. The window is still measured from `created_at`, the receipt time (question 12).
- **Operator tools.** `manage.py purge_expired [--dry-run] [--org SLUG]`, and the runbook `docs/runbooks/retention.md`: what is purged, what stays, how to run it by hand, and the pre-2.8 caveat.
- **Masking setting.** `Organization.mask_pii`: default false; changed through `org.update`; audited through `org.updated`; the UI asks for confirmation because the change is irreversible.
- **`domain/masking.py`** (pure): phones found by `phonenumbers.PhoneNumberMatcher` with the org's region, plus the submitted raw identifier values, become `[phone]`; emails become `[email]`.
- **Ingest with masking on:**
  1. resolve identity from the submitted fields first;
  2. compute `text_sha256`, and the derived key, from the original text, so resubmissions still dedupe;
  3. store the masked text and the masked raw bytes, and set `Communication.masked = true`.

  The scorer reads the stored, masked text, so evidence snippets are masked too.
- **Masking is forward-only** (question 15). Turning it on does not rewrite stored text. While masking is on, review notes and override reasons are masked before the `Review` row is written, and the customer-status export drops `full_name`.
- **The admin** shows the stored values, which are already masked or purged.

**Data model**
- `communications/0004_retention_and_masking`:
  - `evidence_text` (JSONB, default `{}`);
  - `text_purged_at` (null);
  - `raw_object_pending_delete` (512, blank allowed);
  - `masked` (bool, default false).
- `orgs/0007_masking_and_retention_default`: `mask_pii` (bool, default false), and a default of 90 for new `retention_days` rows. This is a state-only default change; existing rows are untouched.
- `customers/0008_conflict_submitted_redacted_at`.
- No append-only table and no trigger changes.

**API**
- `orgs_update` and `orgs_current` gain `mask_pii`.
- `CommunicationOut` gains `text_purged_at` and `masked`; `Evidence` gains `redacted`.
- No new endpoints; the purge stays a worker task plus a management command.

**UI**
- Settings → Organization:
  - retention days (90 for new orgs), with the list of what is kept;
  - a masking toggle with an irreversible-change confirmation dialog.
- Communication detail and the review page show "Text removed by retention on <date>" and "Identifiers masked". Once purged, the evidence view shows cue names without quotes.

**Tests**
- `tests/integration/test_retention.py::test_after_window_text_and_objects_are_gone_and_decisions_remain` (EC5), parametrized over the filesystem backend and moto S3.
  - Setup:
    - retention of 30 days;
    - communications created 31 days ago, each with a unique canary in the customer's turn and in the uploaded filename;
    - scored, with a review that produces a decision version and a labelled example;
    - contact attempts.
  - Run the task body, then assert:
    - the canary appears in no `text`, `varchar` or `jsonb` column of any table (an `information_schema` scan with identifiers composed through `psycopg.sql.Identifier`) and in no stored object;
    - the raw objects are gone;
    - `text_sha256` and `metadata` are unchanged;
    - the `db_fingerprint` of assessments, decisions, decision inputs, reviews, labelled examples and contact attempts is unchanged;
    - the `decisions_current` and `customer_campaign_status` rows are unchanged;
    - the API shows `has_text` false, empty quotes and `redacted` true;
    - there is one `retention.purged` row per batch.
  - Siblings in the same file:
    - `::test_second_run_changes_nothing`;
    - `::test_rows_inside_the_window_and_orgs_without_retention_are_untouched`;
    - `::test_failed_object_delete_is_retried`.
- `tests/integration/test_retention_task.py`:
  - the Procrastinate registry holds `purge_expired_text` with cron `30 3 * * *` and its queueing lock;
  - a deferred job runs through `run_worker_once` (`transaction=True`, queue cleared first). Move that helper from `test_worker.py` to `tests/support/worker.py`.
- `tests/unit/test_masking.py` (hypothesis):
  - E.164 numbers, spaced Indian mobiles, landlines with STD codes and emails are replaced;
  - dates, amounts and numbers under 7 digits are untouched;
  - masking is idempotent;
  - cue phrases are untouched.
- `tests/integration/test_masked_ingest.py`:
  - with masking on, the stored text, the raw object and the snippets contain no submitted phone or email; identity is still resolved; an identical resubmission is a duplicate;
  - with masking off, nothing changes.
- The log-leak test covers the purge and masking paths. Audit coverage covers `orgs_update` with `mask_pii`.
- API: a new org's default retention is 90 (update `test_org_policy.py`); masking RBAC on `orgs_update`.
- Vitest: the masking confirmation and the purged notice.
- `apps/web/e2e/governance.spec.ts`: in an org the test creates, so the shared `lab` org never changes, turn masking on, then upload a transcript with a phone number in its text. The transcript view shows `[phone]`.

**ADRs.** ADR-0024, "Retention and masking":
- evidence text is kept off append-only rows, with the redaction trigger as the documented alternative;
- outbox deletion of objects;
- the retention clock and its default;
- masking happens after identity resolution and before storage and scoring;
- the hash of the original text is kept so dedupe still works.

**Risks**
- Evidence schema v2 touches `domain/signals.py` and `evidence-view.tsx`, which in-flight work is editing. Start only after that work has landed.
- Masked text changes the model's input, so production scores on masked text may differ slightly. The benchmark is unaffected because `eval` never ingests.
- Masking is irreversible; the confirmation dialog and the audit row are the safeguards.
- Rows written before 2.8 keep their quotes; this is local data only.
- The 90-day default purges text 90 days after receipt. Seeded demo rows go 90 days after seeding, not after their call dates.
- Reviewer notes, `Communication.metadata`, `interaction_ref` and customer master data are not purged. This is documented (question 16).

**As built (2026-11-01).** Deviations from the plan above:
- **The evidence column keeps its name.** `communications_assessment.evidence` is the model field `evidence_structure` (`db_column="evidence"`, a state-only rename in `communications/0004`), and `Assessment.evidence` is a property that joins the structure with `Communication.evidence_text[assessment id]` through `join_evidence`; a schema-2 structure without text reads as `redacted` (empty quotes and excerpt), a schema-1 row as it was. New `Evidence` objects are schema 2 by default. Every selector that serializes an assessment loads `communication` (the async `wait` endpoint raised `SynchronousOnlyOperation` on the lazy load).
- **The purge is in `communications.services`**, its reads in `communications.selectors` (`expired_communications`, `parked_communications`, `organizations_with_parked_objects`) and `orgs.selectors` (`organizations_with_retention`, `organizations_among`); a first draft as `communications/retention.py` touched the ORM outside services and selectors and was folded in. `PurgeReport(communications, conflicts, objects_deleted, objects_pending)` is what a run returns and the command prints. One `retention.purged` row per batch and per kind (`communications`, `identity_conflicts`) with `{kind, count, cutoff, retention_days}`; the task binds `job_id` on the log context so the rows carry it, and holds a `lock` (one run at a time) beside the `queueing_lock` (one queued job). Parked raw objects are retried for every organization that has one, window or not, with a stop after five failures in a row; the deleted keys are cleared in one UPDATE. Two partial indexes serve the purge (`ix_comm_unpurged_by_age`, `ix_comm_parked_objects`): the reviewer measured 377 ms per batch against 0.34 ms on 600,000 rows.
- **Masking.** `mask_text(text, *, region, phones, emails)` masks what `PhoneNumberMatcher` reads as valid in the region, plus the submitted phone as written, as digits and as its national digits (a foreign number written nationally), and emails of any script; every pattern is bounded, since the first local-part pattern backtracked for 86 seconds on a 200,000-character run of digits (HIGH review finding; a 200k-token test now bounds the time). The upload's file name is masked with the text. `ingest` masks after identity resolution and hashes the original; review and conflict notes are masked after the permission check and before `review_problems` runs, so the override reason length is checked on what is stored; `mask_pii` can be turned off again (forward-only means nothing stored is rewritten); the status export keeps the `full_name` column and empties it while masking is on.
- **The default window.** `retention_days` defaults to 90 on the model only (`orgs/0007` is a state-only default change); the `org` fixture and the admin tests now see 90, the demo organization keeps its null.
- **Review fixes** (Sonnet reviewer, one HIGH: the regex; MEDIUMs: the parked retry, the indexes, the masking gaps, the convention) are the items above, plus: `raw_filename` masked, the runbook's lock wording and its "what the purge does not cover" list (client keys, unsalted hashes, dead tuples and backups, replays after the window, decisions in review), and tests for the national form, Unicode emails, the file name, a parked key after the window is cleared, masking toggled between resubmissions, every role on `mask_pii`, and the scan's coverage of column types.
- **Tests moved to `tests/support`:** `worker.py` (`clear_queue`, `run_worker_once`), `storage.py` (filesystem and moto backends, `objects_holding`), `db.py::columns_holding` (the canary scan over `information_schema`, identifiers composed with `psycopg.sql`).
- **Web (built by an implementation subagent from a brief; verified by the lead).** Settings → Organization gains a retention card (`retention-form.tsx`: days with the 90-day default, what a purge removes and keeps; 0 keeps forever) and a masking card (`masking-setting.tsx`: a shadcn Switch on Base UI, copied from the registry; turning it on opens a confirmation dialog in the merge-dialog pattern, confirm sends `mask_pii: true`, cancel nothing, off sends `false`, then `invalidateAfter("organizationUpdated")` and `router.refresh()`). The transcript card shows "Text removed by retention on <date>" and an "Identifiers masked" badge with its caption; the evidence view shows cue names and speakers without quotes and "Quotes removed by retention." when `redacted`; `retention.purged` joins the audit vocabulary; fixtures carry the new fields; `e2e/governance.spec.ts` signs in to `/orgs/new`, creates an organization with a unique slug (so `lab` never masks; each run adds a membership for the e2e owner), turns masking on through the dialog, scores a call whose text holds a phone number and reads `[phone]` and the badge on the transcript.

## Exit-criteria traceability

| Criterion | Slice | Proven by |
|---|---|---|
| EC1 Replaying the same contact events twice changes nothing | 2.4; re-checked in 2.7 | `tests/integration/test_contact_replay.py::test_replaying_events_changes_nothing` and its siblings; `tests/integration/test_contact_concurrency.py`; `tests/integration/test_export_roundtrip.py::test_contact_export_reimports_unchanged` |
| EC2 Unanswered and declined attempts count as failed; only connected attempts update first/last contacted | 2.4; status level in 2.5 | `tests/integration/test_contact_metrics.py::test_only_connected_attempts_move_first_and_last_contacted`, `::test_metrics_rebuild_from_history`; `tests/integration/test_customer_status.py::test_not_contacted_scenarios` |
| EC3 `Not contacted` only for pairs with no qualifying contact and no communication | 2.5; storage ban in 2.2 | `tests/integration/test_customer_status.py::test_not_contacted_scenarios`; `tests/integration/test_customer_status_property.py::test_view_matches_derive_status`; `tests/integration/test_decision_constraints.py::test_not_contacted_is_never_stored` (CHECK `ck_decision_resolution_vocabulary`) |
| EC4a Reviewer journey passes end to end | 2.3, 2.6, 2.7 | `apps/web/e2e/review.spec.ts` (part 1: decide and override; part 2: conflict and merge); `apps/web/e2e/exports.spec.ts` |
| EC4b Every review and override has an audit row | 2.3, 2.6 | Database: `reviews/0003_audit_invariants` deferred constraint triggers. Tests: `tests/integration/test_review_audit_invariant.py`; `tests/api/test_reviews_api.py::test_every_review_and_override_has_one_audit_row`; `tests/api/test_audit_coverage.py` |
| EC4c Exports round-trip through the importer | 2.7 | `tests/integration/test_export_roundtrip.py::test_contact_export_reimports_unchanged`; `tests/integration/test_export_codecs.py` |
| EC5 After the retention window, text and raw objects are gone and decisions remain | 2.8; scoring race closed in 2.0 | `tests/integration/test_retention.py::test_after_window_text_and_objects_are_gone_and_decisions_remain` (filesystem and moto S3); `tests/integration/test_retention_task.py`; `tests/integration/test_processing.py::test_text_purged_during_scoring_is_skipped` |
| Phase 1 regression: no cross-org data | every slice | `tests/api/test_org_isolation.py`, extended per slice |

To close the phase at the end of 2.8: every journey passes against the rebuilt stack, this table is checked against the test run, and the Phase 2 row goes into 05's progress log.

## Open questions for the product owner

The plan builds the default in the third column unless the product owner answers otherwise.

| # | Question | Built meanwhile | Slice |
|---|---|---|---|
| 1 | Is `connected` (a two-way exchange) the only outcome that counts as contact, on every channel? Does a delivered email or an SMS reply count? Is this outcome list right: connected, no_answer, busy, declined, voicemail, unreachable, wrong_number? | `connected` only; that list | 2.4 |
| 2 | Should campaigns get target lists, so customers who were never attempted also show as `Not contacted`? | No; the status view covers pairs with an attempt or a communication | 2.5 |
| 3 | When an event id arrives again with a different payload, is that a rejection or a correction? Do integrators need to void attempts? | Reject as `event_conflict`; a correction is a new event; no voiding | 2.4 |
| 4 | Accept attempts for paused campaigns? Reject timestamps without a UTC offset, or read them as IST? | Accept paused, reject archived; reject timestamps without an offset | 2.4 |
| 5 | May an attempt with unknown identifiers create a customer, as ingest does? | Yes | 2.4 |
| 6 | May a reviewer override an explicit opt-out stop to "continue"? Follow-up from 2.3: the lock is per version (it reads the version's own assessment); should an opt-out stick for the whole pair, so that a later uncertain call cannot be decided "interested"? | No (409 `opt_out_locked`); per version | 2.3 |
| 7 | Does a newer engine decision replace a human verdict, or does the verdict stick until a human changes it? Is a note optional when deciding? | The latest version wins; note optional for decide, reason required for override | 2.3 |
| 8 | Who may override, assign items to others, and merge? | Override and assign: `reviews.decide` holders (owner, admin, reviewer). Merge: owner and admin | 2.3, 2.6 |
| 9 | Should a submission refused with 409 be parked and attached automatically after resolution, or resubmitted by the caller? | The caller resubmits; the 409 carries the conflict as `error.instance` | 2.6 |
| 10 | Is split or unmerge needed in Phase 2? | No | 2.6 |
| 11 | Does "round-trip through the importer" mean the contact export re-imports unchanged and the other exports parse back, or do you want importers for decisions or status? Should the status export include names? May API keys export? | The former; names unless masking is on; keys only by explicit scope | 2.7 |
| 12 | Should the retention window count from receipt (`created_at`) or from the call date (`event_time`)? Does the 90-day default from 07 apply to new organizations only? | `created_at`; new organizations only | 2.8 |
| 13 | Do evidence quotes count as text that must be purged? May consented labelled examples keep text beyond retention for Phase 4 training? Must pre-2.8 local rows be redacted? | Yes; no (label and hash only); no (`just reset`) | 2.8 |
| 14 | Is org-level provenance (data origin plus a training-consent snapshot) enough, or is consent needed per communication? | Org-level | 2.3 |
| 15 | Should masking cover phones and emails only? New ingests only, or also re-mask stored text when switched on? Should the masked bytes replace the original raw object? | Phones and emails only; new ingests only; masked bytes replace the original | 2.8 |
| 16 | Customer master data (names, addresses, identifiers) has no retention or erasure rule. Address it in Phase 2 or Phase 5? | Phase 5; resolved conflict submissions are scrubbed in 2.8 | 2.8 |
| 17 | Should only owners and admins see the audit log? Audit rows cannot be deleted; is "kept for the life of the organization" acceptable until Phase 5's offboarding runbook? | Owner and admin; yes | 2.1 |
| 18 | Is 48 hours the right default review SLA? | 48 hours | 2.3 |
| 19 | The demo seed uses real issuer and card names (HDFC, Axis, ICICI, SBI Card) on invented calls and customers. Keep them for local demos, or rename to fictional products? | Keep; labelled invented; never on a shared environment | 2.3, 2.4, 2.6 (seed) |
| 20 | 07 Q3 says the validation policy is strict by default, but the code defaults to `standard`. Which is right? | Keep `standard` and amend 07 | 2.0 (docs) |
| 21 | The plan is about 17 engineer-days against the roadmap's two weeks. Accept it, or cut? Candidates: SLA badges, conflict auto-resolution, masking, the audit log UI | Accept | all |

## Starting a slice

1. **Fresh session, one slice.** Start from the memory index and this document, and end the session when the slice merges.
2. **Read** CLAUDE.md, `docs/plan/README.md`, the progress log at the top of `05-roadmap.md`, this slice's section, the ADRs it touches, and the answers to the open questions it depends on.
3. **Pre-flight against merged `main`:**
   - `git status` is clean and `git pull` is done;
   - the previous slice's progress-log row is present and its CI is green;
   - wait for, or rebase over, other sessions' uncommitted work that touches your files;
   - `just install`, `just db && just migrate`, and `just ci` green before any change;
   - note the latest migration per app and the next free ADR number, and rename this plan's migrations and ADRs if others have landed.
4. **Slice memory.** Before any code, write the slice memory note: the goal, migration and ADR numbers, the product-owner answers in effect, and any deviation from this plan.
5. **Tests first.** Write the exit-criterion and invariant tests named in the slice and watch them fail, then implement.
6. **Build** to "Rules for every slice":
   - layers and the ADR-0006 contract;
   - append-only triggers and `PROTECT`;
   - views with explicit columns;
   - isolation cases and the audit map;
   - the permissions mirror;
   - throttles, the log-leak test and invalidations.

   Apply 06's security checklist: every Phase 2 slice touches inputs or stored data.
7. **Client.** Run `just gen-client`, then stage `packages/api-client`, because `gen-client-check` diffs the working tree against the index.
8. **CI locally.** `just ci` passes: api-lint, api-test, web-lint, web-test and gen-client-check.
9. **Journeys.**
   - Run `just up && just bootstrap-stack`. Read the build output: image builds have failed on transient downloads.
   - Run `just seed-demo-stack` for manual checks.
   - Run `E2E_BASE_URL=http://localhost:8080 npm run e2e -w web`.
   - Restart the api container if allauth's login rate limit trips.
10. **Docs.**
    - 04's data-model and API tables;
    - `docs/data-dictionary.md`, in the same PR as the migrations;
    - the slice's ADRs, plus the ADR range in CLAUDE.md;
    - the layers line in CLAUDE.md when it changes;
    - a progress-log row in 05.
11. **Commit and ship.**
    - Logical conventional commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`, `refactor:`, `ci:`), with no AI attribution.
    - Push, watch CI until it is green, and end the session.