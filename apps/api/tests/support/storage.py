"""The raw-object store on the backends tests run against: the local folder and S3
through moto (in process). Every test gets its own folder or bucket, and AWS settings
from the shell are cleared, so no test can reach a real bucket."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import boto3
import pytest
from django.core.files.storage import storages
from moto import mock_aws
from pydantic import SecretStr
from pytest_django import Settings

from intentguard.config.env import Env

REGION = "us-east-1"


def use_storage(settings: Settings, env: Env) -> None:
    """Point the `objects` alias at the backend `env` describes, as settings/base.py does."""
    settings.STORAGES = {**settings.STORAGES, "objects": env.object_storage_settings()}


def use_filesystem(settings: Settings, root: Path) -> None:
    use_storage(settings, Env(object_storage="filesystem", object_storage_root=root))


def s3_env(bucket: str, endpoint: str | None, key: str) -> Env:
    # Every storage field is explicit, so nothing from the shell or .env applies.
    return Env(
        object_storage="s3",
        s3_bucket=bucket,
        s3_endpoint_url=endpoint,
        s3_region=REGION,
        s3_access_key_id=key,
        s3_secret_access_key=SecretStr(key),
    )


def s3_client(endpoint: str | None, key: str) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=REGION,
        aws_access_key_id=key,
        aws_secret_access_key=key,
    )


def bucket_name() -> str:
    return f"intentguard-test-{uuid.uuid4().hex[:12]}"


def ignore_local_aws_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """botocore also takes endpoints, profiles and config files from the environment.

    An exported AWS_ENDPOINT_URL would send the moto cases to a real server (moto
    only intercepts amazonaws.com), so none of it may apply here.
    """
    for name in ("AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", os.devnull)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", os.devnull)


@contextmanager
def moto_bucket(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, Any]]:
    """An in-process S3 bucket the `objects` alias points at: its name and a client."""
    ignore_local_aws_config(monkeypatch)
    name = bucket_name()
    with mock_aws():
        client = s3_client(None, "testing")
        client.create_bucket(Bucket=name)
        use_storage(settings, s3_env(name, None, "testing"))
        yield name, client


@contextmanager
def object_store(
    backend: str, settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[None]:
    """The `objects` alias on `backend` ("filesystem" or "moto") for one test."""
    if backend == "filesystem":
        use_filesystem(settings, tmp_path)
        yield
        return
    with moto_bucket(settings, monkeypatch):
        yield


def objects_holding(needle: bytes) -> list[str]:
    """Every key in the `objects` store whose content holds `needle`, on any backend."""
    storage = storages["objects"]
    found: list[str] = []

    def walk(prefix: str) -> None:
        directories, files = storage.listdir(prefix)
        for name in files:
            key = f"{prefix}{name}"
            with storage.open(key, "rb") as handle:
                if needle in handle.read():
                    found.append(key)
        for directory in directories:
            walk(f"{prefix}{directory}/")

    walk("")
    return found
