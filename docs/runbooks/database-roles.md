# Runbook: database roles

ADR-0038. Three roles, and nothing that runs day to day connects as the superuser.

| Role | What it may do | Who connects as it |
|---|---|---|
| `intentguard` | Everything: the bootstrap superuser of the `db` container | You, by hand: the role script, `pg_dump`, a restore, `just drop-test-db`; the container's own healthcheck |
| `intentguard_owner` | Owns every table, view, sequence, function and type of `public`; creates, alters, drops, truncates, disables a table's own triggers; may create databases where the tests run. Not a superuser, no `BYPASSRLS`, no `CREATEROLE` | `migrate` (Compose, `just migrate`, CI), the test suite |
| `intentguard_app` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` on tables (`SELECT` only on views once the script has run after the migration that made them), `USAGE` on sequences, `EXECUTE` on routines, `USAGE` on `public`. Nothing else: no `CREATE`, `ALTER`, `DROP`, `TRUNCATE`, `DISABLE TRIGGER`, `SET session_replication_role`, no temporary tables | The api, the three workers, `just dev-*`, `compose exec api ...` |

A runtime process checks its own role before it serves (`manage.py check_database_role`) and
refuses a superuser or a role with `BYPASSRLS`; `/ready` reports it as `checks.role`. From
slice 5.1a it also refuses a session whose `row_security` is off (ADR-0039): a query a policy
would filter fails then instead of returning the caller's own rows.
`DATABASE_ROLE=owner` is for `migrate` and the operator only: a process started with it is
not bound by the runtime limits (the check accepts the owner, which the test suite runs as).

Every command below runs from the repository root. `compose` stands for
`docker compose --env-file .env -f infra/compose.yaml`.

## The superuser has no password

On a volume the stack initialises from now on (ADR-0040), `intentguard` ends with no
password: the image needs one to make the cluster, its entrypoint makes a random one
(`infra/docker/postgres-entrypoint.sh`; the Compose file has none), and
`infra/postgres/initdb.sql` takes it away first, before the role script and before the
server listens on the network. That holds for a first start the role script stops, too
(the "must be URL-safe" row below). No connection over the network can then be
the superuser, from any container, whatever its environment holds. Every command in this
runbook reaches it through the `db` container's socket, which asks for none
(`compose exec db psql -U intentguard`), and keeps working.

A volume made earlier keeps the password `intentguard`. To take it away there too:

```bash
compose exec -T db psql -U intentguard -d intentguard -c 'ALTER ROLE intentguard PASSWORD NULL'
```

To connect as the superuser over the network after all (a tool on the host, a restore that
migrates as it), give it a password of your own for as long as you need it: open
`compose exec db psql -U intentguard` and type `\password intentguard`, so the password is in
no command line and no log. Take it away again afterwards.

The role scripts themselves are inside the `db` image (`infra/docker/postgres.Dockerfile`),
at `/etc/intentguard/postgres/`. `just db` and `just db-roles` rebuild the image first, so an
edit to `infra/postgres/` is what runs.

## The script

`infra/postgres/roles.sql` (with `grants.sql` beside it, which it includes) is run by the
superuser, with psql, in each database that holds the schema. It is idempotent: a second run
changes nothing, and it puts back an attribute, a stored setting, a membership or a grant that
someone changed by hand.

```bash
just db-roles              # the Compose database `intentguard`, on a volume of any age
just db-roles other_name   # another database in the same cluster
just db-roles intentguard -v set_passwords=off   # leave both passwords as they are
```

It needs `INTENTGUARD_OWNER_PASSWORD` and `INTENTGUARD_APP_PASSWORD` in the `db` container's
environment (Compose takes them from `.env`, with the dev-only defaults of `.env.example`) and
stops if either is unset, empty, or holds anything but letters, digits and `. _ ~ -`: Compose
builds each role's URL from the password as written, so it must need no escaping
(`openssl rand -hex 24` makes one). Without Compose:

```bash
INTENTGUARD_OWNER_PASSWORD=... INTENTGUARD_APP_PASSWORD=... \
  psql -v ON_ERROR_STOP=1 -h <host> -U <superuser> -d <database> -f infra/postgres/roles.sql
# -v owner_createdb=off   where nothing runs the tests (a deployment)
# -v set_passwords=off    leave both passwords alone and need no environment variable
```

What it does, in order: creates the two roles if they are missing and sets their attributes and
passwords; resets the settings stored for them (`ALTER ROLE ... SET`, in every database) and
revokes the roles they were made members of; moves every table, view, sequence, function and
type of `public` that the owner does not own to the owner (not what an extension owns); then,
in one transaction, revokes and grants the runtime role's privileges on what exists (nothing
for PUBLIC, no temporary tables, views read-only) and sets default privileges for what the
owner creates later. It does not touch other schemas, the database's own owner, or rows.
Default privileges cannot tell a view from a table, so a view that a migration creates or
replaces carries `INSERT`, `UPDATE` and `DELETE` for the runtime role until the script runs
again (none of the views is automatically updatable, so nothing can be written through one in
the meantime): run `just db-roles` after a migration that touches a view. A
deployment sets its own passwords with `\password` and runs the script with
`-v set_passwords=off`.

## A new volume

`just db` (or `just up`) on a new volume runs the script once, as the database is created
(`/docker-entrypoint-initdb.d/10-roles.sql`, which runs `infra/postgres/roles.sql`), so the
roles exist before the first migration. `migrate` then runs as the owner and the schema
belongs to it.

## Moving an existing database

A volume made before slice 5.0 has the superuser as the owner of everything, and `.env` holds
its URL.

1. Stop everything that uses the database (`just down` keeps the volume): moving the tables
   takes an exclusive lock on each, and a running service would wait on it or fail. A dump first
   is cheap:
   `compose up -d --wait db && compose exec -T db pg_dump -U intentguard -Fc intentguard > intentguard.dump`.
2. `just db-roles`. It recreates the `db` container (the volume is kept; the container gains
   the script's mount, the loopback-only port mapping and the two passwords), runs the script,
   and prints the lines below. Nothing is lost: only ownership and privileges change.
3. In `.env`, with the passwords you chose (dev-only values: `.env.example`):

   ```
   DATABASE_URL=postgresql://intentguard_app:<app password>@localhost:5433/intentguard
   OWNER_DATABASE_URL=postgresql://intentguard_owner:<owner password>@localhost:5433/intentguard
   INTENTGUARD_OWNER_PASSWORD=<owner password>
   INTENTGUARD_APP_PASSWORD=<app password>
   ```

   (The port is `POSTGRES_PORT`.) The host dev loop (`just dev-api`, `dev-worker`, ...) stops at
   start while `DATABASE_URL` still names the superuser, and says so.
4. The suite's own database was made by the superuser, so the owner can neither drop nor use
   it. Drop it once: `just drop-test-db`. The next `just api-test` creates it as the owner
   (`--create-db` alone does not: the owner cannot drop what it does not own). Other `test_*`
   databases made by the superuser are left alone; drop them with `just drop-test-db <name>`
   when nothing needs them.
5. `just up` (the stack): `migrate` runs as the owner, the api and the workers as the runtime
   role.

## Rotating a password

1. Choose the new one, URL-safe: `openssl rand -hex 24`. In production use `\password
   intentguard_app` in psql as the superuser (or the secret manager) instead of the script:
   the script's `ALTER ROLE ... PASSWORD` carries the password in the statement, which a failed
   statement writes to the server's log.
2. In the dev stack: change `INTENTGUARD_APP_PASSWORD` (or the owner's) in `.env`, then
   `just db-roles` (it recreates the `db` container with the new value and runs the script),
   change the password inside `DATABASE_URL` / `OWNER_DATABASE_URL` in `.env`, and `just up`.
3. A running process keeps its connections, which stay valid until they close: restart
   the services (`just up`) to move them to the new password.

## When something fails

| Symptom | Cause | Fix |
|---|---|---|
| `check_database_role` or the api container exits with "runs as 'intentguard', a superuser" | `DATABASE_URL` names the superuser (an old `.env`, or a hand-set URL) | Set it to `intentguard_app`'s URL (above) |
| `/ready` is 503 with `role=superuser` or `role=bypassrls` | The process connected as such a role | Same; a role that was given `BYPASSRLS` by hand is put back by `just db-roles` |
| `/ready` is 503 with `role=row_security_off`, or `check_database_role` exits with "row_security off" | A stored setting turns row security off: for the role (`ALTER ROLE ... SET row_security = off`, in one database or all, which a role may do for itself), or for the database (`ALTER DATABASE ... SET`) | For the role, `just db-roles`: it resets what was stored for both roles (`ALTER ROLE ... RESET ALL`, `IN DATABASE` too). For the database, as the superuser: `ALTER DATABASE <name> RESET row_security` |
| A request answers 500 and the log has `tenancy_refused` with a table's name | A row-security policy refused a write: code wrote a row outside the scope it ran in (ADR-0039). It is a bug, never a setting | Read the line's `scope` and the request's `path` (the same `request_id`); nothing was written |
| The log has `tenancy_scope_repaired` | A session held another scope than its thread's before a statement, and the scope was applied again first. No row crossed, but a scope was changed off the thread that runs the queries | Report it with the line's `held` and `wanted`; the suite fails on the same difference |
| `migrate` in Compose: "password authentication failed for user intentguard_owner" or "role ... does not exist" | The volume predates the roles, or `.env`'s password differs from the one the role was made with | `just db-roles` (it sets the role's password from `.env`) |
| The suite exits with "the test database ... belongs to ..." | The suite's database was made by another role | `just drop-test-db` (step 4) |
| The suite exits with "the suite runs as ..., a superuser" | `OWNER_DATABASE_URL` is unset or names the superuser | Set it to `intentguard_owner`'s URL |
| The suite exits with "the runtime connection is ..." or "cannot log in as intentguard_app" | `DATABASE_URL` holds another role's password, or the runtime role was changed by hand | Set `DATABASE_URL` to `intentguard_app`'s URL; `just db-roles` undoes a hand-made change |
| A new table is "permission denied" for the api | It was created by the superuser, so no default privilege applied | `just db-roles` (it hands it to the owner and grants the runtime role) |
| After a restore the api is "permission denied" everywhere | Restored objects belong to the superuser | `just db-roles` |
| A new volume's `db` exited (code 3) with "must be URL-safe", and the next start says "Skipping initialization", then `migrate` fails to authenticate | The init script refused a password and stopped; the data directory was already made, so the hook never runs again | Fix the two passwords in `.env` (URL-safe), recreate the `db` container, then `just db-roles` |

## Restoring a dump

Dump with the superuser, inside the `db` container, and restore as the superuser; never as the
owner (from slice 5.1 forced row security binds the owner, and `COPY` does not run under row
security).

```bash
compose exec -T db pg_dump -U intentguard -Fc intentguard > intentguard.dump
# into an empty database, as the superuser, without the dump's owners and ACLs (a rehearsal
# uses another name; a real restore drops the damaged database first, with the stack stopped):
compose exec -T db createdb -U intentguard intentguard_restore
compose exec -T db pg_restore -U intentguard -d intentguard_restore --no-owner --no-acl < intentguard.dump
just db-roles intentguard_restore   # the objects pass to the owner, the runtime role gets its privileges
OWNER_DATABASE_URL=postgresql://intentguard_owner:<owner password>@localhost:5433/intentguard_restore just migrate
```

`migrate` does not run the role check, so a restore may also migrate as the superuser before
`just db-roles`, which then moves what that created.

## What each role cannot do, in a command

```bash
# as intentguard_app (the runtime role): each is refused by the database itself
compose exec -e PGPASSWORD="$INTENTGUARD_APP_PASSWORD" db psql -h 127.0.0.1 -U intentguard_app -d intentguard
  TRUNCATE orgs_organization;                                   -- permission denied for table
  ALTER TABLE catalog_policy DISABLE TRIGGER USER;              -- must be owner of table
  SET session_replication_role = replica;                       -- permission denied to set parameter
  CREATE TABLE x (id int);                                      -- permission denied for schema public
  CREATE TEMPORARY TABLE audit_auditevent (id int);             -- permission denied to create temporary tables
```

`tests/integration/test_database_roles.py` runs these, and the append-only table's refusal of
`UPDATE` and `DELETE`, against the test database on every CI run.

## Reading a table under row security by hand

From slice 5.1a `communications_communication` is under a forced policy (ADR-0039), and the
other tenant tables follow. A session of the owner or the runtime role starts with no scope,
so it sees no row of such a table and writes none; that is the rule working, not data lost.

```sql
-- in psql, as intentguard_app or intentguard_owner: one organization's rows for this session
SELECT set_config('app.org_id', '<organization id>', false), set_config('app.scope', 'org', false);
SELECT count(*) FROM communications_communication;
-- what the session holds, and what a table's policies are
SELECT current_setting('app.org_id', true), current_setting('app.scope', true);
SELECT policyname, cmd, qual, with_check FROM pg_policies WHERE tablename = 'communications_communication';
```

`manage.py shell` starts with no scope too: wrap what you run in
`with tenancy.org_scope(org.pk):` (`from intentguard.core import tenancy`). Use an
organization's scope, not `system`, unless the question really is about every organization.
The superuser is not bound by a policy at all, which is why nothing that serves connects as it.

**Statistics of a table under a policy: read them as the superuser.** `pg_stats` shows no row
for such a table to `intentguard_owner` or `intentguard_app`, in any scope: the view hides a
table whose row security is active for the reader, and `pg_statistic` itself is the
superuser's. The planner is not affected (it reads `pg_statistic` directly), but someone
asking why a plan was chosen sees no `n_distinct` and no common values and may take the table
for never analyzed.

```bash
# as the superuser, inside the container: what the planner knows of the pilot table
compose exec db psql -U intentguard -d intentguard -c \
  "SELECT attname, n_distinct, null_frac FROM pg_stats WHERE tablename = 'communications_communication'"
```

`EXPLAIN` as the owner or the runtime role, in the scope the question is about, still shows
the plan that role gets (the policy's filter and its estimate included); as the superuser it
shows the plan with no policy at all.

Deploying the migration that first puts a table under a policy: stop the API and the workers
before `migrate`. A process started earlier sends no scope, so after the migration commits it
sees no row of that table and its writes are refused until it is replaced; `ENABLE` and `FORCE`
also take an exclusive lock on the table for the length of the migration.
