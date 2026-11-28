"""Typed environment for the Django settings modules.

Every value comes from the process environment (or a local `.env`), is
validated once at import time, and is consumed by `settings/base.py`. Secrets
have no defaults outside development.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import unquote

from croniter import croniter
from pydantic import Field, HttpUrl, PostgresDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from intentguard.core.tenancy_session import clear_session
from intentguard.domain.guards import DEFAULT_GUARD_SET, GUARD_SETS

# .../apps/api/src/intentguard/config/env.py -> repository root
_REPO_ROOT = Path(__file__).resolve().parents[5]

DEV_SECRET_KEY = "dev-only-insecure-secret-key-change-me-0123456789abcdef"  # noqa: S105
# The key `infra/compose.yaml` falls back to: public, in the repository, a laptop's alone.
COMPOSE_SECRET_KEY = "compose-only-secret-key-change-me-0123456789abcdef"  # noqa: S105
# The passwords `infra/postgres/roles.sql` gives the two roles when nothing else is set: each
# is its role's name, and as public as the key above.
DEV_DATABASE_PASSWORDS = frozenset({"intentguard_app", "intentguard_owner", "intentguard"})
# Names that mean this machine. A deployment whose browser-facing address is none of them is
# public, and refuses the dev-only defaults (`Env.public_deployment_problems`).
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
WORKER_HEARTBEAT_SECONDS = 10.0
_HEADER_NAME = re.compile(r"[A-Za-z0-9-]+")


def _split_csv(value: str | list[str]) -> list[str]:
    if isinstance(value, list):
        return [v.strip() for v in value if v.strip()]
    return [v.strip() for v in value.split(",") if v.strip()]


class Env(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_REPO_ROOT / ".env", ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    django_secret_key: SecretStr = Field(default=SecretStr(DEV_SECRET_KEY))
    django_debug: bool = False
    django_allowed_hosts: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1"]
    )
    # The role the API and the workers connect as (ADR-0038): `intentguard_app`, which reads and
    # writes rows and can change nothing else. The default is the dev password of the script
    # that makes it (`infra/postgres/roles.sql`).
    database_url: PostgresDsn = Field(
        default=PostgresDsn(
            "postgresql://intentguard_app:intentguard_app@localhost:5432/intentguard"
        )
    )
    # The schema owner (`intentguard_owner`): migrations, and the test suite, which creates its
    # database. No runtime service holds it. Unset where nothing needs it.
    owner_database_url: PostgresDsn | None = None
    # `owner` makes this process connect with `owner_database_url`: `just migrate`, CI's
    # migration step and Compose's `migrate` service set it, and nothing else.
    database_role: Literal["runtime", "owner"] = "runtime"
    database_pool_min: int = 1
    database_pool_max: int = 8
    frontend_url: HttpUrl = Field(default=HttpUrl("http://localhost:3000"))
    csrf_trusted_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )
    session_cookie_secure: bool = False
    # Production settings force Secure cookies; this opt-out exists only for the
    # local Compose stack, which is production-shaped but served over plain HTTP.
    allow_insecure_cookies: bool = False
    # The request header in which the reverse proxy names the client's address (ADR-0040):
    # `X-Real-IP` in the Compose stack, where Caddy writes it over whatever the request
    # carried. Unset (the host dev loop, the tests), the address is the peer's. A request
    # without the header is then refused wherever an address is needed, never counted with
    # everybody else's. It is trusted as written, so it may only name a header that the proxy
    # in front always sets itself.
    trusted_client_ip_header: str | None = None
    log_format: Literal["console", "json"] = "console"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    otel_enabled: bool = False
    otel_service_name: str = "intentguard-api"
    email_host: str | None = None
    email_port: int = 587
    email_username: str | None = None
    email_password: SecretStr | None = None
    email_use_tls: bool = True
    default_from_email: str = "IntentGuard <no-reply@localhost>"
    # Raw transcript objects: a directory locally, an S3-compatible bucket in deployments.
    object_storage: Literal["filesystem", "s3"] = "filesystem"
    object_storage_root: Path = Field(default=_REPO_ROOT / "var" / "objects")
    s3_bucket: str | None = None
    s3_endpoint_url: str | None = None
    s3_region: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: SecretStr | None = None
    # Where pinned model artifacts are cached (a Compose volume in the stack).
    model_cache_dir: Path = Field(default=_REPO_ROOT / "var" / "models")
    # Scorers the worker loads at start (empty: all). CI warms only the baseline.
    worker_warm_scorers: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # Jobs a worker runs at once, and how long a stopping worker (SIGTERM) lets running
    # jobs finish before it leaves them to the stalled-job recovery (ADR-0026).
    worker_concurrency: int = Field(default=4, ge=1, le=64)
    worker_shutdown_timeout: float = Field(default=30.0, ge=0)
    # The `llm-worker`'s graceful shutdown (ADR-0036): longer than an LLM call's budget, so
    # a deploy never cuts a call and pays for it twice. Every process reads it: the
    # stalled-job recovery, which runs in the main worker, waits it out for `llm` jobs.
    llm_worker_shutdown_timeout: float = Field(default=120.0, ge=0)
    # When the worker reads the enabled inboxes (ADR-0027): a five-field cron, UTC.
    discovery_cron: str = Field(default="0 * * * *")
    # LLM scorers (ADR-0036). The Fernet keys that seal provider credentials, comma
    # separated, the first sealing and every one opening: empty, the feature is off. The
    # `host:port` pairs (or `http://host:port`, plain http) a credential may name: empty,
    # no endpoint is reachable.
    credentials_keys: SecretStr = Field(default=SecretStr(""))
    llm_allowed_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # The guard set a communication ingested now is settled with (ADR-0037): `v1`, the English
    # rules, or `v2`, which adds the Hindi rules. Only ingest reads it, and writes the name on
    # the communication; the workers use the communication's, so a rollout in which the api and
    # a worker differ decides each communication by the set that routed it. v2 stays off until
    # a Hindi speaker has reviewed its lists.
    guard_set: str = DEFAULT_GUARD_SET

    @field_validator("discovery_cron")
    @classmethod
    def _cron(cls, value: str) -> str:
        """A schedule the worker's scheduler accepts, checked at start rather than when
        the worker registers its periodic tasks."""
        value = value.strip()
        if len(value.split()) != 5 or not croniter.is_valid(value):
            raise ValueError("DISCOVERY_CRON must be a five-field cron expression")
        return value

    @field_validator("trusted_client_ip_header")
    @classmethod
    def _header_name(cls, value: str | None) -> str | None:
        """A header's name, or nothing: an empty value means unset, as Compose passes it."""
        value = (value or "").strip()
        if not value:
            return None
        if not _HEADER_NAME.fullmatch(value):
            raise ValueError("TRUSTED_CLIENT_IP_HEADER must be a header name")
        return value

    @field_validator("guard_set")
    @classmethod
    def _guard_set(cls, value: str) -> str:
        """A guard set that exists, checked at start so a typo stops the process instead of
        falling back to another set's rules."""
        value = value.strip()
        if value not in GUARD_SETS:
            known = ", ".join(sorted(GUARD_SETS))
            msg = f"GUARD_SET must be one of {known}"
            raise ValueError(msg)
        return value

    @field_validator(
        "django_allowed_hosts",
        "csrf_trusted_origins",
        "worker_warm_scorers",
        "llm_allowed_hosts",
        mode="before",
    )
    @classmethod
    def _csv(cls, value: str | list[str]) -> list[str]:
        return _split_csv(value)

    @property
    def secret_key(self) -> str:
        return self.django_secret_key.get_secret_value()

    @property
    def is_dev_secret(self) -> bool:
        return self.secret_key == DEV_SECRET_KEY

    @property
    def frontend_host(self) -> str:
        """The host of the address the browser uses, lower case, without a port."""
        return (self.frontend_url.host or "").lower()

    def allowed_hosts(self) -> list[str]:
        """Django's ALLOWED_HOSTS: the names given, and the browser-facing host, which the
        API is always reached under (one origin for the web app and the API). Said once, in
        FRONTEND_URL, so the two cannot disagree."""
        hosts = [*self.django_allowed_hosts]
        if self.frontend_host and self.frontend_host not in hosts:
            hosts.append(self.frontend_host)
        return hosts

    @property
    def is_public(self) -> bool:
        """Whether the browser-facing address names anything but this machine. Only a name
        for this machine is local: an address on a private network may be a deployment."""
        host = self.frontend_host
        return not (host in LOCAL_HOSTS or host.endswith(".localhost"))

    def public_deployment_problems(self) -> list[str]:
        """What a public deployment must not start with: each of the dev-only defaults that
        `infra/compose.yaml` falls back to, by the variable to set. Empty for a deployment
        on this machine, and for a public one that set them all."""
        if not self.is_public:
            return []
        problems = []
        if self.frontend_url.scheme != "https":
            problems.append("PUBLIC_URL (FRONTEND_URL) must be an https address")
        if self.allow_insecure_cookies:
            problems.append("ALLOW_INSECURE_COOKIES must be false")
        if self.secret_key in {DEV_SECRET_KEY, COMPOSE_SECRET_KEY} or len(self.secret_key) < 50:
            problems.append(
                "COMPOSE_DJANGO_SECRET_KEY (DJANGO_SECRET_KEY) must be a key of your own, "
                "50 characters or more"
            )
        url = self.owner_database_url if self.database_role == "owner" else self.database_url
        password = unquote(url.hosts()[0].get("password") or "") if url is not None else ""
        if not password or password in DEV_DATABASE_PASSWORDS:
            name = (
                "INTENTGUARD_OWNER_PASSWORD"
                if self.database_role == "owner"
                else "INTENTGUARD_APP_PASSWORD"
            )
            problems.append(f"{name} must be a password of your own")
        if self.trusted_client_ip_header is None:
            problems.append(
                "TRUSTED_CLIENT_IP_HEADER must name the header the reverse proxy writes the "
                "client's address into"
            )
        return problems

    def credentials_key_list(self) -> list[str]:
        """The credential keys, in order; the first seals. Never logged."""
        return _split_csv(self.credentials_keys.get_secret_value())

    @property
    def email_password_value(self) -> str | None:
        return self.email_password.get_secret_value() if self.email_password else None

    def database_settings(
        self, role: Literal["runtime", "owner"] | None = None
    ) -> dict[str, object]:
        """Django DATABASES['default'] for psycopg 3 with a connection pool: the runtime
        role's, or the owner's when `role` (default `DATABASE_ROLE`) says so."""
        url = self.database_url
        if (role or self.database_role) == "owner":
            if self.owner_database_url is None:
                msg = (
                    "OWNER_DATABASE_URL is not set: a process that migrates or runs the tests "
                    "connects as intentguard_owner (docs/runbooks/database-roles.md; "
                    "`just db-roles` prints the lines to put in .env)"
                )
                raise ValueError(msg)
            url = self.owner_database_url
        host = url.hosts()[0]
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": (url.path or "/intentguard").lstrip("/"),
            # A URL carries them percent-encoded (`p%40ss` for `p@ss`); the driver wants the text.
            "USER": unquote(host.get("username") or ""),
            "PASSWORD": unquote(host.get("password") or ""),
            "HOST": host.get("host") or "localhost",
            "PORT": host.get("port") or 5432,
            "CONN_MAX_AGE": 0,
            "OPTIONS": {
                "pool": {
                    "min_size": self.database_pool_min,
                    "max_size": self.database_pool_max,
                    # A connection that comes back holds no tenancy scope before anyone
                    # else takes it, and one that cannot be cleared is discarded (ADR-0039).
                    "reset": clear_session,
                }
            },
        }

    @property
    def worker_stalled_after_seconds(self) -> float:
        """How long a worker may be silent before its jobs are taken for dead (ADR-0026):
        its heartbeat ends before its graceful shutdown does, so three heartbeats past
        that shutdown, and at least a minute. The `llm` queue's jobs wait longer
        (`llm_stalled_after_seconds`)."""
        return max(60.0, self.worker_shutdown_timeout + 3 * WORKER_HEARTBEAT_SECONDS)

    @property
    def llm_stalled_after_seconds(self) -> float:
        """The same for the `llm` queue's jobs (ADR-0036): three heartbeats past the
        `llm-worker`'s graceful shutdown, which lets a call finish."""
        return max(60.0, self.llm_worker_shutdown_timeout + 3 * WORKER_HEARTBEAT_SECONDS)

    @property
    def worker_prune_after_seconds(self) -> float:
        """How long a silent worker's row stays before it is pruned: the longer of the two
        thresholds. A pruned worker's jobs lose their worker, and Procrastinate then takes
        them for stalled at any threshold, so no worker may prune the `llm-worker` before
        its jobs' own threshold has passed."""
        return max(self.worker_stalled_after_seconds, self.llm_stalled_after_seconds)

    def worker_settings(self) -> dict[str, float]:
        """Procrastinate's worker defaults (`PROCRASTINATE_WORKER_DEFAULTS`)."""
        return {
            "concurrency": self.worker_concurrency,
            "shutdown_graceful_timeout": self.worker_shutdown_timeout,
            "update_heartbeat_interval": WORKER_HEARTBEAT_SECONDS,
            # Procrastinate prunes the workers silent this long when a worker starts.
            "stalled_worker_timeout": self.worker_prune_after_seconds,
        }

    def object_storage_settings(self) -> dict[str, object]:
        """Django STORAGES['objects'] for raw transcript objects."""
        if self.object_storage == "s3":
            if not self.s3_bucket:
                msg = "S3_BUCKET is required when OBJECT_STORAGE=s3"
                raise ValueError(msg)
            secret = self.s3_secret_access_key
            return {
                "BACKEND": "storages.backends.s3.S3Storage",
                "OPTIONS": {
                    "bucket_name": self.s3_bucket,
                    "endpoint_url": self.s3_endpoint_url,
                    "region_name": self.s3_region,
                    "access_key": self.s3_access_key_id,
                    "secret_key": secret.get_secret_value() if secret else None,
                    "default_acl": "private",
                    "file_overwrite": True,
                    "querystring_auth": True,
                },
            }
        return {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(self.object_storage_root), "base_url": None},
        }


env = Env()
