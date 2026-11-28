"""Raw object storage behind Django's storage API (the `objects` alias).

Filesystem by default and in tests, an S3 bucket in deployments (LocalStack
locally, ADR-0013); `config.env` picks the backend. Keys are opaque,
slash-separated strings owned by the service that stores the object.

Large objects (a model bundle, ADR-0030) are stored and read back as streams
(`put_file`, `download_object`), never whole in memory.

Objects someone else put there (an inbox's files, ADR-0027) are listed and then read
or deleted by their key exactly as listed, never through the storage API: it cleans
names (a `\\` becomes `/`, `..` is collapsed), so a key that names one object could
reach another, another organization's included. A read or a delete acts only on the
version listed. On a folder, only regular files are listed or opened, never through a
link.
"""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Protocol

from botocore.exceptions import ClientError
from django.core.files.base import ContentFile, File
from django.core.files.storage import FileSystemStorage, storages

STORE = "objects"
_CHUNK = 1024 * 1024
# What a store answers when the object is no longer the version listed.
_CHANGED_CODES = frozenset({"PreconditionFailed", "NoSuchKey", "404", "412"})


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    """An object as a listing shows it. The etag changes whenever the content does:
    S3's own, or a file's modification time and size. `modified` is when it arrived
    or last changed: for a file, the later of its modification and status-change
    times, since a copy may keep a modification time from long before."""

    key: str
    size: int
    etag: str
    modified: datetime


class ObjectChangedError(Exception):
    """The object is no longer the version listed: replaced, removed, or not a regular
    file any more."""


def put_object(key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
    """Store `data` under exactly `key`, replacing any previous object."""
    storage = storages[STORE]
    if storage.exists(key):
        storage.delete(key)
    content = ContentFile(data, name=key.rsplit("/", 1)[-1])
    content.content_type = content_type  # type: ignore[attr-defined]  # read by the S3 backend
    return str(storage.save(key, content))


def put_file(key: str, source: BinaryIO, content_type: str = "application/octet-stream") -> str:
    """Store what the open binary file `source` holds, from its start, under exactly
    `key`, streamed: a large model bundle never sits in memory whole."""
    storage = storages[STORE]
    if storage.exists(key):
        storage.delete(key)
    source.seek(0)
    content = File(source, name=key.rsplit("/", 1)[-1])
    content.content_type = content_type  # type: ignore[attr-defined]  # read by the S3 backend
    return str(storage.save(key, content))


def get_object(key: str) -> bytes:
    with storages[STORE].open(key, "rb") as handle:
        return bytes(handle.read())


class ObjectTooLargeError(Exception):
    """The object holds more than the reader's limit: nothing past it was read."""


class Sink(Protocol):
    """Where `download_object` writes: an open binary file, or anything that takes bytes."""

    def write(self, data: bytes, /) -> object: ...


def download_object(key: str, destination: Sink, *, limit: int) -> int:
    """Copy the object stored under `key` into the open binary file `destination` in
    chunks, and return its size: streamed, never whole in memory, and stopped with
    `ObjectTooLargeError` past `limit` bytes. `FileNotFoundError` when there is none.
    Keys are the caller's own (a model bundle's), never ones another party chose."""
    storage: Any = storages[STORE]
    if isinstance(storage, FileSystemStorage):
        with storage.open(key, "rb") as handle:
            return _copy(iter(lambda: handle.read(_CHUNK), b""), destination, limit)
    client = storage.connection.meta.client  # the S3 backend's boto3 client
    try:
        response = client.get_object(Bucket=storage.bucket_name, Key=key)
    except ClientError as exc:
        if _changed(exc):
            raise FileNotFoundError(key) from None
        raise
    body = response["Body"]
    try:
        return _copy(body.iter_chunks(_CHUNK), destination, limit)
    finally:
        body.close()


def _copy(chunks: Iterator[bytes], destination: Sink, limit: int) -> int:
    size = 0
    for chunk in chunks:
        size += len(chunk)
        if size > limit:
            raise ObjectTooLargeError
        destination.write(chunk)
    return size


def delete_object(key: str) -> None:
    storage = storages[STORE]
    if storage.exists(key):
        storage.delete(key)


def object_exists(key: str) -> bool:
    return bool(storages[STORE].exists(key))


# ---- listed objects -----------------------------------------------------------------------


def iter_objects(prefix: str) -> Iterator[ObjectInfo]:
    """The objects under `prefix` (a folder-like prefix ending in `/`), streamed: S3's
    pages in key order, a folder's entries name by name. Keys are the store's own."""
    storage = storages[STORE]
    if isinstance(storage, FileSystemStorage):
        yield from _walk_folder(Path(storage.location), prefix)
    else:
        yield from _walk_bucket(storage, prefix)


def list_objects(prefix: str) -> list[ObjectInfo]:
    """Every object under `prefix`, in key order."""
    return sorted(iter_objects(prefix), key=lambda info: info.key)


def read_listed(info: ObjectInfo, *, limit: int | None = None) -> bytes:
    """The listed object's bytes, or its first `limit`, read by its key as listed and
    only while it is the version listed (`ObjectChangedError` otherwise)."""
    storage = storages[STORE]
    if isinstance(storage, FileSystemStorage):
        return _read_file(Path(storage.location), info, limit)
    return _read_from_bucket(storage, info, limit)


def delete_listed(info: ObjectInfo) -> None:
    """Delete the listed object by its key as listed, only while it is the version
    listed: a newer one stays (`ObjectChangedError`)."""
    storage = storages[STORE]
    if isinstance(storage, FileSystemStorage):
        _delete_file(Path(storage.location), info)
    else:
        _delete_from_bucket(storage, info)


def _walk_folder(root: Path, prefix: str) -> Iterator[ObjectInfo]:
    """Regular files only, depth first, each folder's entries by name. Links (to files
    or folders), pipes and devices are left alone; a folder that cannot be read is
    passed over."""
    base = root / prefix
    try:
        if not stat.S_ISDIR(os.lstat(base).st_mode):
            return
    except OSError:
        return
    pending = [base]
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as scanned:
                entries = sorted(scanned, key=lambda entry: entry.name)
        except OSError:
            continue
        subfolders: list[Path] = []
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                subfolders.append(Path(entry.path))
                continue
            if not entry.is_file(follow_symlinks=False):
                continue
            try:
                status = entry.stat(follow_symlinks=False)
            except OSError:
                continue  # gone since the folder was read
            yield ObjectInfo(
                key=Path(entry.path).relative_to(root).as_posix(),
                size=status.st_size,
                etag=_file_etag(status),
                modified=_arrived(status),
            )
        pending.extend(reversed(subfolders))  # each folder's files, then its folders, by name


def _walk_bucket(storage: Any, prefix: str) -> Iterator[ObjectInfo]:
    """One paginated listing (the S3 backend of django-storages holds a boto3 client)."""
    client = storage.connection.meta.client
    pages = client.get_paginator("list_objects_v2").paginate(
        Bucket=storage.bucket_name, Prefix=prefix
    )
    for page in pages:
        for item in page.get("Contents", []):
            if item["Key"].endswith("/"):
                continue  # a "folder" placeholder some tools create
            yield ObjectInfo(
                key=item["Key"],
                size=int(item["Size"]),
                etag=str(item["ETag"]).strip('"'),
                modified=item["LastModified"],
            )


def _read_file(root: Path, info: ObjectInfo, limit: int | None) -> bytes:
    path = _listed_path(root, info.key)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags)  # a link in its place fails here (ELOOP)
    except FileNotFoundError as exc:
        raise ObjectChangedError from exc
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EMLINK):  # Linux, FreeBSD's O_NOFOLLOW
            raise ObjectChangedError from exc
        raise
    with os.fdopen(descriptor, "rb") as handle:
        status = os.fstat(handle.fileno())
        if not stat.S_ISREG(status.st_mode) or _file_etag(status) != info.etag:
            raise ObjectChangedError
        return handle.read() if limit is None else handle.read(limit)


def _delete_file(root: Path, info: ObjectInfo) -> None:
    path = _listed_path(root, info.key)
    try:
        status = os.lstat(path)
    except FileNotFoundError:
        return  # already gone
    if not stat.S_ISREG(status.st_mode) or _file_etag(status) != info.etag:
        raise ObjectChangedError
    path.unlink()


def _listed_path(root: Path, key: str) -> Path:
    """The file a folder's key names, refused when a folder on its way is a link: the
    listing never follows one, so neither may a read or a delete."""
    relative = PurePosixPath(key)
    if relative.is_absolute() or ".." in relative.parts:
        raise ObjectChangedError
    folder = root
    for part in relative.parts[:-1]:
        folder = folder / part
        try:
            if not stat.S_ISDIR(os.lstat(folder).st_mode):
                raise ObjectChangedError
        except FileNotFoundError as exc:
            raise ObjectChangedError from exc
    return folder / relative.name


def _read_from_bucket(storage: Any, info: ObjectInfo, limit: int | None) -> bytes:
    client = storage.connection.meta.client
    request: dict[str, object] = {
        "Bucket": storage.bucket_name,
        "Key": info.key,
        "IfMatch": f'"{info.etag}"',
    }
    if limit is not None and info.size > limit:
        request["Range"] = f"bytes=0-{limit - 1}"
    try:
        response = client.get_object(**request)
    except ClientError as exc:
        if _changed(exc):
            raise ObjectChangedError from None
        raise
    data = bytes(response["Body"].read())
    return data if limit is None else data[:limit]


def _delete_from_bucket(storage: Any, info: ObjectInfo) -> None:
    client = storage.connection.meta.client
    try:
        client.delete_object(Bucket=storage.bucket_name, Key=info.key, IfMatch=f'"{info.etag}"')
    except ClientError as exc:
        if _changed(exc):
            raise ObjectChangedError from None
        raise


def _changed(exc: ClientError) -> bool:
    error = exc.response.get("Error", {})
    status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return str(error.get("Code", "")) in _CHANGED_CODES or status in (404, 412)


def _file_etag(status: os.stat_result) -> str:
    return f"{status.st_mtime_ns:x}-{status.st_size:x}"


def _arrived(status: os.stat_result) -> datetime:
    return datetime.fromtimestamp(max(status.st_mtime, status.st_ctime), tz=UTC)
