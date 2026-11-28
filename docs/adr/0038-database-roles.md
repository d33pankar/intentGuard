# ADR-0038: Database roles

Status: accepted · Date: 2026-11-24 · Slice 5.0 (`12-phase-5-plan.md`, "5.0 Database roles"; amends ADR-0014)

## Context
The migrations, the API, the workers and the test suite all connected as one role, the
bootstrap superuser `intentguard`, which also owned every table. ADR-0014 said so: a REVOKE
could not hold, because the role that ran the application could grant itself the privileges
back, and a superuser is not bound by privileges at all. What stood between the application
and the append-only history was a row trigger, and the application could still disable it
(`ALTER TABLE ... DISABLE TRIGGER`), skip it (`SET session_replication_role = replica`) or
empty the table (`TRUNCATE`, which row triggers do not see). Row Level Security (ADR-0039,
slices 5.1 and 5.2) has a second problem: a superuser and a role with BYPASSRLS are never bound
by a policy, and a table's owner is bound only when the policy is forced. Without a role to bind,
a policy proves nothing.

## Decision

### Three roles, grants outside the migrations
| Role | Is | Used by | Owns |
|---|---|---|---|
| `intentguard` | The bootstrap superuser | The operator only: the role script, `pg_dump`, a restore | Nothing in `public` |
| `intentguard_owner` | `LOGIN`, not a superuser, no `BYPASSRLS`, no `CREATEROLE`, no `REPLICATION`; `CREATEDB` where tests run | `migrate`, the test suite | Every table, view, sequence, function and type in `public` |
| `intentguard_app` | `LOGIN`, not a superuser, no `BYPASSRLS`, no `CREATEDB`, no `CREATEROLE`, no `REPLICATION` | The api, the three workers, the dev loop, commands run in the stack | Nothing: `SELECT`, `INSERT`, `UPDATE`, `DELETE` on tables, `USAGE` on sequences, `EXECUTE` on routines; no `TRUNCATE`, `REFERENCES`, `TRIGGER`, `MAINTAIN` or `CREATE` |

- **`infra/postgres/roles.sql`** (psql, run by the superuser, idempotent) makes the roles and
  puts back what was changed by hand: their attributes, the settings stored for them in any
  database (`ALTER ROLE ... RESET ALL`, `IN DATABASE ... RESET ALL`) and the roles they were made
  members of. It hands the objects of `public` of a database made before the slice to the owner
  with an `ALTER ... OWNER` each (`REASSIGN OWNED` cannot: it refuses the superuser's pinned system
  objects, which the same role owns), and includes **`infra/postgres/grants.sql`**, plain SQL,
  inside one transaction, so a re-run on a live stack never opens the gap between a `REVOKE` and
  its `GRANT`. `grants.sql` asserts the runtime role's privileges (`REVOKE ALL`, then `GRANT`)
  and sets default privileges `FOR ROLE intentguard_owner`. The split exists because the test
  suite runs `grants.sql` through the driver, as the owner, in its own database; psql
  commands (`\getenv`, `\gexec`, `\if`) cannot go through a driver.
- **Passwords** are read from the psql process's environment
  (`INTENTGUARD_OWNER_PASSWORD`, `INTENTGUARD_APP_PASSWORD`) with `\getenv`, so none is in a
  file or on a command line; the script refuses to run with one unset or empty. Compose builds
  each role's URL from the password as written, so the script also refuses a password with
  anything but letters, digits and `. _ ~ -` (`openssl rand -hex 24` makes one); the settings
  code percent-decodes a URL's user and password all the same, for a deployment that sets its
  own. A dev-only default is in `.env.example` and Compose. A deployment does not keep the
  script's passwords: it sets its own (`\password`, or its secret manager) after the script,
  because the statement that sets a password reaches the server in clear text and a failed one
  is logged with its text, and it re-runs the script with `-v set_passwords=off`, which leaves
  both passwords alone and needs no environment variable. `-v owner_createdb=off` takes
  `CREATEDB` from the owner where no test runs. Both switches ignore case.
- **No migration names a role.** A table the owner creates later is open to the runtime role
  through the default privileges, so a database without the roles still migrates. Default
  privileges belong to one database and to the role that creates the object, so the script runs
  in each database that holds the schema, and an object a superuser creates (a restore, a
  hand-run migration) has none until `just db-roles` takes it over.
- **A new Compose volume** runs the script once from `/docker-entrypoint-initdb.d/`
  (`infra/postgres/initdb.sql`, a `.sql` file so the image runs it with psql whatever the
  bind mount's permissions are); an existing volume runs it with `just db-roles`; CI runs it
  in the Postgres service container before anything else, and again on a database migrated as
  the superuser, as one made before the slice is (owners and ACLs the same after a second run).
- `public` belongs to `pg_database_owner` and gives nobody `CREATE` (PostgreSQL 15 and later);
  `grants.sql` says so again (`REVOKE CREATE ... FROM PUBLIC`) for a database that was
  upgraded, gives the owner `CREATE` and `USAGE`, and the runtime role `USAGE`.
- **Nothing for PUBLIC.** `grants.sql` revokes PUBLIC's privileges on the tables, sequences and
  routines of `public`, and `TEMPORARY` on the database (the role keeps `CONNECT`: Django creates
  the test database through `postgres`). A function the owner creates later is not executable
  by PUBLIC either (`ALTER DEFAULT PRIVILEGES FOR ROLE intentguard_owner REVOKE EXECUTE ON
  ROUTINES FROM PUBLIC`, the global form, the only one that can take PostgreSQL's default
  away); the runtime role has its own `EXECUTE`. `TEMPORARY` matters because `pg_temp` comes first
  in the search path: a temp table named like a table that a trigger function reads unqualified
  shadows it, and a review was committed with no audit event that way (found in review).
- **A view is read, never written through.** `ALL TABLES` counts views and materialized views,
  so `grants.sql` revokes `INSERT`, `UPDATE` and `DELETE` on each one. Default privileges cannot
  tell a view from a table, so a view that a migration creates or replaces carries them for the
  runtime role until the script runs again; no view of `public` is automatically updatable, so
  nothing can be written through one meanwhile, which a test holds.

### Who connects as what
| Process | Role | Setting |
|---|---|---|
| Compose `migrate`, `just migrate`, CI's migration step | owner | `DATABASE_ROLE=owner` with `OWNER_DATABASE_URL` |
| api, worker, shadow-worker, llm-worker, `just dev-*`, commands run through `compose exec api` | runtime | `DATABASE_URL` |
| The test suite and its worker subprocess | owner | `OWNER_DATABASE_URL` (`settings/test.py`) |
| The role script, a dump, a restore | superuser | By hand, inside the `db` container |

`config/env.py` gains `owner_database_url` and `database_role` (`runtime`, the default, or
`owner`); `database_url` defaults to the runtime role. The one service that changes the schema
holds no runtime URL, and none of the others holds the owner's: the `docker` job asserts both
on the rendered Compose files.

### A runtime process refuses a role that bypasses
`manage.py check_database_role` exits non-zero when `current_user` is a superuser or holds
`BYPASSRLS` (it reads `pg_roles` for those two attributes and nothing else) and prints one
line that names the role and the two settings to change. The API's start command (Compose and
the image's `CMD`: `check_database_role && exec uvicorn ...`, so uvicorn stays PID 1),
`scoring_worker` itself (after the queue names are checked, before any scorer warms) and
`just dev-api` run it. `/ready` gains a `role` check with the same rule, so a process that
slipped past is never ready. The check does not refuse the owner, which the suite and
`migrate` use and which forced policies bind; `migrate` does not run it, so a restore can
migrate as the superuser. **Known limit:** because it accepts the owner, `scoring_worker` also
starts as the owner. The suite's own worker subprocess does that on purpose (`test_connection_loss`
ends its sessions with `pg_terminate_backend`, which needs the same role as the sessions), so
`DATABASE_ROLE=owner` is for `migrate` and the operator only, and a process started with it is not
bound by the runtime limits.

### The suite is the owner
It creates its database and runs the migrations, two migration tests disable a table's own
triggers, and four places truncate. `tests/conftest.py` makes a gate a dependency of
`django_db_setup`, so every route to the database passes through it (a test run alone, the
runtime connection, a fixture that takes the blocker) and a session of unit tests needs none. It
checks, with a connection of its own and before pytest-django creates anything, that the suite's
role is neither a superuser nor `BYPASSRLS`, may create a database if it must, and owns an
existing test database; each failure is one line that names the setting to change
(`OWNER_DATABASE_URL`) or the command to run (`just drop-test-db`) and an exit, so a run as
`intentguard` can never pass for a run that tested the database's own rules. A session fixture
runs `grants.sql` as the owner in the test database for the tests that open a second connection as
`intentguard_app` (`test_database_roles.py`, `test_role_check.py`). That connection always logs in
as `intentguard_app`: only the password comes from `DATABASE_URL`, never the name, and it is
checked (name, superuser, `BYPASSRLS`, `CREATEROLE`, `CREATEDB`) before a test sees it, so a
pre-5.0 `.env` cannot make a test that tries `ALTER ROLE ... SUPERUSER` run as the superuser.

## Consequences
- ADR-0014's two ways past append-only are closed for the runtime: the runtime role owns no
  table (no `DISABLE TRIGGER`, no `DROP TRIGGER`), is refused `TRUNCATE` and
  `session_replication_role`, and cannot grant itself any of it or change its own attributes.
  It can still set its own defaults (`ALTER ROLE ... SET`, or `SET` in a session): `row_security =
  off` makes a policy refuse a statement instead of filtering it, a denial of service and not a
  leak; the script resets what was stored. The owner can still disable a table's user triggers
  (the migration tests do), but nothing that serves requests is the owner.
  `test_append_only.py` still holds the row triggers.
- It stops a mistake and a compromised code path that only reaches the ORM. It does not stop
  SQL run as the runtime role: that role can read and write every row of every tenant, and in
  5.1 it chooses its own scope. A role per tenant would; it is not planned.
- The superuser remains in the `db` container: its healthcheck, `just db-roles` and
  `just drop-test-db` use it. Postgres is published on the host's loopback only
  (`127.0.0.1:${POSTGRES_PORT}`), so nothing outside the machine reaches a superuser with a
  dev-only password. The stack's own services never connect as it. A deployment keeps it to the
  operator.
- An old `.env` stops the dev loop at start with the lines to change, and the suite with its
  own line. A test database an earlier run made as another role (the superuser before this
  slice) cannot be dropped or used by the owner (`must be owner of database`), so `--create-db`
  does not recreate it: drop it once as the superuser (`just drop-test-db`).
- A volume made before the slice migrates only after `just db-roles`: Compose's `migrate` fails
  to log in as `intentguard_owner` until then. Stop the stack first: moving the objects takes an
  exclusive lock on each table.
- Migrations need no superuser and no extension: CI applies, rolls back and applies them again
  as the owner. Whether the role script runs as an RDS master user, and whether a dump role can
  hold `BYPASSRLS` there, is read in AWS's documentation when a cloud exists
  (`12-phase-5-plan.md`, group b).

## Left for 5.1a
Found in review of 5.0 and not done here, because each is a migration or belongs to the tenancy
scope:
- Five trigger functions read a table unqualified. With `TEMPORARY` revoked a temp table can no
  longer shadow one, but they are re-created with a fixed `search_path` (a migration).
- `check_database_role` also requires `row_security = on`, once row security decides what a
  query sees.
- The `tenancy_refused` handler matches the message "new row violates row-level security
  policy", not every 42501: a missing privilege is 42501 too.
