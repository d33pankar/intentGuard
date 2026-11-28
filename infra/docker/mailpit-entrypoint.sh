#!/bin/sh
# Mailpit holds every mail the stack sends: invitations and password resets, each a link that
# signs somebody in. Whoever reads it can take any account, the owner's first. Locally it is
# open, as a mail catcher is. On a deployment with a public address (PUBLIC_URL names a host
# that is not this machine) it starts only with a password for its web UI and API
# (MAILPIT_UI_AUTH, which Compose hands over as Mailpit's MP_UI_AUTH), whether or not anyone
# has given it a domain yet: the api waits for a healthy Mailpit, so the deployment fails
# where the reason is printed, instead of serving the mail to the first visitor.
set -eu

host="${PUBLIC_URL:-}"
host="${host#*://}"         # no scheme
host="${host%%[/?#\\]*}"    # the authority ends at the first / ? # or backslash, as a URL parser has it
host="${host##*@}"          # no userinfo
case "$host" in
    "["*) host="${host%%]*}]" ;;  # an IPv6 literal keeps its brackets and loses its port
    *) host="${host%%:*}" ;;
esac
host="$(printf '%s' "$host" | tr '[:upper:]' '[:lower:]')"

case "$host" in
    "" | localhost | *.localhost | 127.0.0.1 | "[::1]") ;;
    *)
        if [ -z "${MP_UI_AUTH:-}" ]; then
            echo "mailpit: PUBLIC_URL names a public host and MAILPIT_UI_AUTH is empty." >&2
            echo "mailpit: set MAILPIT_UI_AUTH to user:password (docs/runbooks/test-server.md); not starting." >&2
            exit 64
        fi
        ;;
esac

exec /mailpit "$@"
