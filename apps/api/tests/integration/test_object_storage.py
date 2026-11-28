"""The raw-object store contract (core/objects.py) on every backend the app runs on.

The local folder and S3 through moto (in process) always run. A live LocalStack
runs when IG_TEST_S3_ENDPOINT is set, for example after `just localstack`:

    IG_TEST_S3_ENDPOINT=http://localhost:4566 \
        just api-test --no-cov tests/integration/test_object_storage.py

Every test gets its own folder or uniquely named bucket, LocalStack buckets are
removed afterwards, and AWS settings from the shell (endpoint URLs, profiles,
config files) are cleared, so no test can reach the stack's own bucket.
"""

from __future__ import annotations

import io
import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import boto3
import pytest
from django.core.files.storage import FileSystemStorage, storages
from moto import mock_aws
from pydantic import SecretStr
from pytest_django import Settings

from intentguard.config.env import Env
from intentguard.core.objects import (
    ObjectChangedError,
    ObjectInfo,
    ObjectTooLargeError,
    delete_listed,
    delete_object,
    download_object,
    get_object,
    list_objects,
    object_exists,
    put_file,
    put_object,
    read_listed,
)

LOCALSTACK_ENDPOINT = os.environ.get("IG_TEST_S3_ENDPOINT", "")
REGION = "us-east-1"
KEY = "orgs/1/communications/2/raw.txt"

localstack = pytest.param(
    "localstack",
    marks=pytest.mark.skipif(
        not LOCALSTACK_ENDPOINT, reason="set IG_TEST_S3_ENDPOINT to run against LocalStack"
    ),
)


@dataclass(frozen=True)
class Bucket:
    name: str
    client: Any  # a boto3 S3 client; boto3 ships no type information


def _use(settings: Settings, env: Env) -> None:
    """Point the `objects` alias at the backend `env` describes, as settings/base.py does."""
    settings.STORAGES = {**settings.STORAGES, "objects": env.object_storage_settings()}


def _s3_env(bucket: str, endpoint: str | None, key: str) -> Env:
    # Every storage field is explicit, so nothing from the shell or .env applies.
    return Env(
        object_storage="s3",
        s3_bucket=bucket,
        s3_endpoint_url=endpoint,
        s3_region=REGION,
        s3_access_key_id=key,
        s3_secret_access_key=SecretStr(key),
    )


def _client(endpoint: str | None, key: str) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=REGION,
        aws_access_key_id=key,
        aws_secret_access_key=key,
    )


def _bucket_name() -> str:
    return f"intentguard-test-{uuid.uuid4().hex[:12]}"


def _ignore_local_aws_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """botocore also takes endpoints, profiles and config files from the environment.

    An exported AWS_ENDPOINT_URL would send the moto cases to a real server (moto
    only intercepts amazonaws.com), so none of it may apply here.
    """
    for name in ("AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", os.devnull)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", os.devnull)


@contextmanager
def _moto(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[Bucket]:
    _ignore_local_aws_config(monkeypatch)
    name = _bucket_name()
    with mock_aws():
        client = _client(None, "testing")
        client.create_bucket(Bucket=name)
        _use(settings, _s3_env(name, None, "testing"))
        yield Bucket(name, client)


@contextmanager
def _localstack(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[Bucket]:
    _ignore_local_aws_config(monkeypatch)
    name = _bucket_name()
    client = _client(LOCALSTACK_ENDPOINT, "test")
    client.create_bucket(Bucket=name)
    _use(settings, _s3_env(name, LOCALSTACK_ENDPOINT, "test"))
    try:
        yield Bucket(name, client)
    finally:
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=name):
            for item in page.get("Contents", []):
                client.delete_object(Bucket=name, Key=item["Key"])
        client.delete_bucket(Bucket=name)
        client.close()


S3Backend = Callable[[Settings, pytest.MonkeyPatch], AbstractContextManager[Bucket]]
S3_BACKENDS: dict[str, S3Backend] = {"moto": _moto, "localstack": _localstack}


@pytest.fixture(params=["filesystem", "moto", localstack])
def store(
    request: pytest.FixtureRequest,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[None]:
    """Run the test once per backend."""
    if request.param == "filesystem":
        _use(settings, Env(object_storage="filesystem", object_storage_root=tmp_path))
        yield
        return
    with S3_BACKENDS[request.param](settings, monkeypatch):
        yield


@pytest.fixture(params=["moto", localstack])
def s3_bucket(
    request: pytest.FixtureRequest, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Bucket]:
    with S3_BACKENDS[request.param](settings, monkeypatch) as bucket:
        yield bucket


@pytest.mark.usefixtures("store")
def test_put_stores_under_exactly_the_given_key() -> None:
    assert put_object(KEY, b"hello", "text/plain") == KEY
    assert object_exists(KEY)
    assert get_object(KEY) == b"hello"


@pytest.mark.usefixtures("store")
def test_put_replaces_the_object_under_the_same_key() -> None:
    put_object(KEY, b"first", "text/plain")

    assert put_object(KEY, b"second, longer", "text/plain") == KEY
    assert get_object(KEY) == b"second, longer"


@pytest.mark.usefixtures("store")
def test_a_file_is_stored_and_read_back_as_a_stream(tmp_path: Path) -> None:
    """A model bundle (ADR-0030) is stored from its file and downloaded into one, in
    chunks, never whole in memory; the download stops past its limit."""
    data = os.urandom(3 * 1024 * 1024 + 17)  # more than one chunk
    source = tmp_path / "bundle.zip"
    source.write_bytes(data)
    with source.open("rb") as handle:
        handle.read(10)  # stored from its start, wherever the handle stands
        assert (
            put_file("models/1/2/bundle.zip", handle, "application/zip") == "models/1/2/bundle.zip"
        )

    copy = io.BytesIO()
    assert download_object("models/1/2/bundle.zip", copy, limit=len(data)) == len(data)
    assert copy.getvalue() == data
    with pytest.raises(ObjectTooLargeError):
        download_object("models/1/2/bundle.zip", io.BytesIO(), limit=len(data) - 1)
    with pytest.raises(FileNotFoundError):
        download_object("models/1/2/missing.zip", io.BytesIO(), limit=len(data))


@pytest.mark.usefixtures("store")
def test_delete_removes_the_object_and_tolerates_one_already_gone() -> None:
    put_object(KEY, b"hello", "text/plain")

    delete_object(KEY)
    delete_object(KEY)  # the retention purge can meet objects that are already gone

    assert not object_exists(KEY)


def test_s3_objects_are_private_and_keep_their_content_type(s3_bucket: Bucket) -> None:
    put_object(KEY, b'{"ok": true}', "application/json")

    head = s3_bucket.client.head_object(Bucket=s3_bucket.name, Key=KEY)
    grants = s3_bucket.client.get_object_acl(Bucket=s3_bucket.name, Key=KEY)["Grants"]
    assert head["ContentType"] == "application/json"
    assert [(g["Grantee"]["Type"], g["Permission"]) for g in grants] == [
        ("CanonicalUser", "FULL_CONTROL")
    ]


@pytest.mark.usefixtures("store")
def test_a_listing_shows_the_objects_under_a_prefix_with_etags_that_follow_content() -> None:
    """The inbox's listing (slice 3.3): keys under the prefix, in order; an etag that
    changes when an object's content does."""
    put_object("inbox/org-1/calls.jsonl", b'{"text": "a"}\n')
    put_object("inbox/org-1/day/2.txt", b"Customer: yes")
    put_object("inbox/org-2/other.txt", b"elsewhere")
    put_object("orgs/1/communications/9/raw.txt", b"not the inbox")

    listed = list_objects("inbox/org-1/")

    assert [o.key for o in listed] == ["inbox/org-1/calls.jsonl", "inbox/org-1/day/2.txt"]
    assert [o.size for o in listed] == [14, 13]
    assert all(o.etag and o.modified.tzinfo is not None for o in listed)
    before = listed[0].etag
    put_object("inbox/org-1/calls.jsonl", b'{"text": "a"}\n{"text": "b"}\n')
    assert list_objects("inbox/org-1/")[0].etag != before
    assert list_objects("inbox/nobody/") == []


def _put_verbatim(key: str, data: bytes) -> None:
    """An object under exactly `key`, past the storage API's name cleaning: what a
    person or a tool dropping files into the folder or the bucket can make."""
    storage: Any = storages["objects"]
    if isinstance(storage, FileSystemStorage):
        path = Path(storage.location) / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    else:
        client = storage.connection.meta.client
        client.put_object(Bucket=storage.bucket_name, Key=key, Body=data)


@pytest.mark.usefixtures("store")
def test_a_listed_object_is_read_and_deleted_by_its_key_as_listed() -> None:
    """The storage API cleans names (a backslash becomes a slash, `..` collapses), so a
    key read through it could name another organization's object. A listed object is
    read and deleted by its key verbatim (ADR-0027)."""
    put_object("inbox/org-2/secret.txt", b"another organization's")
    _put_verbatim("inbox/org-1/x\\..\\..\\org-2\\secret.txt", b"org-1's own")
    [listed] = list_objects("inbox/org-1/")

    assert read_listed(listed) == b"org-1's own"
    assert read_listed(listed, limit=5) == b"org-1"
    delete_listed(listed)

    assert list_objects("inbox/org-1/") == []
    assert get_object("inbox/org-2/secret.txt") == b"another organization's"


@pytest.mark.usefixtures("store")
def test_a_listed_object_is_read_or_deleted_only_in_the_version_listed() -> None:
    put_object("inbox/org-1/calls.jsonl", b"first")
    [old] = list_objects("inbox/org-1/")
    put_object("inbox/org-1/calls.jsonl", b"second, longer")

    with pytest.raises(ObjectChangedError):
        read_listed(old)
    with pytest.raises(ObjectChangedError):
        delete_listed(old)

    [new] = list_objects("inbox/org-1/")
    assert read_listed(new) == b"second, longer"
    delete_listed(new)
    assert not object_exists("inbox/org-1/calls.jsonl")


def test_a_folder_lists_regular_files_only_and_never_reads_through_a_link(
    settings: Settings, tmp_path: Path
) -> None:
    """Links (to files, to folders, or dangling) and pipes are not listed, and a file
    swapped for a link after the listing is not read through it."""
    root = tmp_path / "store"
    _use(settings, Env(object_storage="filesystem", object_storage_root=root))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"not the inbox's")
    inbox = root / "inbox" / "org-1"
    inbox.mkdir(parents=True)
    (inbox / "calls.jsonl").write_bytes(b"{}")
    (inbox / "link.txt").symlink_to(outside / "secret.txt")
    (inbox / "dangling.txt").symlink_to(tmp_path / "missing.txt")
    (inbox / "folder").symlink_to(outside, target_is_directory=True)
    os.mkfifo(inbox / "pipe.txt")

    [listed] = list_objects("inbox/org-1/")

    assert listed.key == "inbox/org-1/calls.jsonl"
    (inbox / "calls.jsonl").unlink()
    (inbox / "calls.jsonl").symlink_to(outside / "secret.txt")
    with pytest.raises(ObjectChangedError):
        read_listed(listed)
    through_a_folder_link = ObjectInfo(
        key="inbox/org-1/folder/secret.txt",
        size=15,
        etag=listed.etag,
        modified=listed.modified,
    )
    with pytest.raises(ObjectChangedError):
        read_listed(through_a_folder_link)
    with pytest.raises(ObjectChangedError):
        delete_listed(through_a_folder_link)
    assert (outside / "secret.txt").exists()
