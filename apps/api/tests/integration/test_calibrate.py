"""`manage.py run_experiment` on a `calibrate` config (ADR-0031): one calibration per
model version and prompt style, fitted on data the model did not train on and that is
never test, recorded with its run, owned as its model is, and given back by an import.

Each test works in a throwaway git checkout holding the frozen benchmark
(`support.research`), as the run tests do, so the commit and the exports are real.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Iterator
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.test import Client, override_settings

from intentguard.audit.models import AuditEvent
from intentguard.core.db import violated_constraint
from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.export_format import load
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import (
    NewRun,
    RunRefusedError,
    ScorerIdentity,
    export_of,
    import_run,
    record_run,
)
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry.models import Calibration, ModelVersion
from intentguard.modelregistry.services import (
    CalibrationExistsError,
    CalibrationInvalidError,
    CalibrationRefusedError,
    record_calibration,
    sync_registry,
)
from intentguard.modelregistry.services import calibration as service
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization
from intentguard.scoring import artifacts
from intentguard.scoring.calibration import from_params
from intentguard.scoring.calibration_fit import Settings, calibration_block
from support.calibration import calibrate_run
from support.models import candidate
from support.research import (
    Checkout,
    forget_research_rows,
    make_checkout,
    register_frozen,
    rows_for,
)

pytestmark = pytest.mark.django_db

CONTENT_SHA256 = "21ef0959be863d37817ca202c9ca6f4fb796e1ade36e92716a23ff2f05e991be"
CALIBRATE = """\
name = "{name}"
kind = "calibrate"
seed = 3

[dataset]
name = "wts-synthetic"
version = 1
path = "datasets/synthetic"
"""


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Checkout]:
    repo = make_checkout(tmp_path)
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "models")
    with override_settings(REPO_ROOT=repo.root):
        yield repo


def _entry(model: str, split: str, method: str, *, version: str | None = None) -> str:
    lines = ["", "[[runs]]", f'model = "{model}"', f'split = "{split}"', f'method = "{method}"']
    if version:
        lines.append(f'version = "{version}"')
    return "\n".join(lines) + "\n"


def _config(checkout: Checkout, name: str, *entries: str, commit: bool = True) -> Path:
    path = checkout.write(
        f"experiments/calib/{name}.toml", CALIBRATE.format(name=name) + "".join(entries)
    )
    if commit:
        checkout.commit(f"config {name}")
    return path


def _run(*args: str) -> str:
    out = StringIO()
    call_command("run_experiment", *args, stdout=out)
    return out.getvalue()


def _baseline() -> ModelVersion:
    sync_registry()
    return ModelVersion.objects.owned_by(None).get(name="baseline")


def test_a_built_in_is_calibrated_on_train_as_the_project(
    checkout: Checkout, org: Organization
) -> None:
    config = _config(checkout, "baseline-isotonic", _entry("baseline", "train", "isotonic"))

    said = _run(str(config))

    run = ExperimentRun.objects.get(kind="calibrate")
    calibration = Calibration.objects.get()
    block = run.metrics["calibration"]
    assert (run.org_id, run.purpose, run.split, run.registered_model_id) == (
        None,
        "selection",
        "train",
        _baseline().pk,
    )
    assert run.calibration == block and block["method"] == "isotonic"
    assert (calibration.org_id, calibration.model_version_id, calibration.prompt_style) == (
        None,
        _baseline().pk,
        "",
    )
    assert (calibration.method, calibration.params, calibration.run_id) == (
        "isotonic",
        block["params"],
        run.pk,
    )
    assert calibration.metrics == block["metrics"]
    assert calibration.fit == {
        "dataset": "wts-synthetic",
        "version": 1,
        "content_sha256": CONTENT_SHA256,
        "split": "train",
        "n": 16,  # the 22 train calls less the six a guard decided
        "folds": 5,
        "seed": 3,
        "left_out": {"guard": 6, "uncertain": 0},
        "targets": {"INTERESTED": 1.0, "UNCERTAIN": 0.5, "DISENGAGED": 0.0},
    }
    assert calibration.metrics["scored_labels"] == ["INTERESTED", "DISENGAGED"]
    from_params(calibration.method, calibration.params)  # numbers the worker applies
    export = checkout.root / run.artifacts["export"]
    assert json.loads(export.read_text())["run"]["metrics"]["calibration"] == block
    assert f"calibration {calibration.pk}" in said and "Brier" in said
    listed = {m.name: m.calibrated for m in model_selectors.models_visible_to(org)}
    assert listed == {"baseline": True, "zeroshot": False}


def test_a_version_and_style_are_calibrated_once(checkout: Checkout) -> None:
    config = _config(checkout, "once", _entry("baseline", "train", "isotonic"))
    _run(str(config))
    again = _config(checkout, "twice", _entry("baseline", "train", "platt"))

    with pytest.raises(CommandError, match="has its calibration from run") as refused:
        _run(str(again))
    assert "a built-in has no bundle to register again" in str(refused.value)

    assert ExperimentRun.objects.filter(kind="calibrate").count() == 1  # refused unscored
    assert Calibration.objects.count() == 1


def test_a_built_in_fits_on_train_never_on_val_or_test(checkout: Checkout) -> None:
    on_val = _config(checkout, "on-val", _entry("baseline", "val", "isotonic"))
    with pytest.raises(CommandError, match="fits on train"):
        _run(str(on_val))
    on_test = _config(checkout, "on-test", _entry("baseline", "test", "isotonic"))
    with pytest.raises(CommandError, match="never test"):
        _run(str(on_test))
    with pytest.raises(CommandError, match="never reads the test split"):
        _run(str(on_val), "--final")
    no_method = _config(checkout, "no-method", '\n[[runs]]\nmodel = "baseline"\nsplit = "train"\n')
    with pytest.raises(CommandError, match="names its method"):
        _run(str(no_method))

    assert not ExperimentRun.objects.exists() and not Calibration.objects.exists()


def test_an_organizations_model_is_calibrated_on_val_as_the_organization(
    checkout: Checkout, owner: Membership, tmp_path: Path
) -> None:
    model = candidate(owner, tmp_path)
    slug = owner.org.slug
    config = _config(checkout, "acme-platt", _entry(model.name, "val", "platt", version="v1"))

    said = _run(str(config), "--org", slug)

    run = ExperimentRun.objects.get(kind="calibrate")
    calibration = Calibration.objects.get()
    assert (run.org_id, run.split, run.registered_model_id) == (owner.org_id, "val", model.pk)
    assert run.artifacts["bundle_sha256"] == model.artifact_sha256
    assert "export" not in run.artifacts and "no export" in said  # a tenant's run stays here
    assert not (checkout.root / "experiments/calib/results").exists()
    assert (calibration.org_id, calibration.method, calibration.fit["split"]) == (
        owner.org_id,
        "platt",
        "val",
    )
    assert set(calibration.params) == {"a", "b"} and calibration.fit["left_out"]["uncertain"] > 0
    [event] = AuditEvent.objects.filter(action="model.calibrated")
    assert (event.org_id, event.actor_kind, event.actor_display) == (
        owner.org_id,
        "system",
        "calibrate",
    )
    assert event.context == {
        "calibration_id": str(calibration.pk),
        "prompt_style": "",
        "method": "platt",
        "run_id": str(run.pk),
    }


def test_an_organization_calibrates_only_its_own_trained_models_on_val(
    checkout: Checkout, owner: Membership, tmp_path: Path
) -> None:
    model = candidate(owner, tmp_path)
    other = create_organization(name="Other", slug="other", owner=owner.user)
    refusals = {
        "built-in": (
            _entry("baseline", "train", "isotonic"),
            owner.org.slug,
            "a run of the project's",
        ),
        "on-train": (
            _entry(model.name, "train", "isotonic", version="v1"),
            owner.org.slug,
            "fits on val",
        ),
        "unnamed": (
            _entry(model.name, "val", "isotonic"),
            owner.org.slug,
            "name a trained model's version",
        ),
        "elsewhere": (
            _entry(model.name, "val", "isotonic", version="v1"),
            other.slug,
            "has no model",
        ),
        "project": (
            _entry(model.name, "val", "isotonic", version="v1"),
            None,
            "the project has no model",
        ),
    }
    for name, (entry, slug, message) in refusals.items():
        config = _config(checkout, name, entry)
        args = [str(config)] + (["--org", slug] if slug else [])
        with pytest.raises(CommandError, match=message):
            _run(*args)
    with pytest.raises(CommandError, match="No organization"):
        _run(
            str(_config(checkout, "nobody", _entry(model.name, "val", "isotonic", version="v1"))),
            "--org",
            "nobody",
        )
    assert not Calibration.objects.exists() and not ExperimentRun.objects.exists()


def test_an_import_gives_the_calibration_back(checkout: Checkout) -> None:
    config = _config(checkout, "restored", _entry("baseline", "train", "isotonic"))
    _run(str(config))
    run = ExperimentRun.objects.get(kind="calibrate")
    fitted = Calibration.objects.values("method", "params", "fit", "metrics", "run_id").get()
    export = load((checkout.root / run.artifacts["export"]).read_bytes(), source="export")
    assert export is not None
    forget_research_rows()
    with connection.cursor() as cursor:  # what a fresh database holds: no calibration
        cursor.execute("TRUNCATE modelregistry_calibration")

    imported = import_run(export)

    assert imported.created and imported.run.pk == run.pk
    assert (
        Calibration.objects.values("method", "params", "fit", "metrics", "run_id").get() == fitted
    )
    assert not import_run(export).created  # idempotent: nothing written twice
    assert Calibration.objects.count() == 1


def test_an_export_whose_calibration_does_not_follow_from_its_rows_is_refused(
    checkout: Checkout,
) -> None:
    config = _config(checkout, "forged", _entry("baseline", "train", "isotonic"))
    _run(str(config))
    run = ExperimentRun.objects.get(kind="calibrate")
    document = json.loads((checkout.root / run.artifacts["export"]).read_text())
    forget_research_rows()
    with connection.cursor() as cursor:
        cursor.execute("TRUNCATE modelregistry_calibration")
    document["run"]["metrics"]["calibration"]["params"]["y"][-1] = 0.9  # a flatter top

    forged = load(json.dumps(document).encode(), source="forged")
    assert forged is not None
    with pytest.raises(RunRefusedError, match="do not follow from its rows"):
        import_run(forged)

    assert not Calibration.objects.exists()


ISOTONIC = {"x": [0.2, 0.8], "y": [0.1, 0.9]}
FIT: dict[str, object] = {
    **dict.fromkeys(("dataset", "version", "content_sha256", "n", "folds", "seed"), 1),
    "split": "train",
    "left_out": {"guard": 0, "uncertain": 0},
    "targets": {"INTERESTED": 1.0, "UNCERTAIN": 0.5, "DISENGAGED": 0.0},
}
METRICS: dict[str, object] = {
    "n": 1,
    "scored_labels": ["INTERESTED", "DISENGAGED"],
    "brier": {},
    "ece": {},
    "reliability": {},
}


def _write(model: ModelVersion, **fields: object) -> Calibration:
    values: dict[str, object] = {
        "org_id": model.org_id,
        "model_version": model,
        "method": "isotonic",
        "params": ISOTONIC,
        "run_id": "01960000-0000-7000-8000-000000000001",
    }
    values.update(fields)
    return Calibration.objects.create(**values)


def test_the_table_holds_its_rules(org: Organization) -> None:
    baseline = _baseline()
    row = _write(baseline)
    for sql in (
        "UPDATE modelregistry_calibration SET method = 'platt'",
        "DELETE FROM modelregistry_calibration",
    ):
        with (
            pytest.raises(IntegrityError, match="append-only"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(sql)
    for fields, constraint in (
        ({"org_id": org.pk, "prompt_style": "x"}, "calibration_owner"),
        ({"prompt_style": "y", "params": {"x": [0.1]}}, "ck_calibration_params"),
        (
            {"prompt_style": "z", "method": "platt", "params": {"a": "1", "b": 0}},
            "ck_calibration_params",
        ),
        ({"prompt_style": "w", "method": "sigmoid"}, "ck_calibration_method"),
        ({}, "uniq_calibration_version_style"),
    ):
        with pytest.raises(IntegrityError) as refused, transaction.atomic():
            _write(baseline, **fields)
        assert violated_constraint(refused.value) == constraint, fields
    for params, fit in (({"x": [0.5, 0.4], "y": [0.0, 1.0]}, FIT), (ISOTONIC, {"n": 3})):
        with pytest.raises(CalibrationInvalidError):
            record_calibration(
                model=baseline,
                prompt_style="v",
                method="isotonic",
                params=params,
                fit=fit,
                metrics=METRICS,
                run_id=row.run_id,
                run_owner_id=None,
            )
    on_val = {**FIT, "split": "val"}
    for fit, owner_id, message in (
        (FIT, org.pk, "a run of the project's"),  # an organization never writes a built-in's
        (on_val, None, "fits on train"),
    ):
        with pytest.raises(CalibrationRefusedError, match=message):
            record_calibration(
                model=baseline,
                prompt_style="u",
                method="isotonic",
                params=ISOTONIC,
                fit=fit,
                metrics=METRICS,
                run_id=row.run_id,
                run_owner_id=owner_id,
            )

    assert Calibration.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_two_calibrations_racing_for_one_version_one_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both check that the version has no calibration before either writes: the second
    insert waits on the unique index for the first's commit, then meets its row, and is
    refused as the check refuses, naming the run that won."""
    baseline = _baseline()
    runs = [str(calibrate_run(baseline)[0].pk) for _ in range(2)]  # two recorded runs
    real = service.check_not_calibrated
    both_checked = threading.Barrier(2, timeout=10)
    calls = {"count": 0}
    lock = threading.Lock()

    def check_then_wait(model: ModelVersion, style: str | None) -> None:
        real(model, style)
        with lock:
            calls["count"] += 1
            first_two = calls["count"] <= 2
        if first_two:
            both_checked.wait()

    monkeypatch.setattr(service, "check_not_calibrated", check_then_wait)
    outcomes: list[object] = []

    def calibrate(run_id: str) -> None:
        try:
            with transaction.atomic():
                outcomes.append(
                    record_calibration(
                        model=baseline,
                        prompt_style=None,
                        method="isotonic",
                        params=ISOTONIC,
                        fit=FIT,
                        metrics=METRICS,
                        run_id=run_id,  # type: ignore[arg-type]
                        run_owner_id=None,
                    )
                )
        except Exception as exc:
            outcomes.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=calibrate, args=(run,)) for run in runs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    won = [o for o in outcomes if isinstance(o, Calibration)]
    lost = [o for o in outcomes if isinstance(o, CalibrationExistsError)]
    assert len(won) == 1 and len(lost) == 1, outcomes
    assert str(won[0].run_id) in str(lost[0])
    assert Calibration.objects.count() == 1


def test_a_calibrate_runs_detail_carries_its_reliability_table(
    checkout: Checkout, owner_client: Client
) -> None:
    """`experiment_runs_get` hands a calibrate run's block over typed, for the run
    page's reliability table; an eval run has none."""
    config = _config(checkout, "detailed", _entry("baseline", "train", "isotonic"))
    _run(str(config))
    run = ExperimentRun.objects.get(kind="calibrate")
    other = ExperimentRun.objects.create(
        name="plain", model_name="baseline", model_version="v", dataset_version="1", split="val"
    )

    detail = owner_client.get(f"/api/v1/experiments/runs/{run.pk}").json()["data"]
    plain = owner_client.get(f"/api/v1/experiments/runs/{other.pk}").json()["data"]

    calibration = detail["calibration"]
    assert calibration == run.metrics["calibration"]  # the stored block, shape and all
    assert calibration["settings"] == {"folds": 5, "bins": 10, "seed": 3}
    table = calibration["metrics"]["reliability"]
    assert [row["count"] for row in table["before"]] == [
        row["count"] for row in run.metrics["calibration"]["metrics"]["reliability"]["before"]
    ]
    assert set(table["after"][0]) == {"low", "high", "count", "predicted", "observed"}
    assert plain["calibration"] is None


def test_a_project_calibration_never_takes_allow_dirty(checkout: Checkout) -> None:
    """A built-in's calibration is permanent and every organization's worker uses it, so
    it is fitted from a committed config at a clean commit only."""
    config = _config(checkout, "dirty", _entry("baseline", "train", "isotonic"), commit=False)

    with pytest.raises(CommandError, match="never takes --allow-dirty"):
        _run(str(config), "--allow-dirty")

    assert not ExperimentRun.objects.exists() and not Calibration.objects.exists()


def test_an_organizations_import_never_writes_the_projects_calibration(
    checkout: Checkout, owner: Membership
) -> None:
    """The review's probe: an organization imports a project calibrate run's export as
    its own. The run would be the organization's and the calibration the built-in's,
    which every organization's worker uses: the import is refused whole."""
    config = _config(checkout, "shared", _entry("baseline", "train", "isotonic"))
    _run(str(config))
    run = ExperimentRun.objects.get(kind="calibrate")
    export = load((checkout.root / run.artifacts["export"]).read_bytes(), source="export")
    assert export is not None
    forget_research_rows()
    with connection.cursor() as cursor:
        cursor.execute("TRUNCATE modelregistry_calibration")

    with pytest.raises(RunRefusedError, match="a run of the project's"):
        import_run(export, owner=owner.org)

    assert not Calibration.objects.exists() and not ExperimentRun.objects.exists()


def test_an_import_meets_the_split_rule_of_the_run_path() -> None:
    """A project export of the baseline calibrated on val, made through the services as
    no config could make it: its figures follow from its rows, and the import still
    refuses it, as the run path would have (a built-in fits on train)."""
    data = register_frozen()
    baseline = _baseline()
    rows = rows_for(data.version, "val")
    block = calibration_block(rows, Settings("isotonic"))
    run = record_run(
        NewRun(
            name="forged",
            kind="calibrate",
            purpose="selection",
            split="val",
            scorer=ScorerIdentity(baseline.name, baseline.version),
            params=PolicyParams(),
            rows=rows,
            data=data,
            seed=0,
            duration_ms=5,
            git=None,
            environment={"python": "3.14"},
            registered_model=baseline,
            behaviour={"calibration": "isotonic"},
            calibration=block,
        )
    )
    export = export_of(run)
    forget_research_rows()

    with pytest.raises(RunRefusedError, match="fits on train"):
        import_run(export)

    assert not Calibration.objects.exists() and not ExperimentRun.objects.exists()


def test_a_calibration_names_a_recorded_calibrate_run_of_its_model_and_style(
    owner: Membership, tmp_path: Path
) -> None:
    """The review's probe E: the registry reads the run through the reader the
    experiments slice connects, never the caller's word. An invented id, an eval run, a
    run of another model or style, and no reader at all are each refused."""
    baseline = _baseline()
    run, block = calibrate_run(baseline)
    own = candidate(owner, tmp_path)
    own_run, _ = calibrate_run(own)
    evaluation = ExperimentRun.objects.create(
        name="eval",
        model_name="baseline",
        model_version="v",
        dataset_version="1",
        split="train",
        registered_model=baseline,
    )
    record = {
        "model": baseline,
        "prompt_style": None,
        "method": "isotonic",
        "params": block["params"],
        "fit": {**FIT, "split": "train"},
        "metrics": METRICS,
        "run_owner_id": None,
    }
    for run_id in (uuid.uuid7(), evaluation.pk, own_run.pk):
        with pytest.raises(CalibrationRefusedError, match="not a recorded calibrate run"):
            record_calibration(**record, run_id=run_id)  # type: ignore[arg-type]
    with pytest.raises(CalibrationRefusedError, match="not a recorded calibrate run"):
        record_calibration(**{**record, "prompt_style": "x"}, run_id=run.pk)  # type: ignore[arg-type]
    monkeypatch_reader = service._run_reader[:]
    service._run_reader.clear()
    try:
        with pytest.raises(CalibrationRefusedError):
            record_calibration(**record, run_id=run.pk)  # type: ignore[arg-type]
    finally:
        service._run_reader[:] = monkeypatch_reader

    recorded = record_calibration(**record, run_id=run.pk)  # type: ignore[arg-type]

    assert recorded.run_id == run.pk and Calibration.objects.count() == 1
