# syntax=docker/dockerfile:1.7
# The stack's reverse proxy with its Caddyfile inside. A deployment that Coolify builds from the
# repository has no checkout at run time to mount the file from (ADR-0040), and a Caddyfile
# that does not parse fails the build here instead of the container later.
FROM caddy:2
COPY infra/docker/Caddyfile /etc/caddy/Caddyfile
RUN caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile \
    && TRUSTED_EDGE=cloudflare caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
