# ADR-0039: Row Level Security

Status: accepted, begun · Date: 2026-11-24 · Slice 5.1a (`12-phase-5-plan.md`, "5.1a Tenancy scope, with one pilot table"; continued in 5.1b and 5.2; builds on ADR-0009 and ADR-0038)

## Context
Tenancy was a convention. Every tenant table carries `org` (ADR-0009), and a selector is
expected to start with `.for_org(org)`; the managers return everything, and about fifteen
queries filter by `org=` directly. A query that forgets its filter, a join that crosses
organizations or a raw statement that leaves the organization out returns another tenant's
rows, and nothing below the application notices. ADR-0038 gave the database a role it can
bind: the API and the workers no longer connect as a superuser or as the tables' owner.

Two facts of the code decide how a policy can know whose request it serves:
- Django runs each query outside `atomic()` in a transaction of its own (autocommit), and a
  request cannot be wrapped in one: three views are async, and Django refuses
  `ATOMIC_REQUESTS` with async views. `SET LOCAL` lasts one transaction, so it cannot carry a
  request's organization.
- Every process takes its connections from a psycopg pool inside the process
  (`OPTIONS["pool"]`, `CONN_MAX_AGE = 0`). A session is handed from one request or job to the
  next, and two helpers hand a connection back in the middle of a request (a stream's read,
  the wait on an LLM provider).

## Decision

### What it covers, and what it does not
Row security is the second line, not the first: selectors keep their filters. A policy
catches the query that forgot its filter, the join that crosses organizations, the raw
statement that left the organization out and the write that names another organization's id.
It does not stop someone who can run arbitrary SQL as the runtime role: that role sets its
own scope. A role per tenant would, and is not planned.

### A scope, carried by the session
A thread works in one scope at a time, held in a context variable (`core/tenancy.py`):

| Scope | Sees | Writes |
|---|---|---|
| none (the default, in every process) | No tenant row | Nothing |
| `org`, with an id | That organization's rows (and, from 5.2, the project's rows of the registries) | That organization's rows |
| `auth` | The identity tables only (their policies arrive in 5.2) | Nothing |
| `system`, with a reason | Every row | Every row |

The session carries it as two settings, set by one statement so it never holds one scope's
id with another's kind: `SELECT set_config('app.org_id', %s, false), set_config('app.scope',
%s, false)`. Two functions read them for every policy (`core/0001`): `intentguard_org()`
(the organization, or NULL) and `intentguard_scope()` (`org`, `auth`, `system`, or `''`).
`current_setting(name, true)` is NULL for a name the session never set and `''` once it was
set and cleared; both are no scope. `intentguard_org()` is NULL unless the kind is `org`
(`core/0002`): the application cannot leave an id beside another kind, and the database
does not rely on that, so `auth` scope, no scope and a kind nobody defined open no
organization's rows whatever `app.org_id` holds.

**No default scope in any process.** No setting and no environment variable names a scope:
the API, each worker, a management command, a shell and the test settings all start with
none, so a query that runs before a scope is entered sees no tenant row and writes none.

### Four layers keep the session and the thread in step
A session setting outlives the request that made it, so the pool must never hand a session
on with it.
1. **Every checkout applies the scope the thread is in, none included.** Django sends
   `connection_created` on every `connect()`, and with a pool that is a checkout. A connection
   handed back mid-request comes back with the right scope, and one that carried someone
   else's starts clean. In the worker the same holds per job: Procrastinate's Django app
   closes old connections before and after every task, in the task's thread, so a job's first
   query is a checkout.
2. **Entering a scope applies it at once** to the connection the thread holds; leaving
   restores the one before.
3. **The pool's `reset` clears both settings** when a connection returns
   (`core/tenancy_session.clear_session`, in `OPTIONS["pool"]`), and the pool discards a
   connection the reset cannot clear. A connection handed back inside `atomic()` is not in
   autocommit, so the reset commits its statement: a rollback would undo it.
4. **Before every statement an `execute_wrapper` compares** the scope last applied to the
   connection with the thread's, in Python (about 1.5 µs, no round trip), and applies it again
   when they differ. A difference between two known scopes is a defect of the layers above:
   a deployment repairs it and logs `tenancy_scope_repaired`; the suite, and the worker
   subprocess it starts, fail the statement instead (`TENANCY_FAIL_OUT_OF_STEP`, which says
   how a difference is met and never names a scope).

The scope statements go through the driver's own cursor, not Django's, so a query count in a
test sees only the code's own queries.

**A `SET` that a rollback undid.** Postgres undoes a `SET` made in a transaction or savepoint
that rolls back (a release and a commit keep it), and Python's record of what was applied
does not see that happen. So a scope applied inside a transaction is recorded with a witness:
a commit hook that does nothing, registered in that transaction. Django drops a
transaction's hooks when it commits or rolls back, and drops the hooks registered under a
savepoint when that savepoint rolls back. Once the witness is gone the record is unknown and
the wrapper applies the scope before the next statement. A depth alone could not tell a
transaction from the next one entered at the same depth. Under manual transaction
management (`set_autocommit(False)` outside `atomic()`) nothing marks a rollback, so a
record is never trusted there and every statement applies first.

**A rollback Django's transaction API did not make** drops no hook, so it is seen only as
the statement that makes it: the record is forgotten after any statement through Django's
cursor whose text names `ROLLBACK` or `ABORT` as a word, anywhere in it (after a comment,
after another statement, in any case), and after any statement that is not plain text (a
composed one cannot be read). Reading the text costs under a microsecond for a query of the
ORM's and 0.1 ms for a 180 kB bulk insert (two substring searches of the upper-cased text;
a regular expression over the text itself took 4 µs and 1.5 ms).

**The limit of layer 4.** The record survives only the rollbacks it can know of: the ones
Django's API sends and the ones whose statement passes through Django's cursor. A rollback
sent on the driver's own connection (`connection.connection`), or made by a procedure that
ends the transaction itself, is seen by nothing: the session would hold the scope the
transaction began in, the record would say the newer one, and no statement would be
repaired or refused. A thread in system scope that entered an organization's inside such a
transaction would go on reading every organization's rows wherever a query forgot its
filter. Nothing in live code does it: transactions are made with `atomic()` alone, and
`tests/unit/test_transaction_control_reach.py`
fails for a transaction call below `atomic` (`savepoint_create`, `savepoint_rollback`,
`set_autocommit`, `commit()`, `rollback()`), for the driver's connection, and for SQL text
that controls a transaction or calls a procedure, anywhere under `src/`. Its exceptions
are `core/tenancy.py`, the pool's reset, and the `BEGIN` that opens a PL/pgSQL function's
block in a migration, each with its reason.

**Change the scope in sync code, on the thread that runs the queries.** A scope entered on
the event loop reaches that thread only as a context copy, so nothing applies it until layer
4 meets the difference. The entry points below are all sync, and an async task only declares
its scope.

**A deferred constraint trigger reads under the scope the session holds at commit.** So a
scope is left after the transaction it wrote in, never before its commit: left earlier, the
trigger sees no row and refuses the commit.

### Where a scope is entered
The table is the whole list. What `tests/integration/test_scope_reach.py` closes is the wide
part of it: every reference to `system_scope` and `auth_scope` in live code (a call, the
name under an alias, an attribute, the name as a string, at import time or inside a
function), the two places that enter a request's scope, and every command that opts into
system scope, each with its reason. What makes a scope from parts (`Scope`, `_entered`, the
variable) is `core/tenancy.py`'s alone: no other module imports or names it. An
organization's scope may be entered by any code and is not listed; that the periodic work
enters the right one is `test_periodic_scopes.py`'s.

| Where | Scope |
|---|---|
| `OrgContextMiddleware`: a member's request, once the membership is found; left when the request ends | `org` |
| `orgs.selectors.memberships_for_user`, `membership_for`, `api_key_by_prefix`, and `invitation_by_token` without a lock: the lookups that find the organization. They return rows already read, never a queryset | `auth` |
| `ApiKeyAuth`: the key lookup, then the request, the `last_used_at` update first. The auth class is not a block around the view, so the middleware opens a boundary (`request_boundary`) that leaves whatever was entered inside it. Outside a boundary nothing would leave the scope, so none is entered: the update alone runs in the organization's scope and the request goes on with none | `auth`, then `org` |
| A stream's reads and its access re-check (`core/sse.in_org`): they run after the middleware has returned | `org`, per read |
| Accepting an invitation: the token is looked up in `auth` scope, and the accept, its locked read included, runs in the invitation's organization's | `auth`, then `org` |
| Creating an organization: none exists yet | `system` |
| The admin: a request whose path starts with `/internal/admin/`, from a signed-in staff user. Never the user alone: a staff user's `/api/v1/*` request runs in its organization's scope like anyone's | `system` |
| A job for one entity (`per_entity`): one read of the entity's organization in system scope, then the body in that organization's scope | `system` for one read, then `org` |
| A job for one organization (`per_org`) | `org` |
| A periodic task (`selects_work`): system scope for the query that selects its work, and each unit of work in its organization's scope | `system` to select, `org` to work |
| A task that touches no tenant table (`no_tenant_data`: `remove_old_jobs`, `core.ping`) | none |
| A management command whose class says `tenancy_scope = "system"`: `migrate` (a subclass of Django's, since data migrations read tenant rows), `bootstrap`, `seed_demo`, `purge_expired`, `discover_inbox`, `retry_failed_scoring`, `rotate_credentials`, the research and registry commands | `system` |
| `scoring_worker`, `llm_stub`, `check_database_role`, `export_openapi`, `shell`, any command that says nothing. A command of ours that says nothing runs in none however it was called: `call_command` from code that holds a scope gives it none of it | none |
| A test: an autouse fixture enters `system` for it. The test settings set nothing | `system` |

- **A command starts with none** because `scoring_worker` is one: it runs the worker in its
  own process, and Procrastinate copies the caller's context into each job's thread. A scope
  the command entered would be every job's, and a job that forgot its own would read every
  tenant.
- **Every task carries one declaration** (`core/task_scope.py`), directly under `@app.task`,
  and `tests/unit/test_task_scopes.py` fails for one without it. A declaration sets the body's
  scope whatever the thread held, so a job run in a test's process meets what a deployed
  worker's job meets. `per_entity` takes the owning slice's selector, not a model: the read
  stays in the slice that owns the table.
- **A periodic task selects in system scope and works per organization.** `sweep_batches`,
  `close_windows` (its three passes), the retention purge, `discover_inbox` and
  `poll_provider_batches` each read which units are due in system scope, with each unit's
  organization, and handle each in that organization's scope. `retry_stalled_jobs` selects
  nothing of a tenant and settles an abandoned job's record or communication in the scope of
  its organization. The operator's `retry_failed_scoring` does the same, selecting for
  itself. A statement that touched several organizations at once is now one per
  organization; 5.2 measures what that costs.
- **Each of those entries starts with no scope, whatever its caller held**
  (`tenancy.starts_unscoped`: the services behind the five tasks, `settle_abandoned`, and
  `retry_failed_scoring`). A test's own scope is system and so is a command's, and system
  scope sees every row: without this a unit that forgot its organization's scope would pass
  every in-process test and see nothing in a deployed worker, where a due window would be
  closed as having no input, an abandoned job's communication left pending, and a batch
  completed while its communications still wait.
- **One unit's failure does not stop the others.** `close_windows` and the provider-batch
  poll count a unit that fails and go on. The retention purge and the batch sweep log the
  unit by its id and the error's type, finish the rest, then fail with the first error, so
  the job is seen to have failed: organizations come in the same order every night, and one
  that failed would otherwise keep every later one's text past its window.
- **A unit widened to system scope would change no outcome**, since the services keep their
  own filters. So `tests/integration/test_periodic_scopes.py` calls each entry from no scope
  and holds each unit, and every write it makes to a tenant table, to its organization's
  scope with a spy; `test_rls_worker.py` does the same for the provider-batch poll.
- **The row lock of an `auth` lookup.** `SELECT ... FOR UPDATE` is a write as far as row
  security goes, and `auth` scope never writes. So the accept flow looks the token up
  without a lock in `auth` scope, enters the organization's scope, and reads again under the
  lock there.

### The pilot policy
One table is under a forced policy in 5.1a: `communications_communication`, which every
ingest, scoring, list and maintenance path touches (`communications/0018`, its expression
as `communications/0019` left it). This is the text 5.1b copies:

```sql
ALTER TABLE communications_communication ENABLE ROW LEVEL SECURITY;
ALTER TABLE communications_communication FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON communications_communication
    USING (org_id = (SELECT intentguard_org())
           OR (SELECT intentguard_scope() = 'system'))
    WITH CHECK (org_id = (SELECT intentguard_org())
                OR (SELECT intentguard_scope() = 'system'));
```

The scalar subqueries make each function run once per statement, not once per row. `FORCE`
binds the owner too, so the suite and `migrate`, which connect as the owner, meet the
policy. No policy names a role. A row lock (`FOR UPDATE`, `FOR NO KEY UPDATE`, `FOR SHARE`,
`SKIP LOCKED`) takes only rows that pass the `USING` of both reading and updating, which is
one expression here: a scope locks the rows it sees, as before. Advisory locks are
unaffected.

**The comparison is inside the subquery, for the planner.** The planner cannot see into a
scalar subquery, and it multiplies the policy's selectivity into every scan of the table,
in every scope. `0018` wrote the system arm as `(SELECT intentguard_scope()) = 'system'`: a
subquery's result compared with a constant, which is taken for 1 row in 200. Every scan was
then estimated at about `1/ndistinct(org_id) + 0.005` of its rows: fifty times too few on
the dev database (178 estimated against 8,700 for one organization), where the first page
of an organization's list was already planned as a read and sort of all its rows (12 ms)
instead of 54 rows off the `created_at` index (0.4 ms). As a boolean subquery, `(SELECT
intentguard_scope() = 'system')`, the arm is taken for 1 in 2, and the estimate is about
half the truth whatever the organization's size. Both forms are true for the same rows
(`intentguard_scope()` is never NULL). `communications/0019` is an `ALTER POLICY`, and
`tests/integration/test_rls_estimate.py` holds the estimate for an organization's rows
within five times their count on an analyzed table of one large organization among forty,
and fails on `0018`'s form (88 estimated against 3,000; 1,537 now).

**What the policies do not hide.** Foreign-key and unique checks bypass row security, so
constraints behave as before; and so their outcome tells something. A write in one
organization's scope that names another organization's row by id succeeds when the row
exists and fails (`23503`) when it does not, and a unique index that leaves `org_id` out
(on the pilot table, the primary key alone) refuses a value another organization holds:
either is a yes or no about a row the scope cannot read. The ids are UUIDv7, which are not
guessable, and the services look a referenced row up through a `.for_org()` selector before
they write, which is what keeps another organization's id from reaching a constraint: the
filter, not the policy. After 5.1b a child row's policy checks the child's `org_id` alone,
never that its parent is the same organization's. Composite `(org_id, id)` foreign keys
would make the database hold that, at the cost of a unique index per referenced table and
a rewrite of each constraint; 5.1b or 5.2 weighs them for the links worth most (a
communication's customer and campaign, a decision's inputs).

The two functions (`core/0001`) are `STABLE` and `PARALLEL SAFE`, with SQL-standard bodies
(`RETURN ...`). A function is parallel-unsafe unless it says otherwise, and the planner
gives no parallel plan to a statement whose table's policy calls an unsafe function; the
bodies are bound when the functions are created, so no caller's `search_path` changes what
they resolve to, and they stay inlinable (a `SET search_path` clause would stop that).

A statement a policy refuses is SQLSTATE 42501 and can only be a bug. It is logged where it
happens as `tenancy_refused` with the table's name and the scope's kind, which is all
Postgres's message holds, and the API answers 500 and logs `tenancy_refused` again with the
path. A missing privilege is 42501 too: the two are told apart by the policy's message
(`core.db.row_security_refusal`), which Postgres words in English unless `lc_messages` says
otherwise, and a missing privilege stays the `unhandled_api_error` it was. The same code
with "query would be affected by row-level security policy" is a statement on the table while
`row_security` is off: it is named `tenancy_refused` too, and a process refuses to serve in
that state (below). A server that words its messages in another language (`lc_messages`)
would report a refusal as a plain 42501: the Compose database and a default RDS instance
speak English, and a deployment that changes it loses the name, not the refusal.

### What ADR-0038 left for this slice
- The five trigger functions that read another table are created again with `SET search_path
  = pg_catalog, public, pg_temp` and their tables named `public.`, each by its own app's
  migration (`reviews/0004`, `catalog/0015`, `modelregistry/0010`); their bodies are
  otherwise unchanged, and `test_trigger_search_path.py` holds them to the ones they had.
  One migration for all five would have to depend on three apps' migrations, and the
  migration tests that walk one app back with every other app at its head could then build
  no plan. They still run as their caller, under the session's scope.
- `check_database_role` and `/ready` also refuse a session whose `row_security` is off: a
  statement a policy would filter is an error then, so it is a refusal to serve, not a leak.
- `tenancy_refused` matches the policy's message, never every 42501.

### No transaction-mode pooler
The scope is a session setting. A pooler that gives each transaction of a client to whatever
server session is free hands one client's settings to the next: PgBouncer in transaction (or
statement) mode, and RDS Proxy unless it pins the session, are incompatible with this design.
**Django's own pool, inside the process, is the only pooler.** A session-mode pooler keeps a
client on one session and is safe, provided it resets a session it hands on. This is a
condition of any deployment (`12-phase-5-plan.md`, group b, RDS).

## Consequences
- A request costs four or five more statements: the checkout's, the `auth` lookup's two and
  the organization's two (about 0.17 ms each on the laptop). A job costs the same. Nested
  scopes that are already in step cost nothing.
- A test's own work runs in system scope, entered by an autouse fixture that pytest sets up
  first, so the other fixtures and pytest-django's `check_constraints` at teardown run in it
  too. A thread a test starts begins with its starter's scope (`conftest.py` gives it one):
  thirty tests start plain threads, which begin with an empty context and would see no row.
  Only the scope travels; a deployment's threads keep the default.
- The failure-injection worker starts with the test settings, which define no scope, so it
  hides no job that forgot its own: `test_rls_worker.py` runs each organization's jobs in it.
- The owner is bound by the forced policy. A superuser and a role with BYPASSRLS are not,
  which is why `check_database_role` refuses to serve as one (ADR-0038), and why a dump role
  needs BYPASSRLS (5.3).
- A new tenant table ships its policy, with `FORCE`, in the migration that creates it, and a
  selector still starts with `.for_org(org)` (from 5.1b, `test_rls_catalog.py`).
- **Deploying the pilot.** `ENABLE` and `FORCE` take an `ACCESS EXCLUSIVE` lock on the
  busiest table for the length of the migration's transaction, and a process started before
  it sends no scope: after `communications/0018` commits, an old API or worker sees no
  communication and its writes are refused until it is replaced. Stop the API and the
  workers before `migrate`, as for the role script (`docs/runbooks/database-roles.md`).
- `COPY ... FROM` into a table under a policy is refused for every role the policy binds
  (`0A000`), the owner in system scope included, and `pg_dump` turns `row_security` off and
  fails for a role that cannot bypass. Nothing of ours copies in; a dump and a restore run
  as the superuser or a role with BYPASSRLS, never with `--enable-row-security`, which would
  dump the rows of whatever scope the session has, none, and say nothing (5.3).
- **An `UPDATE` or `DELETE` in the wrong scope changes no row and raises nothing.** Code that
  reads a row count of zero as "someone else settled it" (the batch records' conditional
  updates) would hide a wrong scope. Two kinds of test stand against that, and neither is
  every path. `test_rls_worker.py` starts a worker with no scope and runs, for two
  organizations, a scoring job, a batch record, an inbox scan, the purge, the guard pass of
  `close_windows` and the expiry of a stale batch, and calls the provider-batch tasks from
  a thread with no scope. In that worker `close_windows` has no due window and nothing to
  adopt, the stalled-job recovery has nothing stalled, and the sweep's units would read
  "nothing pending" with or without their scope: a missing scope in those four would pass
  it. They are run from no scope in `test_periodic_scopes.py`, with the other periodic
  units, and each of its tests fails when its unit's scope is taken away. A task or a unit
  added later is covered only when it is added to one of the two.
- **`pg_stats` shows nothing of a table under a forced policy** to the owner or the runtime
  role (the view hides a table whose row security is active for the reader); the planner
  reads `pg_statistic` itself and is unaffected. Read a table's statistics as the superuser
  (`docs/runbooks/database-roles.md`).

## Left for 5.1b and 5.2
- 5.1b: the pilot's three statements for the other 29 `OrgScopedModel` tables;
  `security_invoker` on the two views; the per-table proof.
- 5.2: the registries, the parent-scoped tables and the identity tables, which is where
  `auth` scope and a project row's write in system scope start to bind; the cost.

Found in the review of 5.1a, for those slices:
- **One `FOR ALL` policy does not fit the registries or the identity tables (5.2).** Every
  model-judged decision takes `FOR SHARE` on its model version's row
  (`modelregistry.services.serving.share_lock_status`), in the organization's scope, and
  the built-ins are project rows. A row lock must pass the `USING` of `UPDATE` too: if a
  project row may be updated in system scope only, the lock returns no row and every call a
  built-in scores fails as `ModelVersionInactiveError`. Widening one `FOR ALL` policy's
  `USING` instead would let any organization `DELETE` a project row (a delete is checked by
  `USING` alone), and `auth` in a `FOR ALL` policy would let `auth` scope delete memberships
  and keys. So 5.2 writes a policy per command: `SELECT` and `UPDATE` with the wide `USING`,
  `INSERT` and `UPDATE` with the strict `WITH CHECK`, `DELETE` with the strict `USING`, and
  `auth` in the `SELECT` policy alone; with a test that `FOR SHARE` on a project row in an
  organization's scope returns the row.
- **That recipe alone lets an organization adopt a project row (5.2).** An `UPDATE` is
  admitted by the wide `USING` (the project's row is visible) and its new row by the strict
  `WITH CHECK` (it names the caller's organization), so `UPDATE datasets_dataset SET org_id
  = <mine> WHERE id = <the project's dataset>` would pass in an organization's scope, and
  the dataset's versions and items would follow through their parent. A second permissive
  policy cannot forbid it (permissive policies are ORed). Where `org_id` cannot change the
  recipe is safe: `modelregistry_modelversion` pins it by trigger, and
  `experiments_experimentrun`, `modelregistry_calibration` and
  `modelregistry_modelpromotion` are append-only. `datasets_dataset` has no trigger at all,
  so **5.2 pins `datasets_dataset.org_id` by a trigger** (as `trg_modelversion_pinned` does;
  a column privilege cannot, against the table-level `GRANT UPDATE`), in the migration that
  writes the registries' policies, with a test that the update above is refused in an
  organization's scope and in system scope.
- **Two trigger functions fail open once the tables they read are under a policy (5.2).**
  `intentguard_policy_model_active` raises when it *finds* an offending row, and
  `intentguard_model_status_promoted` returns when it finds no version. Under an
  organization's scope neither sees another organization's model version, so a policy
  version naming one would commit. The other three raise when they find nothing, and stay
  closed. 5.1b's `test_rls_triggers.py` must show the cross-organization case refused under
  an organization's scope, and the two functions need the wider read to do it.
- **The policy's `OR` and the planner's estimates (5.2).** The policy rides as a filter
  beside the selector's own `org_id = ...`, which still drives the index; but the planner
  multiplies the filter's selectivity in, and a join or sort above the table may be planned
  for too few rows. The review round measured it on the pilot and `communications/0019`
  took the fifty-fold part out ("The pilot policy"); what is left is the system arm's one
  in two, on every table under the policy, so a join across six of them still compounds.
  5.2 compares estimated and actual rows for the lists, the status view and the purge scan,
  in an organization's scope and as a superuser.

Left by the review round for 5.1b: the stack-log step also fails on `tenancy_scope_repaired`,
`tenancy_scope_not_restored` and `tenancy_request_boundary_missing`; the H4 harness's set-up
enters a scope; and a read-only kind for selecting, which a policy's `USING` would pass and
its `WITH CHECK` would not, so that a write inside a selecting block is refused by the
database rather than seen by a spy.
