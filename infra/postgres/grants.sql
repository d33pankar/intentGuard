-- The runtime role's grants on `public` (ADR-0038), as plain SQL: no psql commands, no
-- variables. `roles.sql` includes it inside a transaction, and the test suite's session fixture
-- runs it as the owner role in the test database, so the grants a test sees are the ones a
-- deployment has.
--
-- Run it as the superuser or as `intentguard_owner`, in one database at a time: grants and
-- default privileges belong to a database. It is idempotent, and it asserts the whole set
-- (REVOKE, then GRANT), so a privilege added by hand is taken back.

-- `public` belongs to pg_database_owner and gives nobody CREATE. The owner role creates in it
-- (migrations); the runtime role may only look things up.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO intentguard_owner;
REVOKE CREATE ON SCHEMA public FROM intentguard_app;
GRANT USAGE ON SCHEMA public TO intentguard_app;

-- No temporary tables: PUBLIC holds TEMPORARY on every database by default, and a temp table
-- named like a table that a trigger function reads unqualified shadows it (pg_temp comes first
-- in the search path). CONNECT stays: Django creates the test database through `postgres`.
DO $$
BEGIN
    EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM intentguard_app', current_database());
END
$$;

-- What exists: rows only. Nothing for PUBLIC; for the runtime role no TRUNCATE, REFERENCES,
-- TRIGGER or MAINTAIN (PostgreSQL 17+), and no ownership, so no ALTER, DROP or DISABLE TRIGGER.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM intentguard_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO intentguard_app;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM intentguard_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO intentguard_app;
-- A function is executable by PUBLIC unless it says otherwise; here only the roles named.
REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM intentguard_app;
GRANT EXECUTE ON ALL ROUTINES IN SCHEMA public TO intentguard_app;

-- A view is read, never written through: ALL TABLES above counts views and materialized views
-- too. A view created later meets this loop the next time the script runs (default privileges
-- cannot tell a view from a table).
DO $$
DECLARE
    item record;
BEGIN
    FOR item IN
        SELECT c.oid::regclass AS name
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relkind IN ('v', 'm')
    LOOP
        EXECUTE format('REVOKE INSERT, UPDATE, DELETE ON %s FROM intentguard_app', item.name);
    END LOOP;
END
$$;

-- What the owner creates later. A migration therefore needs no grant, and none names a role.
-- Default privileges belong to the role that creates the object: objects the superuser
-- creates get none (`just db-roles` takes them over and grants the runtime role again).
ALTER DEFAULT PRIVILEGES FOR ROLE intentguard_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO intentguard_app;
ALTER DEFAULT PRIVILEGES FOR ROLE intentguard_owner IN SCHEMA public
    GRANT USAGE ON SEQUENCES TO intentguard_app;
ALTER DEFAULT PRIVILEGES FOR ROLE intentguard_owner IN SCHEMA public
    GRANT EXECUTE ON ROUTINES TO intentguard_app;
-- A function the owner creates is not executable by PUBLIC (the default is that it is). Only
-- the global form of the command can take that default away.
ALTER DEFAULT PRIVILEGES FOR ROLE intentguard_owner REVOKE EXECUTE ON ROUTINES FROM PUBLIC;
