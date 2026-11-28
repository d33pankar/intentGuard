# syntax=docker/dockerfile:1.7
# Mailpit behind a start-up check: a deployment with a public address never serves its mail
# without a password (infra/docker/mailpit-entrypoint.sh says why).
FROM axllent/mailpit
COPY --chmod=0755 infra/docker/mailpit-entrypoint.sh /usr/local/bin/mailpit-entrypoint
ENTRYPOINT ["/usr/local/bin/mailpit-entrypoint"]
