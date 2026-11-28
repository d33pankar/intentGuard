# syntax=docker/dockerfile:1.7
# PostgreSQL with the role script inside, at the paths the recipes use (ADR-0038): a new volume
# runs it from the image's init hook, an existing one with `just db-roles`. A deployment that
# Coolify builds from the repository has no checkout at run time to mount the files from
# (ADR-0040). Rebuild after changing infra/postgres (`just db` and `just db-roles` do).
FROM postgres:18
COPY infra/postgres/roles.sql infra/postgres/grants.sql /etc/intentguard/postgres/
COPY infra/postgres/initdb.sql /docker-entrypoint-initdb.d/10-roles.sql
# No superuser password is configured anywhere: the entrypoint makes a random one for the
# image's own initialisation, and the init script removes it (ADR-0040).
COPY --chmod=0755 infra/docker/postgres-entrypoint.sh /usr/local/bin/intentguard-postgres-entrypoint
ENTRYPOINT ["intentguard-postgres-entrypoint"]
CMD ["postgres"]
