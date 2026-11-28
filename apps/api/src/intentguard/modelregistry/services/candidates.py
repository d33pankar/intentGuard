"""Registering a candidate (ADR-0030): an organization's new model version, from a
bundle on local disk (`manage.py model_import`, `seed_demo --candidate`). There is no
upload endpoint: a bundle may be hundreds of megabytes.

The bundle meets every rule of `scoring.bundles` and its family's own parser before
anything is written; then, in one transaction, the row is written as a `candidate`,
the bundle stored under its key and `model.registered` recorded. A candidate never
decides: only an active version scores what decisions read. An organization's model
may not take a built-in's name, and a name and version are its once.
"""

from __future__ import annotations

import re
import tempfile
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import BinaryIO

import structlog
from django.db import IntegrityError, transaction

from intentguard.audit.services import record
from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError, FieldError, InvalidInputError
from intentguard.core.objects import delete_object, put_file
from intentguard.domain.audit import AuditAction
from intentguard.domain.auth import Permission
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.modelregistry.services.artifacts import artifact_key
from intentguard.modelregistry.services.registry import (
    builtin_family_names,
    builtin_names,
    held_by_an_organization,
)
from intentguard.orgs.context import Actor, audit_actor
from intentguard.orgs.services import require
from intentguard.scoring import bundles, onnx_classifier, registry, tfidf
from intentguard.scoring.bundles import Bundle, BundleError

log = structlog.get_logger(__name__)

NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
NAME_MAX = 64
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
VERSION_MAX = 100
LABEL_MAX = 120
DESCRIPTION_MAX = 2000
TAKEN = "uniq_modelversion_org_name_version"
# What each family's parser reads from its bundle, so an unloadable bundle is refused
# at registration, never at its first scoring. An `onnx_classifier`'s head is parsed,
# its graph scanned (the ONNX format, no external data reference) and both its graph and
# its tokenizer loaded by the worker's runtimes, its declared width checked (ADR-0031).
_PARSERS = {
    tfidf.FAMILY: (tfidf.MEMBER, tfidf.parse),
    onnx_classifier.FAMILY: (onnx_classifier.HEAD, onnx_classifier.parse_head),
}


class ModelVersionTakenError(ConflictError):
    code = "model_version_taken"
    title = "The organization already has this version of this model"


class BundleRefusedError(InvalidInputError):
    code = "bundle_refused"
    title = "The bundle breaks a rule of model bundles"


def checked_name(name: str, *, project: bool = False) -> str:
    """A slug that no built-in takes; an organization's model also takes no name the
    project's rows hold (a project's trained model included, ADR-0031), so a name never
    means two models to an organization."""
    if len(name) > NAME_MAX or not NAME.fullmatch(name):
        raise InvalidInputError(
            "A model's name is lowercase letters and digits joined by hyphens",
            fields=[FieldError("name", f"at most {NAME_MAX} characters: a-z, 0-9 and -")],
        )
    if name in (builtin_family_names() if project else builtin_names()):
        raise InvalidInputError(
            "A trained model may not take a built-in model's name",
            fields=[FieldError("name", "is a built-in model's name")],
        )
    if project and held_by_an_organization(name):
        raise InvalidInputError(
            "The project's model may not take a name an organization's model has",
            fields=[FieldError("name", "is an organization's model's name")],
        )
    return name


def checked_version(version: str) -> str:
    if len(version) > VERSION_MAX or not VERSION.fullmatch(version):
        raise InvalidInputError(
            "A version is letters, digits, dots, hyphens, pluses and underscores",
            fields=[FieldError("version", f"at most {VERSION_MAX} characters")],
        )
    return version


def checked_text(value: str, *, field: str, limit: int) -> str:
    text = value.strip()
    if len(text) > limit or "\x00" in text:
        raise InvalidInputError(f"`{field}` holds at most {limit} characters, and no NUL")
    return text


def check_bundle(handle: BinaryIO) -> Bundle:
    """The bundle in `handle` after every rule, its family one this build can score and
    its members parsed by that family's code."""
    try:
        bundle = bundles.open_bundle(handle)
        if bundle.manifest.family not in registry.BUNDLE_FAMILIES:
            msg = f"this build cannot score a {bundle.manifest.family} model yet"
            raise BundleError(msg)
        member, parse = _PARSERS[bundle.manifest.family]
        parse(bundle.read(member))
        if bundle.manifest.family == onnx_classifier.FAMILY:
            onnx_classifier.check_model(bundle.chunks(onnx_classifier.MODEL))
            # The worker's runtimes load the tokenizer and the graph once, here on the
            # command line (no upload endpoint: the API server never registers), so a
            # bundle the worker cannot load is refused before it can be promoted.
            onnx_classifier.check_runtime(
                {name: bundle.read(name) for name in onnx_classifier.MEMBERS}
            )
    except BundleError as exc:
        raise BundleRefusedError(str(exc)) from None
    return bundle


def register_candidate(
    *,
    actor: Actor,
    bundle_path: Path,
    name: str,
    version: str,
    label: str = "",
    description: str = "",
    metrics: Mapping[str, object] | None = None,
    measured_sha256: str | None = None,
) -> ModelVersion:
    """The organization's new candidate from the bundle at `bundle_path`: copied first
    into a private temporary file, so the bytes checked, hashed and stored are one copy
    whatever happens to the original meanwhile; checked; then stored with its row and
    its `model.registered` event in one transaction. `measured_sha256`, the checksum the
    run that gave `metrics` scored, must be the bundle's. A name and version the
    organization already has is refused, also when another registration takes it in
    between (`model_version_taken`)."""
    require(actor, Permission.RESEARCH_MANAGE)
    return _register(
        actor,
        bundle_path,
        name=checked_name(name),
        version=version,
        label=label,
        description=description,
        metrics=metrics,
        measured_sha256=measured_sha256,
    )


def register_project_candidate(
    *,
    bundle_path: Path,
    name: str,
    version: str,
    label: str = "",
    description: str = "",
    metrics: Mapping[str, object] | None = None,
    measured_sha256: str | None = None,
) -> ModelVersion:
    """The project's new candidate (ADR-0031): a model trained on a project dataset
    belongs to the project, written as the system (`manage.py train --register` without
    `--org`), with the same checks as an organization's. It never decides: `promote`
    looks a version up among the organization's own. No audit event: the trail is an
    organization's, as a built-in's history is its promotion rows; it is logged by id."""
    model = _register(
        None,
        bundle_path,
        name=checked_name(name, project=True),
        version=version,
        label=label,
        description=description,
        metrics=metrics,
        measured_sha256=measured_sha256,
    )
    log.info(
        "project_model_registered",
        model_version_id=str(model.pk),
        family=model.family,
        artifact_sha256=model.artifact_sha256,
    )
    return model


def _register(
    actor: Actor | None,
    bundle_path: Path,
    *,
    name: str,
    version: str,
    label: str,
    description: str,
    metrics: Mapping[str, object] | None,
    measured_sha256: str | None,
) -> ModelVersion:
    """The candidate of `actor`'s organization, or the project's when `actor` is None."""
    version = checked_version(version)
    label = checked_text(label or name, field="label", limit=LABEL_MAX)
    description = checked_text(description, field="description", limit=DESCRIPTION_MAX)
    with tempfile.TemporaryDirectory(prefix="intentguard-bundle-") as folder:
        copy = Path(folder) / "bundle.zip"
        _copy(bundle_path, copy)
        with copy.open("rb") as handle:
            bundle = check_bundle(handle)
            if measured_sha256 is not None and measured_sha256 != bundle.sha256:
                raise BundleRefusedError(
                    "The run whose figures the version records scored another bundle"
                )
            try:
                return _insert(
                    actor,
                    bundle,
                    handle,
                    name=name,
                    version=version,
                    label=label,
                    description=description,
                    metrics=dict(metrics or {}),
                )
            except IntegrityError as exc:
                if violated_constraint(exc) != TAKEN:
                    raise
    owner = "The project" if actor is None else "The organization"
    raise ModelVersionTakenError(f"{owner} already has {name} {version}")


def _copy(source: Path, target: Path) -> None:
    """`source` copied to `target` in chunks, refused past a bundle's cap."""
    size = 0
    with source.open("rb") as reading, target.open("xb") as writing:
        while chunk := reading.read(bundles.CHUNK):
            size += len(chunk)
            if size > bundles.MAX_BUNDLE_BYTES:
                msg = f"the bundle is larger than {bundles.MAX_BUNDLE_BYTES // bundles.MIB} MiB"
                raise BundleRefusedError(msg)
            writing.write(chunk)


def _insert(
    actor: Actor | None,
    bundle: Bundle,
    handle: BinaryIO,
    *,
    name: str,
    version: str,
    label: str,
    description: str,
    metrics: dict[str, object],
) -> ModelVersion:
    """The row, its stored bundle and (for an organization's) its event. The bundle is
    stored inside the transaction and deleted when anything after it fails, as ingest's
    raw objects are."""
    org = None if actor is None else actor.org
    model = ModelVersion(
        id=uuid.uuid7(),
        org=org,
        name=name,
        version=version,
        kind=registry.FAMILY_KINDS[bundle.manifest.family],
        family=bundle.manifest.family,
        label=label,
        description=description,
        prompt_styles=[],
        default_prompt_style="",
        artifact_sha256=bundle.sha256,
        artifact_size=bundle.size,
        base_model=bundle.manifest.base_model,
        config=dict(bundle.manifest.config),
        metrics=metrics,
        status=ModelStatus.CANDIDATE,
        created_by=None if actor is None else actor.user,
    )
    model.artifact_uri = artifact_key(model)
    stored = False
    try:
        with transaction.atomic():
            model.save(force_insert=True)
            stored = True
            put_file(artifact_key(model), handle, "application/zip")
            if actor is None or org is None:
                return model
            record(
                org=org,
                actor=audit_actor(actor),
                action=AuditAction.MODEL_REGISTERED,
                subject_type="model_version",
                subject_id=model.pk,
                subject_label=f"{name} {version}"[:120],
                context={
                    "family": model.family,
                    "artifact_sha256": model.artifact_sha256,
                    "artifact_size": model.artifact_size,
                },
            )
    except BaseException:
        if stored:
            _discard(model)
        raise
    return model


def _discard(model: ModelVersion) -> None:
    """Best effort: the error behind the rollback is what the caller sees."""
    try:
        delete_object(artifact_key(model))
    except Exception:
        log.error("model_bundle_orphaned", model_version_id=str(model.pk))
