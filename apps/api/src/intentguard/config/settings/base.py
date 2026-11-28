"""Settings shared by every environment. Values come from `config.env`."""

from __future__ import annotations

import logging
from pathlib import Path

from django.utils.csp import CSP

from intentguard.config.env import env
from intentguard.config.logging import configure_logging
from intentguard.core.secrets import check_keys
from intentguard.domain.egress import parse_allowlist
from intentguard.scoring import artifacts

# .../apps/api/src/intentguard/config/settings/base.py -> .../apps/api
API_DIR = Path(__file__).resolve().parents[4]
REPO_ROOT = API_DIR.parents[1]
# The frozen synthetic benchmark (byte-identical to the prototype's).
DATASETS_DIR = REPO_ROOT / "datasets" / "synthetic"
# Model artifacts are pinned by commit and cached here (see scoring/artifacts.py).
artifacts.configure(env.model_cache_dir)

SECRET_KEY = env.secret_key
DEBUG = False
ALLOWED_HOSTS = env.allowed_hosts()  # the names given, and FRONTEND_URL's host

INSTALLED_APPS = [
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "allauth",
    "allauth.account",
    "allauth.headless",
    "django_structlog",
    "procrastinate.contrib.django",
    "ninja",
    "intentguard.core",
    "intentguard.accounts",
    "intentguard.audit",
    "intentguard.orgs",
    "intentguard.catalog",
    "intentguard.customers",
    "intentguard.modelregistry",
    "intentguard.communications",
    "intentguard.contacts",
    "intentguard.decisions",
    "intentguard.datasets",
    "intentguard.experiments",
    "intentguard.dashboard",
    "intentguard.reviews",
    "intentguard.exports",
    "intentguard.worker",
    "intentguard.cli",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django_structlog.middlewares.RequestMiddleware",
    "intentguard.core.middleware.RequestIdHeaderMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "intentguard.orgs.middleware.OrgContextMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
]

ROOT_URLCONF = "intentguard.config.urls"
ASGI_APPLICATION = "intentguard.config.asgi.application"
WSGI_APPLICATION = "intentguard.config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.csp",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {"default": env.database_settings()}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
# Tenancy (ADR-0039). No setting names a scope: every process starts with none, and a
# request, a job and a command each enter their own (`core/tenancy.py`). This one says only
# how a session found holding another scope than its thread's is met before a statement:
# repaired and logged (`tenancy_scope_repaired`) here, an error where the test settings say so.
TENANCY_FAIL_OUT_OF_STEP = False

# ---- Auth -----------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "/login"
LOGIN_REDIRECT_URL = "/internal/admin/"  # the admin is the only Django-rendered login

# Per caller (member or API key) of an organization, for endpoints that use
# core.throttling.ActorRateThrottle. Counts live in the per-process "throttle" cache,
# apart from the default one, which holds allauth's (`ACCOUNT_RATE_LIMITS` below); a cache
# shared between processes is Phase 5.
# A JSON body may hold up to 10 MiB: a batch of 1,000 records (ADR-0025) needs more than
# Django's 2.5 MiB. Files are not counted here; the batch upload checks its own 50 MiB,
# and the proxy caps every request body (infra/docker/Caddyfile).
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
THROTTLE_RATES = {"read": "300/min", "write": "60/min", "export": "10/hour"}
CACHES = {
    # allauth's counts and nothing else. A full cache drops its least recently used third,
    # whether or not those entries have expired, and at Django's 300 entries some two
    # hundred failed logins from other addresses pushed an account's count of failures out:
    # five more guesses at it, as often as wanted. An entry is a few hundred bytes.
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "OPTIONS": {"MAX_ENTRIES": 100_000},
    },
    "throttle": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "throttle",
        "OPTIONS": {"MAX_ENTRIES": 100_000},
    },
}

SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_NAME = "ig_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = env.session_cookie_secure
SESSION_COOKIE_AGE = 60 * 60 * 24 * 14

CSRF_COOKIE_NAME = "ig_csrf"
CSRF_COOKIE_HTTPONLY = False  # the web client reads it and sends X-CSRFToken
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = env.session_cookie_secure
CSRF_TRUSTED_ORIGINS = env.csrf_trusted_origins

# allauth (headless, browser client for the Next.js app)
ACCOUNT_ADAPTER = "intentguard.accounts.adapter.AccountAdapter"  # invitation-only signup
ACCOUNT_LOGIN_METHODS = {"email"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*", "password2*"]
ACCOUNT_USER_MODEL_USERNAME_FIELD = None
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_EMAIL_SUBJECT_PREFIX = "[IntentGuard] "
ACCOUNT_LOGOUT_ON_PASSWORD_CHANGE = True
# allauth's limits, every action spelled out (slice 5.4): `amount/window/per`, where `ip` is
# the client's address, `key` the login or email the request names, and `user` the signed-in
# user. Each is the default of the allauth in `uv.lock` (65.21), and
# `tests/api/test_login_rate_limit.py` compares the two, so an upgrade that changes one, or
# limits something new, is seen. Until 5.4 `login_failed` was `5/5m` here, which allauth
# reads as per address alone: any number of addresses could go on guessing at one account.
ACCOUNT_RATE_LIMITS = {
    # Failed logins: ten a minute from one address, whatever accounts they name, and five in
    # five minutes at one account, wherever they come from. The address is counted first,
    # so an address over its limit spends nothing of an account's count; a sign-in that
    # succeeds gives its own count back and wipes nobody's. A refusal is 400
    # `too_many_login_attempts`, the right password included. The account's count is kept
    # under the login alone (`AccountAdapter`): allauth's own key also holds the Host header.
    "login_failed": "10/m/ip,5/5m/key",
    "login": "30/m/ip",  # sign-ins that got the password right
    "signup": "20/m/ip",  # with an invitation only (`AccountAdapter.is_open_for_signup`)
    "reset_password": "20/m/ip,5/m/key",  # asking for the mail: per address, per email
    "reset_password_from_key": "20/m/ip",  # the page the mail links to
    "confirm_email": "1/180s/key",  # sending a verification mail again, per email
    "change_password": "5/m/user",
    "manage_email": "10/m/user",
    "reauthenticate": "10/m/user",
    # Not switched on here (no login by code, no phone numbers); listed so that switching
    # one on never finds it unlimited.
    "request_login_code": "20/m/ip,3/m/key",
    "change_phone": "1/m/user",
    "verify_phone": "1/30s/key,3/m/ip",
}
# Whose address that is (ADR-0040): the one the reverse proxy wrote into this header, and
# nothing else a request carries. Caddy works it out (a forwarding header counts only from
# one of our own proxies, read from the right) and writes it over whatever was sent, so a
# client can neither take another's count nor leave its own. Unset, as in the host dev loop
# and the tests, allauth takes the peer's address; behind the proxy that would be the proxy's
# for every visitor, and ten mistakes by anyone would lock everyone out. With the header
# named, a request that lacks it is refused (403) instead of being counted with the rest.
ALLAUTH_TRUSTED_CLIENT_IP_HEADER = env.trusted_client_ip_header
HEADLESS_ONLY = True
HEADLESS_CLIENTS = ("browser",)
HEADLESS_SERVE_SPECIFICATION = True  # /api/auth/openapi.json feeds the generated client
_frontend = str(env.frontend_url).rstrip("/")
HEADLESS_FRONTEND_URLS = {
    "account_confirm_email": f"{_frontend}/account/verify-email/{{key}}",
    "account_reset_password": f"{_frontend}/account/password/reset",
    "account_reset_password_from_key": f"{_frontend}/account/password/reset/key/{{key}}",
    "account_signup": f"{_frontend}/signup",
    "socialaccount_login_error": f"{_frontend}/account/provider/callback",
}

# ---- Security headers ------------------------------------------------------
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"
# Report-only until the admin and docs pages are verified under a strict policy (Phase 5).
SECURE_CSP_REPORT_ONLY = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF, CSP.NONCE],
    "style-src": [CSP.SELF, CSP.UNSAFE_INLINE],
    "img-src": [CSP.SELF, "data:"],
    "font-src": [CSP.SELF, "data:"],
    "connect-src": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}

# ---- I18N ------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# ---- Static files (admin, API docs) served by WhiteNoise under /internal/ ---
STATIC_URL = "/internal/static/"
STATIC_ROOT = API_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    # Raw transcript objects (see core/objects.py): filesystem or an S3-compatible bucket.
    "objects": env.object_storage_settings(),
}

# ---- Email (Django 6.1 mailers) ---------------------------------------------
DEFAULT_FROM_EMAIL = env.default_from_email
if env.email_host:
    MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {
                "host": env.email_host,
                "port": env.email_port,
                "username": env.email_username,
                "password": env.email_password_value,
                "use_tls": env.email_use_tls,
                "timeout": 10,
            },
        }
    }
else:
    MAILERS = {"default": {"BACKEND": "django.core.mail.backends.console.EmailBackend"}}

# ---- Logging / telemetry ----------------------------------------------------
LOGGING_CONFIG = None
configure_logging(fmt=env.log_format, level=env.log_level)
DJANGO_STRUCTLOG_CELERY_ENABLED = False
DJANGO_STRUCTLOG_STATUS_4XX_LOG_LEVEL = logging.WARNING
# The reverse proxy sets X-Request-Id for every request (see infra/docker/Caddyfile),
# so the id is consistent across proxy, web, API and worker logs.
DJANGO_STRUCTLOG_TRUST_UPSTREAM_REQUEST_ID = True
# django-structlog's own `ip` is python-ipware's guess: the leftmost public entry of
# `X-Forwarded-For`, or one of a dozen other headers, each of which a client writes as it
# likes. `core/request_logging.py` binds the address `core/client.py` names instead.
DJANGO_STRUCTLOG_IP_LOGGING_ENABLED = False

# ---- Jobs (Procrastinate, Postgres-native) ----------------------------------
# A worker beats every 10 s. One silent for WORKER_STALLED_AFTER_SECONDS is taken for
# dead: its running jobs are stalled, and `retry_stalled_jobs` runs them again
# (ADR-0026). A worker starting up prunes the dead ones with the same threshold.
WORKER_STALLED_AFTER_SECONDS = env.worker_stalled_after_seconds
# The `llm` queue's jobs wait out the llm-worker's longer shutdown (ADR-0036).
LLM_STALLED_AFTER_SECONDS = env.llm_stalled_after_seconds
PROCRASTINATE_WORKER_DEFAULTS = env.worker_settings()
DISCOVERY_CRON = env.discovery_cron  # inbox discovery (ADR-0027)

# ---- LLM scorers (ADR-0036) ----------------------------------------------------
# The keys that seal provider credentials (`core.secrets`), checked here so a malformed
# key stops the process at start-up; none, and the feature answers 409 `llm_unavailable`.
# The operator's allowlist of endpoints (`domain.egress`): none, and nothing is reachable.
CREDENTIALS_KEYS = check_keys(env.credentials_key_list())
LLM_ALLOWED_HOSTS = parse_allowlist(env.llm_allowed_hosts)

# ---- Guard set (ADR-0037) -------------------------------------------------------
# The rules that decide a text before any model: v1 (English) or v2 (v1 plus Hindi). Ingest
# reads it once, through `core.guards.configured_guards`, and writes the name on the
# communication; every later reader uses the communication's, never this.
GUARD_SET = env.guard_set

# ---- Admin (Unfold) ---------------------------------------------------------
UNFOLD = {
    "SITE_TITLE": "IntentGuard admin",
    "SITE_HEADER": "IntentGuard",
    "SITE_SUBHEADER": "internal operations",
    "SITE_SYMBOL": "shield",
    "THEME": "light",
    "SHOW_HISTORY": True,
    "BORDER_RADIUS": "8px",
    "COLORS": {
        # Palette 2 ("Bold · High Contrast · Technical"): #01184B, #02579D, #027FD0, #010102
        "primary": {
            "50": "#E8F3FC",
            "100": "#CCE6F8",
            "200": "#9DCEF2",
            "300": "#66B3EA",
            "400": "#2E96DD",
            "500": "#027FD0",
            "600": "#0269B8",
            "700": "#02579D",
            "800": "#013C78",
            "900": "#01245C",
            "950": "#01184B",
        },
    },
}
