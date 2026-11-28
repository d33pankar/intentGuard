-- IntentGuard database roles (ADR-0038, docs/runbooks/database-roles.md).
--
--   intentguard_owner  owns every object in `public`; runs migrations and the test suite
--   intentguard_app    reads and writes rows; runs the API and the workers
--
-- Run it with psql as the bootstrap superuser, in each database that holds the schema (grants
-- and default privileges belong to one database, the roles to the cluster):
--
--   INTENTGUARD_OWNER_PASSWORD=... INTENTGUARD_APP_PASSWORD=... \
--     psql -v ON_ERROR_STOP=1 -d intentguard -f infra/postgres/roles.sql
--
-- A new Compose volume runs it from initdb.sql; an existing one with `just db-roles`; CI runs it
-- in the Postgres service container. It is idempotent: a second run changes nothing, and it
-- puts back an attribute, a setting, a membership or a grant that was changed by hand. Stop the
-- services that use the database before the first run on an old one: moving the objects takes
-- an exclusive lock on each table.
--
-- The passwords are read from the psql process's environment, so none is in this file or on a
-- command line. Each is sent once, inside an ALTER ROLE that the server hashes; a statement
-- that fails is written to the server's log with its text, so a deployment sets the passwords
-- with `\password` and runs this script with `-v set_passwords=off`. Compose builds each
-- role's URL from its password as it is written, so a password is limited to letters, digits
-- and . _ ~ - (`openssl rand -hex 24` makes one).
--
-- Variables (psql -v name=value, case-insensitive):
--   owner_createdb  on (default) | off: whether the owner role may create databases. The
--                   test suite creates its own, so a laptop and CI keep it; a deployment sets it off.
--   set_passwords   on (default) | off: off leaves both passwords as they are and needs no
--                   environment variable (a role that does not exist yet is made without one).

\set ON_ERROR_STOP on

\if :{?owner_createdb}
\else
  \set owner_createdb on
\endif
\if :{?set_passwords}
\else
  \set set_passwords on
\endif

SELECT lower(:'owner_createdb') IN ('on', 'true', 'yes', '1') AS createdb \gset
SELECT lower(:'set_passwords') IN ('on', 'true', 'yes', '1') AS passwords \gset

\if :passwords
  \getenv owner_password INTENTGUARD_OWNER_PASSWORD
  \getenv app_password INTENTGUARD_APP_PASSWORD

  SELECT :{?owner_password} AND :{?app_password} AS have_passwords \gset
  \if :have_passwords
  \else
    DO $$ BEGIN
      RAISE EXCEPTION 'INTENTGUARD_OWNER_PASSWORD and INTENTGUARD_APP_PASSWORD must be set in the environment of psql (or pass -v set_passwords=off)';
    END $$;
  \endif

  SELECT :'owner_password' <> '' AND :'app_password' <> '' AS passwords_not_empty \gset
  \if :passwords_not_empty
  \else
    DO $$ BEGIN
      RAISE EXCEPTION 'INTENTGUARD_OWNER_PASSWORD and INTENTGUARD_APP_PASSWORD must not be empty';
    END $$;
  \endif

  -- A URL carries the password as it is written, so it must need no escaping.
  SELECT :'owner_password' ~ '^[A-Za-z0-9._~-]+$' AND :'app_password' ~ '^[A-Za-z0-9._~-]+$' AS passwords_url_safe \gset
  \if :passwords_url_safe
  \else
    DO $$ BEGIN
      RAISE EXCEPTION 'INTENTGUARD_OWNER_PASSWORD and INTENTGUARD_APP_PASSWORD may hold only letters, digits and . _ ~ - (they go into a URL as written)';
    END $$;
  \endif
\endif

-- ---- the roles ------------------------------------------------------------------------------
-- Neither is a superuser or holds BYPASSRLS, CREATEROLE or REPLICATION. A role that exists
-- gets its attributes (and, unless set_passwords is off, its password) set again, loses the
-- settings stored for it (ALTER ROLE ... SET, in every database) and every role it is a
-- member of, so what runs as it is what this file says.

SELECT 'CREATE ROLE intentguard_owner'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'intentguard_owner') \gexec
SELECT 'CREATE ROLE intentguard_app'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'intentguard_app') \gexec

SELECT format(
    'ALTER ROLE intentguard_owner WITH LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOREPLICATION %s',
    CASE WHEN :'createdb'::boolean THEN 'CREATEDB' ELSE 'NOCREATEDB' END) \gexec
SELECT 'ALTER ROLE intentguard_app WITH LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION' \gexec

\if :passwords
  SELECT format('ALTER ROLE intentguard_owner PASSWORD %L', :'owner_password') \gexec
  SELECT format('ALTER ROLE intentguard_app PASSWORD %L', :'app_password') \gexec
\endif

-- Settings stored for a role: for every database (RESET ALL) and for one (IN DATABASE).
SELECT format('ALTER ROLE %I IN DATABASE %I RESET ALL', r.rolname, d.datname)
  FROM pg_db_role_setting s
  JOIN pg_roles r ON r.oid = s.setrole
  JOIN pg_database d ON d.oid = s.setdatabase
 WHERE r.rolname IN ('intentguard_owner', 'intentguard_app') \gexec
ALTER ROLE intentguard_owner RESET ALL;
ALTER ROLE intentguard_app RESET ALL;

-- Memberships the two roles hold (a role they belong to lends them its privileges).
SELECT format('REVOKE %I FROM %I GRANTED BY %I', g.rolname, m.rolname, b.rolname)
  FROM pg_auth_members am
  JOIN pg_roles g ON g.oid = am.roleid
  JOIN pg_roles m ON m.oid = am.member
  JOIN pg_roles b ON b.oid = am.grantor
 WHERE m.rolname IN ('intentguard_owner', 'intentguard_app') \gexec

-- ---- ownership of what exists ---------------------------------------------------------------
-- In a database made before this script, the bootstrap superuser owns every object of `public`.
-- REASSIGN OWNED cannot move them: it refuses the superuser's pinned system objects, which the
-- same role owns. Each object is moved with its own ALTER ... OWNER TO, tables first (a table
-- takes the sequences of its columns with it), and only what belongs to no extension.

DO $owner$
DECLARE
    item record;
BEGIN
    FOR item IN
        SELECT c.oid::regclass AS name,
               CASE c.relkind
                    WHEN 'v' THEN 'VIEW'
                    WHEN 'm' THEN 'MATERIALIZED VIEW'
                    WHEN 'f' THEN 'FOREIGN TABLE'
                    ELSE 'TABLE'
               END AS kind
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
           AND c.relowner <> 'intentguard_owner'::regrole
           AND NOT EXISTS (SELECT FROM pg_depend d
                            WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
                              AND d.deptype = 'e')
         ORDER BY c.relkind IN ('v', 'm'), c.oid
    LOOP
        EXECUTE format('ALTER %s %s OWNER TO intentguard_owner', item.kind, item.name);
    END LOOP;

    -- Sequences that no column owns (an owned one moved with its table above).
    FOR item IN
        SELECT c.oid::regclass AS name
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND c.relkind = 'S'
           AND c.relowner <> 'intentguard_owner'::regrole
           AND NOT EXISTS (SELECT FROM pg_depend d
                            WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
                              AND d.deptype IN ('a', 'i', 'e'))
    LOOP
        EXECUTE format('ALTER SEQUENCE %s OWNER TO intentguard_owner', item.name);
    END LOOP;

    -- Functions, procedures and aggregates.
    FOR item IN
        SELECT p.oid::regprocedure AS name
          FROM pg_proc p
          JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public'
           AND p.proowner <> 'intentguard_owner'::regrole
           AND NOT EXISTS (SELECT FROM pg_depend d
                            WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid
                              AND d.deptype = 'e')
    LOOP
        EXECUTE format('ALTER ROUTINE %s OWNER TO intentguard_owner', item.name);
    END LOOP;

    -- Types that are not a table's row type, an array or a multirange (each follows what it
    -- belongs to): enums, domains, ranges and standalone composites.
    FOR item IN
        SELECT t.oid::regtype AS name,
               CASE t.typtype WHEN 'd' THEN 'DOMAIN' ELSE 'TYPE' END AS kind
          FROM pg_type t
          JOIN pg_namespace n ON n.oid = t.typnamespace
         WHERE n.nspname = 'public'
           AND t.typowner <> 'intentguard_owner'::regrole
           AND (t.typtype IN ('e', 'd', 'r')
                OR (t.typtype = 'c'
                    AND EXISTS (SELECT FROM pg_class c WHERE c.oid = t.typrelid AND c.relkind = 'c')))
           AND NOT EXISTS (SELECT FROM pg_depend d
                            WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid
                              AND d.deptype = 'e')
    LOOP
        EXECUTE format('ALTER %s %s OWNER TO intentguard_owner', item.kind, item.name);
    END LOOP;
END
$owner$;

-- ---- privileges -----------------------------------------------------------------------------
-- The same file the test suite runs as the owner in its own database (grants.sql, plain SQL).
-- One transaction: asserting a set of grants is a REVOKE and then a GRANT, and a running
-- service must never see the gap between them.
BEGIN;
\ir grants.sql
COMMIT;
