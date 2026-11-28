"""Model bundles in the object store and in the worker's cache (ADR-0030).

A version's bundle is stored once, at registration, under
`models/<org id>/<model version id>/bundle.zip` (`artifact_key`, computed from the
row's owner and id, which a trigger keeps from changing), and never rewritten. A
promotion streams it back and compares its SHA-256 with the row's. The worker
downloads it once into `MODEL_CACHE_DIR/bundles/<sha256>/bundle.zip`, a folder named
by the row's checksum, never by anything the zip holds: a file already there is used
only when it is a regular file that hashes to that checksum, and replaced otherwise.
The registry verifies the checksum again on the file it parses
(`scoring.bundles.open_bundle`). Downloading is not loading: the API process hashes
bundles, only the worker builds scorers from them.

A fetch that cannot complete (the store unreachable, the cache unwritable) is a
`ModelUnavailableError` with a fixed message: the error a job stores is read through
the API, so it never repeats a path, a bucket's URL or an id (ADR-0015).
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

import structlog
from botocore.exceptions import BotoCoreError, ClientError

from intentguard.core.errors import ConflictError
from intentguard.core.objects import ObjectTooLargeError, Sink, download_object
from intentguard.modelregistry.models import ModelVersion
from intentguard.scoring import artifacts, bundles, registry
from intentguard.scoring.bundles import BundleError
from intentguard.scoring.protocol import Scorer, ScorerUnavailableError

log = structlog.get_logger(__name__)

BUNDLES_FOLDER = "bundles"
PROJECT_FOLDER = "project"
_UNREACHABLE = (OSError, BotoCoreError, ClientError)


class ArtifactMismatchError(ConflictError):
    code = "artifact_mismatch"
    title = "The model's bundle is missing from the object store or differs from its checksum"


class ModelUnavailableError(ScorerUnavailableError):
    """The bundle could not be fetched into the cache or read from it."""

    title = "The model's bundle could not be loaded"

    def __init__(self) -> None:
        super().__init__(self.title)


def artifact_key(model: ModelVersion) -> str:
    """Where the version's bundle is stored: from its owner and id alone."""
    owner = str(model.org_id) if model.org_id is not None else PROJECT_FOLDER
    return f"models/{owner}/{model.pk}/bundle.zip"


class _Hashing:
    """A sink that hashes what it is given, and writes it on when it has a file."""

    def __init__(self, handle: Sink | None = None) -> None:
        self.hasher = hashlib.sha256()
        self._handle = handle

    def write(self, data: bytes, /) -> int:
        self.hasher.update(data)
        if self._handle is not None:
            self._handle.write(data)
        return len(data)


def verify_artifact(model: ModelVersion) -> None:
    """The stored bundle, streamed and hashed: its SHA-256 and size are the row's, or
    `ArtifactMismatchError`. Nothing is written to disk."""
    sink = _Hashing()
    try:
        size = download_object(artifact_key(model), sink, limit=bundles.MAX_BUNDLE_BYTES)
    except FileNotFoundError, ObjectTooLargeError:
        raise ArtifactMismatchError from None
    if sink.hasher.hexdigest() != model.artifact_sha256 or size != model.artifact_size:
        raise ArtifactMismatchError


def bundle_folder(sha256: str) -> Path:
    """Where the worker keeps the bundle with this SHA-256; a checksum is the only name."""
    if not bundles.is_sha256(sha256):
        msg = "a bundle's folder is named by its SHA-256"
        raise BundleError(msg)
    return artifacts.cache_dir() / BUNDLES_FOLDER / sha256


def _holds(path: Path, sha256: str) -> bool:
    """Whether `path` is a regular file (never a link, never a pipe) holding the
    bundle's bytes."""
    try:
        with bundles.open_regular(path) as handle:
            found, _ = bundles.digest(handle)
    except BundleError:
        return False
    return found == sha256


def _folder(sha256: str) -> Path:
    """The bundle's folder, made when missing; a link or a file in its place is
    refused, as the cache is the worker's own."""
    folder = bundle_folder(sha256)
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink() or not folder.is_dir():
        msg = "the bundle cache's folder is not a folder"
        raise BundleError(msg)
    return folder


def fetch_bundle(model: ModelVersion) -> Path:
    """The model's bundle in the cache, downloaded when the cache does not hold its
    bytes, and verified: a download whose SHA-256 differs from the row's is dropped and
    refused. Concurrent fetches each write a file of their own and move it into place.
    A store or a cache that fails is a `ModelUnavailableError`, logged by type."""
    try:
        return _fetch(model)
    except _UNREACHABLE as exc:
        log.warning(
            "model_bundle_unavailable",
            model_version_id=str(model.pk),
            error_type=type(exc).__name__,
        )
        raise ModelUnavailableError from None


def _fetch(model: ModelVersion) -> Path:
    target = _folder(model.artifact_sha256) / registry.BUNDLE_FILE
    if _holds(target, model.artifact_sha256):
        return target
    partial = target.with_name(f".{uuid.uuid4().hex}.part")
    try:
        with partial.open("xb") as handle:
            sink = _Hashing(handle)
            try:
                download_object(artifact_key(model), sink, limit=bundles.MAX_BUNDLE_BYTES)
            except FileNotFoundError, ObjectTooLargeError:
                raise ArtifactMismatchError from None
        if sink.hasher.hexdigest() != model.artifact_sha256:
            msg = "the downloaded bundle's SHA-256 differs from the one recorded for it"
            raise BundleError(msg)
        if target.is_dir() and not target.is_symlink():
            msg = "the bundle cache holds a folder under the bundle's name"
            raise BundleError(msg)
        # A rename replaces whatever entry has the name, a link included, without
        # following it: other bytes, or a link to them, are never read or written.
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    log.info("model_bundle_fetched", model_version_id=str(model.pk), size=model.artifact_size)
    return target


def scorer_ref(model: ModelVersion, prompt_style: str | None) -> registry.ScorerRef:
    """What the registry builds `model`'s scorer from."""
    if model.family in registry.BUILTIN_FAMILIES:
        return registry.builtin_ref(model.name, prompt_style)
    if model.family in registry.BUNDLE_FAMILIES:
        return registry.ScorerRef(
            name=model.name,
            version=model.version,
            family=model.family,
            prompt_style=prompt_style or None,
            bundle=bundle_folder(model.artifact_sha256),
            sha256=model.artifact_sha256,
        )
    raise registry.UnknownScorerError(f"No scorer for the {model.family!r} family in this build")


def scorer_for(
    model: ModelVersion,
    prompt_style: str | None = None,
    *,
    pool: registry.BundlePool = registry.DECISIONS,
) -> Scorer:
    """`model`'s loaded scorer, its bundle fetched first when it is not loaded yet in
    `pool` (the decision path's unless a shadow job asks, ADR-0032)."""
    ref = scorer_ref(model, prompt_style)
    if ref.bundle is not None and not registry.is_loaded(ref, pool=pool):
        fetch_bundle(model)
    return registry.get_scorer(ref, pool=pool)
