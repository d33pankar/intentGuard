"""Object storage settings built from the environment (config/env.py)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from pydantic import PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from intentguard.config.env import Env


class ExplicitEnv(Env):
    """Env from constructor values only: the shell and the developer's .env stay out."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


def test_filesystem_storage_writes_under_the_configured_root(tmp_path: Path) -> None:
    config = ExplicitEnv(object_storage="filesystem", object_storage_root=tmp_path)

    assert config.object_storage_settings() == {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": str(tmp_path), "base_url": None},
    }


def test_s3_storage_keeps_objects_private_and_unwraps_the_secret() -> None:
    config = ExplicitEnv(
        object_storage="s3",
        s3_bucket="intentguard",
        s3_endpoint_url="http://localhost:4566",
        s3_region="us-east-1",
        s3_access_key_id="test",
        s3_secret_access_key=SecretStr("not-a-real-secret"),
    )

    assert config.object_storage_settings() == {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": "intentguard",
            "endpoint_url": "http://localhost:4566",
            "region_name": "us-east-1",
            "access_key": "test",
            "secret_key": "not-a-real-secret",
            "default_acl": "private",
            "file_overwrite": True,
            "querystring_auth": True,
        },
    }


def test_s3_without_static_keys_leaves_credentials_to_the_aws_default_chain() -> None:
    config = ExplicitEnv(object_storage="s3", s3_bucket="intentguard")

    assert config.object_storage_settings()["OPTIONS"] == {
        "bucket_name": "intentguard",
        "endpoint_url": None,
        "region_name": None,
        "access_key": None,
        "secret_key": None,
        "default_acl": "private",
        "file_overwrite": True,
        "querystring_auth": True,
    }


def test_s3_without_a_bucket_fails_when_the_settings_load() -> None:
    config = ExplicitEnv(object_storage="s3")

    with pytest.raises(ValueError, match="S3_BUCKET is required when OBJECT_STORAGE=s3"):
        config.object_storage_settings()


def test_worker_settings_follow_the_environment() -> None:
    """ADR-0026: concurrency and the graceful shutdown come from the environment, and a
    worker is taken for dead only three heartbeats past its shutdown, at least a minute."""
    config = ExplicitEnv(
        worker_concurrency=7, worker_shutdown_timeout=30, llm_worker_shutdown_timeout=0
    )
    assert config.worker_settings() == {
        "concurrency": 7,
        "shutdown_graceful_timeout": 30.0,
        "update_heartbeat_interval": 10.0,
        "stalled_worker_timeout": 60.0,
    }
    assert ExplicitEnv(worker_shutdown_timeout=120).worker_stalled_after_seconds == 150.0
    assert ExplicitEnv(worker_shutdown_timeout=0).worker_stalled_after_seconds == 60.0


def test_the_llm_queue_waits_out_the_llm_workers_shutdown_alone() -> None:
    """ADR-0036: the `llm` queue's jobs wait three heartbeats past the llm-worker's 120 s
    shutdown; every other job keeps its own minute. No worker prunes another before the
    longer threshold, since a pruned worker's jobs count as stalled at once."""
    config = ExplicitEnv(worker_shutdown_timeout=30)
    assert config.worker_stalled_after_seconds == 60.0
    assert config.llm_stalled_after_seconds == 150.0
    assert config.worker_prune_after_seconds == 150.0
    assert config.worker_settings()["stalled_worker_timeout"] == 150.0
    assert ExplicitEnv(llm_worker_shutdown_timeout=200).llm_stalled_after_seconds == 230.0


def test_the_discovery_schedule_is_checked_at_start() -> None:
    """ADR-0027: a schedule the worker's scheduler would refuse fails when the settings
    load, not when the worker registers its periodic tasks."""
    assert ExplicitEnv().discovery_cron == "0 * * * *"
    assert ExplicitEnv(discovery_cron=" 15 * * * * ").discovery_cron == "15 * * * *"
    for wrong in ("hourly", "0 * * *", "0 * * * * *", "61 * * * *"):
        with pytest.raises(ValueError, match="DISCOVERY_CRON"):
            ExplicitEnv(discovery_cron=wrong)


def test_a_process_connects_as_the_runtime_role_unless_it_says_it_is_the_owner() -> None:
    """ADR-0038: DATABASE_URL is the runtime role's, OWNER_DATABASE_URL the schema owner's,
    and only DATABASE_ROLE=owner (`just migrate`, CI's migration step, Compose's `migrate`)
    makes a process use the owner's."""
    runtime = PostgresDsn("postgresql://intentguard_app:app-pw@db:5432/intentguard")
    owner = PostgresDsn("postgresql://intentguard_owner:owner-pw@db:5432/intentguard")
    config = ExplicitEnv(database_url=runtime, owner_database_url=owner)
    assert config.database_settings()["USER"] == "intentguard_app"
    assert config.database_settings(role="owner")["USER"] == "intentguard_owner"
    assert config.database_settings(role="owner")["PASSWORD"] == "owner-pw"
    as_owner = ExplicitEnv(database_url=runtime, owner_database_url=owner, database_role="owner")
    assert as_owner.database_settings()["USER"] == "intentguard_owner"
    assert as_owner.database_settings(role="runtime")["USER"] == "intentguard_app"


def test_the_default_database_url_is_the_runtime_role_never_the_superuser() -> None:
    settings = ExplicitEnv().database_settings()
    assert settings["USER"] == "intentguard_app"


def test_the_owner_role_without_an_owner_url_says_which_line_to_set() -> None:
    config = ExplicitEnv(database_role="owner")
    with pytest.raises(ValueError, match="OWNER_DATABASE_URL is not set"):
        config.database_settings()
    with pytest.raises(ValueError, match="just db-roles"):
        ExplicitEnv().database_settings(role="owner")


def test_a_percent_encoded_username_and_password_reach_the_driver_as_text() -> None:
    """A URL carries `p@ss:w/rd%` as `p%40ss%3Aw%2Frd%25`; the driver must get the text."""
    password = "p@ss:w/rd%"
    url = PostgresDsn(
        f"postgresql://intentguard%40app:{quote(password, safe='')}@db:5432/intentguard"
    )
    settings = ExplicitEnv(database_url=url).database_settings()
    assert settings["USER"] == "intentguard@app"
    assert settings["PASSWORD"] == password
    assert settings["HOST"] == "db"
    owner = ExplicitEnv(owner_database_url=url).database_settings(role="owner")
    assert owner["PASSWORD"] == password


# ---- the browser-facing address, and what a public deployment refuses (ADR-0040) ----------

OWN_KEY = "k" * 25 + "0123456789abcdefghijklmnopqrstuvwxyz"  # 61 characters, nobody's default
PUBLIC: dict[str, Any] = {
    "frontend_url": "https://intentguard.example.org",
    "django_secret_key": SecretStr(OWN_KEY),
    "database_url": PostgresDsn("postgresql://intentguard_app:4f9a1c7e2b@db:5432/intentguard"),
    "owner_database_url": PostgresDsn(
        "postgresql://intentguard_owner:8d2e6b0a3c@db:5432/intentguard"
    ),
    "allow_insecure_cookies": False,
    "trusted_client_ip_header": "X-Real-IP",
}


def from_environment(**values: Any) -> Env:
    """An Env from values as the environment gives them: text, which the model then parses."""
    return ExplicitEnv(**values)


def test_the_frontends_host_is_an_allowed_host_said_once() -> None:
    config = from_environment(
        frontend_url="https://IntentGuard.Example.org:8443/app",
        django_allowed_hosts="localhost,127.0.0.1,api,caddy",
    )
    assert config.allowed_hosts() == [
        "localhost",
        "127.0.0.1",
        "api",
        "caddy",
        "intentguard.example.org",
    ]
    # Already named: not twice.
    assert from_environment(frontend_url="http://localhost:8088").allowed_hosts() == [
        "localhost",
        "127.0.0.1",
    ]


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:3000",
        "http://localhost:8088",
        "http://LOCALHOST",
        "http://127.0.0.1:8080",
        "http://[::1]:8080",
        "http://app.localhost:8080",
    ],
)
def test_an_address_on_this_machine_is_not_public_and_keeps_the_dev_defaults(url: str) -> None:
    config = from_environment(frontend_url=url, allow_insecure_cookies=True)
    assert not config.is_public
    assert config.public_deployment_problems() == []


@pytest.mark.parametrize(
    "url",
    [
        "https://intentguard.example.org",
        "http://46.225.191.61",
        "https://abc.46.225.191.61.sslip.io",
        "http://192.168.1.20:8080",  # a private network may hold a deployment
        "http://localhost.example.org",
        "http://notlocalhost",
        "http://127.0.0.2",
    ],
)
def test_any_other_address_is_public(url: str) -> None:
    assert from_environment(frontend_url=url).is_public


def test_a_public_deployment_with_its_own_settings_starts() -> None:
    assert from_environment(**PUBLIC).public_deployment_problems() == []
    assert from_environment(**PUBLIC, database_role="owner").public_deployment_problems() == []


def test_a_public_deployment_names_every_dev_default_it_still_has() -> None:
    """What `infra/compose.yaml` falls back to when only PUBLIC_URL was set."""
    config = from_environment(
        frontend_url="http://abc.46.225.191.61.sslip.io",
        django_secret_key=SecretStr("compose-only-secret-key-change-me-0123456789abcdef"),
        allow_insecure_cookies=True,
    )
    problems = config.public_deployment_problems()
    assert [problem.split(" ")[0] for problem in problems] == [
        "PUBLIC_URL",
        "ALLOW_INSECURE_COOKIES",
        "COMPOSE_DJANGO_SECRET_KEY",
        "INTENTGUARD_APP_PASSWORD",
        "TRUSTED_CLIENT_IP_HEADER",
    ]
    # The message names variables, never a value.
    assert "compose-only" not in " ".join(problems)
    assert "intentguard_app" not in " ".join(problems).replace("INTENTGUARD_APP_PASSWORD", "")


@pytest.mark.parametrize(
    ("change", "variable"),
    [
        ({"frontend_url": "http://intentguard.example.org"}, "PUBLIC_URL"),
        ({"allow_insecure_cookies": True}, "ALLOW_INSECURE_COOKIES"),
        (
            {
                "django_secret_key": SecretStr(
                    "dev-only-insecure-secret-key-change-me-0123456789abcdef"
                )
            },
            "COMPOSE_DJANGO_SECRET_KEY",
        ),
        (
            {"django_secret_key": SecretStr("compose-only-secret-key-change-me-0123456789abcdef")},
            "COMPOSE_DJANGO_SECRET_KEY",
        ),
        ({"django_secret_key": SecretStr("short-but-mine")}, "COMPOSE_DJANGO_SECRET_KEY"),
        (
            {
                "database_url": PostgresDsn(
                    "postgresql://intentguard_app:intentguard_app@db:5432/intentguard"
                )
            },
            "INTENTGUARD_APP_PASSWORD",
        ),
        (
            {"database_url": PostgresDsn("postgresql://intentguard_app@db:5432/intentguard")},
            "INTENTGUARD_APP_PASSWORD",
        ),
        ({"trusted_client_ip_header": None}, "TRUSTED_CLIENT_IP_HEADER"),
        ({"trusted_client_ip_header": "  "}, "TRUSTED_CLIENT_IP_HEADER"),
    ],
)
def test_each_dev_default_alone_stops_a_public_deployment(
    change: dict[str, Any], variable: str
) -> None:
    problems = from_environment(**{**PUBLIC, **change}).public_deployment_problems()
    assert len(problems) == 1
    assert problems[0].startswith(variable)


def test_the_process_that_migrates_answers_for_the_owners_password() -> None:
    """`migrate` holds the owner's URL and no runtime one: the default it would start with is
    the owner's, and the runtime role's default (which it never uses) does not stop it."""
    dev_owner = PostgresDsn("postgresql://intentguard_owner:intentguard_owner@db:5432/intentguard")
    migrating = from_environment(
        **{**PUBLIC, "owner_database_url": dev_owner}, database_role="owner"
    )
    assert [problem.split(" ")[0] for problem in migrating.public_deployment_problems()] == [
        "INTENTGUARD_OWNER_PASSWORD"
    ]
    serving = from_environment(**{**PUBLIC, "owner_database_url": dev_owner})
    assert serving.public_deployment_problems() == []
    own_owner = {key: value for key, value in PUBLIC.items() if key != "database_url"}
    assert from_environment(**own_owner, database_role="owner").public_deployment_problems() == []


def test_the_client_header_is_a_header_name_or_nothing() -> None:
    assert from_environment().trusted_client_ip_header is None
    assert from_environment(trusted_client_ip_header="").trusted_client_ip_header is None
    assert from_environment(trusted_client_ip_header=" X-Real-IP ").trusted_client_ip_header == (
        "X-Real-IP"
    )
    for wrong in ("X-Real-IP, X-Forwarded-For", "X Real IP", "X-Real-IP:"):
        with pytest.raises(ValueError, match="TRUSTED_CLIENT_IP_HEADER"):
            from_environment(trusted_client_ip_header=wrong)
