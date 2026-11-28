"""Runs and the model versions they name (ADR-0028, ADR-0030): a run names the project's
versions or its own organization's, never another's, so one organization's run is
never evidence for another's promotion, and a project run never shows a tenant's model
to every organization. An organization imports a run of its own from a file only for a
version it has registered."""

from __future__ import annotations

from pathlib import Path

import pytest

from intentguard.accounts.models import User
from intentguard.cli.demo import candidate as demo
from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import (
    NewRun,
    RunRefusedError,
    ScorerIdentity,
    import_run,
    record_run,
)
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_organization
from intentguard.scoring import registry
from support.models import candidate, evaluation_run
from support.research import register_frozen, rows_for

pytestmark = pytest.mark.django_db


@pytest.fixture
def other_owner(db: None) -> Membership:
    user = User.objects.create_user(email="beta-owner@example.com", password=None)
    org = create_organization(name="Beta", slug="beta", owner=user)
    return Membership.objects.select_related("org", "user").get(org=org, user=user)


def _naming(model: ModelVersion) -> NewRun:
    data = register_frozen()
    return NewRun(
        name="eval",
        purpose="selection",
        split="val",
        scorer=ScorerIdentity(model.name, model.version),
        params=PolicyParams(),
        rows=rows_for(data.version, "val"),
        data=data,
        seed=0,
        duration_ms=1,
        git=None,
        environment={},
        registered_model=model,
        behaviour=registry.bundle_behaviour(model.family, model.artifact_sha256),
    )


def test_a_run_never_names_another_organizations_model(
    owner: Membership, other_owner: Membership, tmp_path: Path
) -> None:
    theirs = candidate(other_owner, tmp_path, name="beta-tfidf")
    with pytest.raises(RunRefusedError, match="its own organization's"):
        record_run(_naming(theirs), owner=owner.org)
    with pytest.raises(RunRefusedError, match="its own organization's"):
        record_run(_naming(theirs), owner=None)  # a project run would show it to all
    assert not ExperimentRun.objects.filter(registered_model=theirs).exists()
    assert evaluation_run(theirs, owner=other_owner.org).registered_model_id == theirs.pk


def test_an_organization_imports_the_demo_run_for_the_version_it_registered(
    owner: Membership, other_owner: Membership, tmp_path: Path
) -> None:
    export = demo.val_run()
    with pytest.raises(RunRefusedError, match="not registered here"):
        import_run(export, owner=owner.org)

    mine = candidate(owner, tmp_path, name=demo.NAME, version=demo.VERSION)
    imported = import_run(export, owner=owner.org)

    assert imported.created and imported.run.org_id == owner.org_id
    assert imported.run.registered_model_id == mine.pk
    assert imported.run.pk == export.run.id  # ids kept
    assert not import_run(export, owner=owner.org).created
    # The same file for another organization meets a run that is not its own.
    candidate(other_owner, tmp_path, name=demo.NAME, version=demo.VERSION)
    with pytest.raises(RunRefusedError, match="is here and differs"):
        import_run(export, owner=other_owner.org)
    with pytest.raises(RunRefusedError, match="is here and differs"):
        import_run(export)
