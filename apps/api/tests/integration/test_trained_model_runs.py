"""Runs of trained models (ADR-0031): a model trained on a project dataset is the
project's candidate, `run_experiment` evaluates it by name and version (val, then test
with `--final`), and its exports re-import with their ids; an organization's candidate
evaluated with `--org` gives promotion evidence that `promote` accepts. The bundle loads
through the registry's verified path, and every run records the checksum of the bytes
it scored. A run never names another organization's model, and a project candidate
never decides."""

from __future__ import annotations

from collections.abc import Iterator
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction
from django.test import Client, override_settings

from intentguard.accounts.models import User
from intentguard.core.errors import InvalidInputError, NotFoundError
from intentguard.core.objects import put_object
from intentguard.experiments.export_format import RunExport, dump, load
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import export_of, import_run
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.modelregistry.services import (
    artifact_key,
    promote,
    register_project_candidate,
    resolve_model,
    set_status,
)
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization
from intentguard.scoring import artifacts, registry
from support.models import REASON, write_bundle
from support.research import Checkout
from support.training import roomy_disk, training_checkout, write_config  # noqa: F401 - roomy_disk is a fixture

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("roomy_disk")]

EVAL = """\
name = "{name}"
seed = 3

[dataset]
name = "wts-synthetic"
version = 1
path = "datasets/synthetic"
"""


@pytest.fixture
def other_org(db: None) -> Organization:
    user = User.objects.create_user(email="beta-owner@example.com", password=None)
    return create_organization(name="Beta", slug="beta", owner=user)


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Checkout]:
    repo = training_checkout(tmp_path)
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "models")
    registry.forget_bundle_scorers()
    with override_settings(REPO_ROOT=repo.root):
        yield repo
    registry.forget_bundle_scorers()


def _command(*args: str) -> str:
    out = StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


def _trained(checkout: Checkout, *args: str, model: str = "wts-tfidf") -> ModelVersion:
    _command("train", str(write_config(checkout, model, model=model)), "--register", *args)
    return ModelVersion.objects.get(name=model)


def _eval_config(checkout: Checkout, name: str, model: str, *splits: str) -> Path:
    entries = "".join(
        f'\n[[runs]]\nmodel = "{model}"\nversion = "v1"\nsplit = "{split}"\n' for split in splits
    )
    path = checkout.write(f"experiments/h1/{name}.toml", EVAL.format(name=name) + entries)
    checkout.commit(f"config {name}")
    return path


def _export(path: Path) -> RunExport:
    export = load(path.read_bytes(), source=path.name)
    assert export is not None
    return export


def test_a_project_candidate_is_evaluated_on_val_then_test(checkout: Checkout) -> None:
    model = _trained(checkout)
    assert (model.org_id, model.status) == (None, ModelStatus.CANDIDATE)

    output = _command(
        "run_experiment",
        str(_eval_config(checkout, "h1-tfidf", "wts-tfidf", "val", "test")),
        "--final",
    )

    val, test = ExperimentRun.objects.filter(kind="eval").order_by("created_at", "id")
    assert (val.purpose, test.purpose, test.selected_by_id) == ("selection", "final", val.pk)
    for run in (val, test):
        assert run.org_id is None and run.registered_model_id == model.pk
        assert run.artifacts["bundle_sha256"] == model.artifact_sha256
        export = checkout.root / "experiments" / "h1" / "results" / f"{run.pk}.json"
        assert export.exists() and str(run.pk) in output
        imported = import_run(_export(export))  # every field checked against the export
        assert imported.run.pk == run.pk and not imported.created
    again = _command(
        "run_experiment", str(checkout.root / "experiments/h1/h1-tfidf.toml"), "--final"
    )
    reproduction = ExperimentRun.objects.get(purpose="reproduction")
    assert reproduction.reproduced is True and "reproduced" in again


def test_an_organizations_eval_run_is_promotion_evidence(
    checkout: Checkout, owner: Membership
) -> None:
    model = _trained(checkout, "--org", owner.org.slug, model="acme-tfidf")
    assert model.org_id == owner.org_id

    output = _command(
        "run_experiment",
        str(_eval_config(checkout, "acme", "acme-tfidf", "val")),
        "--org",
        owner.org.slug,
    )

    run = ExperimentRun.objects.get(kind="eval")
    assert run.org_id == owner.org_id and run.registered_model_id == model.pk
    assert run.artifacts["bundle_sha256"] == model.artifact_sha256
    assert "no export" in output and not (checkout.root / "experiments/h1/results").exists()
    promoted = promote(
        actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[run.pk]
    )
    assert promoted.status == ModelStatus.ACTIVE


def test_a_run_never_names_another_organizations_model(
    checkout: Checkout, owner: Membership, other_org: Organization
) -> None:
    _trained(checkout, "--org", other_org.slug, model="beta-tfidf")
    config = str(_eval_config(checkout, "beta", "beta-tfidf", "val"))

    with pytest.raises(CommandError, match="acme or the project has no model beta-tfidf v1"):
        _command("run_experiment", config, "--org", owner.org.slug)
    with pytest.raises(CommandError, match="the project has no model beta-tfidf v1"):
        _command("run_experiment", config)
    assert not ExperimentRun.objects.filter(kind="eval").exists()


def test_a_bundle_that_differs_from_its_checksum_fails_the_run(checkout: Checkout) -> None:
    model = _trained(checkout)
    put_object(artifact_key(model), b"other bytes")  # the store's copy, tampered with

    with pytest.raises(CommandError, match="failed"):
        _command("run_experiment", str(_eval_config(checkout, "h1-tfidf", "wts-tfidf", "val")))
    assert not ExperimentRun.objects.filter(kind="eval").exists()


def test_a_project_candidate_never_decides(checkout: Checkout, owner: Membership) -> None:
    model = _trained(checkout)

    listed = model_selectors.models_visible_to(owner.org).get(pk=model.pk)
    assert listed.status == ModelStatus.CANDIDATE  # listed to every organization
    with pytest.raises(NotFoundError):
        promote(actor=owner, model_version_id=model.pk, reason=REASON, evidence_run_ids=[])
    with pytest.raises(InvalidInputError, match="Unknown or inactive model"):
        resolve_model(owner.org, model.name, None)
    disabled = set_status(model=model, enable=False, reason="An operator's check of the rule.")
    enabled = set_status(model=disabled, enable=True, reason="An operator's check of the rule.")
    assert enabled.status == ModelStatus.CANDIDATE  # never back to active by itself


class _RollbackError(Exception):
    """Leaves a block's writes behind: what remains is a fresh database."""


def test_a_project_run_imports_where_its_model_is_missing_and_links_once_restored(
    checkout: Checkout,
) -> None:
    """The committed exports of a project candidate's runs, imported into a database
    without that candidate (after `just reset`, say): unlinked, the same run on every
    import, and exported again byte for byte, its model still named. Restored from its
    kept bundle with the run that measured it (`model_import --project --run`), the model
    links to the runs imported afterwards, by name, version and checksum."""
    with pytest.raises(_RollbackError), transaction.atomic():
        model = _trained(checkout)
        _command("run_experiment", str(_eval_config(checkout, "h1-tfidf", "wts-tfidf", "val")))
        run = ExperimentRun.objects.get(kind="eval")
        trained = ExperimentRun.objects.get(kind="train")
        assert trained.registered_model_id == model.pk  # the run that trained it names it
        results = checkout.root / "experiments"
        exported = results / "h1" / "results" / f"{run.pk}.json"
        train_export = results / "training" / "results" / f"{trained.pk}.json"
        kept = checkout.root / "var" / "artifacts" / f"{model.artifact_sha256}.zip"
        sha, run_id, train_id = model.artifact_sha256, run.pk, trained.pk
        raise _RollbackError
    assert not ModelVersion.objects.filter(name="wts-tfidf").exists()
    assert not ExperimentRun.objects.exists() and exported.exists() and kept.exists()

    with pytest.raises(_RollbackError), transaction.atomic():
        first, second = import_run(_export(exported)), import_run(_export(exported))
        assert first.created and not second.created and second.run.pk == run_id
        assert first.run.registered_model_id is None
        assert dump(export_of(first.run)) == exported.read_bytes()  # re-exported as committed
        raise _RollbackError

    # The `import_runs` command imports it too, warning that its model is missing.
    checkout.commit("the exports")  # import_runs reads committed exports only
    with pytest.raises(_RollbackError), transaction.atomic():
        errors = StringIO()
        call_command("import_runs", str(exported), stdout=StringIO(), stderr=errors)
        assert "names wts-tfidf v1, which is not registered here" in errors.getvalue()
        assert "model_import" in errors.getvalue()
        raise _RollbackError

    import_run(_export(train_export))  # the run that measured it, unlinked
    output = _command(
        "model_import",
        str(kept),
        "--project",
        "--name",
        "wts-tfidf",
        "--version",
        "v1",
        "--run",
        str(train_id),
    )
    restored = ModelVersion.objects.get(name="wts-tfidf")
    assert (restored.org_id, restored.artifact_sha256) == (None, sha)
    assert restored.metrics["run_id"] == str(train_id)
    assert "registered for the project as a candidate" in output
    linked = import_run(_export(exported))
    assert linked.created and linked.run.registered_model_id == restored.pk
    assert import_run(_export(exported)).run.pk == run_id


def test_a_run_links_only_the_bytes_it_scored(checkout: Checkout, tmp_path: Path) -> None:
    with pytest.raises(_RollbackError), transaction.atomic():
        _trained(checkout)
        _command("run_experiment", str(_eval_config(checkout, "h1-tfidf", "wts-tfidf", "val")))
        run = ExperimentRun.objects.get(kind="eval")
        exported = checkout.root / "experiments" / "h1" / "results" / f"{run.pk}.json"
        raise _RollbackError
    # Another bundle under the same name and version: the demo's tfidf members.
    register_project_candidate(bundle_path=write_bundle(tmp_path), name="wts-tfidf", version="v1")
    imported = import_run(_export(exported))
    assert imported.created and imported.run.registered_model_id is None


def test_model_import_project_needs_a_project_run_that_scored_the_bundle(
    checkout: Checkout, owner: Membership, tmp_path: Path
) -> None:
    other = str(write_bundle(tmp_path))  # the demo's tfidf members: bytes no run scored
    with pytest.raises(CommandError, match="--project needs --run"):
        _command("model_import", other, "--project", "--name", "wts-tfidf", "--version", "v9")
    _trained(checkout)
    trained = ExperimentRun.objects.get(kind="train", org__isnull=True)
    args = ("--project", "--name", "wts-tfidf", "--version", "v1", "--run", str(trained.pk))
    with pytest.raises(CommandError, match="scored another bundle"):
        _command("model_import", other, *args)
    _trained(checkout, "--org", owner.org.slug, model="acme-tfidf")
    tenant_run = ExperimentRun.objects.get(kind="train", org=owner.org)
    with pytest.raises(CommandError, match="no run the project's"):
        _command(
            "model_import",
            other,
            "--project",
            "--name",
            "acme-tfidf",
            "--version",
            "v1",
            "--run",
            str(tenant_run.pk),
        )


def test_a_project_model_takes_no_built_in_or_organizations_name(
    checkout: Checkout, owner: Membership, tmp_path: Path
) -> None:
    bundle = write_bundle(tmp_path)
    with pytest.raises(InvalidInputError, match="built-in model's name"):
        register_project_candidate(bundle_path=bundle, name="baseline", version="v9")
    _trained(checkout, "--org", owner.org.slug, model="acme-tfidf")
    with pytest.raises(InvalidInputError, match="may not take a name an organization's"):
        register_project_candidate(bundle_path=bundle, name="acme-tfidf", version="v9")


def test_an_organization_may_not_take_a_project_models_name(
    checkout: Checkout, owner: Membership
) -> None:
    _trained(checkout)  # the project's wts-tfidf
    with pytest.raises(CommandError, match="built-in model's name"):
        _command(
            "train",
            str(write_config(checkout, "again", model="wts-tfidf", version="v2")),
            "--register",
            "--org",
            owner.org.slug,
        )


def test_the_models_runs_list_the_run_that_trained_it(
    checkout: Checkout, owner: Membership, owner_client: Client
) -> None:
    model = _trained(checkout, "--org", owner.org.slug, model="acme-tfidf")
    trained = ExperimentRun.objects.get(kind="train")
    assert trained.registered_model_id == model.pk
    assert model.metrics["run_id"] == str(trained.pk)

    response = owner_client.get(f"/api/v1/experiments/runs?model_version_id={model.pk}")
    assert response.status_code == 200, response.content
    items = response.json()["data"]["items"]
    assert [item["id"] for item in items] == [str(trained.pk)]
