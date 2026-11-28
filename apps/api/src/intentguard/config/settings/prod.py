"""Production settings: secure cookies, HTTPS behind the proxy, deployment checks."""

from intentguard.config.env import env
from intentguard.config.settings.base import *  # noqa: F403

if env.is_dev_secret:
    msg = "DJANGO_SECRET_KEY must be set to a real value in production"
    raise RuntimeError(msg)

if not env.email_host:
    msg = "EMAIL_HOST must point at an SMTP server in production (console mail is dev-only)"
    raise RuntimeError(msg)

# A deployment whose address is not this machine's refuses every dev-only default that the
# Compose file falls back to (ADR-0040): the keys and passwords in the repository, cookies
# without Secure, a client address taken from the proxy's own. One message names them all, by
# the variable to set, and no value.
if problems := env.public_deployment_problems():
    msg = (
        f"{env.frontend_host} is not this machine, so this is a public deployment, and it "
        "still has dev-only settings: " + "; ".join(problems) + " (docs/runbooks/test-server.md)"
    )
    raise RuntimeError(msg)

DEBUG = False
if env.allow_insecure_cookies:  # local Compose over http://localhost only
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_SECURE = False
    SESSION_COOKIE_NAME = "ig_session"
else:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_NAME = "__Host-ig_session"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = False  # TLS terminates at the reverse proxy
SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = False
# W008: TLS terminates at the reverse proxy. W021: HSTS preload is a deliberate later step.
SILENCED_SYSTEM_CHECKS = ["security.W008", "security.W021"]
