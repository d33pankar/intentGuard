"""Helpers for the model registry tests (ADR-0030): bundles, candidates registered
through the service, evaluation runs that name them, and promotions."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from intentguard.cli.demo import candidate as demo
from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import NewRun, ScorerIdentity, record_run
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import promote, register_candidate
from intentguard.orgs.context import Actor
from intentguard.orgs.models import Membership, Organization
from intentguard.scoring import bundles, registry
from support.research import register_frozen, rows_for

REASON = "Measured on the val split; better than the baseline here."


def tfidf_member(**overrides: object) -> bytes:
    """The demo candidate's `tfidf.json` with some fields replaced."""
    document = json.loads(demo.members()["tfidf.json"])
    document.update(overrides)
    return json.dumps(document).encode()


def write_bundle(
    folder: Path, members_: Mapping[str, bytes] | None = None, *, name: str = "b.zip"
) -> Path:
    path = folder / name
    path.write_bytes(bundles.bundle_bytes(members_ if members_ is not None else demo.members()))
    return path


def raw_zip(
    entries: Sequence[tuple[zipfile.ZipInfo | str, bytes]], *, compression: int = zipfile.ZIP_STORED
) -> bytes:
    """A zip written entry by entry as given, duplicates and odd names included."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        for info, data in entries:
            if isinstance(info, zipfile.ZipInfo):
                info.compress_type = compression
            archive.writestr(info, data)
    return buffer.getvalue()


def candidate(
    actor: Actor,
    folder: Path,
    *,
    name: str = "acme-tfidf",
    version: str = "v1",
    members_: Mapping[str, bytes] | None = None,
) -> ModelVersion:
    """A candidate of the actor's organization, registered through the service."""
    path = write_bundle(folder, members_, name=f"{name}-{version}.zip")
    return register_candidate(actor=actor, bundle_path=path, name=name, version=version)


def _llm_behaviour(config: Mapping[str, object]) -> dict[str, object]:
    """What defines an `llm` version's scores, for a run's config key: its family, prompt
    version, provider, host and model id (run_experiment does not run LLM versions yet)."""
    return {"family": "llm", **{key: config.get(key, "") for key in LLM_IDENTITY}}


LLM_IDENTITY = ("prompt_version", "provider", "host", "model")


def evaluation_run(
    model: ModelVersion,
    *,
    owner: Organization | None,
    split: str = "val",
    kind: str = "eval",
    bundle_sha256: str | None = None,
) -> ExperimentRun:
    """A selection run of `owner` over every item of `split` that names `model`; for a
    bundle model it records the bundle's checksum, as a run that scored its bytes does,
    unless `bundle_sha256` says otherwise (blank: none recorded)."""
    data = register_frozen()
    behaviour = (
        registry.bundle_behaviour(model.family, model.artifact_sha256)
        if model.artifact_sha256
        else _llm_behaviour(model.config)
        if model.family == "llm"
        else None
    )
    scored = model.artifact_sha256 if bundle_sha256 is None else bundle_sha256
    return record_run(
        NewRun(
            name="model-eval",
            kind=kind,
            purpose="selection",
            split=split,
            scorer=ScorerIdentity(model.name, model.version),
            params=PolicyParams(),
            rows=rows_for(data.version, split),
            data=data,
            seed=0,
            duration_ms=5,
            git=None,
            environment={"python": "3.14"},
            registered_model=model,
            behaviour=behaviour,
            artifacts={"bundle_sha256": scored} if scored else {},
        ),
        owner=owner,
    )


def promoted(owner: Membership, model: ModelVersion) -> ModelVersion:
    """`model` promoted by `owner` with a val run of its organization as evidence."""
    run = evaluation_run(model, owner=owner.org)
    return promote(actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk])
