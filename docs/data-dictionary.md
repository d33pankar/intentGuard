# Data dictionary

Every table, view, trigger, function and row-security policy that IntentGuard's
migrations create in PostgreSQL 18, as of slice 5.1a (2026-11-24). Latest migrations:
`core/0002`, `accounts/0001`, `orgs/0013`, `audit/0002`, `catalog/0015`,
`customers/0008`, `modelregistry/0010`, `communications/0019`, `contacts/0002`,
`decisions/0012`, `dashboard/0007`, `datasets/0009`, `reviews/0004`,
`experiments/0003`.

This file changes in the same commit as any migration.
`apps/api/tests/integration/test_data_dictionary.py` fails when a model's
table or a view has no section here, when a trigger is not named in its
table's section, or when a function has no section.

## How to read a section

- **Type** is the PostgreSQL type. `varchar(n)` is `character varying(n)`,
  `timestamptz` is `timestamp with time zone`, `double` is `double precision`.
- **Null** says whether the column accepts NULL. Character columns are NOT
  NULL and hold `''` for "no value", except where a section says otherwise.
- **Default** is the value Django fills in when the caller gives none. The
  database defines no column defaults, apart from the identity columns of the
  many-to-many tables, `modelregistry_modelpromotion.created_at` (the
  statement's time, ADR-0030) and `orgs_egressconsent.created_at` (the same,
  ADR-0036), so a row inserted with raw SQL must supply every
  other NOT NULL column. `—` marks a value the application always supplies.
- **Choices** listed in a meaning are enforced by the application, not by a
  CHECK constraint.
- Constraint and index names are the real ones. Django names the constraints
  and indexes the models leave unnamed, with a hash in the name.

## Conventions

- **Primary keys.** `id` is a UUIDv7 that Python generates
  (`core.models.UUIDv7Model`, `uuid.uuid7` in Python 3.14). The values are
  time-ordered, and the database has no default for the column. The
  many-to-many tables Django creates keep a `bigint` identity `id`.
- **Timestamps.** `created_at` is set on insert and indexed; `updated_at` is
  set on every save. Django runs with `USE_TZ = True`.
- **Tenancy.** Tenant tables extend `core.models.OrgScopedModel`: `org_id`
  references `orgs_organization` with `PROTECT`, and the manager adds
  `.for_org(org)`. Selectors start every query with it. That is a convention,
  not a rule the manager enforces: an unscoped query still runs, so
  `apps/api/tests/api/test_org_isolation.py` checks every list, detail and
  dashboard endpoint over tenant data against a second organization, except
  the pending-invitation and API-key lists, which
  `apps/api/tests/api/test_org_list_permissions.py` checks. Tables without
  `org_id` are scoped through a parent row, as their sections say.
- **Row security** (ADR-0039). The filter is the first line and a policy the
  second: a table under row security shows a session only the rows of the scope
  it is in, so a query that forgot its filter returns nothing of another
  organization. The scope is two session settings, `app.org_id` and `app.scope`,
  which `core/tenancy.py` sets and the functions `intentguard_org()` and
  `intentguard_scope()` read (see "Functions and triggers"). A session in no
  scope sees no row of such a table and writes none; `org` scope sees and writes
  one organization's rows; `system` scope every row; `auth` scope none (it is for
  the identity tables, from slice 5.2). Every policy is named `tenant`, is
  `FORCE`d so that the table's owner is bound too, and names no role. A section
  says "Row security" when its table has one. From slice 5.1a that is
  `communications_communication`, the pilot; the other organization tables follow
  in 5.1b and the registries, the parent-scoped and the identity tables in 5.2.
  A statement a policy refuses is SQLSTATE `42501`, logged as `tenancy_refused`
  with the table's name. Foreign-key and unique checks bypass row security, so
  whether a write that names another organization's id succeeds or is refused
  tells that the id exists (ADR-0039, "What the policies do not hide"; ids are
  UUIDv7 and are not guessable). `TRUNCATE` is not subject to row security.
- **Project rows and tenant rows** (ADR-0028, ADR-0030). The research registries
  `datasets_dataset` and `experiments_experimentrun`, and the model registry
  `modelregistry_modelversion`, extend `core.models.ProjectOrOrgModel`: `org_id`
  is nullable. A row with `org_id` null is the project's (a registered benchmark,
  its runs, a built-in model), readable by every organization and written only by
  the command line; a row with an `org_id` is that tenant's alone. Selectors read
  with `.visible_to(org)` (the project's rows and the organization's) and look up
  what they write with `.owned_by(org)` (`None` for the project).
  `test_org_isolation.py` has two cases per research and model endpoint: the
  project's row is visible to both organizations, another organization's is not.
- **Foreign keys.** In the database every foreign key is `NO ACTION`,
  `DEFERRABLE INITIALLY DEFERRED` and named
  `<table>_<column>_<hash>_fk_<target>`, and its column has a b-tree index.
  The `on_delete` rule in each section is applied by Django, in Python, before
  it deletes the parent row; the database does not apply it. Postgres checks
  a deferred key when the transaction that wrote it commits, with `FOR KEY
  SHARE` on the referenced row, which a `FOR UPDATE` lock on that row
  blocks; that is why the services lock an organization row `FOR NO KEY
  UPDATE`.
- **Positive integers.** Every `PositiveIntegerField` and
  `PositiveSmallIntegerField` column gets a CHECK named
  `<table>_<column>_check` (`>= 0`).
- **Pattern indexes.** A unique or indexed `varchar` column also gets a
  `varchar_pattern_ops` index (name suffix `_like`) for `LIKE 'prefix%'`.
- **Append-only tables** (ADR-0008, ADR-0014, ADR-0016, ADR-0019, ADR-0020,
  ADR-0022, ADR-0028, ADR-0029, ADR-0030): `catalog_policy`,
  `communications_assessment`, `contacts_contactattempt`,
  `customers_customermerge`, `decisions_decision`, `decisions_decisioninput`,
  `audit_auditevent`, `datasets_labeledexample`, `datasets_annotation`,
  `datasets_adjudication`, `datasets_datasetversion`, `datasets_datasetitem`,
  `experiments_experimentrun`, `modelregistry_modelpromotion` and
  `reviews_review`. A `BEFORE UPDATE OR DELETE` row trigger calls
  `intentguard_forbid_change()`, every foreign key from these tables is
  `PROTECT`, and their admin pages are read-only, the policy versions on a
  campaign's page included. Where they have an `updated_at`, Django sets it
  at insert from its own read of the clock, microseconds after
  `created_at`, and the trigger keeps it from changing.
- **Unique-constraint races.** A write that looks before it inserts can lose
  to a concurrent one. It catches the violation by constraint name
  (`core.db.violated_constraint`, which reads the psycopg error the
  exception was raised from), outside the transaction that failed, and
  answers as its lookup would have answered: ingest
  (`uniq_communication_org_idempotency`,
  `uniq_communication_org_channel_ref`) returns the stored row, identity
  resolution (`uniq_identifier_org_kind_value`) resolves once more,
  `create_organization` (`orgs_organization_slug_key`), `create_product`
  (`uniq_product_org_code`), and `create_campaign` and `update_campaign`
  (`uniq_campaign_org_product_name`, a create or a rename) refuse the slug,
  code or name with the same 409, `add_identifier`
  (`uniq_identifier_org_kind_value`) looks once more and refuses with the
  same 409, and `accept_invitation` (`accounts_user_email_key`) accepts once
  more as the account another invitation's accept just created.
  `add_identifier` also holds the customer's row lock, so adds to one
  customer never race on `uniq_identifier_customer_kind_position`. None
  returns 500; any other `IntegrityError` propagates. Checks no constraint
  expresses run under a row lock: an invitation's while it is accepted, the
  organization's while its owners are counted and while an invitation
  supersedes the address's pending ones.
- **Personal data and transcript text** are listed in each section. None of it
  may appear in logs, trace spans, problem details or stored error fields.
  Database error messages repeat row values (Postgres' `DETAIL` line), so
  database errors are logged, stored and recorded on spans by type, SQLSTATE
  and constraint name only; an SMTP error names the recipient, so it is
  logged and recorded by type and reply code. Search terms are personal
  data too (`customers_list`'s `q` matches names, phone digits and emails),
  so request log lines and span URL attributes carry the path without the
  query string, and a secret path parameter (an invitation token) by its
  name (ADR-0015).
- **Written by and read by** name the slice (Django app), its service and
  selector functions, and the API operation ids that reach them. Staff can
  also edit, in the internal admin, every table whose admin is not read-only.

## Organizations and accounts

### `orgs_organization`

One tenant. Every tenant row references one, and its typed columns are the
organization's settings.

Model `orgs.Organization` · created by `orgs/0001_initial`, columns added by
`orgs/0003`, `0004`, `0005`, `0006`, `0007` and `0008` · not org-scoped (it is
the organization)

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | Creation time |
| `updated_at` | timestamptz | no | each save | Last change |
| `slug` | varchar(64) | no | — | Unique URL-safe name, such as `lab` |
| `name` | varchar(200) | no | — | Display name |
| `settings` | jsonb | no | `{}` | Unused. The settings are the typed columns below |
| `mid_sequence` | integer | no | `0` | The last customer number allocated. MIDs read `MID-000001`, `MID-000002`, … |
| `default_region` | varchar(2) | no | `'IN'` | ISO 3166-1 alpha-2 region used to read phone numbers written without a country code |
| `retention_days` | integer | yes | `90` (model default since `orgs/0007`; organizations created before keep their value) | Days after receipt (`created_at`) after which transcript text, evidence text and raw objects are purged and resolved conflict submissions redacted; null keeps them (ADR-0024) |
| `validation_policy` | varchar(16) | no | `'standard'` | `standard`: one valid phone number or email address is enough. `strict`: every header field is required, as in the prototype |
| `review_sla_hours` | integer | yes | `48` | Hours a decision may wait in the review queue before it counts as overdue; null disables the SLA (ADR-0019) |
| `training_consent` | boolean | no | `false` | Whether labelled examples made from this organization's communications may train models; snapshotted onto each example as `consent` |
| `data_origin` | varchar(16) | no | `'real'` | `real` or `synthetic` (the demo seed marks its organization synthetic); snapshotted onto each example as `origin` |
| `mask_pii` | boolean | no | `false` | Masking (ADR-0024): phones and emails in new transcripts, review notes and verdict notes are stored as `[phone]` and `[email]`; forward-only, stored text is never rewritten. Added by `orgs/0007_masking_and_retention_default` |
| `inbox_enabled` | boolean | no | `false` | Inbox discovery (ADR-0027): while on, the files dropped under `inbox/<id>/` in the object store are read on `DISCOVERY_CRON` (hourly). Added by `orgs/0008_inbox` |
| `inbox_scanned_at` | timestamptz | yes | null | When discovery last read the inbox; never moved back by an earlier scan. Added by `orgs/0008_inbox` |

- **Primary key** `orgs_organization_pkey` (`id`).
- **Unique** `orgs_organization_slug_key` (`slug`).
- **Check** `orgs_organization_mid_sequence_check` (`mid_sequence >= 0`),
  `orgs_organization_retention_days_check` (`retention_days >= 0`),
  `orgs_organization_review_sla_hours_check` (`review_sla_hours >= 0`).
- **Foreign keys** none. Every org-scoped table references this one with
  `PROTECT`, so an organization that owns any data cannot be deleted, and
  every organization created from slice 2.1 on owns its `org.created` audit
  event from the start (there is no backfill).
  `orgs_membership`, `orgs_invitation` and `orgs_apikey` reference it with
  `CASCADE`. The research registries `datasets_dataset` and
  `experiments_experimentrun` reference it with `PROTECT` through a nullable
  `org_id`, null for the project's rows (ADR-0028). The admin neither adds organizations (`create_organization`
  writes the owner's membership and the event with it) nor deletes them;
  offboarding is a Phase 5 maintenance procedure.
- **Indexes** `created_at`.
- **Race** two `orgs_create` calls with one slug can both pass the slug
  check. The later insert violates `orgs_organization_slug_key`; its
  organization and membership roll back together, and it is refused with
  the same 409 (`conflict`) as a slug taken before the check.
- **Written by** orgs: `create_organization` (`orgs_create`; the owner's
  membership is written in the same transaction), `update_organization`
  (`orgs_update`: name, region, validation policy, retention, masking, the
  inbox switch and the review settings; `retention_days = 0` clears the window,
  `review_sla_hours = 0` disables the SLA; `seed_demo` sets `data_origin =
  'synthetic'` through it)
  and `bootstrap` (`manage.py bootstrap`, which also creates the reviewer it
  is given). customers: `allocate_mid` increments
  `mid_sequence` under a `FOR NO KEY UPDATE` row lock in the transaction
  that creates the customer, so MIDs are allocated one at a time and a
  failed insert gives its number back. The lock is not `FOR UPDATE`, which
  blocks the `FOR KEY SHARE` that every insert referencing the organization
  takes at commit: a customer created while its phone was being added to
  another customer deadlocked (SQLSTATE 40P01). `allocate_mid` is the
  counter's only writer: the admin shows `mid_sequence` read-only and saves
  an existing organization with only the fields staff changed on the page,
  so a page loaded before a MID was allocated cannot move the counter back. orgs:
  `change_member_role` and `remove_member` take the same lock, writing
  nothing, before they read the member and count the owners, and
  `invite_member` before it supersedes the address's pending invitations.
  communications: `discover` sets `inbox_scanned_at` through
  `orgs.services.record_inbox_scan` after each scan.
- **Read by** the org middleware and API-key authentication (the request's
  organization), ingest (`validation_policy`), identity resolution
  (`default_region`), the nightly purge (`retention_days`), ingest and the
  reviews (`mask_pii`), the review queue
  (`review_sla_hours`: `due_at` and `overdue`) and `record_example`
  (`data_origin`, `training_consent`), and discovery (`inbox_enabled`: the
  hourly run, `inbox_scan` and each scan check it again).

### `orgs_membership`

A user's role in an organization. Session callers act through their
membership in the active organization, and its role decides their
permissions (`domain/auth.py`).

Model `orgs.Membership` · created by `orgs/0001_initial` · has `org_id` with
`CASCADE`, not `OrgScopedModel`

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the user joined |
| `updated_at` | timestamptz | no | each save | Last change |
| `role` | varchar(16) | no | `'analyst'` | `owner`, `admin`, `analyst`, `reviewer` or `researcher` |
| `user_id` | uuid | no | — | The member |
| `org_id` | uuid | no | — | The organization |

- **Primary key** `orgs_membership_pkey` (`id`).
- **Unique** `uniq_membership_org_user` (`org_id`, `user_id`).
- **Foreign keys** `user_id` → `accounts_user` (`CASCADE`); `org_id` →
  `orgs_organization` (`CASCADE`).
- **Indexes** `org_id`, `user_id`, `created_at`.
- **Written by** orgs: `create_organization` and `bootstrap` (the owner),
  `accept_invitation` (`invitations_accept`, with the invited role),
  `change_member_role` (`members_set_role`) and `remove_member`
  (`members_remove`), which deletes the row. An organization always keeps at
  least one owner: both lock the organization row (`FOR NO KEY UPDATE`)
  before they count the owners, so two owners demoting or removing each
  other at once leave one, and the second change gets 409. The admin shows
  memberships read-only, on the organization's page and on their own, so
  staff cannot add, change or delete one there; deleting the organization
  deletes them.
- **Read by** the org middleware (`resolve_active_membership`: the session's
  active organization, else the first membership), `require` (permission
  checks) and orgs selectors (`members_list`, `me_get`).

### `orgs_invitation`

An email invitation to join an organization with a role. It stays pending
until it is accepted or revoked, and it can be accepted only until it
expires. Only a hash of the token is stored.

Model `orgs.Invitation` · created by `orgs/0002_alter_membership_options_invitation`
· has `org_id` with `CASCADE`, not `OrgScopedModel`

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was sent |
| `updated_at` | timestamptz | no | each save | Last change |
| `email` | varchar(254) | no | — | The invitee's address |
| `role` | varchar(16) | no | `'analyst'` | Role granted on acceptance (choices as in `orgs_membership`) |
| `token_hash` | varchar(64) | no | — | SHA-256 hex of the single-use token in the emailed link |
| `expires_at` | timestamptz | no | — | Seven days after creation |
| `accepted_at` | timestamptz | yes | null | When it was accepted |
| `revoked_at` | timestamptz | yes | null | When it was revoked; the row stays |
| `accepted_by_id` | uuid | yes | null | The user who accepted |
| `invited_by_id` | uuid | yes | null | The member who invited |
| `org_id` | uuid | no | — | The organization |

- **Primary key** `orgs_invitation_pkey` (`id`).
- **Unique** `orgs_invitation_token_hash_key` (`token_hash`).
- **Foreign keys** `org_id` → `orgs_organization` (`CASCADE`);
  `invited_by_id` and `accepted_by_id` → `accounts_user` (`SET_NULL`).
- **Indexes** `ix_invitation_org_email` (`org_id`, `email`).
- **Personal data** `email`.
- **Token** a credential, stored only as `token_hash`. Clients send it to
  the API only in request bodies (`invitations_lookup`,
  `invitations_accept`), never in a URL (ADR-0015).
- **Written by** orgs: `invite_member` (`invitations_create`; under the
  organization row's `FOR NO KEY UPDATE` lock it revokes the address's
  pending invitations, then checks membership, in the same transaction, and
  the email is sent after the commit), `revoke_invitation`
  (`invitations_revoke`: one `UPDATE` of the invitation if it is still
  pending; an accepted, revoked or superseded one is left as it is, with the
  same 204) and `accept_invitation` (`invitations_accept`).
- **Race** `accept_invitation` reads the invitation with `SELECT … FOR
  UPDATE OF "orgs_invitation"` (the organization row stays free) and checks
  that it is pending and unexpired under that lock, so a token is used once.
  A concurrent accept, revoke or superseding invitation either commits
  first, and the accept gets the 404 a used token gets, or waits for the
  accept and then finds the invitation accepted: a second accept gets that
  404, and a revoke or supersede leaves it as it is. No invitation ends both
  accepted and revoked. Two invitations to one address at once run one after
  the other under the organization's lock, so the later one supersedes the
  earlier and one stays pending; no constraint makes a pending
  (organization, email) unique, and without the lock both stayed pending.
  That lock does not conflict with the `FOR KEY SHARE` an accept's
  membership insert takes on the organization at commit, so an invitation
  waiting for an accept's invitation row cannot deadlock with it.
- **Read by** orgs: `pending_invitations_for` (`invitations_list`, which
  requires `members.manage`, as issuing and revoking do) through the
  selector `pending_invitations_of`, and the selector `invitation_by_token`
  (`invitations_lookup` without a lock, `invitations_accept` with
  `for_update=True`).

### `orgs_apikey`

An integrator's key for one organization, sent as `Authorization: Bearer
ig_<prefix>_<secret>`. Only a hash is stored; the full key is shown once.

Model `orgs.ApiKey` · created by `orgs/0001_initial` · has `org_id` with
`CASCADE`, not `OrgScopedModel`

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was issued |
| `updated_at` | timestamptz | no | each save | Last change |
| `name` | varchar(120) | no | — | Label chosen by the member who created it |
| `prefix` | varchar(12) | no | — | Eight hex characters, the lookup part of the key |
| `key_hash` | varchar(64) | no | — | SHA-256 hex of the full key, compared in constant time |
| `scopes` | jsonb | no | `[]` | Permission names the key holds, from `KEY_ALLOWED_PERMISSIONS` |
| `last_used_at` | timestamptz | yes | null | Set on every successful authentication |
| `revoked_at` | timestamptz | yes | null | A revoked key no longer authenticates; the row stays |
| `created_by_id` | uuid | yes | null | The member who created it |
| `org_id` | uuid | no | — | The organization it acts for |

- **Primary key** `orgs_apikey_pkey` (`id`).
- **Unique** `orgs_apikey_key_hash_key` (`key_hash`).
- **Foreign keys** `org_id` → `orgs_organization` (`CASCADE`);
  `created_by_id` → `accounts_user` (`SET_NULL`).
- **Indexes** `prefix`, `org_id`, `created_by_id`, `created_at`.
- **Written by** orgs: `issue_api_key` through `create_api_key`
  (`api_keys_create`), `revoke_api_key_for` (`api_keys_revoke`), and
  `authenticate_api_key` (`last_used_at`).
- **Read by** orgs: `authenticate_api_key` (the Bearer auth class) and
  `api_keys_for` (`api_keys_list`, which requires `api_keys.manage`, as
  creating and revoking do; no API key holds it) through the selector
  `api_keys_of`.

### `orgs_providercredential`

An organization's key for an LLM provider's endpoint (ADR-0036). The endpoint is
checked once, at creation, against the operator's `LLM_ALLOWED_HOSTS`
(`domain.egress`) and stored rebuilt from its parts; the secret is sealed by
`core.secrets` (Fernet under `CREDENTIALS_KEYS`) and never returned, logged or
audited.

Model `orgs.ProviderCredential` · created by `orgs/0009_llm`; `0012_providers_anthropic_google`
widens its provider check · tenant
(`OrgScopedModel`)

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was added |
| `updated_at` | timestamptz | no | each save | Last change |
| `org_id` | uuid | no | — | The owning organization |
| `provider` | varchar(32) | no | — | `openai_compatible`, `anthropic` or `google` (`orgs/0012_providers_anthropic_google` widens `ck_providercredential_provider`; the last two take a key, and use their vendors' SDKs) |
| `label` | varchar(120) | no | — | The organization's name for it; unique per organization |
| `base_url` | varchar(2048) | no | — | The endpoint as rebuilt from its checked parts: scheme, host, port, path, no user info, query or fragment |
| `host` | varchar(300) | no | — | Its `host:port` (lower-cased, IDNA), as the allowlist and the consent rows name it |
| `model` | varchar(200) | no | — | The provider's model id, typed by the organization |
| `ciphertext` | text | no | `''` | The sealed secret (a Fernet token); blank for an endpoint that takes no key, and emptied by a revocation |
| `key_id` | varchar(32) | no | `''` | Which key sealed it: 12 hex characters of a labelled SHA-256 of the key, never the key |
| `secret_prefix` | varchar(8) | no | `''` | The secret's first characters for display: at most 8 and at most a quarter of it |
| `status` | varchar(16) | no | `'active'` | `active` or `revoked` (for good) |
| `daily_request_cap` | integer | no | `200` | Calls a UTC day may make through it (1 to 100,000) |
| `created_by_id` | uuid | yes | null | The member who added it |
| `revoked_at` | timestamptz | yes | null | When it was revoked |
| `last_used_at` | timestamptz | yes | null | When its last call was made |
| `last_error_code` | varchar(40) | no | `''` | The last call's outcome code when it failed (`llm_auth`, `llm_timeout`, ...); `''` after an answer |

- **Primary key** `orgs_providercredential_pkey` (`id`).
- **Unique** `uniq_providercredential_label` (`org_id`, `label`).
- **Check** `ck_providercredential_provider`, `ck_providercredential_status`,
  `ck_providercredential_cap` (1 to 100,000), `ck_providercredential_revoked_at`
  (revoked exactly when `revoked_at` is set), `ck_providercredential_sealed` (a
  token has its key id; without a token, no key id, and no prefix unless revoked),
  `orgs_providercredential_daily_request_cap_check` (`>= 0`).
- **Foreign keys** `org_id` → `orgs_organization`, `created_by_id` →
  `accounts_user`, both `PROTECT`. Referenced by
  `modelregistry_modelversion.credential_id` and
  `communications_llmcall.credential_id` with `PROTECT`.
- **Indexes** `org_id`, `created_by_id`, `created_at`.
- **Pinned columns** `trg_providercredential_pinned` (`BEFORE UPDATE OR DELETE`,
  for each row, calling `intentguard_providercredential_pinned()`): `id`,
  `org_id`, `provider`, `base_url`, `host`, `model`, `secret_prefix` and
  `created_by_id` never change, a revoked row stays revoked with no token, and no
  row is deleted (refused as `provider_credential_pinned`).
- **Written by** orgs: `create_credential` (`llm_credentials_create`),
  `revoke_credential` (`llm_credentials_revoke`), `rotate_credentials`
  (`manage.py rotate_credentials`: `ciphertext` and `key_id`, under the row's
  lock), and `note_credential_used` (after each call, from the communications
  slice's call path: `last_used_at`, `last_error_code`).
- **Read by** orgs: `credentials_for` (`llm_credentials_list`), `credential_of`,
  `credential_secret` (the call path, which opens the token for one call);
  modelregistry: `register_llm_scorer`, `check_llm_consent`; communications: the
  call path's checks before every call.

### `orgs_egressconsent`

An owner's consent to send text to a host, or its withdrawal (ADR-0036).
Append-only; the newest row for an organization and a host is the state.

Model `orgs.EgressConsent` · created by `orgs/0009_llm`; `0010_consent_statement_v2`,
`0011_consent_statement_v3` and `0013_consent_statement_v4` move the statement version's
default to 2, 3 and then 4 (Django's default only: no SQL, no row rewritten);
`0012_providers_anthropic_google` widens its provider check · tenant (`OrgScopedModel`)

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | the statement's time (database default) | When it was written: the newest row is the state |
| `updated_at` | timestamptz | no | each save | Equal to the insert time: rows never change |
| `org_id` | uuid | no | — | The organization |
| `host` | varchar(300) | no | — | `host:port`, read as the allowlist reads its entries |
| `provider` | varchar(32) | no | — | `openai_compatible`, `anthropic` or `google` |
| `action` | varchar(16) | no | — | `granted` or `revoked` |
| `statement_version` | integer | no | `4` | The consent statement the owner agreed to (`CONSENT_STATEMENT_VERSION`); a consent stands only under the current one (version 3 says plainly that masking is best-effort, version 4 what a provider keeps of a batch: `orgs/0011` and `0013_consent_statement_v4` move the default, no row changes) |
| `actor_id` | uuid | no | — | The owner who wrote it |

- **Primary key** `orgs_egressconsent_pkey` (`id`).
- **Check** `ck_egressconsent_action`, `ck_egressconsent_provider`,
  `orgs_egressconsent_statement_version_check` (`>= 0`).
- **Foreign keys** `org_id` → `orgs_organization`, `actor_id` →
  `accounts_user`, both `PROTECT`.
- **Indexes** `ix_egressconsent_org_host` (`org_id`, `host`, `created_at` DESC),
  `org_id`, `actor_id`, `created_at`.
- **Append-only** `trg_egressconsent_append_only` (`BEFORE UPDATE OR DELETE`,
  `intentguard_forbid_change()`).
- **Written by** orgs: `grant_consent` (`egress_consents_grant`) and
  `revoke_consent` (`egress_consents_revoke`), owners only, under the
  organization's row lock (`FOR NO KEY UPDATE`); granting what is granted and
  revoking what is not write nothing.
- **Read by** orgs: `consent_state`, `consent_granted` (granted under the current
  statement; `check_consent`: a model's registration, a policy version or shadow rule
  naming an `llm` model; the call path before every call and again before its answer is
  stored; never ingest), `consents_of` (`egress_consents_list`).

### `accounts_user`

A person who signs in with an email address and a password: the custom user
model (`AUTH_USER_MODEL`), with no username. Roles live in `orgs_membership`;
`is_staff` and `is_superuser` gate only the internal admin.

Model `accounts.User` (`AbstractUser` with a UUIDv7 key) · created by
`accounts/0001_initial` · global

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `password` | varchar(128) | no | — | Django password hash |
| `last_login` | timestamptz | yes | null | Set by Django at each sign-in |
| `is_superuser` | boolean | no | `false` | Holds every Django permission in the admin |
| `first_name` | varchar(150) | no | `''` | Django's field; the app uses `display_name` |
| `last_name` | varchar(150) | no | `''` | Django's field; the app uses `display_name` |
| `is_staff` | boolean | no | `false` | May sign in to the internal admin |
| `is_active` | boolean | no | `true` | `false` deactivates the account. Users are deactivated, never deleted (ADR-0014) |
| `date_joined` | timestamptz | no | insert time | When the account was created |
| `id` | uuid | no | UUIDv7 | Primary key |
| `email` | varchar(254) | no | — | Sign-in name, unique; the domain part is lowercased |
| `display_name` | varchar(150) | no | `''` | Name shown in the app |

- **Primary key** `accounts_user_pkey` (`id`).
- **Unique** `accounts_user_email_key` (`email`).
- **Foreign keys** none. Referenced by `orgs_membership` and Django's and
  allauth's tables with `CASCADE`; by `orgs_invitation`, `orgs_apikey` and
  `customers_identityconflict` with `SET_NULL`; and by
  `catalog_policy.created_by_id`, `decisions_decision.created_by_id`,
  `datasets_dataset.created_by_id`, `datasets_datasetversion.created_by_id` and
  `experiments_experimentrun.created_by_id` with `PROTECT`, so the author of a
  policy version cannot be deleted.
- **Indexes** `email` (unique and pattern).
- **Personal data** `email`, `first_name`, `last_name`, `display_name`.
- **Written by** orgs: `accept_invitation` creates the account of a new
  invitee with a verified primary email, and `bootstrap` creates the first
  superuser. Django sets `last_login`; allauth headless changes and resets
  passwords.
- **Race** two invitations to one new address, from two organizations,
  accepted at once both find no account. The later insert violates
  `accounts_user_email_key`; that accept rolls back and runs once more as
  for an existing account: the account's password joins, and another
  password gets the usual 422 and leaves the invitation pending.
- **Read by** session authentication, the org middleware, orgs selectors
  (`members_list`) and the admin.

### `accounts_user_groups` and `accounts_user_user_permissions`

Django's links from a user to permission groups and to single permissions,
created for the custom user by `PermissionsMixin`. They decide what staff may
do in the internal admin and nothing else; tenant roles are
`orgs_membership`.

Auto-created many-to-many tables of `accounts.User.groups` and
`accounts.User.user_permissions` · created by `accounts/0001_initial` ·
global

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | bigint | no | identity | Primary key |
| `user_id` | uuid | no | — | The user |
| `group_id` (`accounts_user_groups`) | integer | no | — | A group in `auth_group` |
| `permission_id` (`accounts_user_user_permissions`) | integer | no | — | A permission in `auth_permission` |

- **Primary keys** `accounts_user_groups_pkey`,
  `accounts_user_user_permissions_pkey` (`id`).
- **Unique** `accounts_user_groups_user_id_group_id_59c0b32f_uniq`
  (`user_id`, `group_id`) and
  `accounts_user_user_permi_user_id_permission_id_2ab516c2_uniq` (`user_id`,
  `permission_id`).
- **Foreign keys** `user_id` → `accounts_user`, `group_id` → `auth_group`,
  `permission_id` → `auth_permission`, all `CASCADE`.
- **Written and read by** the Django admin and Django's permission checks for
  staff only.

## Catalogue

### `catalog_product`

A product the organization sells, such as a credit card in the demo data.
Products are archived, not deleted.

Model `catalog.Product` · created by `catalog/0001_initial` · org-scoped

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | Creation time |
| `updated_at` | timestamptz | no | each save | Last change |
| `code` | varchar(64) | no | — | Slug, unique in the organization; submissions name a product by it (`product_code`), and header extraction looks for it |
| `name` | varchar(200) | no | — | Display name; header extraction looks for it too |
| `description` | text | no | `''` | Free text |
| `metadata` | jsonb | no | `{}` | Free-form object; the demo seed stores `{"demo": true}` |
| `is_archived` | boolean | no | `false` | Hidden from lists unless `include_archived`; its campaigns take no new communications |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `catalog_product_pkey` (`id`).
- **Unique** `uniq_product_org_code` (`org_id`, `code`).
- **Foreign keys** `org_id` → `orgs_organization` (`PROTECT`). Referenced by
  `catalog_campaign.product_id` with `PROTECT`; every product has its Default
  campaign, so a product cannot be deleted.
- **Indexes** `code`, `org_id`, `created_at`.
- **Race** two `products_create` calls with one code can both pass the code
  check. The later insert violates `uniq_product_org_code`, its transaction
  rolls back with nothing written, and it is refused with the same 409
  (`conflict`) as a code taken before the check.
- **Written by** catalog: `create_product` (`products_create`; the product,
  its Default campaign and that campaign's policy version 1 in one
  transaction) and `update_product` (`products_update`: name, description,
  archive).
- **Read by** catalog selectors (`products_list`, `products_get`) and
  communications: ingest finds the product by id or code, and the extraction
  preview (`communications_extract`) looks for product codes and names in the
  header.

### `catalog_campaign`

A campaign that sells one product. Communications, decisions and policy
versions belong to a campaign. Every product gets one Default campaign,
created with it.

Model `catalog.Campaign` · created by `catalog/0001_initial`, the window policy's
trigger by `catalog/0010_window_policy_fixed` · org-scoped

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | Creation time |
| `updated_at` | timestamptz | no | each save | Last change |
| `name` | varchar(200) | no | — | Unique per product; `Default` for the product's default campaign |
| `status` | varchar(16) | no | `'active'` | `active`, `paused` or `archived`. Only an active campaign of a product that is not archived takes new communications; a replay of a stored one is returned whatever the status |
| `window_policy` | varchar(32) | no | `'per_communication'` | `per_communication` (a version per scored communication, window `default`), `monthly` (the UTC calendar month of the event time, `YYYY-MM`) or `rolling_30d` (the 30 days up to the pair's newest event): ADR-0035. Set at creation and never changed (`campaigns_update` does not take it). A trigger refuses an UPDATE that changes it (`catalog/0010`) and the admin shows it read-only. A campaign created windowed before 4.7 decided per communication; it fuses from its next scored communication, its `default` versions kept |
| `is_default` | boolean | no | `false` | The product's Default campaign. Only `create_product` sets it; no constraint limits a product to one |
| `org_id` | uuid | no | — | Owning organization |
| `product_id` | uuid | no | — | The product sold |

- **Primary key** `catalog_campaign_pkey` (`id`).
- **Unique** `uniq_campaign_org_product_name` (`org_id`, `product_id`,
  `name`).
- **Foreign keys** `org_id` → `orgs_organization` and `product_id` →
  `catalog_product`, both `PROTECT`. Referenced by `catalog_policy`,
  `communications_communication` and `decisions_decision` with `PROTECT`.
  Every campaign has policy version 1, so campaigns are archived, never
  deleted (ADR-0014); the admin shows its "Cannot delete" page.
- **Indexes** `org_id`, `product_id`, `created_at`.
- **Trigger** `trg_campaign_window_policy_fixed` (`BEFORE UPDATE OF window_policy`,
  for each row, calling `intentguard_campaign_window_policy_fixed()`): an UPDATE that
  changes `window_policy` is refused (SQLSTATE `23000`); the other columns stay
  writable.
- **Race** two writes that give one name to campaigns of a product, each a
  `campaigns_create` or a rename through `campaigns_update`, can both pass
  the name check. The later write violates `uniq_campaign_org_product_name`,
  its transaction rolls back with nothing written, and it is refused with
  the same 409 (`conflict`) as a name taken before the check.
- **Written by** catalog: `create_product` (the Default campaign),
  `create_campaign` (`campaigns_create`, with policy version 1) and
  `update_campaign` (`campaigns_update`: name, status; a name another
  campaign of the product has, `Default` included, is refused with the
  create's 409, and nothing is written). `add_policy_version`
  locks the campaign row (`SELECT … FOR UPDATE`) to number versions without
  writing to it.
- **Read by** catalog selectors (`campaigns_list`, `campaigns_get`), ingest
  (the named campaign or the product's Default, and the open check) and the
  dashboard's `campaign_id` filters.

### `catalog_policy`

One immutable version of a campaign's decision policy. Append-only; the
highest version is the current one. Changing a policy adds a version.

Model `catalog.Policy` · created by `catalog/0001_initial`, trigger by
`catalog/0002_policy_append_only`, foreign keys made `PROTECT` by
`catalog/0003_policy_fks_protect` (state only, no SQL), `model_version_id` and
the constraint triggers by `catalog/0004_policy_model` (`ADD COLUMN ... NULL`:
no row version written, so the append-only trigger never fired), `score_kind` by
`catalog/0005_policy_score_kind` (`ADD COLUMN ... DEFAULT 'raw' NOT NULL`: no row
version written either; the reverse is refused while a version reads calibrated
scores), `cost_review` and `source_run_id` by `catalog/0007_policy_costs` (`ADD COLUMN
... DEFAULT 0 NOT NULL` and `ADD COLUMN ... NULL`: no row version written; the reverse
is refused while a version names a run or a review cost), the costs' finite checks by
`catalog/0008_policy_finite_costs` (constraints only), `channel_weights`,
`expected_channels`, `within_channel` and `review_on_conflict` by
`catalog/0009_policy_fusion` (`ADD COLUMN ... DEFAULT ... NOT NULL`: no row version
written; the reverse is refused while a version sets any of them to other than the
default), `ck_policy_channel_weights_bounded` by `catalog/0010_window_policy_fixed`
(a check only), made strict and floored by `catalog/0011_policy_weights_strict` (a check
replaced), `min_channels` and `cutoff_hours` by `catalog/0012_policy_readiness` (`ADD
COLUMN ... DEFAULT ... NOT NULL`: no row version written; the reverse is refused while a
version sets either to other than the default), `ck_policy_learned_shape` by
`catalog/0013_policy_learned_shape` (a check added) and made to require a numeric schema by
`catalog/0014_policy_learned_schema_number` (a check replaced) · org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the version was added |
| `updated_at` | timestamptz | no | insert time | Set at insert from Django's own read of the clock, microseconds after `created_at`; the trigger keeps it from changing |
| `version` | integer | no | — | 1, 2, … per campaign, numbered under a lock on the campaign row |
| `threshold` | double | no | `0.5` | An INTERESTED label decides `Interested` when the score is at least this |
| `review_low` | double | no | `0.4` | A score below this is DISENGAGED |
| `review_high` | double | no | `0.6` | A score at or above this is INTERESTED; between the two it is UNCERTAIN and goes to review |
| `cost_false_stop` | double | no | `1.0` | Cost of stopping an interested customer (ADR-0033); the engine does not read it: it acts through the threshold a `threshold` run chose for it |
| `cost_false_continue` | double | no | `1.0` | Cost of contacting a disengaged customer (ADR-0033); not read by the engine either |
| `fusion` | varchar(16) | no | `'average'` | How a windowed campaign fuses a window's channels (ADR-0035): `average` (the mean over the channels present), `weighted` (the mean weighted by `channel_weights`, renormalized over the channels present) or, from 4.9, `learned` (a logistic regression over the channels `config.learned` names: the sigmoid of its intercept plus each named channel's score and presence terms, an absent channel entering as 0.5 with presence 0; a channel it does not name takes no part). `learned` needs a valid `config.learned` (422 `learned_config_invalid` otherwise); a version stored with `learned` before 4.9, with no numbers, fuses as `average`. A per-communication campaign never reads it |
| `config` | jsonb | no | `{}` | Free-form, except `config.learned` (4.9): a learned fusion's numbers, `{"schema": 1, "channels": [...], "intercept": x, "score": {channel: x}, "presence": {channel: x}, "fitted_by": "<run id>" or ""}`, known channels each once, `score` and `presence` naming exactly them, every number finite and at most 1e3 in size (`domain.fusion.learned_problem`, checked by the service under any `fusion`; 422 `learned_config_invalid`). `PolicyOut.learned` shows it (`schema` as `schema_version`). Not part of a threshold run's match; a version naming a `fusion` run (`source_run_id`) carries that run's numbers |
| `note` | varchar(500) | no | `''` | Why the version was added; `initial defaults` for version 1 |
| `campaign_id` | uuid | no | — | The campaign |
| `created_by_id` | uuid | yes | null | The member who added the version; every service sets it |
| `org_id` | uuid | no | — | Owning organization |
| `model_version_id` | uuid | yes | null | The model that scores the campaign's communications ingested under this version (ADR-0030); null: the default model |
| `score_kind` | varchar(16) | no | `'raw'` (a database default) | The score the band and the threshold read (ADR-0031): `raw`, the model's score, or `calibrated`, its calibration's value; `calibrated` needs `model_version_id` and that model's calibration for its own prompt style, refused 422 (`score_kind`) at creation otherwise. A call settled on another model before the version (with no calibration for its style) goes to review on its raw score |
| `cost_review` | double | no | `0` (a database default) | Cost of sending a communication to review, beside a false stop and a false continue (ADR-0033); 0 or more; not read by the engine |
| `source_run_id` | uuid | yes | null | The `threshold` (from 4.7 also `fusion`) run whose choice this version's threshold, band, costs, score kind and model are (ADR-0033): one the organization may read, checked at creation (422 `policy_run_mismatch` otherwise); null: stated by hand. A plain id, no foreign key: `experiments` sits above `catalog` |
| `channel_weights` | jsonb | no | `{}` (a database default) | Each channel's weight under `weighted` (ADR-0035), an object of channel (`call`, `email`, `chat`, `form`) to 0 or a number from 1e-6 to 1e6, not every channel at 0 (422 `channel_weights`); a channel it does not name weighs 1, so `{}` is equal weights. Not part of a threshold run's match |
| `expected_channels` | jsonb | no | `[]` (a database default) | The channels a windowed decision reports missing (`DecisionOut.missing_channels`) when it has no input from them, each once (422 `expected_channels`); an absent channel is never counted as a zero |
| `within_channel` | varchar(16) | no | `'latest'` (a database default) | Which score of a channel a window reads: `latest`, its newest communication's (by event time), or `mean`, the mean of its communications' |
| `review_on_conflict` | boolean | no | `true` (a database default) | Whether an INTERESTED and a DISENGAGED channel in one window (each channel's score through the band) send it to review, whatever the fused score (open question 13) |
| `min_channels` | smallint | no | `1` (a database default) | Readiness (slice 4.8): a windowed campaign's window with no version waits until this many channels count, 1 to 4 (422 `min_channels`): a channel counts with an input that counts (a usable score with a weight above 0), never a bare reply, an inactive model's score or a channel weighed 0; an opt-out never waits. 1 decides at the first assessment, whatever it is. Not part of a threshold run's match; a per-communication campaign never reads it |
| `cutoff_hours` | smallint | no | `72` (a database default) | A waiting window is decided with what it has this many hours after its first communication was received (`created_at`, never its event time), 1 to 720 (422 `cutoff_hours`); the cutoff is fixed when the window first waits and never moves later (`decisions_pendingwindow.cutoff_at`) |

- **Primary key** `catalog_policy_pkey` (`id`).
- **Unique** `uniq_policy_campaign_version` (`campaign_id`, `version`).
- **Check** `ck_policy_band_order` (`0 <= review_low <= threshold <=
  review_high <= 1`), `catalog_policy_version_check` (`version >= 0`),
  `ck_policy_score_kind` (`raw` or `calibrated`), `ck_policy_cost_review`
  (`cost_review >= 0`), and from `0008` `ck_policy_cost_false_stop` and
  `ck_policy_cost_false_continue` (each `>= 0` and `< 'Infinity'`) and
  `ck_policy_cost_review_finite` (`cost_review < 'Infinity'`): in PostgreSQL NaN sorts
  above every number, so `>= 0` alone lets NaN and Infinity through and `< 'Infinity'`
  refuses both.
  From `0009`, `ck_policy_within_channel` (`latest` or `mean`),
  `ck_policy_channel_weights_object` (`jsonb_typeof(channel_weights) = 'object'`) and
  `ck_policy_expected_channels_array` (`jsonb_typeof(expected_channels) = 'array'`);
  the service checks the channels and the numbers. `ck_policy_channel_weights_bounded`
  (`0010`; strict and floored from `0011`: `NOT jsonb_path_exists(channel_weights,
  'strict $.* ? (@.type() != "number" || @ < 0 || @ > 1000000 || (@ > 0 && @ <
  0.000001))')`): each weight 0 or a number from 1e-6 to 1e6, never an array (a lax path
  unwrapped them). From `0012`, `ck_policy_min_channels` (1 to 4) and
  `ck_policy_cutoff_hours` (1 to 720), beside the `>= 0` checks Django adds to both
  (`catalog_policy_min_channels_check`, `catalog_policy_cutoff_hours_check`). From
  `0013_policy_learned_shape`, `ck_policy_learned_shape` (`NOT (config ? 'learned') OR
  (jsonb_typeof(config->'learned') = 'object' AND COALESCE(config->'learned'->>'schema', '') = '1')`;
  `->>` reads a missing key as null, so no row raises): a learned block, when given, is
  an object of schema 1, and the service checks the rest. A check added, no row written;
  the migration first counts the versions that would break it and refuses with the
  count. From `0014_policy_learned_schema_number` the schema must also be a JSON number
  (`COALESCE(jsonb_typeof(config->'learned'->'schema'), '') = 'number'`), so the string
  `"1"` is refused; a check replaced, with the same refusing count first.
- **Foreign keys** `org_id` → `orgs_organization`, `campaign_id` →
  `catalog_campaign`, `created_by_id` → `accounts_user` and `model_version_id`
  → `modelregistry_modelversion`, all `PROTECT`. Referenced by
  `communications_assessment`, `communications_shadowassessment` and
  `decisions_decision` with `PROTECT`.
- **Indexes** `campaign_id`, `created_by_id`, `org_id`, `created_at`,
  `model_version_id`.
- **Append-only trigger** `trg_policy_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Constraint trigger** `ctrg_policy_model_active` (`AFTER INSERT`, for each
  row, `DEFERRABLE INITIALLY DEFERRED`, calling
  `intentguard_policy_model_active()`): at commit, the inserted version's
  campaign's newest version names no model, or an `active` one that is the
  project's or the campaign's organization's.
- **Written by** catalog: `add_policy_version`, reached from
  `create_product` and `create_campaign` (version 1) and from
  `add_policy_version_for` (`policies_create`). Insert only. A version that
  names a model takes the model's turn (shared) and its row `FOR SHARE`
  (`modelregistry.services.lock_for_policy`) before it locks the campaign's row,
  the order a decision takes them in, and refuses a model that is not active and
  visible (422). A version on calibrated scores reads the model's calibration
  without a lock: calibrations are never replaced.
- **Read by** catalog selectors: `policies_of` (`policies_list`),
  `current_policy` (`policies_current`, ingest, which settles the model the
  current version names, and the worker, which decides with the current
  version), `campaigns_of` (`campaigns_list`'s `model_version_id`: campaigns
  whose current version names the model) and `with_current_models`
  (`CampaignOut.model_version`).

### `catalog_shadowrule`

A model version that scores a sample of a campaign's live communications beside the
one that decides (ADR-0032). Its scores are `communications_shadowassessment` rows,
which no decision reads. Mutable: stopping a rule keeps its row.

Model `catalog.ShadowRule` · created by `catalog/0006_shadow_rules` (a new table: no
existing row changed; the reverse is refused while a rule exists) · org-scoped

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key; with the communication's id, the input of the rule's sampling hash |
| `created_at` | timestamptz | no | insert time | When the rule started: it shadows calls scored from then on |
| `updated_at` | timestamptz | no | save time | Last change (a stop) |
| `prompt_style` | varchar(32) | no | — | The style the model scores with: its own default when the request named none, `''` for a model that takes none |
| `sample_percent` | smallint | no | — | 1 to 100: the share of the campaign's scored calls it takes, by `domain.shadow.samples_in` (the first 8 bytes of SHA-256 over the rule's and the call's ids, modulo 100), the same answer every time |
| `enabled` | boolean | no | `true` | False once stopped |
| `stopped_at` | timestamptz | yes | null | When it was stopped; set exactly when `enabled` is false |
| `campaign_id` | uuid | no | — | The campaign it shadows |
| `model_version_id` | uuid | no | — | The shadowed version: a candidate or an active one the organization may read (the project's or its own) when the rule started |
| `created_by_id` | uuid | yes | null | The member who started it; every service sets it |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `catalog_shadowrule_pkey` (`id`).
- **Unique** `uniq_shadowrule_enabled` (`campaign_id`, `model_version_id`,
  `prompt_style`) where `enabled`: one enabled rule per model and style on a
  campaign; a stopped rule's row is kept and the model may be shadowed again.
- **Check** `ck_shadowrule_sample_percent` (1 to 100), `ck_shadowrule_stopped`
  (`enabled` and no `stopped_at`, or neither), `catalog_shadowrule_sample_percent_check`
  (`sample_percent >= 0`).
- **Foreign keys** `org_id` → `orgs_organization`, `campaign_id` →
  `catalog_campaign`, `model_version_id` → `modelregistry_modelversion`,
  `created_by_id` → `accounts_user`, all `PROTECT`.
- **Indexes** `ix_shadowrule_enabled` (`campaign_id`) where `enabled`, the
  scoring transaction's read; `created_at`, and one per foreign key.
- **Written by** catalog: `create_shadow_rule` (`shadow_rules_create`,
  `research.manage`; the campaign's row locked `FOR NO KEY UPDATE` while its
  enabled rules are counted, at most three, 409 `shadow_limit`; 409
  `shadow_rule_exists`; 422 for a disabled model, another organization's or none;
  `shadow.started`) and `stop_shadow_rule` (`shadow_rules_stop`; the row locked
  `FOR NO KEY UPDATE`; `shadow.stopped`; a stopped rule writes nothing).
- **Read by** catalog selectors: `shadow_rules_of` (`shadow_rules_list`),
  `enabled_shadow_rules` (the enabled rules whose model is not disabled: the
  scoring transaction's deferral of shadow jobs, a plain read, which skips the
  rule of the version and style that just decided the call, and each shadow job's
  run, which scores only the rules still enabled that started before the call was
  scored, never the call's own deciding version and style).

## Customers

### `customers_customer`

A customer of the organization, keyed by a system-assigned MID. Phone numbers
and email addresses live in `customers_customeridentifier`. A merged customer
(ADR-0017) points at its survivor through `merged_into`: its rows stay where
they are, its identifiers name the survivor, and current state gathers the
pair under the survivor. Merges stay flat (a survivor is never itself
merged), so the effective customer is always `COALESCE(merged_into_id, id)`.

Model `customers.Customer` · created by `customers/0001_initial`; merge
columns by `customers/0003_customer_merged_into` · org-scoped

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the customer was first seen |
| `updated_at` | timestamptz | no | each save | Last change |
| `mid` | varchar(32) | no | — | `MID-000001`, … from the organization's `mid_sequence`; never taken from input |
| `full_name` | varchar(240) | no | `''` | Name as submitted or edited |
| `address` | text | no | `''` | Address as submitted or edited |
| `attributes` | jsonb | no | `{}` | Free-form; returned by the API, written by nothing yet |
| `org_id` | uuid | no | — | Owning organization |
| `merged_into_id` | uuid | yes | null | The survivor this customer was merged into; null for every customer until slice 2.6's merge service exists. Never itself a merged customer |
| `merged_at` | timestamptz | yes | null | When it was merged; set exactly when `merged_into_id` is |

- **Primary key** `customers_customer_pkey` (`id`).
- **Unique** `uniq_customer_org_mid` (`org_id`, `mid`).
- **Checks** `ck_customer_not_merged_into_self` (`merged_into_id IS NULL OR
  NOT (merged_into_id = id)`) and `ck_customer_merged_at_with_merged_into`
  (`merged_into_id` and `merged_at` are both null or both set).
- **Foreign keys** `org_id` → `orgs_organization` (`PROTECT`) and
  `merged_into_id` → `customers_customer` (`PROTECT`). Referenced by
  `communications_communication` and `decisions_decision` with `PROTECT`, and
  by `customers_customeridentifier` and the conflict candidates table with
  `CASCADE`. The `decisions_current` view joins it for `merged_into_id`.
- **Indexes** `org_id`, `created_at`, `merged_into_id`.
- **Personal data** `full_name`, `address`, `attributes`.
- **Written by** customers: `resolve_customer` creates a customer, its MID and
  its identifiers in one transaction when no identifier is known
  (`customers_resolve`, and ingest); `resolve_many` creates a batch's new
  customers together, their MIDs one block under the organization's row lock
  (`contact_attempts_create`, `contact_attempts_import`); `update_customer`
  (`customers_update`: name, address); `merge_customers` (`customers_merge`,
  ADR-0022) sets `merged_into_id` and `merged_at` on the merged customer and
  re-points the customers already merged into it, both rows locked in
  primary-key order `FOR NO KEY UPDATE`.
- **Read by** customers selectors: `customers_of` (`customers_list`, searching
  MID, name, phone digits and email; merged customers left out),
  `customer_or_404` (`customers_get`, with `merged_into_mid`),
  `effective_customer` (ingest by MID, and its replay lookup, resolve to the
  survivor), `owner_of_identifier` (the effective owner, so a merged
  customer's phone names the survivor) and `merge_group_ids` (the `customer`
  filter of `communications_list` and `decisions_list` covers the group).
  decisions: `lock_effective_customer` locks the effective customer's row
  (`SELECT … FOR NO KEY UPDATE`) while a decision version is written, reading
  `merged_into_id` again under the lock (ADR-0017); `current_decision_for`
  reads `merged_into_id` to query the view. customers: `add_identifier` locks
  the customer row (`FOR UPDATE`) while it adds an identifier, so adds to one
  customer take turns; a customer deleted meanwhile is a 404.

### `customers_customeridentifier`

A phone number or an email address that identifies one customer. A value
belongs to at most one customer per organization, and a customer keeps at
most five values of each kind.

Model `customers.CustomerIdentifier` · created by `customers/0001_initial`;
`customers/0002_phone_identifiers_e164` (data) rewrote phones to E.164 ·
org-scoped

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the value was first seen |
| `updated_at` | timestamptz | no | each save | Last change |
| `kind` | varchar(8) | no | — | `phone` or `email` |
| `value_normalized` | varchar(320) | no | — | Phones in E.164, read with the organization's `default_region`; emails trimmed and lowercased. Matching uses this |
| `value_raw` | varchar(320) | no | — | The value as first submitted, trimmed; the API shows it |
| `position` | smallint | no | — | 1 to 5 within the customer and kind: the lowest position free when the value was stored |
| `customer_id` | uuid | no | — | The customer |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `customers_customeridentifier_pkey` (`id`).
- **Unique** `uniq_identifier_org_kind_value` (`org_id`, `kind`,
  `value_normalized`), and `uniq_identifier_customer_kind_position`
  (`customer_id`, `kind`, `position`).
- **Check** `ck_identifier_position_range` (`position` between 1 and 5),
  `customers_customeridentifier_position_check` (`position >= 0`).
- **Foreign keys** `org_id` → `orgs_organization` (`PROTECT`); `customer_id`
  → `customers_customer` (`CASCADE`).
- **Indexes** `customer_id`, `org_id`, `created_at`.
- **Personal data** `value_normalized`, `value_raw`.
- **Race** two requests that both see a value as new race on
  `uniq_identifier_org_kind_value`. `resolve_customer` catches it by name and
  resolves once more, which matches the winner's customer or records a
  conflict; the loser's customer, identifiers and MID increment roll back
  together. `add_identifier` catches it the same way, rolls back and looks
  once more, so the loser gets the 409 the lookup gives: the value already
  belongs to another customer (named by its MID), or is already on this one.
  Each attempt holds the customer's row lock, so two adds to one customer
  read its free positions one after the other and never collide on
  `uniq_identifier_customer_kind_position`.
- **Positions** `store_identifier` gives a new value the lowest free
  position from 1 to 5, and `add_identifier` refuses a sixth value of a kind
  with 409. No service removes or renumbers an identifier, so positions
  follow first sight; a gap left by a row removed or renumbered outside the
  services (in SQL, or in the admin before its inline became read-only) is
  filled by the next value. `created_at` always records first sight.
- **Written by** customers: `store_identifier`, from `resolve_customer` (new
  customers) and `add_identifier` (`customers_add_identifier`, under the
  customer's row lock). The admin shows identifiers read-only on the
  customer's page, with no add, change or delete, so they change only
  through these services.
- **Read by** customers selectors: `owner_of_identifier`, through `identify`
  for identity resolution and for ingest's replay lookup (one read-only
  lookup for both), and directly for `add_identifier`; and `customers_of`
  (search). Customer reads prefetch the identifiers.

### `customers_identityconflict`

A submission whose phone number and email address belong to different
customers. It is recorded for review and the request is refused with 409
(`identity_conflict`, whose `error.instance` is the conflict's path); nothing
else is written. The same disagreement submitted again names the conflict
already open instead of recording another (ADR-0020). No endpoint resolves
conflicts yet (slice 2.6).

Model `customers.IdentityConflict` · created by `customers/0001_initial`,
`fingerprint` and `source` added by `customers/0004_conflict_fingerprint`,
the fingerprints of earlier conflicts filled by
`customers/0005_backfill_conflict_fingerprints`, `verdict` and `survivor`
added by `customers/0006_conflict_resolution_and_merge` · org-scoped

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the conflict was recorded |
| `updated_at` | timestamptz | no | each save | Last change |
| `submitted` | jsonb | no | `{}` | What was submitted: `phone` (E.164), `email` (lowercased), `full_name` and `address`; `{"redacted": true}` once retention redacted a resolved conflict (ADR-0024) |
| `submitted_redacted_at` | timestamptz | yes | null | When retention replaced `submitted`; null while the values are stored. Added by `customers/0008_conflict_submitted_redacted_at` |
| `status` | varchar(16) | no | `'open'` | `open` or `resolved` |
| `resolution` | varchar(500) | no | `''` | A fixed summary of the verdict (`resolved as the same customer; MID-… survives`, `resolved as different customers`, `not actionable`, `resolved by merge into MID-…`); never the reviewer's note, which stays on `reviews_review` |
| `resolved_at` | timestamptz | yes | null | When it was resolved |
| `org_id` | uuid | no | — | Owning organization |
| `resolved_by_id` | uuid | yes | null | Who resolved it |
| `fingerprint` | varchar(64) | yes | null | One value per disagreement: SHA-256 hex of the organization id, the normalized phone and email and the sorted effective candidate ids (`domain.identity.conflict_fingerprint`). Null only on conflicts recorded before slice 2.4 that repeat a newer open one |
| `source` | varchar(24) | no | `''` | Where the first sighting came from: `communication`, `contact_attempt` or `customer_form`; `''` on conflicts recorded before slice 2.4 |
| `verdict` | varchar(24) | no | `''` | How it was resolved (ADR-0022): `same_customer`, `different_customers` or `not_actionable`; `''` while open |
| `survivor_id` | uuid | yes | null | The candidate that survives, for a `same_customer` verdict (by a reviewer, or by the merge that collapsed the conflict) |

The candidate customers are the many-to-many field `candidate_customers`,
stored in `customers_identityconflict_candidate_customers`.

- **Primary key** `customers_identityconflict_pkey` (`id`).
- **Unique** `uniq_identityconflict_open_fingerprint` (`org_id`,
  `fingerprint`) `WHERE status = 'open'`: a partial unique index, so a
  violation reports its name as the constraint. At most one open conflict
  records a disagreement; a resolved one may be recorded again.
- **Foreign keys** `org_id` → `orgs_organization` (`PROTECT`);
  `resolved_by_id` → `accounts_user` (`SET_NULL`); `survivor_id` →
  `customers_customer` (`PROTECT`).
- **Indexes** `ix_identityconflict_fprint` (`org_id`, `fingerprint`: the
  remembered-verdict lookup), `org_id`, `resolved_by_id`, `survivor_id`,
  `created_at`.
- **Personal data** `submitted`.
- **Written by** customers: `resolve_customer` and `resolve_many` record a
  conflict, its candidates and its event in their own transaction before
  refusing (`customers_resolve`, ingest, `contact_attempts_create` and
  `contact_attempts_import`); a repeat of an open conflict's fingerprint, or
  of a resolved one whose verdict settled it (`different_customers`,
  `same_customer`), reuses it and writes nothing, and the loser of two
  concurrent first sightings reads the winner's row. `resolve_conflict` sets
  `status`, `verdict`, `survivor_id`, `resolution` (the reviewer's note),
  `resolved_by_id` and `resolved_at` once, under the row's lock, inside the
  review's transaction (`reviews_create` with kind `conflict`, ADR-0022; the
  survivor is judged among the effective candidates);
  `merge_customers` resolves the open conflicts a merge collapses the same
  way, with the resolution `resolved by merge into MID-…`.
  `redact_resolved_conflicts` (the retention purge, in batches under `FOR
  UPDATE SKIP LOCKED`) replaces `submitted` with `{"redacted": true}` and sets
  `submitted_redacted_at` on resolved conflicts recorded before the
  organization's window; open conflicts keep theirs for review, and the
  fingerprint keeps the dedupe. The admin is read-only.
- **Read by** customers: `conflicts_of` (`identity_conflicts_list`, open
  conflicts by default; the conflict queue, `reviews_queue_conflicts`),
  `conflict_or_404` (`identity_conflicts_get`, the verdict and the merge),
  `open_conflict` and `remembered_conflict` (the dedupe lookups).

### `customers_identityconflict_candidate_customers`

The customers an identity conflict points at: the phone number's owner and
the email address's owner.

Auto-created many-to-many table of `customers.IdentityConflict.candidate_customers`
· created by `customers/0001_initial` · scoped through its conflict

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | bigint | no | identity | Primary key |
| `identityconflict_id` | uuid | no | — | The conflict |
| `customer_id` | uuid | no | — | A candidate customer |

- **Primary key** `customers_identityconflict_candidate_customers_pkey`
  (`id`).
- **Unique** `customers_identityconfli_identityconflict_id_cust_b1322027_uniq`
  (`identityconflict_id`, `customer_id`).
- **Foreign keys** `identityconflict_id` → `customers_identityconflict` and
  `customer_id` → `customers_customer`, both `CASCADE`.
- **Written by** customers: `resolve_customer`, with the conflict.
- **Read by** customers: `conflicts_of` prefetches it (`candidate_mids`).

### `customers_customermerge`

One customer merged into another by redirection (ADR-0017, ADR-0022): who
merged what, when, on the strength of which conflict resolved as the same
customer. The redirection itself is `customers_customer.merged_into_id`; this
is its record. Append-only.

Model `customers.CustomerMerge` · created by
`customers/0006_conflict_resolution_and_merge` (which refuses to reverse while
rows exist), trigger by `customers/0007_customermerge_append_only` ·
org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the merge happened |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `note` | varchar(1000) | no | `''` | The merger's note |
| `flattened_ids` | jsonb | no | `[]` | Ids of the customers that were merged into `merged_id` and now point at `survivor_id` (merges stay one hop deep) |
| `actor_id` | uuid | no | — | The owner or admin who merged (`customers.merge`) |
| `conflict_id` | uuid | no | — | The conflict resolved as `same_customer` with this survivor |
| `merged_id` | uuid | no | — | The customer merged away |
| `survivor_id` | uuid | no | — | The customer that survives |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `customers_customermerge_pkey` (`id`).
- **Unique** `uniq_customermerge_org_merged` (`org_id`, `merged_id`): a
  customer is merged away once.
- **Foreign keys** `org_id` → `orgs_organization`, `survivor_id` and
  `merged_id` → `customers_customer`, `conflict_id` →
  `customers_identityconflict`, `actor_id` → `accounts_user`, all `PROTECT`.
- **Indexes** one per foreign key, `created_at`.
- **Append-only trigger** `trg_customermerge_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Written by** customers: `merge_customers` (`customers_merge`), in the
  transaction that sets `merged_into` and writes the event `customer.merged`.
  Insert only.
- **Read by** the admin (read-only) and the audit trail; nothing else yet.

## Models, datasets and experiments

### `modelregistry_modelversion`

A model version (ADR-0030): the project's (`org_id` null: the built-ins this build
ships, mirrored from `intentguard.scoring.registry`, and from slice 4.3 the models
trained on a project dataset, ADR-0031) or one organization's (a trained model
registered from a checksummed bundle). A trained version starts as a `candidate`,
which never decides (a project candidate is never promoted: `promote` finds only the
organization's own); its status changes only with a row of
`modelregistry_modelpromotion`, which the database requires.

Model `modelregistry.ModelVersion` · created by `modelregistry/0001_initial`;
`0002_seed_baseline` and `0003_seed_zeroshot` (data) insert the two shipped
scorers; `0004_registry_v2` adds the owner, the family, the bundle and the
statuses (existing rows stay the project's and take their name as their family);
`0005_promotions` adds the constraint trigger and `0006_version_pinned` the
pinned-columns trigger; `0009_llm_models` adds `credential_id`, its check, and the
credential to the pinned columns (ADR-0036) ·
project or tenant (`ProjectOrOrgModel`)

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key; part of the bundle's key |
| `created_at` | timestamptz | no | insert time | When it was registered |
| `updated_at` | timestamptz | no | each save | Last change (a status) |
| `org_id` | uuid | yes | null | The owning organization; null: the project's (a built-in) |
| `name` | varchar(64) | no | — | The name requests and policies use: `baseline`, `zeroshot`, or an organization's slug, never a built-in's |
| `version` | varchar(100) | no | — | Exact version, such as `baseline-tfidf-lr-v1` |
| `kind` | varchar(16) | no | — | `sklearn`, `onnx`, `hf`, `llm` or `linear` (the `tfidf` family) |
| `family` | varchar(32) | no | — | Which code builds its scorer: `baseline`, `zeroshot`, `tfidf`, `onnx_classifier`, `llm` |
| `label` | varchar(120) | no | — | Display name |
| `description` | text | no | `''` | Returned by `models_list` |
| `prompt_styles` | jsonb | no | `[]` | Prompt styles the scorer accepts, such as `["direct", "literal", "role"]`; `[]` for a bundle model |
| `default_prompt_style` | varchar(32) | no | `''` | Style used when a request names none |
| `artifact_uri` | varchar(512) | no | `''` | The bundle's object-store key, `models/<org id>/<model version id>/bundle.zip`; blank for a built-in |
| `artifact_sha256` | varchar(64) | no | `''` | The bundle's SHA-256, verified before every first use; blank for a built-in |
| `artifact_size` | bigint | yes | null | The bundle's size in bytes; null for a built-in |
| `base_model` | varchar(255) | no | `''` | A pinned base model's repository and commit, or blank |
| `config` | jsonb | no | `{}` | The training configuration and data version, from the bundle's manifest |
| `metrics` | jsonb | no | `{}` | The headline val figures of the run that measured it (`run_id`, `dataset`, `split`, `n`, `accuracy`, `macro_f1`, the error and review rates, `intervals`) |
| `status` | varchar(16) | no | `'candidate'` | `candidate` (never decides), `active` (may be requested and named by a policy) or `disabled`; a built-in is created `active` |
| `is_default` | boolean | no | `false` | Used when a request and its campaign's policy name no model |
| `created_by_id` | uuid | yes | null | The member who registered it; null for the system (`model_import`) and the built-ins |
| `credential_id` | uuid | yes | null | An `llm` version's provider credential (ADR-0036): the endpoint, the provider's model id and the key it scores with; null for every other family |

- **Primary key** `modelregistry_modelversion_pkey` (`id`).
- **Unique** `uniq_modelversion_org_name_version` (`org_id`, `name`,
  `version`, NULLS NOT DISTINCT); `uniq_modelversion_single_default`, a partial
  unique index on `is_default` `WHERE is_default`: at most one default; and
  `uniq_modelversion_active_name`, a partial unique index on (`org_id`, `name`)
  `WHERE org_id IS NOT NULL AND status = 'active'`: an organization has one
  active version of a name. The partial ones are indexes, not table
  constraints, so they do not appear in `pg_constraint`.
- **Check** `ck_modelversion_family` (one of the five families),
  `ck_modelversion_status` (one of the three statuses),
  `ck_modelversion_default_is_project` (the default has no `org_id`),
  `ck_modelversion_builtin_is_project` (a `baseline` or `zeroshot` family has
  no `org_id`), `ck_modelversion_artifact` (a `tfidf` or `onnx_classifier`
  version has a key, a 64-hex SHA-256 and a positive size; any other has none
  of them), `modelregistry_modelversion_artifact_size_check` (`>= 0`),
  `ck_modelversion_llm_credential` (an `llm` version has a credential and an
  `org_id`; any other has no credential).
- **Foreign keys** `org_id` → `orgs_organization`, `created_by_id` →
  `accounts_user`, `credential_id` → `orgs_providercredential`, all `PROTECT`.
  Referenced by `communications_llmcall.model_version_id`,
  `communications_assessment.model_version_id`,
  `communications_communication.requested_model_version_id`,
  `experiments_experimentrun.registered_model_id`,
  `catalog_policy.model_version_id` and
  `modelregistry_modelpromotion.model_version_id` with `PROTECT`.
- **Indexes** `name`, `org_id`, `created_by_id`, `created_at`, `credential_id`.
- **Pinned columns** `trg_modelversion_pinned` (`BEFORE UPDATE`, for each row,
  calling `intentguard_modelversion_pinned()`, created by `0006_version_pinned`):
  `id`, `org_id`, `name`, `version`, `family`, `artifact_uri`, `artifact_sha256`,
  `artifact_size`, `base_model` and (from `0009_llm_models`) `credential_id` never
  change, so the bytes a version was
  registered, measured and promoted with are the bytes it scores with, under the key
  computed from its id and owner (refused at once as `model_version_pinned`). The built-ins' sync writes these columns
  again with the values they hold, which the trigger lets through.
- **Constraint triggers** (`DEFERRABLE INITIALLY DEFERRED`, for each row):
  `ctrg_modelversion_status_promoted` (`AFTER INSERT OR UPDATE OF status,
  org_id`, calling `intentguard_model_status_promoted()`): at commit, the
  version's status is where its promotions leave it; `ctrg_modelversion_in_use`
  (`AFTER UPDATE OF status, org_id`, calling `intentguard_policy_model_active()`,
  created by `catalog/0004`): no campaign's newest policy version names a
  version that is no longer active and visible to the campaign's organization
  (refused as `model_in_use`).
- **Written by** modelregistry: `sync_registry` (`manage.py sync_models`, and
  `resolve_model` or `registered_version` when the table does not know a
  shipped scorer) upserts one project row per shipped scorer, created active,
  and restores a default; `register_candidate` (`manage.py model_import` as the
  system, `seed_demo --candidate` as the owner, `manage.py train --register --org`
  as the system actor `train`) inserts an organization's candidate;
  `register_llm_scorer` (`llm_scorers_create`, ADR-0036) an organization's `llm`
  candidate from its credential, after its host's consent;
  `register_project_candidate` (`manage.py train --register`, and `model_import
  --project` restoring one from its kept bundle, as the system, no audit event) a
  project's; `promote` and `demote` (`models_promote`, `models_demote`) and
  `set_status` (`manage.py model_status`) change `status` after the version's turn
  in its queue (the transaction-level advisory lock named by
  `serving.version_lock_name`, exclusive) under the row's lock (`FOR NO KEY
  UPDATE`), with the promotion row. The admin is read-only.
- **Read by** modelregistry: `resolve_model` (ingest, batch defaults, the
  worker for a communication from before `communications/0008`: the
  organization's active version of a name, else the project's),
  `check_style_accepted` (a batch's default prompt style with no campaign),
  `registered_version` (the model a research run names, the owner's or the
  project's, whatever its status), `models_visible_to` (`models_list`,
  `models_get`, `model_promotions_list`), `owned_model_or_404` (a write's
  lookup: the organization's own only), `lock_for_policy` (`policies_create`:
  the version's turn, shared, and its row `FOR SHARE` until the policy commits),
  `hold_active` (the worker's decision transaction: the same, refused unless
  `active`); experiments: `evaluations_of` (a promotion's evidence). Shared turns
  never wait for each other, so policy versions and jobs naming one model (a
  built-in every organization uses) never queue behind each other; a status
  change waits for them, and the advisory lock's queue is fair: one that comes
  after a waiting status change waits behind it, where the row's `FOR SHARE` alone
  would let it in and starve the change. The row locks hold against writers that go
  around the services.

### `modelregistry_modelpromotion`

One change of a model version's status (ADR-0030, EC3): a promotion or a demotion
by an owner or an admin, or an operator's disabling or enabling. Append-only.

Model `modelregistry.ModelPromotion` · created by `modelregistry/0005_promotions`,
which also wrote a `disable` row, as the system, for each built-in already disabled
· org-scoped through its model version (`org_id` null for a built-in's) ·
append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | `STATEMENT_TIMESTAMP()` (a database default) | When it was written, by the database's clock: the newest row is the last written under the version's lock |
| `org_id` | uuid | yes | — | The version's owner, null for a built-in's; the constraint trigger holds it to the version's |
| `model_version_id` | uuid | no | — | The version |
| `action` | varchar(16) | no | — | `promote`, `demote`, `disable` or `enable` |
| `from_status` | varchar(16) | no | — | The status it moved the version from |
| `to_status` | varchar(16) | no | — | The status it moved the version to |
| `actor_id` | uuid | yes | null | The member who promoted or demoted; null for the system (`model_status`, a migration) |
| `reason` | varchar(500) | no | — | Why, 10 to 500 characters: staff's free text, masked while the organization masks (ADR-0024), never in a log line, an audit payload or a problem detail |
| `evidence_run_ids` | jsonb | no | `[]` | The ids of the experiment runs that measured the version (plain ids: `experiments` sits above the registry); at least one for a promotion |

- **Primary key** `modelregistry_modelpromotion_pkey` (`id`).
- **Check** `ck_modelpromotion_transition` (each action's moves: promote
  candidate → active, demote active → candidate, disable candidate or active →
  disabled, enable disabled → candidate or active), `ck_modelpromotion_reason`
  (10 to 500 characters), `ck_modelpromotion_actor` (a promotion and a demotion
  have an actor), `ck_modelpromotion_evidence` (a JSON array of at most 20, at
  least one for a promotion; added by raw SQL in `0005`, so the model's state
  does not list it). The bounds are `REASON_MIN`, `REASON_MAX` and
  `MAX_EVIDENCE` in `modelregistry.models`, which the schemas and the services
  read; `test_model_status_invariant.py` holds the raw SQL check to them.
- **Foreign keys** `org_id` → `orgs_organization`, `model_version_id` →
  `modelregistry_modelversion`, `actor_id` → `accounts_user`, all `PROTECT`.
- **Indexes** `model_version_id`, `org_id`, `actor_id`, `created_at`.
- **Append-only trigger** `trg_modelpromotion_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Constraint trigger** `ctrg_modelpromotion_status_promoted` (`AFTER
  INSERT`, for each row, `DEFERRABLE INITIALLY DEFERRED`, calling
  `intentguard_model_status_promoted()`): a promotion written without its status
  change fails at commit.
- **Written by** modelregistry: `promote`, `demote` and `set_status`, each under
  the version's row lock, with the status change and, for an organization's
  version, its audit event. Insert only.
- **Read by** modelregistry: `promotions_of` (`model_promotions_list`, newest
  first). The API shows `reason` to the organization that owns the version; on a
  built-in's rows (`org_id` null), which every organization reads, it is withheld
  (an empty string): an operator's reason is staff's text.

### `modelregistry_calibration`

A model version's one calibration for a prompt style (ADR-0031): the numbers that
map its scores onto what the labels say, fitted by a `calibrate` run on data the
model did not train on and that is never test. Append-only and never replaced: to
calibrate again, register a new version.

Model `modelregistry.Calibration` · created by `modelregistry/0007_calibration`
(the reverse is refused while a calibration exists) · project or organization:
owned as its model version is · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was fitted |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `org_id` | uuid | yes | null | The version's owner: null for a built-in's (the project's, fitted on the project's data by a project run), the organization for its own model's; a trigger holds it to the version's |
| `model_version_id` | uuid | no | — | The version calibrated |
| `prompt_style` | varchar(32) | no | `''` | The prompt style it was fitted for; `''` for a model that takes none |
| `method` | varchar(16) | no | — | `isotonic` (fitted on the label as a number: INTERESTED 1, UNCERTAIN 0.5, DISENGAGED 0) or `platt` (stop-or-continue items only) |
| `params` | jsonb | no | — | What `scoring.calibration` applies: an isotonic calibration's knots `x` (strictly increasing scores) and `y` (non-decreasing, in [0, 1]); a Platt calibration's `a` and `b`, `1 / (1 + exp(-(a * score + b)))`. Rounded to six digits |
| `fit` | jsonb | no | `{}` | The data as plain values: `dataset`, `version`, `content_sha256`, `split` (train for a built-in, val for a trained model), `n` (the items fitted on), `folds` and `seed` (of the out-of-fold figures), `left_out` (`guard`: decided by a guard; `uncertain`: left out of a Platt fit), `targets` (what each label was fitted as: isotonic fits UNCERTAIN as 0.5, Platt INTERESTED and DISENGAGED only) |
| `metrics` | jsonb | no | `{}` | Over the stop-or-continue items the model judged (`scored_labels`), whatever the method fits: `n`, `brier` and `ece` each `before` (the raw score) and `after` (out of fold) with a bootstrap interval, and `reliability` (`bins`, and each bin's `low`, `high`, `count`, `predicted` and `observed`, before and after) |
| `run_id` | uuid | no | — | The `calibrate` run that fitted it (a plain id: `experiments` sits above the registry) |

- **Primary key** `modelregistry_calibration_pkey` (`id`).
- **Unique** `uniq_calibration_version_style` (`model_version_id`,
  `prompt_style`): one calibration per version and style.
- **Check** `ck_calibration_method` (`isotonic` or `platt`),
  `ck_calibration_params` (an isotonic calibration's `x` and `y` are arrays of
  one length, at least one; a Platt calibration's `a` and `b` are numbers; added
  by raw SQL, so the model's state does not list it).
- **Foreign keys** `org_id` → `orgs_organization`, `model_version_id` →
  `modelregistry_modelversion`, both `PROTECT`.
- **Indexes** `model_version_id`, `org_id`, `created_at`.
- **Append-only trigger** `trg_calibration_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Owner trigger** `trg_calibration_owner` (`BEFORE INSERT`, for each row,
  calling `intentguard_calibration_owner()`).
- **Written by** modelregistry: `record_calibration`, called by the experiments
  slice's `run_calibration` (`manage.py run_experiment` on a `calibrate` config,
  in the run's transaction) and by `import_run` (a `calibrate` run's export gives
  its calibration back when the version has none). The registry reads the run named
  through the experiments slice's reader (`connect_run_reader`): a recorded
  `calibrate` run of that version and style. Both meet `check_fit`: the run
  is the model's owner's (an organization's import never writes a built-in's) and
  fitted on train for a built-in, val for a trained model. Only the command line
  writes it, as the system; an organization's records `model.calibrated`. Insert
  only.
- **Read by** modelregistry selectors: `calibration_for` (the worker, which
  writes `calibrated_score` with it, and `add_policy_version`, which needs one for
  a policy on calibrated scores; neither locks it, since it never changes),
  `models_visible_to` (`models_list`'s `calibrated`: a calibration for the
  version's default prompt style) and `model_or_404`
  (`models_get`'s `calibrations`).

### `datasets_dataset`

A named dataset of the research registry (ADR-0028). With `org_id` null it is
the project's, read from a folder of the repository (the frozen benchmark is
`wts-synthetic`); with an `org_id` it is that organization's (4.1). Mutable: its
versions are the history.

Model `datasets.Dataset` · created by `datasets/0003_registry` · project or
org-scoped (`core.models.ProjectOrOrgModel`)

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key; an import keeps it |
| `created_at` | timestamptz | no | insert time | When it was registered; an import keeps it |
| `updated_at` | timestamptz | no | each save | Last change |
| `name` | varchar(64) | no | — | Lowercase letters and digits joined by hyphens, unique per owner: `wts-synthetic` |
| `task` | varchar(16) | no | — | `intent` (one text, one label) or `multichannel` (a case of several texts with one label) |
| `label_rule` | varchar(64) | no | `''` | The annotation contract's id: `wts-label-rule-1` is the label rule in `datasets/README.md`; a multichannel dataset's texts' rule |
| `case_label_rule` | varchar(64) | no | `''` | A multichannel dataset's rule for a case's label (`wts-case-rule-1`; 4.9, `datasets/0007`): its case tasks label under it, and an export names it. Blank for an intent dataset |
| `description` | text | no | `''` | What the dataset is |
| `created_by_id` | uuid | yes | null | Who registered it; the command line leaves it null |
| `org_id` | uuid | yes | null | Null for the project's dataset; otherwise the owning organization |

- **Primary key** `datasets_dataset_pkey` (`id`).
- **Unique** `uniq_dataset_owner_name` (`org_id`, `name`) with `NULLS NOT
  DISTINCT`: the project counts as one owner, so two project datasets never
  share a name.
- **Checks** `ck_dataset_task` (the two tasks), `ck_dataset_case_label_rule` (only
  a multichannel dataset names a case label rule; `datasets/0007`).
- **Foreign keys** `org_id` → `orgs_organization` and `created_by_id` →
  `accounts_user`, both `PROTECT`. Referenced by
  `datasets_datasetversion.dataset_id` with `PROTECT`.
- **Indexes** `created_at`, `name` (with its `_like` index), and one per foreign
  key.
- **Personal data** none.
- **Written by** datasets: for the project, `register_files` (`manage.py
  dataset_register`, which registers only files tracked and equal to HEAD, and on
  demand `manage.py run_experiment` and `eval --save`) and `restore_version`
  (`manage.py import_runs`), never through the API; for an organization,
  `create_dataset` (`datasets_create`, `research.manage`, with `dataset.created`;
  409 `dataset_name_taken` on `uniq_dataset_owner_name`; a multichannel one's case
  label rule defaults to `wts-case-rule-1`, 4.9). The project's rows take no API
  write.
- **Read by** datasets selectors: `datasets_visible_to` (`datasets_list`,
  `research.manage`, session only), `dataset_or_404` (`dataset_versions_list`),
  `owned_dataset_or_404` (`dataset_versions_create`, the organization's own only;
  `manage.py dataset_export`).

### `datasets_datasetversion`

One frozen version of a dataset (ADR-0028): its canonical manifest, its two
checksums, its counts and its provenance. A run names the version it read, so
the version is history.

Model `datasets.DatasetVersion` · created by `datasets/0003_registry`, with its
trigger · scoped through its dataset · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key; an import keeps it |
| `created_at` | timestamptz | no | insert time | When the version was registered; an import keeps it |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `version` | integer | no | — | The version number, from the folder's `manifest.json`; unique per dataset |
| `source` | varchar(16) | no | — | `files` (a folder of the repository) or `annotation` (cut from annotations, 4.1) |
| `source_path` | varchar(255) | no | `''` | For `files`: the folder, relative to the repository root, such as `datasets/synthetic` |
| `file_checksums` | jsonb | no | `{}` | For `files`: the SHA-256 of the bytes of each file the reader read, by file name |
| `manifest` | jsonb | no | `{}` | The canonical manifest: the split `rule`, the `seed`, and `counts` (the items, and the items by split, label, split and label, scenario, style and channel; blank values are not counted) |
| `manifest_sha256` | varchar(64) | no | — | SHA-256 of the manifest as canonical JSON (sorted keys, no spaces, UTF-8) |
| `content_sha256` | varchar(64) | no | — | SHA-256 of the canonical JSON list of every item's `[key, text_sha256, label, split]`, in key order: the same items give the same hash in any file order |
| `item_count` | integer | no | — | The items of the version |
| `provisional` | boolean | no | `false` | True when a model wrote or labelled any item |
| `provenance` | jsonb | no | `{}` | Who wrote the texts and who labelled them. For a version cut from annotations (4.1): `texts.origin` (counts by the communications' origin stamps), `labels` (by source: `annotation_unanimous`, `annotation_adjudicated`, `review`, `override`), `annotators`, `adjudicators`, `tasks`, `reviews` (the period in UTC, or null), `excluded` (per reason, `duplicate`, `conflicting_labels`, `no_consent`, `text_purged`, `text_changed`, `pin_conflict` or `bridge` (a new item left out so that none joins items settled in two splits: each joined to two splits, then, in what is left of a region, those joined to the split fewer of its items reach; not always the fewest items): `{"count": n, "keys": [the first 50 communication ids]}`), `stranded` (from 4.3: the `pin_conflict` items whose text is in a registered test split while an earlier version trained or validated on them, `{"count", "share" of the items considered, "keys": [the first 20]}`; more than a quarter refuses the cut) and `agreement` (raw, kappa per pair with the annotators named `annotator-1`, `annotator-2`, alpha and the confusion, each with its `n`) |
| `leakage_report` | jsonb | no | `{}` | `passed`; `checks`, each of `same_text_in_two_splits`, `near_duplicates_across_splits` (texts that cover each other), `group_in_two_splits`, `train_or_val_in_a_registered_test_split`, `test_in_another_datasets_train_or_val` (a test text another dataset of the organization trains or validates on), `clear_corpus_in_val_or_test` and `probe_corpus_in_train_or_val` with whether it passed, how many items failed it and the first 50 of their keys (for near-duplicates also the first 50 straddling pairs); `reported`, findings that refuse nothing: `contained_texts_across_splits` (a text of three tokens or more covered by another that does not cover it, in another split) with how many items it names, the first 50 of their keys and the first 50 `[part, whole]` pairs; and `compared`: `registered_test_texts`, `trained_elsewhere_texts` (the train and val text hashes of the organization's other datasets), `clear_lines`, `probe_lines` (4.1, `domain.leakage`) |
| `note` | text | no | `''` | Free text |
| `created_by_id` | uuid | yes | null | Who registered it; the command line leaves it null |
| `dataset_id` | uuid | no | — | The dataset |
| `parent_id` | uuid | yes | null | The version it grew from (4.1) |

- **Primary key** `datasets_datasetversion_pkey` (`id`).
- **Unique** `uniq_datasetversion_dataset_version` (`dataset_id`, `version`).
- **Checks** `ck_datasetversion_source` (the two sources),
  `ck_datasetversion_files_path` (a `files` version names its folder),
  `datasets_datasetversion_version_check` and
  `datasets_datasetversion_item_count_check` (`>= 0`).
- **Foreign keys** `dataset_id` → `datasets_dataset`, `parent_id` →
  `datasets_datasetversion` and `created_by_id` → `accounts_user`, all
  `PROTECT`. Referenced by `datasets_datasetitem.version_id` and
  `experiments_experimentrun.data_version_id`, both `PROTECT`.
- **Indexes** `created_at`, and one per foreign key.
- **Append-only trigger** `trg_datasetversion_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row). The reverse of `datasets/0003_registry` refuses while
  a version exists.
- **Personal data** none: hashes and counts.
- **Written by** datasets: `register_files`, which refuses a folder whose bytes
  differ from the registered version, a folder registered as another version,
  a folder under a `results/` folder, and items (`content_sha256`) the project
  already registered under another name or version; `restore_version`, which
  checks the record's hashes first and restores only the project's versions;
  `cut_version` (`dataset_versions_create`, ADR-0029: source `annotation`, the
  next number of the dataset, the newest version as `parent`, under the
  dataset's row lock, with `dataset_version.created`; 422 `dataset_empty`,
  `dataset_leakage` and `dataset_too_large` (over 20,000 communications), 409
  `task_not_closed`). Insert only.
- **Read by** datasets selectors: `versions_of` (`dataset_versions_list`),
  `version_or_404` (`dataset_versions_get`, with the manifest, counts and
  checksums), `file_versions` (`manage.py dataset_verify`, which hashes each
  folder again), `version_record` (a run's export), `newest_version` (a cut's
  parent), `version_numbered` (`manage.py dataset_export`).

### `datasets_datasetitem`

One labelled item of a dataset version: its key in the source, its split and
label, and the hash of its text, never the text (ADR-0028).

Model `datasets.DatasetItem` · created by `datasets/0003_registry`, with its
trigger · scoped through its version's dataset · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key; an import keeps it |
| `created_at` | timestamptz | no | insert time | When the item was written |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `key` | varchar(100) | no | — | The item's id in its source: `wts-001`, or a communication's id (4.1; a multichannel version's text, 4.9); unique per version |
| `split` | varchar(8) | no | — | `train`, `val` or `test`; a multichannel case's texts share their case's |
| `label` | varchar(16) | no | — | `INTERESTED`, `UNCERTAIN` or `DISENGAGED`; a multichannel text's own label, blank when no communication-scoped example gives one (4.9) |
| `scenario` | varchar(32) | no | `''` | One of the benchmark's eight scenarios, or blank |
| `style` | varchar(32) | no | `''` | `terse`, `hinglish_roman` and the like, or blank; the frozen benchmark names none |
| `channel` | varchar(16) | no | `''` | Blank when the source names none, as the frozen benchmark's files do |
| `case_key` | varchar(100) | no | `''` | Groups the texts of one multichannel case (the file's `case`; in a cut version the case's key, `<effective customer>/<campaign>/<window>`); blank otherwise |
| `case_label` | varchar(16) | no | `''` | A multichannel text's case's label (4.9, `datasets/0007`); blank otherwise |
| `order` | smallint | no | 0 | A multichannel text's place in its case's time order, from 1 (4.9, `datasets/0007`); 0 otherwise |
| `group_key` | varchar(100) | no | `''` | What must not straddle two splits: a customer (`customer:<effective customer id>` in a cut version), or a case; blank for an item that stands alone |
| `text_sha256` | varchar(64) | no | — | SHA-256 of the item's text in UTF-8, as ingest hashes a transcript. In a cut version, the text as stored: for a communication stored masked, the masked text's hash, which an export writes |
| `communication_id` | uuid | yes | null | The communication, for annotated versions (4.1) |
| `example_id` | uuid | yes | null | The labelled example, for annotated versions (4.1) |
| `version_id` | uuid | no | — | The version |

- **Primary key** `datasets_datasetitem_pkey` (`id`).
- **Unique** `uniq_datasetitem_version_key` (`version_id`, `key`).
- **Checks** `ck_datasetitem_split`; `ck_datasetitem_label` (the vocabulary
  above, or blank on a row with a `case_key`: a case's text may have no label of its
  own; `datasets/0007`); `ck_datasetitem_case_label` (blank, or a label on a row with
  a `case_key`); `datasets_datasetitem_order_check` (`>= 0`).
- **Foreign keys** `version_id` → `datasets_datasetversion`, `communication_id`
  → `communications_communication` and `example_id` →
  `datasets_labeledexample`, all `PROTECT`.
- **Indexes** `datasets_item_version_split` (`version_id`, `split`),
  `created_at`, and one per foreign key.
- **Append-only trigger** `trg_datasetitem_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Personal data** none: the text's hash, never the text.
- **Written by** datasets: `register_files`, `restore_version` and `cut_version`,
  with their version (a multichannel cut writes one row per text of each case, the
  case's example as each text's `example_id`; 4.9). Insert only. `datasets/0007` added
  `case_label` and `order` by `ADD COLUMN ... DEFAULT`, which writes no row version.
- **Read by** datasets selectors: `items_of` (a run's export), `history_splits`
  (each key's split in the newest earlier version of the dataset holding it: a new
  version's pins), `registered_test_hashes` (every test item of a version the
  organization may read: a copy is pinned to test, and the leakage check),
  `export_rows` (`manage.py dataset_export`, with each communication's text and
  origin stamp).

### `experiments_experimentrun`

One research run (ADR-0028): what was scored, on which dataset version, with
which model, policy, config and commit, and the metrics with each item's row. A
run is evidence: the table is append-only. With `org_id` null a run is the
project's (the benchmark is synthetic and its numbers belong to the project);
with an `org_id` it is that organization's alone.

Model `experiments.ExperimentRun` · created by `experiments/0001_initial`;
`0002_run_provenance` adds the provenance columns and marks Phase 1's test-split
runs as reproductions; `0003_run_append_only` adds the trigger · project or
org-scoped (`core.models.ProjectOrOrgModel`) · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key; an export and an import keep it |
| `created_at` | timestamptz | no | insert time | When the run was recorded; an import keeps it |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `name` | varchar(120) | no | — | The config's name, or `eval`'s `--name` |
| `kind` | varchar(16) | no | `'eval'` | `eval`, `train`, `calibrate`, `threshold` or `fusion`; Phase 1's rows are `eval` |
| `purpose` | varchar(16) | no | `'selection'` | `selection` (train and val), `final` (the configuration's first look at the test split) or `reproduction` (a repeat of it); Phase 1's test-split rows are reproductions |
| `model_name` | varchar(64) | no | — | Scorer name, a readable label |
| `model_version` | varchar(100) | no | — | Scorer version, a readable label |
| `prompt_style` | varchar(32) | no | `''` | Prompt style, `''` for none |
| `dataset` | varchar(64) | no | `'synthetic'` | Dataset name, a readable label: `wts-synthetic` from 4.0 |
| `dataset_version` | varchar(32) | no | — | Dataset version number, a readable label |
| `split` | varchar(16) | no | — | `train`, `val` or `test` |
| `params` | jsonb | no | `{}` | Policy thresholds used: `threshold`, `review_low`, `review_high` |
| `metrics` | jsonb | no | `{}` | Summary: item count, accuracy, macro F1, confusion matrix, false stops and false continues with their rates (over the gold INTERESTED and DISENGAGED items), review rate, accuracy per scenario and per style, `intervals` (Wilson for accuracy and the rates, a seeded percentile bootstrap for macro F1, each with its `n`), and the misclassified items by id. A `calibrate` run adds `calibration` (ADR-0031); a `threshold` run adds `threshold` (ADR-0033): its `stage` (`selection` on val, `test` on test), settings, seed, score kind and the calibration's numbers it read, `source_run_id` and `source_config_key` (the val run a selection read, and that run's configuration key as checked when it was recorded), counts, and each chosen threshold or band by cost ratio, review cost and objective with its figures (loss with a bootstrap interval, false stops, false continues, reviews, rates with Wilson intervals, what the guards decided, gold-UNCERTAIN items forced); on test also `comparisons` (the paired difference in loss against the accuracy-chosen policy, with its interval and verdict). A `fusion` run (slice 4.9) holds `fusion` alone: its `stage`, settings (costs, band, `within_channel` `latest`, `review_on_conflict` true, channels, the seven patterns, the weight grid and the regularization values), seed, resamples, score kind and calibration, counts by split, `texts` (each scored text's key, case, split, channel, order, labels, raw score and guard; no text), `choices` (`weighted`'s weights with their val loss and ties; `learned`'s status, chosen `C`, numbers as `config.learned` stores them with `fitted_by` the selection run's id, val loss, `fit_rows` (the train rows fitted on by label: those that reach rule 4) and every candidate C with its numbers and loss or its refusal, or `not_run` with its reason), `figures` per method and pattern (and `all`): rows, cases, normalized loss over the stop-or-continue rows, the action accuracy with its `interval` (`wilson` per pattern, `case_bootstrap` over every pattern: a percentile bootstrap over cases, its `n` the cases), false stops, false continues, reviews, UNCERTAIN cases forced, `rows` per case, pattern and method, on test `comparisons` (each method minus `average`, with a bootstrap interval over cases and its verdict) and `selection_run_id` |
| `rows` | jsonb | no | `[]` | One entry per item: id, scenario, style, expected, predicted, score, guard. No text. A `threshold` selection run's rows are its source run's, row for row. A `fusion` run's are empty: its rows are in its block |
| `config_path` | varchar(255) | no | `''` | The config file, relative to the repository (`experiments/benchmark/phase1-parity.toml`); `''` for a run `eval` saved |
| `config_sha256` | varchar(64) | no | `''` | SHA-256 of the config file's bytes |
| `config` | jsonb | no | `{}` | The config as parsed |
| `config_key` | varchar(64) | no | `''` | SHA-256 of what defines the scores, and the dataset version: the kind; the model's name, version, prompt style and behaviour (the pinned artifact's revision and the prompt's template, or the hash of the baseline's training lines and its hyperparameters); the pipeline's guards (order, scores, the hash of their patterns and word lists); the policy; the dataset version (name, number, content hash). Split, purpose, seed and time are left out, so a configuration's val and test runs share it |
| `method_key` | varchar(64) | no | `''` | The same as `config_key` without the dataset version: the same method on the same test items meets it under any dataset |
| `split_sha256` | varchar(64) | no | `''` | SHA-256 of the items of the split the run read: each one's text hash and label, sorted, so a copy under other keys or another dataset hashes the same |
| `commit` | varchar(40) | no | `''` | `git rev-parse HEAD` when the run started |
| `dirty` | boolean | yes | null | Whether the tree had changes (run exports aside); null when not recorded |
| `data_version_id` | uuid | yes | null | The dataset version read; null for Phase 1's rows |
| `data_sha256` | varchar(64) | no | `''` | The version's `content_sha256` as verified when the run read the files |
| `registered_model_id` | uuid | yes | null | The model version scored |
| `selected_by_id` | uuid | yes | null | For a final run, the val run of its configuration it follows (for a `threshold` final run, the `threshold` selection run whose frozen values it scores test with); a reproduction names the same one |
| `seed` | bigint | yes | null | The run's seed (the macro-F1 bootstrap's for an `eval` run); a config's is 0 to 2^32 - 1 from 4.9 |
| `environment` | jsonb | no | `{}` | Python, the platform, the machine's CPU, the device, the versions of the packages that can move a number, and `code_fingerprint`: the git tree hashes at HEAD of `apps/api/src/intentguard/scoring` and `.../domain` (null where the checkout holds none). No host name |
| `duration_ms` | integer | yes | null | How long scoring took |
| `artifacts` | jsonb | no | `{}` | What the run wrote: `export`, its JSON export's path under `experiments/`. A `train` run (4.3, ADR-0031) adds `training` (rung, family, seed, items, label counts, the keys of the train items a guard left out, steps, pairs, losses, seconds, base model, and for an encoder the SHA-256 of the head's numbers and of the tuned encoder's state), `probe` when probed, and with `--register` `bundle_sha256` (the bundle as built and verified), `bundle_size`, `bundle_file` (`var/artifacts/<sha256>.zip`) and `checks` (parity, quantization with the CPU that gated it, the ONNX opset and precision). A `train` run the probe refused has no rows, and its `metrics` hold only `not_run`, the probe's figures |
| `reproduced` | boolean | yes | null | For a reproduction, whether its rows equal the final run's |
| `created_by_id` | uuid | yes | null | Who ran it; the command line leaves it null |
| `org_id` | uuid | yes | null | Null for a project run; otherwise the owning organization |

- **Primary key** `experiments_experimentrun_pkey` (`id`).
- **Checks** `ck_experimentrun_kind` and `ck_experimentrun_purpose` (the
  vocabularies above); `ck_experimentrun_test_split` (a `test` run is `final`
  or `reproduction`); `ck_experimentrun_split_purpose` (`purpose = 'selection'
  OR split = 'test'`: final and reproduction runs read nothing else);
  `ck_experimentrun_final` (a final run names its data version, its selection
  run, its config, both keys and its split hash, and a commit with `dirty IS
  FALSE`, so a run `eval` saved or a dirty tree can never make one);
  `ck_experimentrun_reproduced` (only a reproduction records whether it
  matched); `experiments_experimentrun_duration_ms_check` (`>= 0`).
- **Unique** two partial unique indexes `WHERE purpose = 'final'`, both `NULLS
  NOT DISTINCT` so that the project (org null) counts as one owner:
  `uniq_experimentrun_final` on (`org_id`, `data_version_id`, `config_key`), one
  first look per owner at a version's test split per configuration; and
  `uniq_experimentrun_final_items` on (`org_id`, `split_sha256`, `method_key`),
  one first look per owner and method at the same test items under any dataset.
  They are indexes, not table constraints.
- **Foreign keys** `org_id` → `orgs_organization`, `data_version_id` →
  `datasets_datasetversion`, `registered_model_id` →
  `modelregistry_modelversion`, `selected_by_id` → `experiments_experimentrun`
  and `created_by_id` → `accounts_user`, all `PROTECT`.
- **Indexes** `experiments_model_n_889854_idx` (`model_name`, `split`,
  `created_at DESC`), `created_at`, and one per foreign key.
- **Append-only trigger** `trg_experimentrun_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row). The reverse of `0003_run_append_only` refuses while a
  run exists, and that of `0002_run_provenance` while a run carries provenance.
- **Personal data** none: item keys, labels, scores and hashes.
- **Written by** experiments: `record_run`, through `run_config` (`manage.py
  run_experiment`, which also writes the run's export, and holds a session
  advisory lock on the test items and method while a test entry scores) and
  `manage.py eval --save` (selection runs only); `import_run` (`manage.py
  import_runs`). Both meet `experiments.services.rules.check_rules`; an import
  also has its figures computed again from its rows (a `threshold` run's block
  too, a test run's from what its selection froze). Insert only.
- **Read by** experiments selectors: `runs_visible_to`
  (`experiment_runs_list`, filters `name`, `kind`, `split`, `purpose`, `model`,
  newest first), `run_or_404` (`experiment_runs_get`, with the rows), both
  `research.manage` and session only, with `test_looks` annotated (the owner's
  final and reproduction runs on the run's dataset version); `final_run`,
  `final_for_items` and `selection_run` (the test-split rules; a selection run
  is clean); `project_runs` (`manage.py export_runs`).

## Communications

### `communications_communication`

One customer communication: a call transcript today. Stored once per
submission, with its raw object and its scoring job. Retention purges the
text, the evidence text and the raw object and keeps the rest (ADR-0024);
masking stores the text with phones and emails replaced.

Model `communications.Communication` · created by
`communications/0001_initial`, `event_date_only` added by
`communications/0003_event_date_only`, `origin` by
`communications/0007_communication_origin`, `requested_model_version_id` by
`communications/0008_requested_model_version`, `ix_comm_unscored_recent` by
`communications/0010_unscored_recent` and `ix_comm_unguarded_recent` by
`communications/0011_unguarded_recent` (indexes only), `guard_set` by
`communications/0017_communication_guard_set`, row security by
`communications/0018_rls_pilot`, its policy's expression by
`communications/0019_rls_pilot_estimate` · org-scoped

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was received; retention counts from here |
| `updated_at` | timestamptz | no | each save | Last change |
| `channel` | varchar(16) | no | `'call'` | `call`, `email`, `chat` or `form` |
| `interaction_ref` | varchar(200) | no | `''` | The integrator's own reference, trimmed; unique per organization and channel when not empty. An email's, unless the submission gave one, is `msgid:` and the first 32 hex digits of the SHA-256 of its sender's address and its Message-ID (ADR-0034): a resent email is a replay, two senders' emails sharing an id are not, and the reference holds no address |
| `idempotency_key` | varchar(128) | no | — | The client's `idempotency_key`, or `derived:` followed by the SHA-256 of channel, customer id, campaign id and text hash |
| `event_time` | timestamptz | no | — | When it happened: the submitted `event_time` (read as UTC without an offset), a `date_of_call` as midnight UTC, or the time of ingest |
| `source` | varchar(16) | no | `'api'` | `ui` (a session user), `api` (an API key) or `batch` (Phase 3) |
| `text` | text | yes | — | The transcript, masked when the organization masked at receipt; null once retention purged it. An empty transcript is refused, so null always means purged. An email's is its reply (with `Subject: <subject>` first unless the subject is a reply's or a forward's), a form's its questions and answers as `Agent:` and `Customer:` turns (ADR-0034) |
| `text_sha256` | varchar(64) | no | — | SHA-256 hex of the submitted text (the original, even when the stored text is masked, so a resubmission dedupes); kept after the purge |
| `text_chars` | integer | no | `0` | Length of the stored text in characters (of the masked text when masked); kept after the purge |
| `raw_object_key` | varchar(512) | no | `''` | Key of the raw object in object storage, `orgs/<org id>/communications/<id>/raw.txt`; `''` after the purge (the key moves to `raw_object_pending_delete` until the object is gone). An email's raw object is its stored text, never the `.eml` file (ADR-0034) |
| `raw_filename` | varchar(255) | no | `''` | Uploaded file name; `''` for JSON submissions and after the purge (a filename can carry a name) |
| `raw_content_type` | varchar(100) | no | `''` | Content type of the raw object; `text/plain` for JSON submissions |
| `raw_size` | integer | no | `0` | Size of the raw object in bytes (of the masked bytes when masked); kept after the purge |
| `evidence_text` | jsonb | no | `{}` | The text of this communication's assessments' evidence, keyed by assessment id, and of its shadow assessments' under `shadow:<id>` (ADR-0032): `{"excerpt": …, "quotes": [one per cue, in cue order]}`. The one mutable home of quoted transcript text; `{}` once purged. Added by `communications/0004_retention_and_masking` |
| `text_purged_at` | timestamptz | yes | null | When retention emptied `text` and `evidence_text`; null while the text is stored. Added by `communications/0004` |
| `raw_object_pending_delete` | varchar(512) | no | `''` | The raw object's key between the purge transaction and the delete that follows it; a key left here means the delete failed and the next run retries it. Added by `communications/0004` |
| `masked` | boolean | no | `false` | Stored with phones and emails replaced by `[phone]` and `[email]` (the organization's `mask_pii` at receipt); `text_sha256` is still the original's. Added by `communications/0004` |
| `requested_model` | varchar(64) | no | `''` | Name of the model that scores it, as ingest resolved it: the requested one, else the campaign's current policy's, else the default |
| `requested_model_version_id` | uuid | yes | null | The model version ingest settled (ADR-0030): the request's model, else the campaign's current policy's, else the default, as it was active then. The worker scores with exactly this version, and fails the job when it is no longer active (`ModelVersionInactiveError`) or is neither the organization's nor the project's (`ModelVersionNotVisibleError`). Null for rows ingested before `communications/0008` (`ADD COLUMN`, no backfill), which resolve `requested_model` by name. `0008`'s reverse is refused while a communication still to be scored (`pending` or `failed`) holds one |
| `requested_prompt_style` | varchar(32) | no | `''` | Requested prompt style; `''` means the model's default |
| `guard_set` | varchar(16) | no | `'v1'` | The guard set this communication is read with (ADR-0037): `v1`, the English rules, or `v2`, which adds the Hindi ones. Settled at ingest from `GUARD_SET` and written once (`ingestion.ingest`, in the `INSERT`), as `requested_model_version` is; the table is mutable but nothing updates this column. The worker, a shadow job, the guard retry of a communication that failed unguarded and a provider batch read this name through `core.guards.guards_named`, never their own process's setting, so a rollout whose api and workers disagree decides each communication by the set that routed it (the queue it was put on). Added by `communications/0017_communication_guard_set` with `ADD COLUMN ... DEFAULT 'v1'` (a database default, no row rewritten): rows from before it were read by `v1`. No CHECK on the name. The reverse is refused while a row names another set. `communications_assessment.guard_set` records the set that read each assessment |
| `metadata` | jsonb | no | `{}` | Free-form object sent with a JSON submission, returned as sent. A `.eml`'s is `{"email": {"attachments": n, "quoted_lines": k}}` (`k`: the body's lines the reply left out) and a form's `{"form": {"rating": r, "max_rating": m, "answers": k}}`, numbers only (ADR-0034); the API shows them as `email_attachments`, `email_quoted_lines`, `form_rating` and `form_max_rating` |
| `status` | varchar(16) | no | `'pending'` | `pending`, then `scored`, `failed` (after the last retry) or `skipped` (text purged before scoring) |
| `error` | varchar(500) | no | `''` | Why scoring failed or was skipped. A database error is stored as its type, SQLSTATE and constraint only (`worker.tasks.safe_error`), any other as `Type: message` cut to 200 characters; `text purged by retention` when skipped; from 4.8 a failure whose opt-out guard could not run either starts with the fixed code `unguarded: ` (the cutoff sweep runs the guard again, then clears the code or scores the opt-out) |
| `scored_at` | timestamptz | yes | null | When scoring succeeded |
| `campaign_id` | uuid | no | — | The campaign |
| `customer_id` | uuid | no | — | The customer |
| `org_id` | uuid | no | — | Owning organization |
| `event_date_only` | boolean | no | `false` | The source gave a date of call without a time; the web shows the date alone |
| `batch_id` | uuid | yes | null | The batch whose record created it (ADR-0025); null for a single upload. Added by `communications/0005_batches` |
| `origin` | varchar(16) | no | `'real'` | `real` or `synthetic`: the organization's `data_origin` when the communication was ingested, stamped once by `ingest` and never changed (ADR-0029). Labelled examples take their origin from it; a dataset version's consent rule and `manage.py dataset_export` read it, never the organization's flag, which can be flipped later. `communications/0007` stamped the rows already stored with their organization's flag then |

- **Primary key** `communications_communication_pkey` (`id`).
- **Unique** `uniq_communication_org_idempotency` (`org_id`,
  `idempotency_key`), and `uniq_communication_org_channel_ref` (`org_id`,
  `channel`, `interaction_ref`) `WHERE interaction_ref <> ''`. The second is
  a partial unique index, so it is not in `pg_constraint`, but a violation
  reports its name as the constraint.
- **Check** `communications_communication_text_chars_check`,
  `communications_communication_raw_size_check` (`>= 0`), `ck_communication_origin`
  (`real` or `synthetic`).
- **Foreign keys** `org_id` → `orgs_organization`, `customer_id` →
  `customers_customer`, `campaign_id` → `catalog_campaign`, `batch_id` →
  `communications_batch` and `requested_model_version_id` →
  `modelregistry_modelversion`, all `PROTECT`. Referenced by
  `communications_assessment`, `communications_batchrecord` and
  `datasets_datasetitem` (4.1) with `PROTECT`.
- **Indexes** `communicati_org_id_19b909_idx` (`org_id`, `customer_id`,
  `created_at DESC`), `communicati_org_id_96ddcd_idx` (`org_id`,
  `campaign_id`, `status`), `event_time`, `created_at`, `batch_id`,
  `requested_model_version_id`, and the
  partial `ix_comm_batch_pending` (`batch_id`) `WHERE batch_id IS NOT NULL AND
  status = 'pending'`, which the batch finisher probes, and from `0010` the partial
  `ix_comm_unscored_recent` (`created_at`, `id`) `WHERE status IN ('failed',
  'skipped')`, which the `close_windows` backstop reads in keyset order
  (`decisions.selectors.unattended_unscored`), and from `0011` the partial
  `ix_comm_unguarded_recent` (`created_at`, `id`) `WHERE status = 'failed' AND error LIKE
  'unguarded: %'`, which the sweep's guard retry reads
  (`communications.selectors.unguarded_recent`).
- **Row security** (ADR-0039, `communications/0018_rls_pilot`; reverse: the policy
  dropped, `NO FORCE`, `DISABLE`). The table has `ROW LEVEL SECURITY` enabled and
  forced, and one policy, `tenant`, permissive, for every command and every role:
  `USING (org_id = (SELECT intentguard_org()) OR (SELECT intentguard_scope() =
  'system'))`, with the same expression as `WITH CHECK`
  (`communications/0019_rls_pilot_estimate`, an `ALTER POLICY`; reverse: the
  expression `0018` wrote, `... OR (SELECT intentguard_scope()) = 'system'`). The
  two forms are true for the same rows; they differ in what the planner expects.
  It cannot see into a scalar subquery: compared with a constant outside it, the
  system arm was taken for 1 row in 200, which made every scan of the table look
  about fifty times smaller than it is on the dev database and tipped the plans
  above it; as a boolean subquery it is taken for 1 in 2.
  `apps/api/tests/integration/test_rls_estimate.py` holds the estimate for an
  organization's rows within five times the count (3,000 rows among forty other
  organizations: 88 under `0018`'s form, which fails it, and 1,537 now). A session
  in an
  organization's scope reads, inserts, updates, deletes and locks that
  organization's rows only; in system scope every row; in `auth` scope or none, no
  row. A row that names another organization, or one moved to another, is refused
  (SQLSTATE `42501`, `new row violates row-level security policy for table
  "communications_communication"`); an UPDATE or DELETE of a row the scope does not
  see changes nothing, and a row lock (`FOR UPDATE`, `FOR NO KEY UPDATE`, `SKIP
  LOCKED`) takes only rows the scope sees. `COPY ... FROM` into the table is refused
  for every role the policy binds (`0A000`), and a dump of it needs a superuser or a
  role with BYPASSRLS. The scalar subqueries run each function once per statement.
  It is the pilot table of slice 5.1a: every ingest, scoring, list and maintenance
  path touches it. `apps/api/tests/integration/test_rls_pilot.py` shows each case
  through an unfiltered manager, as the owner and as the runtime role.
- **Personal data and text** `text` and the raw object hold the transcript;
  `metadata`, `interaction_ref` and `raw_filename` hold whatever the
  integrator sent.
- **Replays** a submission with a stored `idempotency_key`, the same
  `interaction_ref` on the channel, or the same derived key returns the
  stored row (HTTP 200) and writes nothing. Replays are looked up before the
  checks on state that may have changed, so a paused campaign, an archived
  product or a stricter validation policy never refuses one. A concurrent
  duplicate that loses the race on either unique key also gets the stored
  row: `ingest` catches the two constraints by name.
- **Raw object** written inside the insert transaction and deleted again if
  the transaction fails. A process that dies between the write and the commit
  can leave one object without a row; that is accepted.
- **Written by** communications: `ingest` (`communications_create`,
  `communications_upload`, batch records; the row, the raw object and the
  scoring job in one transaction; it settles `requested_model` and
  `requested_model_version_id` once, never changed after), `mark_scored` (from the worker's `process_communication`,
  under the row lock), `mark_skipped` (from `process_communication`: at
  once when the text was purged before the job ran, or under the row lock
  when a purge commits while the model runs), `mark_failed` (the worker,
  after the last retry; it never overwrites `scored`), `record_assessment`
  (`evidence_text[assessment id]`, under the row lock), `file_evidence` (a shadow
  job's `evidence_text["shadow:<id>"]`, one `||` UPDATE that matches only while
  `text` is there and leaves `updated_at`, which a batch's `completed_at` reads; the
  row lock it takes lasts until the job's write commits, and the purge passes the row
  by for that run) and `purge_expired`
  (`communications.retention`: the nightly `purge_expired_text` job and
  `manage.py purge_expired`; per organization, batches of 500 rows received
  before `now - retention_days` with `text_purged_at` null, selected `FOR
  UPDATE SKIP LOCKED`; one transaction per batch sets `text` to null,
  `evidence_text` to `{}`, `raw_object_pending_delete` to the key,
  `raw_object_key` and `raw_filename` to `''` and `text_purged_at`, with one
  `retention.purged` event; the objects are deleted after the commit and each
  key cleared, a failed delete leaving its key for the next run). Each batch
  sends `communications.services.text_purged` in its transaction with
  `send_robust`, and the datasets slice makes the open and disputed annotation
  items of those communications `unavailable`. Each receiver connected through
  `connect_purge_receiver` runs in a savepoint of its own, so one that fails (a
  database error included) takes back only its own writes; a savepoint the
  purge holds around them all is rolled back, with every receiver's writes,
  only when a receiver connected otherwise fails. Each failure is logged by the
  receiver's name and exception type, and the purge goes on (ADR-0029). The worker
  re-reads `text` under the row lock, so a purge that commits while a model
  runs leaves the communication `skipped` with no assessment or decision. An
  annotation or adjudication locks the communication `FOR NO KEY UPDATE` before
  its item, so the purge skips it for that run instead of deadlocking.
- **Read by** communications selectors (`communications_list`,
  `communications_get`, and the replay lookups by key and by reference),
  decisions (`communication_detail`), the dashboard's counts and activity,
  and the worker (`process_communication`, which reads `requested_model_version`
  and scores with it).

### `communications_assessment`

One model's output for one communication: label, score, guard and evidence.
Append-only.

Model `communications.Assessment` · created by `communications/0001_initial`,
trigger by `communications/0002_assessment_append_only`, `guard_set` added by
`communications/0016_assessment_guard_set` · org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was scored |
| `updated_at` | timestamptz | no | insert time | Set at insert from Django's own read of the clock, microseconds after `created_at`; the trigger keeps it from changing |
| `prompt_style` | varchar(32) | no | `''` | Prompt style used; `''` for scorers without one |
| `scored_scope` | varchar(16) | no | — | `customer` (the customer's turns) or `whole` (the whole dialogue, when no customer turn was found) |
| `label` | varchar(16) | no | — | `INTERESTED`, `UNCERTAIN` or `DISENGAGED`, from the policy band (on the score its `score_kind` names; on the raw score when a calibrated policy met a version with no calibration, whose decision then goes to review), or from a guard |
| `score` | double | no | — | Interest score from 0 to 1 after the guards; higher means more interested |
| `calibrated_score` | double | yes | null | The model's `score` calibrated (ADR-0031): written whenever the scoring version has a calibration for the prompt style it scored with; null for a guard's score, which is never calibrated, and when there is none. The column came with `communications/0001_initial` and was never written before slice 4.3 |
| `guard` | varchar(16) | no | `''` | `opt_out` or `bare_reply` when a deterministic guard fired (ADR-0012), else `''` |
| `guard_set` | varchar(16) | no | `'v1'` | The guard set that read the text (ADR-0037): `v1`, the English rules, or `v2`, which adds the Hindi opt-out patterns, Hindi bare replies and words counted in any script. Added by `communications/0016_assessment_guard_set` with `ADD COLUMN ... DEFAULT 'v1'` (a database default, so no row was rewritten and the append-only trigger never fired): every row from before it was read by `v1`, and there is no backfill. No CHECK on the name: a later set needs no migration. Set by `communications.services.record_assessment` from the pipeline's result (`AssessmentResult.guard_set`), which takes it from the set the communication was settled with at ingest (`communications_communication.guard_set`) |
| `insufficient_signal` | boolean | no | `false` | A bare reply: the model was not called |
| `opt_out_detected` | boolean | no | `false` | An explicit opt-out was found |
| `evidence` | jsonb | no | `{}` | Model field `evidence_structure` (schema 2, ADR-0024): verdict, guard, prompt, and each cue's word, speaker and strength, and `cues_skipped: true` (written only when set, ADR-0037) when no cue list was built because the call is Hindi or code-mixed and the cues are English words; the quotes and the excerpt live in the communication's `evidence_text` under this row's id, and `Assessment.evidence` joins the two (redacted once purged). Rows written before 2.8 hold `schema_version` 1 with the quotes and excerpt inside |
| `latency_ms` | integer | no | `0` | Scoring time in milliseconds |
| `model_version_id` | uuid | no | — | The model version that scored it |
| `org_id` | uuid | no | — | Owning organization |
| `policy_id` | uuid | no | — | The policy version whose band set the label |
| `communication_id` | uuid | no | — | The communication |

- **Primary key** `communications_assessment_pkey` (`id`).
- **Check** `communications_assessment_latency_ms_check` (`latency_ms >= 0`).
- **Foreign keys** `org_id` → `orgs_organization`, `communication_id` →
  `communications_communication`, `model_version_id` →
  `modelregistry_modelversion` and `policy_id` → `catalog_policy`, all
  `PROTECT`. Referenced by `decisions_decisioninput` and
  `communications_shadowassessment` (`primary_id`) with `PROTECT`.
- **Indexes** `communicati_org_id_a9b24d_idx` (`org_id`,
  `communication_id`, `created_at DESC`), and one per foreign key.
- **Append-only trigger** `trg_assessment_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Transcript text** none from schema 2: the quotes and the excerpt are in
  `communications_communication.evidence_text`, which the retention purge
  empties. Schema-1 rows written before 2.8 still quote the transcript here;
  no production data exists, and a local database is reset with `just reset`
  (09, question 13).
- **Written by** communications: `record_assessment`, called by
  `decisions.services.process_communication` in the worker's write
  transaction, with the decision and the communication's status. Insert
  only.
- **Read by** communications selectors (`assessments_list`, the latest
  assessment and label per communication), decisions (`communication_detail`)
  and the dashboard's score distribution.

### `communications_shadowassessment`

Another model version's output for a communication the active model already scored
(ADR-0032): what a shadow rule's job wrote. Append-only. No decision reads it:
`decisions_decisioninput.assessment_id` points at `communications_assessment` only,
and every reader of assessments reads that table alone.

Model `communications.ShadowAssessment` · created, with its trigger, by
`communications/0009_shadow` (a new table: no existing row changed; the reverse is
refused while a row exists), `guard_set` added by `communications/0016_assessment_guard_set`
· org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key; its evidence text is under `shadow:<id>` in the communication's `evidence_text` |
| `created_at` | timestamptz | no | insert time | When the shadow job wrote it |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `prompt_style` | varchar(32) | no | `''` | The style the shadowed model scored with; `''` for one that takes none |
| `scored_scope` | varchar(16) | no | — | As an assessment's |
| `label` | varchar(16) | no | — | `INTERESTED`, `UNCERTAIN` or `DISENGAGED`: the shadowed model's score through the band of `policy_id`, or a guard's (ADR-0012) |
| `score` | double | no | — | The shadowed model's score after the guards, on its raw scale |
| `calibrated_score` | double | yes | null | Its calibration's value when the shadowed version has one for the style; null for a guard's score |
| `score_kind` | varchar(16) | no | `'raw'` | The score the label read: `calibrated` only when the policy reads calibrated scores and the version has a calibration for the style |
| `calibration_missing` | boolean | no | `false` | The policy reads calibrated scores and the version has none for the style: the label is the raw score's, and a decision would have gone to review |
| `guard` | varchar(16) | no | `''` | `opt_out` or `bare_reply` when a guard fired |
| `guard_set` | varchar(16) | no | `'v1'` | The guard set that read the text, as an assessment's (ADR-0037); added by `communications/0016_assessment_guard_set` with `ADD COLUMN ... DEFAULT 'v1'`, no backfill |
| `insufficient_signal` | boolean | no | `false` | A bare reply |
| `opt_out_detected` | boolean | no | `false` | An explicit opt-out |
| `evidence` | jsonb | no | `{}` | Model field `evidence_structure`: the structure only (schema 2, and `cues_skipped` as an assessment's); the quotes and the excerpt live in the communication's `evidence_text` under `shadow:<id>`, and `ShadowAssessment.evidence` joins the two (redacted once purged) |
| `latency_ms` | integer | no | `0` | Scoring time in milliseconds |
| `communication_id` | uuid | no | — | The communication |
| `model_version_id` | uuid | no | — | The shadowed version (the organization's or the project's) |
| `policy_id` | uuid | no | — | The policy version whose band made the label: the one the decision read (`primary_id`'s) |
| `primary_id` | uuid | no | — | The assessment it shadows, the one the decision read |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `communications_shadowassessment_pkey` (`id`).
- **Unique** `uniq_shadowassessment_model_style` (`communication_id`,
  `model_version_id`, `prompt_style`): a second run of a job is a no-op.
- **Check** `ck_shadowassessment_label` (the three labels),
  `ck_shadowassessment_score_kind` (`raw` or `calibrated`),
  `communications_shadowassessment_latency_ms_check` (`latency_ms >= 0`).
- **Foreign keys** `org_id` → `orgs_organization`, `communication_id` →
  `communications_communication`, `model_version_id` →
  `modelregistry_modelversion`, `policy_id` → `catalog_policy` and `primary_id` →
  `communications_assessment`, all `PROTECT` (deferred, as Django makes them: checked
  at commit).
- **Indexes** `ix_shadow_org_model_created` (`org_id`, `model_version_id`,
  `created_at DESC`), `created_at`, and one per foreign key.
- **Append-only trigger** `trg_shadowassessment_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Transcript text** none: the quotes and the excerpt are in
  `communications_communication.evidence_text` under `shadow:<id>`, which the
  retention purge empties with the rest (the EC5 canary covers it).
- **Written by** communications: `score_shadow`, the worker's `shadow_score` job
  (queue `shadow`, priority 5, key `shadow:<communication id>:<model version id>`),
  queued by `defer_shadow_jobs` in `process_communication`'s write transaction for
  each model an enabled rule samples the call into. The model runs outside any
  transaction; one short transaction then inserts the row and files its evidence
  text (`file_evidence`, only while the communication's text is there). It takes
  none of the decision path's locks (no turn in the version's queue, no customer,
  no campaign). Insert only.
- **Read by** communications selectors (`shadow_assessments_list`; `shadow_pairs`,
  the comparison's rows: a campaign's calls decided in a period, never a pair of a
  version with itself, optionally one active model's) and the experiments slice's
  comparison (`models_compare`, `models_compare_disagreements`: SQL aggregates over
  those rows, agreement and the confusion over calls no guard decided).

### `communications_batch`

A set of communications submitted together (ADR-0025): JSON records through the
API, a `.jsonl`, `.csv` or `.zip` file, or (3.3) an inbox pickup. Its records
are staged in `communications_batchrecord` and ingested one job each.

Model `communications.Batch` · created by `communications/0005_batches` ·
org-scoped · mutable

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was created; retention counts from here |
| `updated_at` | timestamptz | no | each save | Last change |
| `source` | varchar(16) | no | — | `api` (JSON records), `upload` (a file) or `discovery` (the inbox, 3.3) |
| `format` | varchar(8) | no | — | `json`, `jsonl`, `csv`, `zip` or `txt` |
| `status` | varchar(16) | no | `'open'` | `open` (takes records), `processing` (finalized), `completed` (every record settled and no communication it created pending), `cancelled` (3.1), `expired` (left open past 24 hours) or `failed` (a file that could not be read) |
| `name` | varchar(200) | no | `''` | The caller's label, trimmed |
| `source_name` | varchar(255) | no | `''` | The uploaded or discovered file's name, masked when the organization masks; `''` after the retention window |
| `defaults` | jsonb | no | `{}` | `channel`, `product_code`, `product_id`, `campaign_id`, `model`, `prompt_style` for records that leave them out (the product and campaign only for records naming none of the three); checked at creation |
| `record_count` | integer | no | `0` | Records staged, at most 10,000 |
| `error` | varchar(500) | no | `''` | Why a file could not be read |
| `created_by_id` | uuid | yes | null | The member whose rights the batch's jobs use (`SET_NULL`) |
| `api_key_id` | uuid | yes | null | Or the API key (`SET_NULL`). Both are null for an inbox's batches, whose jobs act as the system actor `discovery` (ADR-0027) |
| `actor_display` | varchar(200) | no | `''` | How the screens name who created it (`discovery` for an inbox's) |
| `finalized_at` | timestamptz | yes | null | When it was closed and its records queued |
| `completed_at` | timestamptz | yes | null | When its last record or communication became final |
| `cancelled_at` | timestamptz | yes | null | When it was cancelled (3.1) |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `communications_batch_pkey` (`id`).
- **Check** `ck_batch_source_vocabulary`, `ck_batch_format_vocabulary`,
  `ck_batch_status_vocabulary`, `communications_batch_record_count_check`
  (`>= 0`).
- **Foreign keys** `org_id` → `orgs_organization` (`PROTECT`),
  `created_by_id` → `accounts_user` and `api_key_id` → `orgs_apikey` (`SET
  NULL`). Referenced by `communications_batchrecord`,
  `communications_communication` and `communications_ingestedfile` with
  `PROTECT`.
- **Indexes** `ix_batch_org_created` (`org_id`, `created_at DESC`),
  `ix_batch_org_status` (`org_id`, `status`), and one per foreign key.
- **Personal data** `source_name` may carry one (a file named after a
  number); `name` is whatever the caller typed. Audit rows label a batch by
  its format only.
- **Written by** communications: `create_batch` (`batches_create`),
  `upload_batch` (`batches_upload`), `add_records` (`batches_records_add`),
  `finalize_batch` (`batches_finalize`; the row locked `FOR NO KEY UPDATE`),
  `finish_batch_if_done` (after every record's outcome and every scoring run
  of its communications, and the minute `sweep_batches` task; under the row
  lock), `sweep_batches` (expires open batches older than 24 hours),
  `purge_expired` (`source_name`), and discovery (3.3): `create_discovered_batch`
  (a file, or a scan's loose `.txt` files, staged and finalized with its
  manifest rows) and `create_unreadable_batch` (a `failed` batch with its
  reason, for a file that could not be read at all).
- **Read by** communications selectors (`batches_list`, `batches_get`,
  progress) and the record jobs.

### `communications_batchrecord`

One staged record of a batch and, once its job ran, its outcome (ADR-0025).
The record's fields, text included, stay in `payload` until the outcome is
final; `failed` and `identity_conflict` keep them for a retry, until the
retention window.

Model `communications.BatchRecord` · created by `communications/0005_batches` ·
org-scoped · mutable

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key; time-ordered, so `(created_at, id)` is file order |
| `created_at` | timestamptz | no | insert time | When it was staged; retention counts from here |
| `updated_at` | timestamptz | no | each save | Last change |
| `position` | integer | no | — | 1-based order in the batch |
| `line` | integer | yes | null | Where it started in its file (a JSONL line; a CSV line counting the header as line 1); null for JSON records and zip members |
| `member` | varchar(255) | no | `''` | A zip member's name, or an inbox `.txt` file's name under the inbox (3.3), masked when the organization masks; `''` after the retention window |
| `payload` | jsonb | yes | null | The record (format v1 fields, `metadata`, and for zip members `filename` and `extract`; for a `.eml` member or inbox file its extracted text, sender, date, Message-ID hash, attachment count and `subject`, never the MIME bytes, ADR-0034) until its outcome is final |
| `outcome` | varchar(20) | no | `'pending'` | `pending`, `created`, `duplicate`, `rejected`, `identity_conflict`, `failed` or `cancelled` |
| `error_code` | varchar(40) | no | `''` | The refusal's code (`invalid_input`, `not_found`, `forbidden`, `identity_conflict`, `failed`, `expired`, `purged`) |
| `errors` | jsonb | no | `[]` | `[{"field", "message"}]`: the fields at fault, never their values |
| `error` | varchar(500) | no | `''` | A safe message; for `failed`, the error's type and, for a database error, SQLSTATE and constraint only |
| `attempts` | integer | no | `0` | The run of the record's job that settled it |
| `finished_at` | timestamptz | yes | null | When the outcome was written |
| `batch_id` | uuid | no | — | The batch |
| `communication_id` | uuid | yes | null | The communication the record created, or the stored one a duplicate repeats |
| `conflict_id` | uuid | yes | null | The identity conflict a refused record was recorded as |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `communications_batchrecord_pkey` (`id`).
- **Unique** `uniq_batchrecord_batch_position` (`batch_id`, `position`), and
  the partial `uniq_batchrecord_creator` (`communication_id`) `WHERE outcome =
  'created'`: one record creates a communication.
- **Check** `ck_batchrecord_outcome_vocabulary`;
  `ck_batchrecord_communication_iff_ingested` (`communication_id` set exactly
  for `created` and `duplicate`);
  `ck_batchrecord_conflict_iff_identity_conflict`;
  `ck_batchrecord_settled_without_payload` (no payload once `created`,
  `duplicate`, `rejected` or `cancelled`); `position`, `line` and `attempts`
  `>= 0`.
- **Foreign keys** `org_id` → `orgs_organization`, `batch_id` →
  `communications_batch`, `communication_id` → `communications_communication`
  and `conflict_id` → `customers_identityconflict`, all `PROTECT`.
- **Indexes** the partial `ix_batchrecord_pending` (`batch_id`) `WHERE outcome
  = 'pending'`, which the batch finisher probes; `ix_batchrecord_outcome`
  (`batch_id`, `outcome`, `position`); the partial `ix_batchrecord_unpurged`
  (`org_id`, `created_at`, `id`) `WHERE payload IS NOT NULL OR member <> ''`,
  the retention purge's scan; one per foreign key.
- **Personal data and text** `payload` holds the transcript and the
  customer's identifiers until the outcome is final (or, for a retryable one,
  the retention window); `member` may carry a number.
- **Written by** communications: `create_batch`, `upload_batch` and
  `add_records` (staged with `bulk_create`, at most 500 rows and about 4 MiB of
  text per statement; records that cannot be read alone staged `rejected`);
  `ingest` (`created`, in the transaction that creates the communication, the
  row claimed `FOR UPDATE OF` itself first); `ingest_record` and
  `mark_record_failed` (every other outcome, from the `ingest_batch_record`
  job); `sweep_batches` (an expired batch's pending records `cancelled`); and
  `purge_expired` (records past the window lose `payload` and `member`, in
  chunks of 500 `FOR UPDATE SKIP LOCKED` with one `retention.purged` event
  each; a pending one is `cancelled` with `purged`).
- **Read by** communications selectors (`batches_records_list`, progress,
  the record jobs).

### `communications_ingestedfile`

The inbox manifest (ADR-0027): one row per version of a file that discovery
saw in an organization's inbox, a version being the file's key and its etag.
A file is read once per version: a scan skips the versions it finds here.

Model `communications.IngestedFile` · created by
`communications/0006_inbox_manifest` · org-scoped · mutable (`name`, by
retention)

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When this version was first seen; retention counts from here |
| `updated_at` | timestamptz | no | each save | Last change |
| `key_sha256` | varchar(64) | no | — | SHA-256 of the object's key, hex: the version's key without the file's name |
| `etag` | varchar(200) | no | — | S3's ETag, or for the local folder the modification time and size (`<mtime_ns hex>-<size hex>`) |
| `name` | varchar(255) | no | `''` | The file's name under the inbox (`2026-11/calls.csv`), masked when the organization masks; `''` after the retention window |
| `size` | bigint | no | — | Bytes, as listed |
| `modified_at` | timestamptz | no | — | When the object arrived or last changed, as listed: S3's `LastModified`, or for a folder the later of the file's modification and status-change times |
| `status` | varchar(16) | no | — | `ingested` (its batch was created), `failed` (it could not be read, or the database refused its batch: its batch is `failed`) or `skipped` (not `.jsonl`, `.csv`, `.zip` or `.txt`, or over 50 MiB: no batch) |
| `reason` | varchar(200) | no | `''` | Why it failed or was skipped; never a value from the file |
| `batch_id` | uuid | yes | null | The batch that holds it (several `.txt` files share one) |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `communications_ingestedfile_pkey` (`id`).
- **Unique** `uniq_ingestedfile_version` (`org_id`, `key_sha256`, `etag`): a
  version is recorded once, and a scan that loses a race to another commits
  nothing for it.
- **Check** `ck_ingestedfile_status_vocabulary`;
  `ck_ingestedfile_batch_unless_skipped` (a batch for `ingested` and
  `failed`, none for `skipped`); `size >= 0`.
- **Foreign keys** `org_id` → `orgs_organization` and `batch_id` →
  `communications_batch`, both `PROTECT`.
- **Indexes** `ix_ingestedfile_org_created` (`org_id`, `created_at DESC`,
  `id DESC`), the files list; the partial `ix_ingestedfile_named` (`org_id`,
  `created_at`, `id`) `WHERE name <> ''`, the retention purge's scan; one per
  foreign key; `created_at`.
- **Personal data** `name` may carry one (a recording named after a
  number). Logs name a file by `key_sha256` only.
- **Written by** communications: `discover` (the `discover_inbox_org` job,
  `manage.py discover_inbox`): `ingested` and `failed` rows in the
  transaction that creates their batch, `skipped` rows a statement per 1,000
  (`ON CONFLICT DO NOTHING`); a scan records at most 10,000 files and queues
  the next; `purge_expired` empties `name` past the window, in
  chunks of 500 `FOR UPDATE SKIP LOCKED` with one `retention.purged` event
  each (`kind` `ingested_files`). The inbox files themselves are deleted
  by the same purge (`kind` `inbox_files`), aged from this row's
  `created_at`; a file never read is aged from its arrival, and only while
  the inbox is off. Files are read and deleted by the key as listed, never
  through the storage API's name cleaning.
- **Read by** discovery (the versions already seen), `inbox_files_list`, and
  the purge (the versions first seen inside the window, kept).

### `communications_llmcall`

One request to an LLM provider, whatever came of it (ADR-0036). It holds no text and
no key. A check that refused a call before it was made (no consent, a revoked
credential, a host off the allowlist, the day's cap) writes none.

Model `communications.LlmCall` · created by `communications/0012_llm_calls` · tenant
(`OrgScopedModel`)

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the call's row was written, after the call; the cap counts these per UTC day |
| `updated_at` | timestamptz | no | each save | Equal to the insert time: rows never change |
| `org_id` | uuid | no | — | The credential's organization |
| `credential_id` | uuid | no | — | The credential it went through |
| `model_version_id` | uuid | yes | null | The `llm` version that scored; null for a credential's test |
| `communication_id` | uuid | yes | null | The communication it scored; null for a credential's test |
| `purpose` | varchar(16) | no | — | `scoring`, `shadow`, `backfill` (a backfill's job, 4.11), `backfill_batch` (one row per request of a provider batch, written in the transaction that records its submission: `communications/0013_backfills` widens `ck_llmcall_purpose`) or `test` |
| `outcome` | varchar(16) | no | — | `ok`, `invalid_output`, `refused` (the model declined), `rate_limited`, `auth`, `timeout` or `error` |
| `status_code` | smallint | yes | null | The provider's HTTP status; null when none came back (a timeout, a connection failure) |
| `input_tokens` | integer | yes | null | Prompt tokens the provider reported |
| `output_tokens` | integer | yes | null | Completion tokens the provider reported |
| `latency_ms` | integer | no | `0` | The request's wall time |

- **Primary key** `communications_llmcall_pkey` (`id`).
- **Check** `ck_llmcall_purpose`, `ck_llmcall_outcome`, `ck_llmcall_subject` (a
  `test` call names no communication and no version; every other names both), and
  `>= 0` on the counts, the status code and the latency.
- **Foreign keys** `org_id` → `orgs_organization`, `credential_id` →
  `orgs_providercredential`, `model_version_id` → `modelregistry_modelversion`,
  `communication_id` → `communications_communication`, all `PROTECT`.
- **Indexes** `ix_llmcall_credential_created` (`credential_id`, `created_at`),
  `ix_llmcall_org_created` (`org_id`, `created_at` DESC), and Django's on each
  foreign key and `created_at`.
- **Append-only** `trg_llmcall_append_only` (`BEFORE UPDATE OR DELETE`,
  `intentguard_forbid_change()`).
- **Written by** communications: `llm.call` (the scoring job and shadow jobs, a
  backfill's jobs included) and `try_credential` (`llm_credentials_test`), one row per
  request made, in its own short transaction after the call; and
  `llm.record_batch_calls` (a provider-batch backfill's submission, when the provider has
  accepted the batch), one `backfill_batch` row per request in the transaction that records the
  batch id and releases the backfill's hold. Until then the requests are held on the backfill
  (`reserved_requests`), under a transaction-level advisory lock of the credential
  (`llm.cap:<id>`), and counted by the cap: this table is append-only, so a row for an upload
  the provider refused could not be taken back.
- **Read by** communications: `cap_used_today` (the cap, before every call and test: the
  day's calls here plus the requests held on backfills, `reserved_today`), `calls_today`
  and `calls_today_by_credential` (`llm_credentials_list`).

### `communications_backfill`

A model version scoring a campaign's past communications in bulk, as shadow
assessments and nothing else (ADR-0036, slice 4.11). It never writes an assessment
that decides, nor a decision. Mutable: its counts, its status and its provider batch
change as it runs. The communications it covers are the campaign's with an event time in
`[range_from, range_to)` and text still present, the oldest `limit` that the version has not
decided itself and has no shadow row for, when it starts, and are written then as its items
(`communications_backfillitem`); `total` is how many that was, fixed from then on.

Model `communications.Backfill` · created by `communications/0013_backfills`, `upload_started_at`
added by `communications/0014_backfill_items`, `reserved_requests` and `reserved_at` by
`communications/0015_backfill_reservation` · tenant (`OrgScopedModel`)

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was started |
| `updated_at` | timestamptz | no | each save | Last change |
| `org_id` | uuid | no | — | The owning organization |
| `model_version_id` | uuid | no | — | The version that scores (the organization's, or the project's) |
| `campaign_id` | uuid | no | — | The campaign whose past it scores |
| `prompt_style` | varchar(32) | no | `''` | The style it scores with (the model's own default when none was given; `''` for a model that takes none, an `llm` version included) |
| `range_from` | timestamptz | no | — | The range's start, inclusive (event time) |
| `range_to` | timestamptz | no | — | The range's end, exclusive; after `range_from` |
| `limit` | integer | no | — | The most communications scored, 1 to 10,000 |
| `mode` | varchar(16) | no | — | `jobs` (one `shadow_score` job per communication) or `provider_batch` (one provider batch) |
| `status` | varchar(16) | no | `'running'` | `running`, `completed`, `cancelled` or `failed` |
| `provider_batch_id` | varchar(200) | no | `''` | The provider's id of its batch once submitted; `''` for a jobs backfill and before a submission |
| `submitting_until` | timestamptz | yes | null | A submission's lease: a worker that died between the claim and the provider's answer is retried after it |
| `upload_started_at` | timestamptz | yes | null | When the batch's requests were reserved against the day's cap and the upload began (cleared when the provider refused it, kept when its outcome is unknown); set with no `provider_batch_id` it means the provider may hold a batch this system does not know, and the backfill settles `failed` as `provider_batch_submit_unknown` |
| `reserved_requests` | integer | no | `0` | The requests of the batch about to be, or being, uploaded, held against the credential's daily cap (`selectors.cap_used_today` adds them to the day's calls): set under the credential's cap lock before the upload, kept by a refused upload for its retry, zeroed when the batch is accepted (the call rows are then written) or the backfill settles or is cancelled without an upload, and left in place when the upload's outcome is unknown (counted for the UTC day of `reserved_at`) |
| `reserved_at` | timestamptz | yes | null | When the hold was made: the UTC day it counts for; null when none is held |
| `submitted_at` | timestamptz | yes | null | When the batch was recorded as submitted |
| `last_polled_at` | timestamptz | yes | null | When the poller last found the batch still running |
| `total` | integer | no | `0` | The communications it covers: its items, written when it started |
| `done` | integer | no | `0` | Items `done` or `skipped`: scored, already scored, covered by a live job or a row, or purged since |
| `failed` | integer | no | `0` | Items `failed` (`done + failed <= total`) |
| `error_code` | varchar(40) | no | `''` | A fixed code for the first failure (`llm_refused`, `provider_batch_item_errored`, ...), or of the batch as a whole; never a provider's words |
| `created_by_id` | uuid | yes | null | The member who started it |
| `completed_at` | timestamptz | yes | null | When nothing was left to settle; a cancelled provider batch keeps it empty until the results of the requests the provider had processed are stored |

- **Primary key** `communications_backfill_pkey` (`id`).
- **Unique** `uniq_backfill_unsettled` (`org_id`, `campaign_id`, `model_version_id`,
  `prompt_style`) where `completed_at IS NULL`: one backfill of a model and style on a
  campaign is unsettled at a time, or what is waiting would be scored, and paid for, twice.
- **Check** `ck_backfill_reserved` (a hold says when), `ck_backfill_mode`, `ck_backfill_status`,
  `ck_backfill_limit` (1 to 10,000),
  `ck_backfill_range`, `ck_backfill_progress` (`done <= total - failed`),
  `ck_backfill_batch_mode` (a batch id belongs to a provider-batch backfill),
  `ck_backfill_completed_at` (a completed or failed backfill says when), and `>= 0` on the
  counts.
- **Foreign keys** `org_id` → `orgs_organization`, `model_version_id` →
  `modelregistry_modelversion`, `campaign_id` → `catalog_campaign`, `created_by_id` →
  `accounts_user`, all `PROTECT`.
- **Indexes** `ix_backfill_org_model` (`org_id`, `model_version_id`, `created_at` DESC),
  `ix_backfill_unsettled_batch` (`created_at`) where `mode = 'provider_batch' AND
  completed_at IS NULL` (the poller's scan), `ix_backfill_reserved` (`reserved_at`) where
  `reserved_requests > 0` (the cap's read of what is held), and Django's on each foreign key and
  `created_at`.
- **Written by** communications: `backfills.start` (`backfills_create`: the row, its items,
  its jobs or its submission and its `backfill.started` event in one transaction),
  `backfills.cancel` (`backfills_cancel`, `backfill.cancelled`), `backfill_items` (every
  move of an item, and the counts and the completion that follow it, in the same
  transaction), and `provider_batches` / `batch_poll` (the submission's lease, reservation and
  batch id; the poller's settlement, once, under `completed_at IS NULL`).
- **Read by** communications: `backfill_candidates` (the estimate and the start),
  `backfills_of_model` (`backfills_list`), `backfill_or_404` (`backfills_get`),
  `running_backfill` (a job: one no longer running makes no call), `unsettled_batches` (the
  poller).

### `communications_backfillitem`

One communication a backfill covers, and what became of it (ADR-0036, slice 4.11, fix round
1). Written when the backfill starts (`status = 'pending'`); it leaves `pending` (or `sent`, in
a provider batch) **once**, by a conditional UPDATE, and the backfill's `done` and `failed`
follow in the same transaction: a job that runs twice counts once, the backfill is over when no
item is open, and a provider batch's result is stored only for an item sent in it. Mutable: its
status and its code change once; a row is never deleted.

Model `communications.BackfillItem` · created by `communications/0014_backfill_items` ·
tenant (`OrgScopedModel`)

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the backfill started |
| `updated_at` | timestamptz | no | each save | When the item last moved |
| `org_id` | uuid | no | — | The owning organization |
| `backfill_id` | uuid | no | — | The backfill |
| `communication_id` | uuid | no | — | The communication it covers |
| `status` | varchar(16) | no | `'pending'` | `pending` (waiting), `sent` (a provider batch carries it), `done`, `failed` or `skipped` (a live job, a row or a purge covers it: nothing is owed, counted as done) |
| `error_code` | varchar(40) | no | `''` | A fixed code when `failed`, else `''`; never a provider's words |

- **Primary key** `communications_backfillitem_pkey` (`id`).
- **Unique** `uniq_backfillitem_communication` (`backfill_id`, `communication_id`).
- **Check** `ck_backfillitem_status`, `ck_backfillitem_code` (a code belongs to a `failed` item).
- **Foreign keys** `org_id` → `orgs_organization`, `backfill_id` → `communications_backfill`,
  `communication_id` → `communications_communication`, all `PROTECT`.
- **Indexes** `ix_backfillitem_status` (`backfill_id`, `status`: the walk of the open items and
  the "none open" test), and Django's on each foreign key and `created_at`.
- **Written by** communications: `backfill_items.create_items` (the start), `settle_item` (a
  job's end, a result stored), `skip_items`, `mark_sent` (a submission) and `close_open_items`
  (a batch that failed as a whole, requests nobody answered, a revocation).
- **Read by** communications: `open_item_chunk` and `status_of_items` (a submission, a poll).

## Contact attempts

### `contacts_contactattempt`

One attempt to reach a customer about a campaign, as a dialer or CRM
reported it (ADR-0020): a call, email, SMS, chat or visit with its outcome.
Only `connected` counts as contact; the other outcomes are tries. The event
id the source gave is the identity: a repeat of it changes nothing. Rows are
written by the API and by file imports, never by transcripts. Append-only.

Model `contacts.ContactAttempt` · created by `contacts/0001_initial`, trigger
by `contacts/0002_contactattempt_append_only` · org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was recorded |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `event_id` | varchar(128) | no | — | The source's id for the event: letters, digits, `.`, `_`, `:` or `-`, starting with a letter or a digit; unique per organization |
| `channel` | varchar(16) | no | — | `call`, `email`, `sms`, `chat` or `visit` (CHECK) |
| `outcome` | varchar(16) | no | — | `connected`, `no_answer`, `busy`, `declined`, `voicemail`, `unreachable` or `wrong_number` (CHECK) |
| `occurred_at` | timestamptz | no | — | When the attempt happened, as submitted with its UTC offset; at most five minutes ahead of the clock at submission |
| `duration_seconds` | integer | yes | null | How long the exchange lasted, 0 to 86,400; null when the source gave none |
| `agent_ref` | varchar(64) | no | `''` | The source's reference for the agent who made the attempt |
| `source` | varchar(16) | no | — | `api` (`contact_attempts_create`) or `import` (`contact_attempts_import`) |
| `import_id` | uuid | no | — | The request or file import that recorded it; its audit event's subject |
| `campaign_id` | uuid | no | — | The campaign |
| `customer_id` | uuid | no | — | The effective customer when the attempt was recorded (ADR-0017) |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `contacts_contactattempt_pkey` (`id`).
- **Unique** `uniq_contactattempt_org_event` (`org_id`, `event_id`). A batch
  is written with `ON CONFLICT DO NOTHING`, so an event another request (or
  the same batch) stored first is left to its first writer and read back.
- **Checks** `ck_contactattempt_channel`, `ck_contactattempt_outcome` (the
  vocabularies above), `contacts_contactattempt_duration_seconds_check`
  (`>= 0`).
- **Foreign keys** `org_id` → `orgs_organization`, `customer_id` →
  `customers_customer`, `campaign_id` → `catalog_campaign`, all `PROTECT`.
- **Indexes** `ix_attempt_cust_camp_time` (`org_id`, `customer_id`,
  `campaign_id`, `occurred_at`), `ix_attempt_campaign_time` (`org_id`,
  `campaign_id`, `occurred_at`), `ix_attempt_org_recent` (`org_id`,
  `occurred_at DESC`, `id DESC`), `import_id`, `created_at`, and one per
  foreign key.
- **Append-only trigger** `trg_contactattempt_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Written by** contacts: `record_attempts` (`contact_attempts_create`,
  `contact_attempts_import`): the new events of a batch in one transaction
  with one `contact_attempts.recorded` event (counts and the import id, no
  customer data), after `customers.services.resolve_many` resolved or created
  their customers. Insert only.
- **Read by** contacts selectors: `attempts_of` (`contact_attempts_list`, the
  `customer` filter covering the merge group), `attempt_or_404`
  (`contact_attempts_get`), `stored_events` (the replay lookup) and
  `metrics_of` (`contact_attempts_summary`: per campaign over the merge
  group, rebuilt from the rows every time, so there is no rollup to drift).

## Decisions

### `decisions_decision`

One version of the When-To-Stop decision for a customer, a campaign and a
decision window. Append-only: a new assessment adds an engine version (a
per-communication campaign's in window `default`, a windowed campaign's in the
communication's window when it changes what the window says, ADR-0035), and a
human verdict (slice 2.3) adds a `review` or `override` version that names the
one it supersedes (ADR-0018). From 4.7 every engine version names the window's
version it supersedes too. Versions are numbered per decided customer and window,
and written under the effective customer's row lock (ADR-0017).

Model `decisions.Decision` · created by `decisions/0001_initial`, trigger by
`decisions/0002_decision_append_only`, provenance by
`decisions/0005_decision_provenance`, `window_start`, `window_end` and
`ck_decision_window_bounds` by `decisions/0007_windows` (`ADD COLUMN ... NULL`: no row
version written; the reverse is refused while a windowed version exists),
`scored_communication_id`, `fusion_method` and `ck_decision_fusion_method` by
`decisions/0008_window_provenance` (`ADD COLUMN ... NULL` and `ADD COLUMN ... DEFAULT ''
NOT NULL`: no row version written; the reverse is refused while a windowed version
exists), `ix_decision_scored_comm` by `decisions/0009_contested_and_rolling_rank` (an
index only), `review_reason` and `ck_decision_review_reason` by
`decisions/0011_decision_review_reason` (`ADD COLUMN ... DEFAULT '' NOT NULL`: no row
version written; the reverse is refused while a version carries a code),
`ck_decision_fusion_method` widened to `learned` by `decisions/0012_fusion_method_learned`
(a check replaced, no row written; the reverse is refused while a version says `learned`)
· org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the version was decided |
| `updated_at` | timestamptz | no | insert time | Set at insert from Django's own read of the clock, microseconds after `created_at`; the trigger keeps it from changing |
| `window_id` | varchar(32) | no | `'default'` | Decision window (ADR-0035): `default` for a per-communication campaign; a monthly campaign's UTC month of the event time (`2026-11`); a rolling campaign's one series, `rolling_30d` |
| `version` | integer | no | — | 1, 2, … per customer, campaign and window, numbered under a lock on the customer row |
| `status` | varchar(20) | no | — | `DECIDED` or `REQUIRES_REVIEW` |
| `engine_resolution` | varchar(20) | yes | null | `Interested` or `Not interested`; null while the status is `REQUIRES_REVIEW`. `Not contacted` is derived from history and never stored |
| `to_stop` | boolean | yes | null | `true` to stop contacting (`Not interested`), `false` to continue (`Interested`), null under review |
| `aggregate_score` | double | no | — | The raw model score, on that scale always, whatever score the policy read (ADR-0031): a per-communication version's one assessment's; a windowed version's inputs' raw scores under the weights they were fused with (`weight_used`), or 0.5, the no-signal score, when none counted. The inputs' `score_used` and `score_kind` say which score decided. The dashboard's average and both decision exports read it |
| `reason` | varchar(300) | no | `''` | Machine-written explanation, such as `INTERESTED at 0.82, threshold 0.50, band 0.40-0.60: decided` or, for a window, `average of call+email at 0.70, threshold 0.50, band 0.40-0.60: decided`; never transcript text |
| `campaign_id` | uuid | no | — | The campaign |
| `customer_id` | uuid | no | — | The customer |
| `org_id` | uuid | no | — | Owning organization |
| `policy_id` | uuid | no | — | The policy version applied |
| `source` | varchar(16) | no | `'engine'` (a database default too) | Who wrote the version: `engine`, `review` or `override` |
| `created_by_id` | uuid | yes | null | The author of a human version; null on engine rows |
| `supersedes_id` | uuid | yes | null | The version this one replaced: a human verdict's reviewed version, and from 4.7 an engine version's window's current version when it was written (null for a window's first). Engine rows written before 4.7 hold null |
| `window_start` | timestamptz | yes | null | A windowed version's first instant (ADR-0035): a month's first, or 30 days before a rolling window's end; null in window `default` |
| `window_end` | timestamptz | yes | null | A windowed version's end: the next month's first instant (exclusive), or a rolling window's newest event (inclusive); null in window `default`. `decisions_current` ranks a pair's windows by `COALESCE(window_end, created_at)` |
| `scored_communication_id` | uuid | yes | null | The communication whose scoring job wrote the version, from the job's locked row, so the version names it whatever its inputs' timestamps say (they are stamped before the customer lock); a human version copies its reviewed version's; always null on a version a merge's re-fusion wrote (no communication's job wrote it; the merge's `customer.merged` event lists those versions' ids, `fused_decision_ids`) and on rows from before `0008`, whose readers name the newest input (`producing_communication`). Indexed where set (`ix_decision_scored_comm`, `0009`): `decision_for_communication` reads by it. A plain id, no foreign key: a migration-level reference would tie the `decisions` and `communications` migrations together |
| `fusion_method` | varchar(16) | no | `''` (a database default) | The fusion a windowed version applied, `average`, `weighted` or (from `0012`) `learned` (a policy stored with `learned` before 4.9, with no numbers, fuses as `average`), never the policy's word for it; blank in window `default` and on windowed rows from before `0008` (`DecisionOut.fusion` reads null for them). Under `learned` the inputs' `weight_used` are `average`'s shares (how each channel's score is formed) and `aggregate_score` is the learned function of the channels' raw scores |
| `review_reason` | varchar(32) | no | `''` (a database default) | Why the version is in review when no input can say, a code, never text (slice 4.8): `no_valid_input`, a window decided at its cutoff with no assessment at all (every communication failed or was skipped: `REQUIRES_REVIEW`, `to_stop` null, no input rows, `aggregate_score` 0.5, the reason `no valid channel assessment`); else `''`. The review queue item shows it when no input carries a code |

- **Primary key** `decisions_decision_pkey` (`id`).
- **Unique** `uniq_decision_customer_campaign_window_version`
  (`customer_id`, `campaign_id`, `window_id`, `version`).
- **Checks** `decisions_decision_version_check` (`version >= 0`);
  `ck_decision_source` (`source IN ('engine', 'review', 'override')`);
  `ck_decision_status` (`status IN ('DECIDED', 'REQUIRES_REVIEW')`);
  `ck_decision_provenance` (`source = 'engine' AND created_by_id IS NULL`,
  or `source <> 'engine' AND supersedes_id IS NOT NULL`; the author of a
  human version is required by the service, not the database);
  `ck_decision_resolution_vocabulary` (`engine_resolution IS NULL OR
  engine_resolution IN ('Interested', 'Not interested')`, so `Not contacted`
  is never stored); `ck_decision_window_bounds` (`window_id = 'default'` with both
  bounds null, or any other window with both set and `window_start <= window_end`);
  `ck_decision_fusion_method` (`''`, `average` or `weighted`; `learned` too from
  `0012_fusion_method_learned`, which replaces the check and writes no row; its reverse
  is refused while a version says `learned`); from `0011`,
  `ck_decision_review_reason` (`''` or `no_valid_input`:
  `domain.fusion.DECISION_REVIEW_REASONS`).
- **Foreign keys** `org_id` → `orgs_organization`, `customer_id` →
  `customers_customer`, `campaign_id` → `catalog_campaign`, `policy_id` →
  `catalog_policy`, `created_by_id` → `accounts_user` and `supersedes_id` →
  `decisions_decision`, all `PROTECT`. Referenced by `decisions_decisioninput`
  and by `supersedes_id` with `PROTECT`.
- **Indexes** `decisions_d_org_id_f75100_idx` (`org_id`, `campaign_id`,
  `created_at DESC`), `ix_decision_scored_comm` (`scored_communication_id` `WHERE
  scored_communication_id IS NOT NULL`, from `0009`), and one per foreign key.
- **Append-only trigger** `trg_decision_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Constraint trigger** `ctrg_decision_human_review` (`AFTER INSERT`, for
  each row, `DEFERRABLE INITIALLY DEFERRED`, `reviews/0003_audit_invariants`):
  a row with `source <> 'engine'` commits only if a `reviews_review` row has
  it as `resulting_decision_id` (`intentguard_human_decision_has_review()`).
- **Written by** decisions: `record_decision` (a per-communication campaign) and
  `evaluate_window` (a windowed one, through `decide_window`: nothing when the
  window's inputs are the same and, for the engine's own current version, its policy,
  outcome and score; a human verdict is compared by its inputs alone; an opt-out also
  decides the month it was received in), in `process_communication`'s write
  transaction, after `lock_effective_customer` (engine rows: `source = 'engine'`, no
  author, `supersedes` the window's current version, read under the lock by
  `decisions.selectors.current_in_window`); `fuse_again_after_merge`, in
  `customers.services.merge_customers`'s transaction under both customers' locks (on the
  survivor, only in the windows that hold a merged-away customer's communication, by
  its event time or an opt-out's receipt, and only where a window's inputs changed);
  while a human verdict holds the window (the newest human version, every version after
  it a contested review) the window is compared by its inputs alone, and new inputs that
  fuse to another outcome than the verdict's write a contested review
  (`REQUIRES_REVIEW`, `to_stop` null, its new inputs `verdict_contested`), until a person
  decides or the evidence agrees again; an opt-out always stops; from 4.8 a window
  with no version writes nothing while it waits (`decisions_pendingwindow`), and is
  decided when it is ready, by the scoring job, a failed or skipped communication's
  settlement (`fail_scoring`, the skip paths) or a merge, or at its cutoff by
  `close_windows` (the sweep, forced: with no input at all, the `no_valid_input` review);
  a communication whose scoring failed for good but whose text holds an opt-out
  (`fail_scoring`: the guard alone, its decision through `record_decision` or
  `evaluate_window`); `recompute` (`decisions_recompute`: the window's current version
  decided again with the current policy, an engine version, `scored_communication_id`
  null; never over a verdict that holds the window, a waiting window or a `default`
  version of a windowed campaign); `record_human_decision`, inside
  `reviews.services.record_review`'s transaction (`source` `review` or
  `override`, the author, `supersedes`, and the policy, score, window bounds and
  inputs copied from the reviewed version). Insert only.
- **Read by** decisions selectors (`decisions_list`, whose `customer` filter
  covers the merge group, `decisions_get`, the decision a communication
  produced) and, through `decisions_current`, `current_decision_for` and the
  dashboard. Payloads load `policy` (`policy_version`) and `created_by`
  (`author_display`) with the row.

### `decisions_decisioninput`

The evidence one decision version used: which assessment, with which score,
weight and availability. A windowed version has one per input it fused (ADR-0035).
Append-only.

Model `decisions.DecisionInput` · created by `decisions/0001_initial`,
trigger by `decisions/0002_decision_append_only`, `score_kind` by
`decisions/0006_decisioninput_score_kind` with `review_reason` (`ADD COLUMN ...
DEFAULT ... NOT NULL`: no row version written; the reverse is refused while an input
used a calibrated score), `ck_decisioninput_availability` by
`decisions/0008_window_provenance` (a check only), `verdict_contested` in
`ck_decisioninput_review_reason` by `decisions/0009_contested_and_rolling_rank` (a check
replaced; the reverse is refused while an input carries it) · no `org_id` and no timestamps:
scoped and dated through its decision · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `channel` | varchar(16) | no | — | Channel of the assessed communication |
| `score_used` | double | no | — | Score taken from the assessment: its `score`, or its `calibrated_score` when the policy read calibrated scores (`score_kind`) |
| `score_kind` | varchar(16) | no | `'raw'` (a database default) | Which score `score_used` is (ADR-0031): `raw` or `calibrated`; a guard's is always `raw`. A human version copies its inputs, this column included. Rows from before slice 4.3 read `raw`, which they were |
| `review_reason` | varchar(32) | no | `''` (a database default) | Why this input sent its decision to review when the band could not read it, a code, never text. The policy reads calibrated scores and the scoring version has no calibration for its prompt style, so `score_used` is the raw score and the assessment keeps the model's own label: `calibration_missing` (the version that scored is not the policy's model: a call queued across a rollout, or a request that named another model) or `calibration_missing_for_style` (the policy's own model, but not calibrated for the style the request named); from `decisions/0009`, `verdict_contested` (ADR-0035: a person decided the window, and this input, which the verdict had not read, fuses to another outcome: the version is back in review); else `''`. The review queue item shows it, `verdict_contested` first |
| `weight_used` | double | no | `1.0` | Weight in the fused score (ADR-0035): the channel's weight renormalized over the channels that counted (split evenly among a channel's inputs under `mean`), so a version's `present` inputs sum to 1 and, under `average` and `weighted`, `aggregate_score` is their weighted raw score; 0 for an input that did not count; 1.0 for a per-communication version's one input. Under `learned` (4.9) they are `average`'s shares, which say how each channel's score was formed: the fused score is the learned function of the channels' scores, not the inputs' weighted sum, and `aggregate_score` is that function of the raw scores |
| `availability` | varchar(16) | no | `'present'` | What the input was to the fused score (ADR-0035): `present` (it counts), `no_signal` (a bare reply), `unweighted` (its channel weighs 0 in the policy), `model_inactive` (its model version is no longer active, ADR-0030; never a guard's) or `opt_out` (the window's one opt-out witness, held by its event or its receipt). A per-communication version's is `present` |
| `assessment_id` | uuid | no | — | The assessment |
| `decision_id` | uuid | no | — | The decision version |

- **Primary key** `decisions_decisioninput_pkey` (`id`).
- **Check** `ck_decisioninput_score_kind` (`raw` or `calibrated`),
  `ck_decisioninput_review_reason` (`domain.fusion.REVIEW_REASONS`: `''`,
  `calibration_missing`, `calibration_missing_for_style` and, from `0009`,
  `verdict_contested`), `ck_decisioninput_availability` (from `0008`:
  `domain.fusion.AVAILABILITIES`, which a test holds equal to it).
- **Foreign keys** `decision_id` → `decisions_decision` and `assessment_id`
  → `communications_assessment`, both `PROTECT`.
- **Indexes** `decision_id`, `assessment_id`.
- **Append-only trigger** `trg_decisioninput_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Written by** decisions: `record_decision`, one input per decision;
  `decide_window`, one per input of the window (each channel's newest usable
  assessment, or its newest 20 under `mean`, and one opt-out witness: at most 81 rows a
  version); `record_human_decision`, a copy of the reviewed version's. Insert only.
- **Read by** decisions selectors (prefetched with each decision and its assessment,
  `decisions_get`, `DecisionInputOut.communication_id`; the newest by assessment is the
  communication a version names, `producing_communication`), the dashboard's results
  (`dashboard_results`: the communication behind each current decision), the review
  queue (the newest input, and any input's `review_reason`) and the opt-out lock of a
  verdict (every input's assessment).

### `decisions_pendingwindow`

A windowed campaign's window that waits (ADR-0035, slice 4.8): it has no version and is
not ready (its assessments cover fewer channels than the policy's `min_channels`, and
none is an opt-out, which never waits), or all its communications failed or were
skipped. Mutable state, not history: one row per effective customer, campaign and window,
deleted in the transaction that writes the window's first version. Its pending state is
here, never on the window's communication rows, so a writer that holds the effective
customer's lock never updates another communication and the scoring job's lock order
holds for every writer.

Model `decisions.PendingWindow` · created by `decisions/0010_pending_window` ·
org-scoped · mutable (no trigger)

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the window first waited |
| `updated_at` | timestamptz | no | insert time | Its last evaluation that left it waiting |
| `org_id` | uuid | no | — | Owning organization |
| `customer_id` | uuid | no | — | The effective customer (a merge moves the merged customers' rows to the survivor) |
| `campaign_id` | uuid | no | — | The windowed campaign |
| `window_id` | varchar(32) | no | — | The window: a month (`2026-11`) or `rolling_30d`; never `default` |
| `window_start` | timestamptz | no | — | The window's first instant at its last evaluation |
| `window_end` | timestamptz | no | — | Its end at its last evaluation (a month's next first instant, exclusive; a rolling window's newest event, inclusive) |
| `cutoff_at` | timestamptz | no | — | When it is decided anyway with what it has: the policy's `cutoff_hours` after the first of its communications was received (`created_at`, whatever its status); fixed when the window first waits and never later (an evaluation keeps the earlier of the two, a merge the earlier of two rows) |

- **Primary key** `decisions_pendingwindow_pkey` (`id`).
- **Unique** `uniq_pendingwindow_customer_campaign_window` (`customer_id`, `campaign_id`,
  `window_id`).
- **Check** `ck_pendingwindow_window` (`window_id <> 'default'` and `window_start <=
  window_end`).
- **Foreign keys** `org_id` → `orgs_organization`, `customer_id` → `customers_customer`
  and `campaign_id` → `catalog_campaign`, all `PROTECT`.
- **Indexes** `ix_pendingwindow_cutoff` (`cutoff_at`, `id`: the sweep's keyset), one per
  foreign key, `created_at`.
- **Written by** decisions: `decisions.services.pending` (`wait`, `stop_waiting`,
  `move_after_merge`), only under the effective customer's lock (`FOR NO KEY UPDATE`),
  from `decide_window` (the scoring job, `fail_scoring` and the skip paths, a merge's
  re-fusion, the `close_windows` sweep and its backstop, which adopts a failed or skipped
  communication's window that has neither a pending row nor a version, a recompute).
  Inserted, updated (bounds, an earlier cutoff, a merge's survivor) and deleted.
- **Read by** decisions selectors: `due_windows` (the sweep, across organizations, by
  `ix_pendingwindow_cutoff`), `pending_window` (the sweep, before and again under the
  customer's lock), `unattended_unscored` (the backstop: a window with no row),
  `waiting_window` (a recompute, 409 `window_waiting`), `waiting_window_of`
  (`CommunicationDetailOut.waiting`); the `customer_campaign_status` view
  (`awaiting_decision`); the dashboard's status list (`CustomerStatusOut.waiting`).

### `decisions_current` (view)

Current state: one row per pair, effective customer and campaign, holding the
current version of the pair's newest window (ADR-0017, ADR-0018, ADR-0035). A view
over `decisions_decision` joined to `customers_customer`, read through an unmanaged
model.

View v1 created by `decisions/0003_current_decision_view`; v2 by
`decisions/0005_decision_provenance` (which drops v1 first; reversed, it
recreates v1 from an explicit column list); v3 by `decisions/0007_windows` (which
drops v2 first; reversed, it refuses while a windowed version exists, then recreates
v2 as `0005` wrote it); v4 by `decisions/0008_window_provenance` (which drops v3 first;
reversed, it refuses while a windowed version exists, then recreates v3 as `0007`
wrote it); v5 by `decisions/0009_contested_and_rolling_rank` (reversed, it recreates v4
as `0008` wrote it); unmanaged model `decisions.CurrentDecision`, recorded in
migration state by `decisions/0004_currentdecision_view_model` · org-scoped (it
carries `org_id`)

```sql
CREATE VIEW decisions_current AS
    SELECT DISTINCT ON (w.org_id, w.customer_id, w.campaign_id)
           w.id,
           w.created_at,
           w.updated_at,
           w.window_id,
           w.version,
           w.status,
           w.engine_resolution,
           w.to_stop,
           w.aggregate_score,
           w.reason,
           w.campaign_id,
           w.customer_id,
           w.decided_customer_id,
           w.org_id,
           w.policy_id,
           w.source,
           w.created_by_id,
           w.supersedes_id,
           w.window_start,
           w.window_end,
           w.scored_communication_id,
           w.fusion_method
      FROM (
           SELECT DISTINCT ON (
                      s.org_id,
                      COALESCE(c.merged_into_id, s.customer_id),
                      s.campaign_id,
                      s.window_id
                  )
                  s.id,
                  s.created_at,
                  s.updated_at,
                  s.window_id,
                  s.version,
                  s.status,
                  s.engine_resolution,
                  s.to_stop,
                  s.aggregate_score,
                  s.reason,
                  s.campaign_id,
                  COALESCE(c.merged_into_id, s.customer_id) AS customer_id,
                  s.customer_id AS decided_customer_id,
                  s.org_id,
                  s.policy_id,
                  s.source,
                  s.created_by_id,
                  s.supersedes_id,
                  s.window_start,
                  s.window_end,
                  s.scored_communication_id,
                  s.fusion_method
             FROM (
                  SELECT DISTINCT ON (d.org_id, d.customer_id, d.campaign_id, d.window_id)
                         d.id, d.created_at, d.updated_at, d.window_id, d.version, d.status,
                         d.engine_resolution, d.to_stop, d.aggregate_score, d.reason,
                         d.campaign_id, d.customer_id, d.org_id, d.policy_id,
                         d.source, d.created_by_id, d.supersedes_id,
                         d.window_start, d.window_end,
                         d.scored_communication_id, d.fusion_method
                    FROM decisions_decision AS d
                   ORDER BY d.org_id, d.customer_id, d.campaign_id, d.window_id, d.version DESC
                  ) AS s
             JOIN customers_customer AS c ON c.id = s.customer_id
            ORDER BY s.org_id,
                     COALESCE(c.merged_into_id, s.customer_id),
                     s.campaign_id,
                     s.window_id,
                     s.created_at DESC,
                     s.version DESC,
                     s.id DESC
           ) AS w
     ORDER BY w.org_id,
              w.customer_id,
              w.campaign_id,
              CASE
                  WHEN w.window_id = 'rolling_30d' THEN GREATEST(w.window_end, w.created_at)
                  ELSE COALESCE(w.window_end, w.created_at)
              END DESC,
              w.created_at DESC,
              w.version DESC,
              w.id DESC;
```

Columns: the 21 columns of `decisions_decision`, with the same names and
types, plus `decided_customer_id` (uuid). `customer_id` is the effective
customer (the survivor, when the row's customer was merged) and
`decided_customer_id` the row's own customer; they are equal for an unmerged
customer. As view columns, all are reported as nullable.

- Three steps. The innermost query keeps the highest `version` of each series
  (`customer_id`, `campaign_id`, `window_id`): the row lock orders a series'
  writes, so the version number decides there, whatever the writers' clocks
  said (`created_at` is set by Python on the API or worker host). The middle
  query (v2) keys those rows by the effective customer and keeps one per
  (`org_id`, effective customer, `campaign_id`, `window_id`): the newest
  across the merge group by `created_at`, then `version`, then `id`, so the
  latest version wins whether a human or the engine wrote it. The outer query
  keeps one per pair: a monthly version ranked by `window_end`, a `default` one by
  `created_at` (v4), and a rolling one by `GREATEST(window_end, created_at)` (v5: its
  end is an event time, which trails the clock; its one series' newest version fuses
  every scored communication of its window, `default`-decided ones included), newest
  first, then the newest. A monthly version keeps `window_end`: a late October version
  written after a November `default` stop must not outrank it. A pair with only `default` versions has one window, so v3's rows are v2's
  (`tests/integration/test_window_migration.py`), and v2's were v1's on unmerged data.
- The pair is the unit because the dashboard, the status view, the review queue and
  the exports all mean "this customer's decision for this campaign"; an older
  window's versions stay in the history, and a verdict on one is refused
  (`decision_superseded`).
- `org_id` leads every `DISTINCT ON` key: a customer belongs to one
  organization, so the rows are the same, and Postgres pushes the `org_id`
  and `campaign_id` filters every reader applies down into the view instead
  of computing current state for every tenant first.
- The explicit column list makes the definition deterministic, but the view
  still depends on each column it names: a migration that alters one drops
  the view and creates it again. A column added to `decisions_decision`
  later is invisible here until then.
- No keys, constraints or indexes of its own. The model's foreign keys exist
  only in Django: `customer`, `decided_customer`, `campaign`, `policy`,
  `created_by` and `supersedes` are `DO_NOTHING`, and `org`, inherited from
  `OrgScopedModel`, is `PROTECT`. The autodetector ignores field changes on
  an unmanaged model, so `tests/integration/test_view_models_match_views.py`
  compares the model's columns with `information_schema.columns`.
- Reversing `decisions/0005_decision_provenance` refuses while a `review` or
  `override` version exists, since the reverse drops `source`, `created_by_id`
  and `supersedes_id` (`tests/integration/test_provenance_migration.py` runs
  the migration both ways over existing rows); reversing `decisions/0007_windows` or
  `0008_window_provenance` refuses while a windowed version exists.
- **Written by** nothing: it is a view.
- **Read by** dashboard selectors (`dashboard_summary`, `dashboard_results`:
  a merged pair counts once and shows under its survivor), the review queue
  (`reviews.selectors.in_review`), the current-only decisions export and
  `decisions.selectors.current_decision_for`. The engine reads a window's own
  current version from the base table instead (`current_in_window`, under the
  effective customer's lock).

## Customer-campaign status

### `customer_campaign_status` (view)

The current state of every customer-campaign pair seen in contact history or
in communications (ADR-0021): its contact metrics, its communications, its
current decision version (its newest window's, ADR-0035) and the `status` and
`resolution` that `domain.status.derive_status` derives from them, computed
here in SQL. Pairs with no history have no row (no target lists, question 2
of 09). `Not contacted` is never stored anywhere: it is this view's
resolution for a pair with tries and no contact.

Created by `dashboard/0001_customer_campaign_status_view` (reversed, it drops
the view); its `current_decision` reads the pair's newest window from
`dashboard/0003_status_newest_window` (which drops `0001`'s view and creates this one;
reversed, it refuses while a windowed version exists, then creates `0001`'s again),
ranked as `decisions_current` v4 from `dashboard/0004_status_window_ranking`
(`COALESCE(window_end, created_at)`; reversed, it creates `0003`'s view again) and as v5
from `dashboard/0005_status_rolling_rank` (a rolling version by `GREATEST(window_end,
created_at)`; reversed, it creates `0004`'s view again); from
`dashboard/0006_status_waiting` (slice 4.8) a pair with a waiting window
(`decisions_pendingwindow`) that ranks above its current decision (none at all, or a later
window: a month by its `window_end`, the rolling series by `GREATEST(window_end,
created_at)`) is `awaiting_decision` with no resolution, unless its current decision is in
review; its columns stay `0005`'s, the decision columns the pair's `decisions_current`
row (reversed, it creates `0005`'s view again); from `dashboard/0007_status_stop_first`
a current decision that stops (`to_stop`) outranks the waiting window: `needs_review`,
then the stop, then `awaiting_decision`, so a standing stop is never hidden (reversed,
it creates `0006`'s view again);
unmanaged model `dashboard.CustomerCampaignStatus`, recorded in migration state by
`dashboard/0002_customercampaignstatus` · org-scoped (it carries `org_id`) · built
over base tables only, so it repeats `decisions_current` v5's rule (`decisions/0009`)
without `0001`'s `window_id = 'default'`, and
`tests/integration/test_customer_status_property.py` keeps the two in step.

```sql
CREATE VIEW customer_campaign_status AS
WITH attempts AS NOT MATERIALIZED (
    SELECT a.org_id,
           COALESCE(c.merged_into_id, a.customer_id) AS customer_id,
           a.campaign_id,
           count(*) AS attempts_total,
           count(*) FILTER (WHERE a.outcome = 'connected') AS attempts_successful,
           count(*) FILTER (WHERE a.outcome <> 'connected') AS attempts_failed,
           min(a.occurred_at) FILTER (WHERE a.outcome = 'connected') AS first_contacted_at,
           max(a.occurred_at) FILTER (WHERE a.outcome = 'connected') AS last_contacted_at,
           min(a.occurred_at) AS first_attempt_at,
           max(a.occurred_at) AS last_attempt_at,
           (array_agg(a.outcome ORDER BY a.occurred_at DESC, a.event_id DESC))[1]::varchar(16)
               AS last_outcome
      FROM contacts_contactattempt AS a
      JOIN customers_customer AS c ON c.id = a.customer_id AND c.org_id = a.org_id
     GROUP BY a.org_id, COALESCE(c.merged_into_id, a.customer_id), a.campaign_id
),
communications AS NOT MATERIALIZED (
    SELECT m.org_id,
           COALESCE(c.merged_into_id, m.customer_id) AS customer_id,
           m.campaign_id,
           count(*) AS communications_total,
           min(m.event_time) AS first_communication_at,
           max(m.event_time) AS last_communication_at,
           (array_agg(m.status ORDER BY m.event_time DESC, m.id DESC))[1]::varchar(16)
               AS last_communication_status
      FROM communications_communication AS m
      JOIN customers_customer AS c ON c.id = m.customer_id AND c.org_id = m.org_id
     GROUP BY m.org_id, COALESCE(c.merged_into_id, m.customer_id), m.campaign_id
),
pairs AS NOT MATERIALIZED (
    SELECT org_id, customer_id, campaign_id FROM attempts
    UNION
    SELECT org_id, customer_id, campaign_id FROM communications
),
current_decision AS NOT MATERIALIZED (
    SELECT DISTINCT ON (w.org_id, w.customer_id, w.campaign_id)
           w.id,
           w.created_at,
           w.version,
           w.status,
           w.engine_resolution,
           w.to_stop,
           w.aggregate_score,
           w.source,
           w.campaign_id,
           w.org_id,
           w.customer_id,
           CASE
               WHEN w.window_id = 'rolling_30d' THEN GREATEST(w.window_end, w.created_at)
               ELSE COALESCE(w.window_end, w.created_at)
           END AS rank_at
      FROM (
           SELECT DISTINCT ON (
                      s.org_id,
                      COALESCE(c.merged_into_id, s.customer_id),
                      s.campaign_id,
                      s.window_id
                  )
                  s.id,
                  s.created_at,
                  s.version,
                  s.status,
                  s.engine_resolution,
                  s.to_stop,
                  s.aggregate_score,
                  s.source,
                  s.campaign_id,
                  s.org_id,
                  COALESCE(c.merged_into_id, s.customer_id) AS customer_id,
                  s.window_id,
                  s.window_end
             FROM (
                  SELECT DISTINCT ON (d.org_id, d.customer_id, d.campaign_id, d.window_id)
                         d.id, d.created_at, d.version, d.status, d.engine_resolution,
                         d.to_stop, d.aggregate_score, d.source, d.campaign_id,
                         d.customer_id, d.org_id, d.window_id, d.window_end
                    FROM decisions_decision AS d
                   ORDER BY d.org_id, d.customer_id, d.campaign_id, d.window_id, d.version DESC
                  ) AS s
             JOIN customers_customer AS c ON c.id = s.customer_id AND c.org_id = s.org_id
            ORDER BY s.org_id,
                     COALESCE(c.merged_into_id, s.customer_id),
                     s.campaign_id,
                     s.window_id,
                     s.created_at DESC,
                     s.version DESC,
                     s.id DESC
           ) AS w
     ORDER BY w.org_id,
              w.customer_id,
              w.campaign_id,
              CASE
                  WHEN w.window_id = 'rolling_30d' THEN GREATEST(w.window_end, w.created_at)
                  ELSE COALESCE(w.window_end, w.created_at)
              END DESC,
              w.created_at DESC,
              w.version DESC,
              w.id DESC
),
waiting AS NOT MATERIALIZED (
    SELECT p.org_id,
           COALESCE(c.merged_into_id, p.customer_id) AS customer_id,
           p.campaign_id,
           CASE
               WHEN p.window_id = 'rolling_30d' THEN GREATEST(p.window_end, p.created_at)
               ELSE p.window_end
           END AS rank_at
      FROM decisions_pendingwindow AS p
      JOIN customers_customer AS c ON c.id = p.customer_id AND c.org_id = p.org_id
),
waits AS NOT MATERIALIZED (
    SELECT DISTINCT wt.org_id, wt.customer_id, wt.campaign_id
      FROM waiting AS wt
      LEFT JOIN current_decision AS cd
             ON cd.org_id = wt.org_id
            AND cd.customer_id = wt.customer_id
            AND cd.campaign_id = wt.campaign_id
     WHERE cd.id IS NULL OR wt.rank_at > cd.rank_at
)
SELECT md5(p.org_id::text || ':' || p.customer_id::text || ':' || p.campaign_id::text)::uuid
           AS id,
       LEAST(a.first_attempt_at, m.first_communication_at) AS created_at,
       GREATEST(a.last_attempt_at, m.last_communication_at, d.created_at) AS updated_at,
       p.org_id,
       p.customer_id,
       p.campaign_id,
       cp.product_id,
       COALESCE(a.attempts_total, 0) AS attempts_total,
       COALESCE(a.attempts_successful, 0) AS attempts_successful,
       COALESCE(a.attempts_failed, 0) AS attempts_failed,
       a.first_contacted_at,
       a.last_contacted_at,
       a.last_attempt_at,
       a.last_outcome,
       COALESCE(m.communications_total, 0) AS communications_total,
       m.last_communication_at,
       m.last_communication_status,
       d.id AS decision_id,
       d.version AS decision_version,
       d.status AS decision_status,
       d.source AS decision_source,
       d.engine_resolution,
       d.to_stop,
       d.aggregate_score,
       d.created_at AS decided_at,
       (CASE
            WHEN d.status = 'REQUIRES_REVIEW' THEN 'needs_review'
            WHEN wa.customer_id IS NOT NULL AND d.to_stop IS NOT TRUE THEN 'awaiting_decision'
            WHEN d.engine_resolution = 'Interested' THEN 'interested'
            WHEN d.engine_resolution = 'Not interested' THEN 'not_interested'
            WHEN COALESCE(m.communications_total, 0) > 0 THEN 'awaiting_decision'
            WHEN COALESCE(a.attempts_successful, 0) > 0 THEN 'contacted'
            ELSE 'not_contacted'
        END)::varchar(24) AS status,
       (CASE
            WHEN d.status = 'REQUIRES_REVIEW' THEN NULL
            WHEN wa.customer_id IS NOT NULL AND d.to_stop IS NOT TRUE THEN NULL
            WHEN d.engine_resolution IN ('Interested', 'Not interested') THEN d.engine_resolution
            WHEN COALESCE(m.communications_total, 0) > 0 THEN NULL
            WHEN COALESCE(a.attempts_successful, 0) > 0 THEN NULL
            ELSE 'Not contacted'
        END)::varchar(20) AS resolution
  FROM pairs AS p
  JOIN catalog_campaign AS cp ON cp.id = p.campaign_id
  LEFT JOIN attempts AS a
         ON a.org_id = p.org_id AND a.customer_id = p.customer_id AND a.campaign_id = p.campaign_id
  LEFT JOIN communications AS m
         ON m.org_id = p.org_id AND m.customer_id = p.customer_id AND m.campaign_id = p.campaign_id
  LEFT JOIN current_decision AS d
         ON d.org_id = p.org_id AND d.customer_id = p.customer_id AND d.campaign_id = p.campaign_id
  LEFT JOIN waits AS wa
         ON wa.org_id = p.org_id AND wa.customer_id = p.customer_id AND wa.campaign_id = p.campaign_id;
```

| Column | Type | Null | Meaning |
|---|---|---|---|
| `id` | uuid | no | `md5(org_id:customer_id:campaign_id)::uuid`: stable for the pair, never stored |
| `created_at` | timestamptz | no | The pair's first activity: the earliest attempt or communication |
| `updated_at` | timestamptz | no | The pair's latest activity: the latest attempt, communication or current decision; the list is keyed on it |
| `org_id` | uuid | no | Owning organization |
| `customer_id` | uuid | no | The effective customer: a merged customer's attempts and communications count on its survivor |
| `campaign_id` | uuid | no | The campaign |
| `product_id` | uuid | no | The campaign's product |
| `attempts_total` | bigint | no | Attempts recorded for the pair |
| `attempts_successful` | bigint | no | Attempts with outcome `connected` |
| `attempts_failed` | bigint | no | The other attempts |
| `first_contacted_at` | timestamptz | yes | Earliest connected attempt; null when none reached the customer |
| `last_contacted_at` | timestamptz | yes | Latest connected attempt |
| `last_attempt_at` | timestamptz | yes | Latest attempt of any outcome |
| `last_outcome` | varchar(16) | yes | The latest attempt's outcome |
| `communications_total` | bigint | no | Communications stored for the pair, whatever their scoring status |
| `last_communication_at` | timestamptz | yes | Latest `event_time` |
| `last_communication_status` | varchar(16) | yes | That communication's status (`pending`, `scored`, `failed`, `skipped`) |
| `decision_id` | uuid | yes | The current decision version (`decisions_decision`): the pair's `decisions_current` row, its newest window's |
| `decision_version` | integer | yes | Its version |
| `decision_status` | varchar(20) | yes | `DECIDED` or `REQUIRES_REVIEW` |
| `decision_source` | varchar(16) | yes | `engine`, `review` or `override` |
| `engine_resolution` | varchar(20) | yes | The version's resolution |
| `to_stop` | boolean | yes | The version's stop flag |
| `aggregate_score` | double | yes | The version's score |
| `decided_at` | timestamptz | yes | When the version was written |
| `status` | varchar(24) | no | `needs_review` (the decision in review), `not_interested` when the decision stops (from `0007`, ahead of a waiting window), `awaiting_decision` (from `0006`: a waiting window ranks above a decision that does not stop), `interested`, `not_interested` (from the decision), else `awaiting_decision` (a communication exists), `contacted` (a connected attempt), `not_contacted` (tries only) |
| `resolution` | varchar(20) | yes | The decision's resolution (null while a window waits above a decision that does not stop), `Not contacted` for `not_contacted`, null otherwise |

- **Read by** dashboard selectors: `customer_status_of` (`customer_status_list`,
  the `customer` filter covering the merge group, keyed on `updated_at`),
  `status_summary` (`customer_status_summary`) and `summary`
  (`dashboard_summary`: `not_contacted`, `contacted`, `awaiting_decision`).
- **Written by** nothing: the view is read-only and nothing in it is stored.

## Reviews and labelled examples

### `reviews_review`

A reviewer's verdict (ADR-0019): a decide on a decision the engine sent to
review, an override of any current decision, or (from slice 2.6) a resolved
identity conflict. Append-only. A decide or override points at the version it
reviewed, the version it produced and the labelled example it made.

Model `reviews.Review` · created by `reviews/0001_initial`, trigger by
`reviews/0002_review_append_only`, constraint trigger by
`reviews/0003_audit_invariants` · org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the verdict was recorded |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `kind` | varchar(16) | no | — | `decide`, `override` or `conflict` |
| `verdict` | varchar(24) | no | — | `interested` or `not_interested` (conflict verdicts arrive with 2.6) |
| `label` | varchar(16) | no | `''` | The reviewer's label (`INTERESTED`, `UNCERTAIN`, `DISENGAGED`); required to decide, optional to override |
| `note` | varchar(2000) | no | `''` | A decide's optional note, or an override's reason (10 to 1,000 characters). Free text, never copied into audit payloads |
| `reviewer_role` | varchar(16) | no | — | The reviewer's role when they decided |
| `reviewer_id` | uuid | no | — | The reviewer |
| `decision_id` | uuid | yes | null | The version reviewed |
| `resulting_decision_id` | uuid | yes | null | The version the verdict produced; one review per version |
| `labeled_example_id` | uuid | yes | null | The example the verdict made, when it carried a label |
| `conflict_id` | uuid | yes | null | The identity conflict resolved (2.6) |
| `survivor_id` | uuid | yes | null | The customer a resolved conflict kept (2.6) |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `reviews_review_pkey` (`id`).
- **Unique** `reviews_review_resulting_decision_id_key`,
  `reviews_review_labeled_example_id_key` (one-to-one fields).
- **Checks** `ck_review_kind`; `ck_review_shape` (a decide or override has
  `decision_id` and `resulting_decision_id` and no `conflict_id`; a conflict
  review has `conflict_id` and neither decision); `ck_review_decide_has_label`
  (`kind <> 'decide' OR label <> ''`); `ck_review_override_has_reason`
  (`kind <> 'override' OR char_length(note) >= 10`).
- **Foreign keys** `org_id` → `orgs_organization`, `reviewer_id` →
  `accounts_user`, `decision_id` and `resulting_decision_id` →
  `decisions_decision`, `labeled_example_id` → `datasets_labeledexample`,
  `conflict_id` → `customers_identityconflict` and `survivor_id` →
  `customers_customer`, all `PROTECT`.
- **Indexes** `ix_review_org_created` (`org_id`, `created_at DESC`),
  `ix_review_org_decision` (`org_id`, `decision_id`), `ix_review_org_conflict`
  (`org_id`, `conflict_id`), and one per foreign key.
- **Append-only trigger** `trg_review_append_only` (`BEFORE UPDATE OR DELETE`,
  for each row).
- **Constraint trigger** `ctrg_review_audit_event` (`AFTER INSERT`, for each
  row, `DEFERRABLE INITIALLY DEFERRED`): a review commits only if an
  `audit_auditevent` row with `subject_type = 'review'` and its id exists
  (`intentguard_review_has_audit_event()`): EC4b.
- **Written by** reviews: `record_review` (`reviews_create`), in one
  transaction with the human decision version, the labelled example, the
  pair's assignment removed and the event `review.recorded` or
  `decision.overridden`. Insert only.
- **Read by** reviews selectors (`reviews_list`, `reviews_get`).

### `reviews_reviewassignment`

Who is working a queue item: the only mutable review state. Keyed by the pair
(effective customer, campaign, window) for decisions, so it survives new
versions; removed when the item is reviewed. Any `reviews.decide` holder may
still decide any item.

Model `reviews.ReviewAssignment` · created by `reviews/0001_initial` ·
org-scoped

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When first assigned |
| `updated_at` | timestamptz | no | each save | Last reassignment |
| `subject_kind` | varchar(16) | no | — | `decision` or `conflict` |
| `window_id` | varchar(32) | no | `''` | The pair's decision window (`default`) |
| `customer_id` | uuid | yes | null | The pair's effective customer |
| `campaign_id` | uuid | yes | null | The pair's campaign |
| `conflict_id` | uuid | yes | null | The identity conflict (2.6) |
| `assignee_id` | uuid | no | — | The membership working the item |
| `assigned_by_id` | uuid | yes | null | The membership that assigned it |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `reviews_reviewassignment_pkey` (`id`).
- **Unique** `uniq_assignment_decision_pair` (`org_id`, `customer_id`,
  `campaign_id`, `window_id`) where `subject_kind = 'decision'`;
  `uniq_assignment_conflict` (`org_id`, `conflict_id`) where
  `subject_kind = 'conflict'`.
- **Check** `ck_assignment_shape` (a decision assignment has a customer and a
  campaign and no conflict; a conflict assignment has a conflict).
- **Foreign keys** `org_id` → `orgs_organization`, `customer_id` →
  `customers_customer`, `campaign_id` → `catalog_campaign` and `conflict_id` →
  `customers_identityconflict` (`PROTECT`); `assignee_id` →
  `orgs_membership` (`CASCADE`: removing a member removes their assignments);
  `assigned_by_id` → `orgs_membership` (`SET_NULL`).
- **Indexes** one per foreign key, `created_at`.
- **Written by** reviews: `assign` (`reviews_assign`: create or reassign, under
  the row's `FOR NO KEY UPDATE` lock; a lost race on the partial unique
  constraint looks once more), `unassign` (`reviews_unassign`) and
  `record_review` (removes the pair's assignment). Each writes its event
  (`review.assigned`, `review.unassigned`).
- **Read by** reviews selectors: the queue (`reviews_queue_decisions`, filter
  `assignee`), `reviews_summary`.

### `datasets_labeledexample`

A person's reading of one communication, with the provenance Phase 4 training
needs (ADR-0019): a reviewer's, or (from slice 4.1) the reading an annotation item
settled on (ADR-0029). Append-only, and never the text: the example keeps the
transcript's hash and points at the communication. The Django app `datasets`
has nothing to do with the repository folder `datasets/`, the frozen benchmark.

Model `datasets.LabeledExample` · created by `datasets/0001_initial`, trigger
by `datasets/0002_labeledexample_append_only`; `datasets/0004_annotation` adds the
last six columns with `ADD COLUMN ... DEFAULT`, which writes no row version, so the
trigger never fires and existing rows read `communication`;
`ck_labeledexample_case_key` by `datasets/0006_labeledexample_case_key` (a check only)
· org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the example was written |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `label` | varchar(16) | no | — | `INTERESTED`, `UNCERTAIN` or `DISENGAGED` |
| `source` | varchar(16) | no | — | `review`, `override`, `annotation` or `synthetic` (Phase 2 writes the first two) |
| `annotator_role` | varchar(16) | no | — | The annotator's role when they labelled |
| `origin` | varchar(16) | no | — | `real` or `synthetic`: from 4.1 the origin stamped on the communication at ingest (`communications_communication.origin`), before it the organization's `data_origin` at write time |
| `consent` | varchar(16) | no | — | The organization's `training_consent` at write time: `granted` or `not_granted` |
| `text_sha256` | varchar(64) | no | — | The communication's transcript hash; the text itself is never copied |
| `model_label` | varchar(16) | no | `''` | What the model said about the same communication |
| `model_score` | double | yes | null | The model's score |
| `annotator_id` | uuid | no | — | The annotator: the reviewer, or for an annotation's example the person whose write settled the item (the second annotator, or the adjudicator) |
| `communication_id` | uuid | no | — | The communication labelled |
| `assessment_id` | uuid | yes | null | The assessment behind the reviewed decision; for an annotation's example, the communication's latest assessment, which no annotator is shown |
| `model_version_id` | uuid | yes | null | The model version that produced that assessment |
| `policy_id` | uuid | yes | null | The policy version the reviewed decision applied; null for an annotation's |
| `org_id` | uuid | no | — | Owning organization |
| `annotation_item_id` | uuid | yes | null | The annotation item that wrote it (4.1); null for a review's |
| `scenario` | varchar(32) | no | `''` | The scenario both annotators gave or the adjudicator set; blank otherwise |
| `style` | varchar(32) | no | `''` | The style, by the same rule |
| `agreement` | varchar(16) | no | `''` | `unanimous` (two equal labels) or `adjudicated` for an annotation's example; blank for a review's |
| `scope` | varchar(16) | no | `'communication'` | `communication`, or `case` for a verdict on a fused (windowed) decision, which labels the case and not its newest text (ADR-0035), or for a case item's agreed or adjudicated reading (4.9); text-level readers take `communication` examples only |
| `case_key` | varchar(100) | no | `''` | The case a `case` example labels: `<effective customer id>/<campaign id>/<window>` at the verdict, the window a month's id or a rolling window's end (`20261120T090000Z`), so two rolling verdicts months apart are two cases; blank otherwise. Its `communication_id` is the case's newest input. `LabeledExampleOut` shows it, and `labeled_examples_list` filters by `scope` |

- **Primary key** `datasets_labeledexample_pkey` (`id`).
- **Checks** `ck_labeledexample_label`, `ck_labeledexample_source`,
  `ck_labeledexample_origin`, `ck_labeledexample_consent`,
  `ck_labeledexample_agreement`, `ck_labeledexample_scope` (the vocabularies
  above); `ck_labeledexample_annotation_shape` (an `annotation` example names its
  item and an agreement; any other names neither); `ck_labeledexample_case_key` (a
  `case` example has a `case_key`, any other has none).
- **Unique** `uniq_labeledexample_annotation_item`, a partial unique index on
  `annotation_item_id` `WHERE annotation_item_id IS NOT NULL`: one example per item.
- **Foreign keys** `org_id` → `orgs_organization`, `annotator_id` →
  `accounts_user`, `communication_id` → `communications_communication`,
  `assessment_id` → `communications_assessment`, `model_version_id` →
  `modelregistry_modelversion`, `policy_id` → `catalog_policy` and
  `annotation_item_id` → `datasets_annotationitem`, all `PROTECT`. Referenced by
  `reviews_review.labeled_example_id` and `datasets_datasetitem.example_id` (4.1)
  with `PROTECT`.
- **Indexes** `datasets_la_org_id_14c09f_idx` (`org_id`, `label`,
  `created_at DESC`), and one per foreign key.
- **Append-only trigger** `trg_labeledexample_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Personal data** none: the hash, the labels and ids. The annotator is an
  organization member.
- **Written by** datasets: `record_example`, inside
  `reviews.services.record_review`'s transaction, when the verdict carried a
  label (`case` scope for a windowed version's); and inside `record_annotation`'s
  (two equal labels) or `record_adjudication`'s transaction (ADR-0029; a case item's
  is `case` scope, its key built as a review's, its `communication_id` the case's
  newest text, 4.9). Insert only.
- **Read by** datasets selectors (`labeled_examples_list`, `research.manage`;
  `annotation_examples` and `review_examples`, a version's cut: an intent version's
  `communication` scope, a multichannel version's `case` scope (4.9);
  `text_examples`, a multichannel text's own label, `communication` scope;
  `people_label` and `annotation_tag`, the shadow comparison's, `communication` scope
  only).

## Annotation

### `datasets_annotationtask`

A set of communications, or of cases (4.9), two people label, blind (ADR-0029).
Mutable: it opens, collects annotations and closes; its items and their annotations
are the record.

Model `datasets.AnnotationTask` · created by `datasets/0004_annotation` ·
org-scoped

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the task was created |
| `updated_at` | timestamptz | no | each save | Last change |
| `name` | varchar(120) | no | — | The researcher's name for it |
| `kind` | varchar(16) | no | `'communication'` | What its items are: `communication` (drawn by the selection) or `case` (created empty, its cases added one by one; 4.9, `datasets/0007`). Set at creation |
| `label_rule` | varchar(64) | no | `'wts-label-rule-1'` | The annotation contract: a version takes the tasks of its dataset's rule (a multichannel dataset's case tasks: its case label rule). The service defaults it to the kind's (`wts-case-rule-1` for a case task) and refuses the other kind's |
| `instructions` | varchar(4000) | no | `''` | What the annotators read; masked while the organization masks |
| `status` | varchar(16) | no | `'open'` | `open` or `closed` |
| `selection` | jsonb | no | `{}` | What chose the items: `campaign_id`, `event_from`, `event_to`, `channel`, `not_in_other_task`, `sample_size`, `seed`, and how many communications `matched` and were `chosen`; `{}` for a case task (its cases are served in their secret order) |
| `closed_at` | timestamptz | yes | null | When it closed |
| `created_by_id` | uuid | no | — | Who created it |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `datasets_annotationtask_pkey` (`id`).
- **Checks** `ck_annotationtask_status` (the two statuses);
  `ck_annotationtask_closed_at` (`open` with no `closed_at`, `closed` with one);
  `ck_annotationtask_kind` (the two kinds; `datasets/0007`).
- **Foreign keys** `org_id` → `orgs_organization` and `created_by_id` →
  `accounts_user`, both `PROTECT`. Referenced by `datasets_annotationitem.task_id`
  with `PROTECT`.
- **Indexes** `ix_annotationtask_org_created` (`org_id`, `created_at DESC`),
  `created_at`, and one per foreign key.
- **Personal data** none: the instructions are the researcher's, masked.
- **Written by** datasets: `create_task` (`annotation_tasks_create`,
  `research.manage`, under the organization's task-creation advisory lock, with
  `annotation_task.created`; 422 `task_empty`; a case task takes no selection),
  `add_case` (the task's row locked `FOR NO KEY UPDATE` for its status and its size, at
  most 2,000 cases, 409 `task_full`; nothing on the task changes) and `close_task`
  (`annotation_tasks_close`: the task's row and then every item's locked `FOR NO KEY
  UPDATE`; 409 `task_has_disputes`, `task_closed`; `annotation_task.closed`).
- **Read by** datasets selectors: `tasks_of` (`annotation_tasks_list`,
  `datasets.annotate`, with the items counted by state), `task_or_404`
  (`annotation_tasks_get` and every item endpoint), `tasks_by_ids` (a version's cut).

### `datasets_annotationitem`

One communication of a task, at its place in the task's random order, or one case
(4.9: a customer, a campaign and a window, read across the window's communications of
the customer's merge group), and its state (`domain.annotation`): `open` until two
people read it, then `agreed` or `disputed`, `adjudicated` once settled, `unavailable`
when its text, or any text of its case, was purged while it was open or disputed.
Mutable: the services move it along.

Model `datasets.AnnotationItem` · created by `datasets/0004_annotation` ·
org-scoped

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the task drew it |
| `updated_at` | timestamptz | no | each save | Last state change |
| `kind` | varchar(16) | no | `'communication'` | `communication`, or `case` (4.9, `datasets/0007`) |
| `position` | integer | no | — | A communication's place in the task, the order it is served in: the order of MD5 over `"<seed>:<communication id>"`; a case's, the order it was added in, never shown (the API shows a case's rank in its `order_key` order) |
| `state` | varchar(16) | no | `'open'` | `open`, `agreed`, `disputed`, `adjudicated` or `unavailable` |
| `communication_id` | uuid | yes | null | The communication to read; null for a case (nullable from `datasets/0007`) |
| `customer_id` | uuid | yes | null | A case's customer: the effective one when it was added; its texts are its merge group's as the group is when they are read |
| `campaign_id` | uuid | yes | null | A case's campaign, which decides by windows |
| `window_id` | varchar(32) | no | `''` | A case's window: a month (`2026-10`) or `rolling_30d`; never `default` |
| `window_start` | timestamptz | yes | null | A case's window's first instant (inclusive) |
| `window_end` | timestamptz | yes | null | A case's window's end: a month's next first instant (exclusive), a rolling window's newest event (inclusive) |
| `added_by_id` | uuid | yes | null | Who added a case (`datasets/0009`): they read its decision, so they never annotate it (409 `adder_not_blind`); null for a communication's item. 0009 gave the cases written before it their task's creator |
| `order_key` | varchar(64) | no | `''` | A case's place in the served order (`datasets/0009`): HMAC-SHA-256 keyed by a key derived from `SECRET_KEY` with a fixed purpose label, over `"<task id>:<customer>/<campaign>/<window id>/<window end>"`, which nobody outside the server can compute; blank for a communication's item |
| `task_id` | uuid | no | — | The task |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `datasets_annotationitem_pkey` (`id`).
- **Unique** `uniq_annotationitem_task_communication` (`task_id`,
  `communication_id`), `uniq_annotationitem_task_position` (`task_id`, `position`),
  `uniq_annotationitem_task_case` (`task_id`, `customer_id`, `campaign_id`,
  `window_id`, `window_end`) where `kind = 'case'` (409 `case_in_task`).
- **Checks** `ck_annotationitem_kind`, `ck_annotationitem_state` (the vocabularies
  above), `datasets_annotationitem_position_check` (`>= 0`);
  `ck_annotationitem_kind_shape` (`datasets/0007`): a communication's item names its
  communication and no case column; a case's names its customer, campaign, window
  (not blank, not `default`) and bounds (start at or before end), and no
  communication; `ck_annotationitem_case_order` (`datasets/0009`): a case names its
  adder and a 64-hex `order_key`, a communication's item neither.
- **Foreign keys** `org_id` → `orgs_organization`, `task_id` →
  `datasets_annotationtask`, `communication_id` → `communications_communication`,
  `customer_id` → `customers_customer`, `campaign_id` → `catalog_campaign` and
  `added_by_id` → `accounts_user`, all `PROTECT`. Referenced by `datasets_annotation.item_id`,
  `datasets_adjudication.item_id` and `datasets_labeledexample.annotation_item_id`
  with `PROTECT`.
- **Indexes** `ix_annotationitem_task_state` (`task_id`, `state`, `position`),
  `ix_annotationitem_case` (`campaign_id`, `customer_id`) where `kind = 'case'` (the
  purge's receiver), `ix_annotationitem_case_order` (`task_id`, `order_key`) where
  `kind = 'case'` (a case task's served order), `created_at`, and one per foreign key.
- **Personal data** none: the texts stay on the communications.
- **Written by** datasets: `create_task` (the items, in one insert), `add_case`
  (`annotation_items_create`, `research.manage`, with `annotation_item.created`: the
  task, the item, the window's id and the count of texts); and, under the item's row
  lock (`FOR NO KEY UPDATE`, after the communication's, or a case's communications' in
  id order), `record_annotation` and `record_adjudication` (a reading refused because a
  text is gone, or a case grew past 50, makes the item unavailable in the same
  transaction, committed before the refusal; no audit event, as the receiver's);
  `mark_purged_unavailable`, the receiver of `communications.services.text_purged`, in
  the purge's transaction (a communication's items and the cases holding a purged
  communication by its event time, or an opt-out's receipt, locked together in id
  order);
  `close_task` (which also makes unavailable a case whose text the purge missed).
- **Read by** datasets selectors: `items_of_task` (`annotation_items_list`,
  `research.manage`, oldest first, filter `state`), `item_or_404`
  (`annotation_items_get`), `next_item` (`annotation_items_next`: the first open item
  the caller has not annotated and did not add, that can be read whole: its text, or
  every text of a case, stored, at most 50; a case task in `order_key` order),
  `case_texts` (a case's communications by event time, and its opt-outs by receipt, in
  event-time order, at most 50), `case_ranks` and `case_rank` (a case's `position` in
  the API), `case_items_holding` (the purge's receiver).

### `datasets_annotation`

One person's reading of an item: a label, and a scenario, a style and a note.
Append-only; nobody is shown another person's label before the item has two.

Model `datasets.Annotation` · created by `datasets/0004_annotation`, trigger by
`datasets/0005_annotation_append_only` · org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was recorded |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `annotator_role` | varchar(16) | no | — | The annotator's role when they read it |
| `label` | varchar(16) | no | — | `INTERESTED`, `UNCERTAIN` or `DISENGAGED` |
| `scenario` | varchar(32) | no | `''` | One of the benchmark's eight scenarios for a communication, one of `wts-multichannel`'s eight for a case (4.9), or blank |
| `style` | varchar(32) | no | `''` | `plain`, `terse`, `verbose`, `indirect`, `hinglish_roman`, `hinglish_devanagari`, or blank |
| `note` | varchar(1000) | no | `''` | Free text: masked while the organization masks, never purged, never in a log line, an audit payload or a problem |
| `texts_digest` | varchar(64) | no | `''` | A case's reading (4.9, `datasets/0008`): the SHA-256 of the case's texts as the annotator was shown them (`domain.cases.texts_digest`: channel, event time and text or null, in order); blank for a communication's |
| `annotator_id` | uuid | no | — | Who read it |
| `item_id` | uuid | no | — | The item |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `datasets_annotation_pkey` (`id`).
- **Unique** `uniq_annotation_item_annotator` (`item_id`, `annotator_id`): one
  reading per person; the service counts the item's readings under its row lock,
  so a third is refused (409 `item_complete`) before the insert.
- **Checks** `ck_annotation_label`, `ck_annotation_scenario` (either set of
  scenarios, or blank, from `datasets/0007`; the rule per kind is the service's),
  `ck_annotation_style`, `ck_annotation_texts_digest` (blank or 64 hex digits;
  `datasets/0008`, which added the column by `ADD COLUMN ... DEFAULT`, so no row
  version was written; its reverse is refused while a digest exists).
- **Foreign keys** `org_id` → `orgs_organization`, `item_id` →
  `datasets_annotationitem` and `annotator_id` → `accounts_user`, all `PROTECT`.
- **Indexes** `created_at`, and one per foreign key.
- **Append-only trigger** `trg_annotation_append_only` (`BEFORE UPDATE OR DELETE`,
  for each row). The reverses of `datasets/0005` and `0004` refuse while an
  annotation exists.
- **Personal data** the note may hold what an annotator types; masked while
  masking is on.
- **Written by** datasets: `record_annotation` (`annotations_create`,
  `datasets.annotate`), with the item's new state, the labelled example when two
  equal labels agree, and `annotation.recorded`, whose context carries no label; a
  case's with the digest it sent, checked against the case's texts under the item's
  lock (409 `case_changed`). Insert only.
- **Read by** datasets selectors: `item_detail` (the caller's own; both from two on
  for `research.manage`), `item_rows` (both from two on), `task_ratings` and
  `readings_of` (agreement, over every item holding two, whatever its state),
  `paired_items` and `agreeing_items` (a task list's raw agreement), `reading_digests`
  (a multichannel cut: a case whose readings saw other texts is left out).

### `datasets_adjudication`

The reading that settles a disputed item: the final label, and the scenario and
style the adjudicator sets. Append-only, one per item.

Model `datasets.Adjudication` · created by `datasets/0004_annotation`, trigger by
`datasets/0005_annotation_append_only` · org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When it was recorded |
| `updated_at` | timestamptz | no | insert time | Set at insert; the trigger keeps it from changing |
| `adjudicator_role` | varchar(16) | no | — | The adjudicator's role then |
| `label` | varchar(16) | no | — | The final label |
| `scenario` | varchar(32) | no | `''` | Set by the adjudicator; blank leaves the annotators' shared scenario, if any |
| `style` | varchar(32) | no | `''` | Likewise for the style |
| `note` | varchar(1000) | no | `''` | Free text, as an annotation's note |
| `texts_digest` | varchar(64) | no | `''` | A case's adjudication: the digest of the texts the adjudicator was shown, as an annotation's (`datasets/0008`) |
| `adjudicator_id` | uuid | no | — | Who settled it: any `research.manage` holder, the two annotators included |
| `item_id` | uuid | no | — | The item; one adjudication per item |
| `org_id` | uuid | no | — | Owning organization |

- **Primary key** `datasets_adjudication_pkey` (`id`).
- **Unique** `datasets_adjudication_item_id_key` (one-to-one field).
- **Checks** `ck_adjudication_label`, `ck_adjudication_scenario` (as an
  annotation's, from `datasets/0007`), `ck_adjudication_style`,
  `ck_adjudication_texts_digest` (as an annotation's, `datasets/0008`).
- **Foreign keys** `org_id` → `orgs_organization`, `item_id` →
  `datasets_annotationitem` and `adjudicator_id` → `accounts_user`, all `PROTECT`.
- **Indexes** `created_at`, and one per foreign key.
- **Append-only trigger** `trg_adjudication_append_only` (`BEFORE UPDATE OR DELETE`,
  for each row).
- **Personal data** the note, as an annotation's.
- **Written by** datasets: `record_adjudication` (`adjudications_create`,
  `research.manage`; 409 `not_disputed`), with the labelled example (`adjudicated`),
  the item's state and `annotation.adjudicated`. Insert only.
- **Read by** datasets selectors: `item_detail` and `item_rows` (with the item's
  annotations), `adjudicator_count` (a version's provenance).

## Audit

### `audit_auditevent`

One state change made through a service: who acted, on what, and what changed.
Append-only and written in the transaction of the change it records, so the two
commit or roll back together (ADR-0016). It never holds a customer's personal
data: a customer's name or address appears in `changes` only as
`{"changed": true}`, and identifier values, conflict submissions and transcripts
not at all.

Model `audit.AuditEvent` · created by `audit/0001_initial`, trigger by
`audit/0002_auditevent_append_only` · org-scoped · append-only

| Column | Type | Null | Default | Meaning |
|---|---|---|---|---|
| `id` | uuid | no | UUIDv7 | Primary key |
| `created_at` | timestamptz | no | insert time | When the change was recorded |
| `updated_at` | timestamptz | no | insert time | Set at insert, microseconds after `created_at`; the trigger keeps it from changing |
| `action` | varchar(64) | no | — | What happened, from the catalogue `domain.audit.AuditAction` (`org.created`, `member.role_changed`, `communication.ingested`, …) |
| `subject_type` | varchar(32) | no | — | What it happened to: `organization`, `membership`, `invitation`, `api_key`, `product`, `campaign`, `policy`, `customer`, `identity_conflict` or `communication` |
| `subject_id` | uuid | yes | null | The subject's id; no foreign key, so the row outlives its subject |
| `subject_label` | varchar(120) | no | `''` | A handle that is never a customer's personal data: a MID, a product code, a campaign name, a key prefix, an organization's slug; a member's or invitee's email (the organization's own users) |
| `actor_kind` | varchar(16) | no | — | `member`, `api_key` or `system` |
| `actor_user_id` | uuid | yes | null | The acting member's user; no foreign key |
| `actor_api_key_id` | uuid | yes | null | The acting API key; no foreign key |
| `actor_display` | varchar(200) | no | `''` | Snapshot at write time: the member's email, the key's name and prefix (`crm (ig_1a2b3c4d)`), or the system's name (`bootstrap`) |
| `actor_role` | varchar(16) | no | `''` | The member's role at write time; empty for keys and the system |
| `request_id` | varchar(64) | no | `''` | The request id the request middleware bound to the log context |
| `job_id` | varchar(64) | no | `''` | The Procrastinate job id the worker bound to the log context; empty for requests, and so far always empty: no audited write runs in the worker yet |
| `changes` | jsonb | no | `{}` | `{field: {"before": …, "after": …}}` (`domain.audit.changes_between`); a personal-data field as `{"changed": true}` |
| `context` | jsonb | no | `{}` | Counts, related ids and reason codes (a role, the identifier kinds submitted, the candidate customers' ids, the new organization's owner); never personal data |
| `org_id` | uuid | no | — | Owning organization; `org.created` belongs to the new organization |

- **Primary key** `audit_auditevent_pkey` (`id`).
- **Check** `ck_auditevent_actor_shape`: a `member` names a user and no key, an
  `api_key` a key and no user, the `system` neither.
- **Foreign keys** `org_id` → `orgs_organization`, `PROTECT`. The actor and
  subject ids have none, so deleting a user or a key never touches history;
  the organization, which every event references, can never be deleted.
- **Indexes** `ix_auditevent_org_created` (`org_id`, `created_at DESC`),
  `ix_auditevent_org_subject` (`org_id`, `subject_type`, `subject_id`),
  `ix_auditevent_org_action` (`org_id`, `action`, `created_at DESC`), and
  Django's `org_id` and `created_at`.
- **Append-only trigger** `trg_auditevent_append_only` (`BEFORE UPDATE OR
  DELETE`, for each row).
- **Written by** `audit.services.record`, which raises
  `NotInTransactionError` outside a transaction and binds `request_id` and
  `job_id` from the log context. Each update reads its row again under a row
  lock and computes `changes` from that read, so overlapping writes record
  what each changed against what the one before left, and a request that
  changes nothing records nothing. Every service an API write reaches calls
  it:
  orgs (`create_organization`, `update_organization`, `change_member_role`,
  `remove_member`, `invite_member`, `revoke_invitation`, `accept_invitation`,
  `create_api_key`, `revoke_api_key_for`, `bootstrap`), catalog
  (`create_product`, `update_product`, `create_campaign`, `update_campaign`,
  `add_policy_version_for`), customers (a new customer, `update_customer`,
  `add_identifier`, a refused conflict, whose event commits with the conflict
  in its own transaction), communications (`ingest`, created rows only) and
  exports (`download`: the `export.downloaded` row an export writes in its own
  transaction before the file is returned, with the kind, format, filters and
  row count and never a row's content; ADR-0023) and the retention purge
  (`communications.retention`: one `retention.purged` row per batch, system
  actor `retention`, subject the organization, context the kind
  (`communications` or `identity_conflicts`), count, cutoff and window;
  ADR-0024), and datasets (`create_dataset`, `create_task`, `close_task`,
  `record_annotation`, `record_adjudication`, `cut_version`: ids, counts and states,
  never a note, a text, or a label before the item has two; ADR-0029).
  `tests/api/test_audit_coverage.py` maps every mutating API operation.
- **Read by** `audit.selectors.audit_events_of`, through
  `orgs.services.audit_events_for` (`audit_events_list`, `audit.view`: owners
  and admins).

## Functions and triggers

Every function of ours that reads a table takes a fixed `search_path` and names the
table with its schema (ADR-0038, ADR-0039): `SET search_path = pg_catalog, public,
pg_temp`, with `pg_temp` last, so no temporary table and no caller's setting chooses
what it reads. That is the five below that say so, each created again by its own app's
`*_trigger_search_path` migration with its body otherwise unchanged
(`apps/api/tests/integration/test_trigger_search_path.py` holds each body to the one
it had, and fails for a new function that neither has the setting nor is listed as
reading no table). No function is `SECURITY DEFINER`: each runs as its caller, and the
ones that read a table read it under the session's tenancy scope.

### `intentguard_org()`

The organization the session works for (ADR-0039). SQL, `STABLE`, `PARALLEL SAFE`,
created by `core/0001_tenancy` (reverse: `DROP FUNCTION`) and replaced by
`core/0002_org_only_in_org_scope` (`CREATE OR REPLACE`, which keeps its owner, its
grants and the policies that call it; reverse: `0001`'s body, which read `app.org_id`
whatever the scope's kind), with a SQL-standard body: `RETURN CASE WHEN
pg_catalog.current_setting('app.scope', true) = 'org' THEN
NULLIF(pg_catalog.current_setting('app.org_id', true), '')::pg_catalog.uuid END`.
NULL unless the session's scope is `org` and names an organization, so a policy's
`org_id = (SELECT intentguard_org())` is then true for no row: an id left set beside
the kind `auth`, an empty kind or an unknown one opens nothing. The application
cannot produce that state (one statement sets both settings, and only an `org` scope
has an id); the function does not rely on it. A malformed id under `org` is an error
(`22P02`) for every statement on a table under a policy, which fails closed. It reads
no table. Its body is
parsed when the function is created and stored with what it resolved to, so no
caller's `search_path` changes what it means, and it needs no `SET search_path` (which
would stop the planner inlining it). `PARALLEL SAFE` because it only reads a setting,
which a parallel worker inherits: the default (unsafe) would forbid a parallel plan
for every statement on a table whose policy calls it. Every row-security policy calls
it, inside a scalar subquery, so it runs once per statement. The setting is written by
one statement, `set_config('app.org_id', ..., false)` together with `app.scope`
(`core/tenancy_session.SET_SCOPE`): `core/tenancy.py` sends it for a scope, and the
pool's `reset` (`clear_session`) sends it with two empty strings when a connection
comes back.

### `intentguard_scope()`

The kind of scope the session is in (ADR-0039). SQL, `STABLE`, `PARALLEL SAFE`,
created by `core/0001_tenancy` (reverse: `DROP FUNCTION`), with a SQL-standard body:
`RETURN COALESCE(pg_catalog.current_setting('app.scope', true), '')`. `'org'`,
`'auth'`, `'system'`, or `''` for none (never set, or cleared). A policy's `(SELECT
intentguard_scope() = 'system')` opens every row to system scope, with the comparison
inside the subquery (see `communications_communication`, "Row security", for why);
from 5.2 the identity tables' policies also read `'auth'`. It reads no table, and is
bound and parallel-safe as `intentguard_org()` is.

### `intentguard_forbid_change()`

The trigger function behind every append-only table. PL/pgSQL, created by
`catalog/0002_policy_append_only` (reverse: `DROP FUNCTION IF EXISTS`). It
raises `<table> rows are append-only (<operation>)` with SQLSTATE `23000`
(`integrity_constraint_violation`), so the statement fails and Django raises
`IntegrityError`. A migration that adds an append-only trigger depends on
`catalog/0002_policy_append_only`.

| Trigger | Table | When | Created by |
|---|---|---|---|
| `trg_policy_append_only` | `catalog_policy` | `BEFORE UPDATE OR DELETE`, for each row | `catalog/0002_policy_append_only` |
| `trg_assessment_append_only` | `communications_assessment` | `BEFORE UPDATE OR DELETE`, for each row | `communications/0002_assessment_append_only` |
| `trg_shadowassessment_append_only` | `communications_shadowassessment` | `BEFORE UPDATE OR DELETE`, for each row | `communications/0009_shadow` |
| `trg_contactattempt_append_only` | `contacts_contactattempt` | `BEFORE UPDATE OR DELETE`, for each row | `contacts/0002_contactattempt_append_only` |
| `trg_customermerge_append_only` | `customers_customermerge` | `BEFORE UPDATE OR DELETE`, for each row | `customers/0007_customermerge_append_only` |
| `trg_decision_append_only` | `decisions_decision` | `BEFORE UPDATE OR DELETE`, for each row | `decisions/0002_decision_append_only` |
| `trg_decisioninput_append_only` | `decisions_decisioninput` | `BEFORE UPDATE OR DELETE`, for each row | `decisions/0002_decision_append_only` |
| `trg_auditevent_append_only` | `audit_auditevent` | `BEFORE UPDATE OR DELETE`, for each row | `audit/0002_auditevent_append_only` |
| `trg_labeledexample_append_only` | `datasets_labeledexample` | `BEFORE UPDATE OR DELETE`, for each row | `datasets/0002_labeledexample_append_only` |
| `trg_annotation_append_only` | `datasets_annotation` | `BEFORE UPDATE OR DELETE`, for each row | `datasets/0005_annotation_append_only` |
| `trg_adjudication_append_only` | `datasets_adjudication` | `BEFORE UPDATE OR DELETE`, for each row | `datasets/0005_annotation_append_only` |
| `trg_datasetversion_append_only` | `datasets_datasetversion` | `BEFORE UPDATE OR DELETE`, for each row | `datasets/0003_registry` |
| `trg_datasetitem_append_only` | `datasets_datasetitem` | `BEFORE UPDATE OR DELETE`, for each row | `datasets/0003_registry` |
| `trg_experimentrun_append_only` | `experiments_experimentrun` | `BEFORE UPDATE OR DELETE`, for each row | `experiments/0003_run_append_only` |
| `trg_modelpromotion_append_only` | `modelregistry_modelpromotion` | `BEFORE UPDATE OR DELETE`, for each row | `modelregistry/0005_promotions` |
| `trg_calibration_append_only` | `modelregistry_calibration` | `BEFORE UPDATE OR DELETE`, for each row | `modelregistry/0007_calibration` |
| `trg_review_append_only` | `reviews_review` | `BEFORE UPDATE OR DELETE`, for each row | `reviews/0002_review_append_only` |
| `trg_egressconsent_append_only` | `orgs_egressconsent` | `BEFORE UPDATE OR DELETE`, for each row | `orgs/0009_llm` |
| `trg_llmcall_append_only` | `communications_llmcall` | `BEFORE UPDATE OR DELETE`, for each row | `communications/0012_llm_calls` |

- Each trigger's reverse SQL is `DROP TRIGGER IF EXISTS`.
- Row triggers do not fire on `TRUNCATE`. The test runner flushes tables with
  it; no application code issues it.
- `apps/api/tests/integration/test_append_only.py` finds the append-only
  tables through `pg_trigger` (trigger names `trg_%_append_only`), checks
  that each rejects a raw UPDATE and DELETE, and checks that every foreign
  key from their models is `PROTECT`.

### `intentguard_review_has_audit_event()`

EC4b in the database (ADR-0019). PL/pgSQL, created by
`reviews/0003_audit_invariants` (reverse: `DROP FUNCTION IF EXISTS`) and created
again by `reviews/0004_trigger_search_path` with `SET search_path = pg_catalog,
public, pg_temp` and `public.audit_auditevent` (its reverse restores `0003`'s). Behind
the constraint trigger `ctrg_review_audit_event` (`AFTER INSERT ON
reviews_review`, for each row, `DEFERRABLE INITIALLY DEFERRED`): when the
transaction commits, or at `SET CONSTRAINTS ALL IMMEDIATE`, it raises
`reviews_review <id> has no audit event` (SQLSTATE `23000`) unless an
`audit_auditevent` row with `subject_type = 'review'` and the review's id
exists. pytest-django's teardown runs `check_constraints()`, so a test that
writes a review without its event fails.

### `intentguard_human_decision_has_review()`

The other half of EC4b. PL/pgSQL, created by `reviews/0003_audit_invariants`
(reverse: `DROP FUNCTION IF EXISTS`) and created again by
`reviews/0004_trigger_search_path` with `SET search_path = pg_catalog, public,
pg_temp` and `public.reviews_review` (its reverse restores `0003`'s). Behind the
constraint trigger
`ctrg_decision_human_review` (`AFTER INSERT ON decisions_decision`, for each
row, `DEFERRABLE INITIALLY DEFERRED`): a version with `source <> 'engine'`
commits only if a `reviews_review` row has it as `resulting_decision_id`;
otherwise it raises `decisions_decision <id> (source <source>) has no review`
(SQLSTATE `23000`). Together with the review's own trigger, every human
version has a review, and every review has an audit event.
`apps/api/tests/integration/test_review_audit_invariant.py` shows both
refusals.

### `intentguard_model_status_promoted()`

EC3 in the database (ADR-0030). PL/pgSQL, created by `modelregistry/0005_promotions`
(reverse: `DROP FUNCTION IF EXISTS`) and replaced by `0008_project_candidates` (its
reverse restores `0005`'s and is refused while the project holds a trained version),
then created again by `modelregistry/0010_trigger_search_path` with `SET search_path =
pg_catalog, public, pg_temp` and its two tables named `public.` (its reverse restores
`0008`'s). Behind the constraint triggers
`ctrg_modelversion_status_promoted` (`AFTER INSERT OR UPDATE OF status, org_id ON
modelregistry_modelversion`) and `ctrg_modelpromotion_status_promoted` (`AFTER
INSERT ON modelregistry_modelpromotion`), both for each row and `DEFERRABLE
INITIALLY DEFERRED`. When the transaction commits, or at `SET CONSTRAINTS ...
IMMEDIATE`, it reads the version as it is then and walks its promotions oldest
first (`created_at`, then `id`): they start where a version starts (`candidate` for
an organization's and, from `modelregistry/0008_project_candidates` (ADR-0031), for a
project version of a bundle family, a model trained on a project dataset; `active`
for every other project version, the built-ins), each moves from where the one
before left it (else `model_promotion_history`) and belongs to the version's owner
(else `model_promotion_owner`), and the version's status is where the newest left
it (else `model_status_promoted`). Each refusal is SQLSTATE `23000` with the
constraint name given, which `core.db.violated_constraint` reads; the messages
name ids and statuses only. The promotion services run the check inside their
transaction (`SET CONSTRAINTS ... IMMEDIATE`, then `DEFERRED` again).
`apps/api/tests/integration/test_model_status_invariant.py` shows each refusal
under raw writes.

### `intentguard_modelversion_pinned()`

What a model version is never changes (ADR-0030). PL/pgSQL, created by
`modelregistry/0006_version_pinned` (reverse: `DROP FUNCTION IF EXISTS`). Behind
`trg_modelversion_pinned` (`BEFORE UPDATE ON modelregistry_modelversion`, for each
row; reverse `DROP TRIGGER IF EXISTS`): an UPDATE that changes `id`, `org_id`,
`name`, `version`, `family`, `artifact_uri`, `artifact_sha256`, `artifact_size`,
`base_model` or (replaced by `modelregistry/0009_llm_models`, whose reverse restores
`0006`'s) `credential_id` (`IS DISTINCT FROM` the stored value) raises SQLSTATE `23000` with the
constraint name `model_version_pinned`; the message names the row's id only. A write
of the same values passes, as the built-ins' sync does. Status, label,
description, metrics and the default flag stay writable.
`apps/api/tests/integration/test_model_status_invariant.py` shows each refusal.

### `intentguard_providercredential_pinned()`

A provider credential's endpoint never moves (ADR-0036). PL/pgSQL, created by
`orgs/0009_llm` (reverse: `DROP FUNCTION IF EXISTS`), behind
`trg_providercredential_pinned` (`BEFORE UPDATE OR DELETE ON orgs_providercredential`,
for each row). It raises (SQLSTATE `23000`, constraint `provider_credential_pinned`) on
any DELETE; on an UPDATE of `id`, `org_id`, `provider`, `base_url`, `host`, `model`,
`secret_prefix` or `created_by_id`; and, once a row is revoked, on an UPDATE that makes
it active again, writes a token back or moves `revoked_at`. Another endpoint or model
is another credential, so the version that names it means what it meant when it was
registered.

### `intentguard_calibration_owner()`

A calibration belongs to its model version's owner (ADR-0031). PL/pgSQL, created by
`modelregistry/0007_calibration` (reverse: `DROP FUNCTION IF EXISTS`) and created again
by `modelregistry/0010_trigger_search_path` with `SET search_path = pg_catalog, public,
pg_temp` and `public.modelregistry_modelversion` (its reverse restores `0007`'s). Behind
`trg_calibration_owner` (`BEFORE INSERT ON modelregistry_calibration`, for each row;
reverse `DROP TRIGGER IF EXISTS`): an insert whose `org_id` is not its version's
(`IS NOT DISTINCT FROM`) raises SQLSTATE `23000` with the constraint name
`calibration_owner`; the message names the row's id only. A built-in's one
calibration is therefore the project's, and an organization's model's is its own.
`apps/api/tests/integration/test_calibrate.py` shows the refusal.

### `intentguard_policy_model_active()`

The other fact of ADR-0030. PL/pgSQL, created by `catalog/0004_policy_model`
(reverse: `DROP FUNCTION IF EXISTS`) and created again by
`catalog/0015_trigger_search_path` with `SET search_path = pg_catalog, public, pg_temp`
and its three tables named `public.` (its reverse restores `0004`'s). Behind the
constraint triggers
`ctrg_policy_model_active` (`AFTER INSERT ON catalog_policy`) and
`ctrg_modelversion_in_use` (`AFTER UPDATE OF status, org_id ON
modelregistry_modelversion`), both for each row and `DEFERRABLE INITIALLY
DEFERRED`. For a policy version, it checks its campaign's newest version as it is
at the check: it names no model, or an `active` one that is the project's or the
campaign's organization's (else `policy_model_active`). For a model version, it
checks that no campaign's newest version names it unless it is still so (else
`model_in_use`, which `demote` turns into its 409). Older versions are history
and are not checked. SQLSTATE `23000`; the messages name ids only. The function
lives in the catalogue's migration because the registry sits below the catalogue.

### `intentguard_campaign_window_policy_fixed()`

A campaign's window policy never changes (ADR-0035). PL/pgSQL, created by
`catalog/0010_window_policy_fixed` (reverse: `DROP FUNCTION IF EXISTS`). Behind the
trigger `trg_campaign_window_policy_fixed` (`BEFORE UPDATE OF window_policy ON
catalog_campaign`, for each row): it raises SQLSTATE `23000` when the new
`window_policy` differs from the old one, and returns the row otherwise. The message
names no value.

## Third-party tables

The migrations of installed apps create these tables. They are described
here without column detail.

| Tables | App | What they hold |
|---|---|---|
| `auth_group`, `auth_group_permissions`, `auth_permission` | Django auth | Groups and model permissions, which gate staff in the admin through `accounts_user_groups` and `accounts_user_user_permissions` |
| `django_content_type` | Django contenttypes | One row per model; permissions and the admin log point at it |
| `django_session` | Django sessions | Database-backed sessions behind the session cookie; the session data holds the signed-in user and the active organization (`active_org_id`) |
| `django_admin_log` | Django admin | Changes staff made in the internal admin |
| `django_migrations` | Django | Applied migrations |
| `account_emailaddress`, `account_emailconfirmation` | django-allauth | Users' email addresses and their verification; `accept_invitation` and `bootstrap` write a verified primary address |
| `procrastinate_jobs`, `procrastinate_events`, `procrastinate_periodic_defers`, `procrastinate_workers` | Procrastinate | The job queue: jobs (`score_communication`, one per communication through the queueing lock `score:<communication id>`, and the nightly `purge_expired_text`), their events, periodic deferrals and worker heartbeats. Job arguments carry ids and timestamps, never text |

Procrastinate also creates the types `procrastinate_job_status`,
`procrastinate_job_event_type` and `procrastinate_job_to_defer_v1`, its
`procrastinate_*` functions, and seven triggers on `procrastinate_jobs`. The
dictionary test leaves out views and functions whose names start with a
third-party app's label (`procrastinate_`, `auth_`, `account_` and so on) or
with `django_`.
