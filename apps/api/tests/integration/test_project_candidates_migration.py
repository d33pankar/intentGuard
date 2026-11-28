"""`modelregistry/0008_project_candidates` both ways (ADR-0031): before it, a project
version's history starts `active`, so a project candidate cannot commit; after it, a
project version of a bundle family starts `candidate`, as an organization's does. The
reverse is refused while the project holds a trained version."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from django.db import DatabaseError, IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor

from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.modelregistry.services import register_project_candidate
from support.models import write_bundle

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE = ("modelregistry", "0007_calibration")


def _migrate(target: tuple[str, str] | None) -> None:
    executor = MigrationExecutor(connection)
    leaves = executor.loader.graph.leaf_nodes()
    executor.migrate(
        [node for node in leaves if node[0] != "modelregistry"] + [target] if target else leaves
    )


@pytest.fixture(autouse=True)
def _back_to_the_leaves() -> Iterator[None]:
    yield
    _migrate(None)


def _candidate(tmp_path: Path, version: str) -> ModelVersion:
    return register_project_candidate(
        bundle_path=write_bundle(tmp_path, name=f"{version}.zip"), name="wts-tfidf", version=version
    )


def _candidate_then(version: str) -> None:
    """A project candidate written through the table as it was at `BEFORE` (a later
    migration, `0009_llm_models`, added a column today's model writes)."""
    then = MigrationExecutor(connection).loader.project_state([BEFORE]).apps
    then.get_model("modelregistry", "ModelVersion").objects.create(
        org=None,
        name="wts-tfidf",
        version=version,
        kind="linear",
        family="tfidf",
        label="wts-tfidf",
        artifact_uri=f"models/project/{version}/bundle.zip",
        artifact_sha256="0" * 64,
        artifact_size=1,
        status="candidate",
    )


def test_a_project_candidate_commits_only_after_the_migration(tmp_path: Path) -> None:
    _migrate(BEFORE)
    with pytest.raises(IntegrityError, match=r"promotions leave it candidate|leave it active"):
        _candidate_then("v1")
    assert not ModelVersion.objects.filter(name="wts-tfidf").exists()

    _migrate(None)
    model = _candidate(tmp_path, "v1")
    assert (model.org_id, model.status) == (None, ModelStatus.CANDIDATE)


def test_the_reverse_is_refused_while_the_project_holds_a_trained_version(
    tmp_path: Path,
) -> None:
    _candidate(tmp_path, "v1")
    with pytest.raises(DatabaseError, match="cannot be reversed"):
        _migrate(BEFORE)
    assert ModelVersion.objects.filter(name="wts-tfidf", org__isnull=True).count() == 1
