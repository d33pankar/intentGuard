#!/bin/sh
# The image will not initialise a volume without a password for the superuser. This stack
# gives it none (ADR-0040): the superuser is reached through the socket, and the init script
# takes its password away. So the one the image insists on is made here, at random, and told
# to nobody: if initialisation stops half way (a role's password the script refuses, a
# container stopped mid-init), the volume is left with a superuser nobody can be over the
# network, not with a password that is in the repository.
set -eu

if [ -z "${POSTGRES_PASSWORD:-}" ] && [ -z "${POSTGRES_PASSWORD_FILE:-}" ]; then
    POSTGRES_PASSWORD="$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
    export POSTGRES_PASSWORD
fi

exec docker-entrypoint.sh "$@"
