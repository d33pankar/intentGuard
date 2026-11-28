-- Runs once, when the data volume is first created (the image's /docker-entrypoint-initdb.d,
-- ADR-0038): the roles and their grants in the new database, from the same script an existing
-- volume runs with `just db-roles`. The passwords come from this container's environment
-- (INTENTGUARD_OWNER_PASSWORD, INTENTGUARD_APP_PASSWORD), which Compose sets. A .sql file, not
-- a shell script: the image runs it with psql whatever the file's permissions are.

-- First, before anything that can stop this script: the bootstrap superuser, which runs it,
-- ends with no password (ADR-0040). The image needs one to initialise a volume, and
-- infra/docker/postgres-entrypoint.sh gave it a random one; the server that runs these scripts
-- listens on the socket alone. Without a password no connection over the network can be the
-- superuser, from any container, whatever it holds in its environment. The operator reaches it
-- through the socket, as every recipe and runbook does: `docker compose exec db psql -U
-- intentguard`. A volume made before this line keeps its password: the same statement, run
-- there once, takes it away (docs/runbooks/database-roles.md).
ALTER ROLE CURRENT_USER PASSWORD NULL;

\i /etc/intentguard/postgres/roles.sql
