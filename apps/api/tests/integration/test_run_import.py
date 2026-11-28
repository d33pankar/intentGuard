"""Importing runs (ADR-0028): an export gives a fresh database its runs back, and an
import meets the registry's rules as a run recorded now does.

Each forged case starts from a real run's export and changes what a forger would:
invented figures, a final on the wrong split, a tenant's run as the selection, a
config path out of the repository, rows that are not the split's items, a split
hash or a reproduction flag that does not hold. Every one is refused, and the real
run it would have blocked still runs.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import override_settings

from intentguard.core.db import violated_constraint
from intentguard.datasets import selectors as dataset_selectors
from intentguard.datasets.models import DatasetVersion
from intentguard.datasets.services import DatasetMismatchError, restore_version
from intentguard.experiments.export_format import EXPORT_FORMAT, RowRecord, RunExport, RunRecord
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import (
    RunRefusedError,
    import_run,
    run_record,
    write_export,
)
from intentguard.orgs.models import Organization
from intentguard.scoring.benchmark import metrics
from support.research import (
    Checkout,
    entry,
    forget_research_rows,
    git,
    make_checkout,
    small_run,
    tenant_dataset,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def checkout(tmp_path: Path) -> Iterator[Checkout]:
    repo = make_checkout(tmp_path)
    with override_settings(REPO_ROOT=repo.root):
        yield repo


def _run(*args: str) -> str:
    out = StringIO()
    call_command("run_experiment", *args, stdout=out)
    return out.getvalue()


def _runs() -> list[ExperimentRun]:
    return list(ExperimentRun.objects.order_by("created_at", "id"))


def _val_run(checkout: Checkout) -> ExperimentRun:
    """The project's clean val run of a config whose test entry has not run yet."""
    checkout.config("val", entry("baseline", "val"))
    checkout.config("both", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    _run(str(checkout.root / "experiments" / "bench" / "val.toml"))
    return ExperimentRun.objects.get()


def _forged(run: ExperimentRun, **changes: Any) -> RunExport:
    """`run`'s export under a new id, with `changes`; `rows` changes the figures too, so
    that the forgery gets past the check of its figures."""
    record: RunRecord = run_record(run)
    if changes.get("rows"):
        figures = metrics([row.as_row() for row in changes["rows"]], seed=record.seed or 0)
        figures.pop("rows")
        changes.setdefault("metrics", figures)
    assert run.data_version is not None
    return RunExport(
        format=EXPORT_FORMAT,
        run=record.model_copy(update={"id": uuid.uuid4(), **changes}),
        data_version=dataset_selectors.version_record(run.data_version),
    )


def _test_rows(run: ExperimentRun) -> list[RowRecord]:
    """Rows for every test item of the run's version, each predicted right."""
    assert run.data_version is not None
    return [
        RowRecord(
            id=item.key,
            scenario=item.scenario,
            expected=item.label,  # type: ignore[arg-type]
            predicted=item.label,  # type: ignore[arg-type]
            score=0.5,
            guard=None,
        )
        for item in dataset_selectors.split_items(run.data_version, "test")
    ]


def test_an_export_imports_back_equal(checkout: Checkout) -> None:
    checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    _run(str(checkout.root / "experiments" / "bench" / "bench.toml"), "--final")
    checkout.commit("the runs' exports")
    before = {run.pk: run_record(run) for run in _runs()}
    version = DatasetVersion.objects.get()
    record = dataset_selectors.version_record(version)
    exports = {path: path.read_bytes() for path in (checkout.root / "experiments").rglob("*.json")}

    forget_research_rows()  # a fresh database
    out = StringIO()
    call_command("import_runs", str(checkout.root / "experiments"), stdout=out)

    assert "2 run(s) imported, 0 already here" in out.getvalue()
    assert {run.pk: run_record(run) for run in _runs()} == before
    assert dataset_selectors.version_record(DatasetVersion.objects.get()) == record
    final = ExperimentRun.objects.get(purpose="final")
    assert final.selected_by_id is not None and final.data_version_id == version.pk
    # Exporting the imported runs writes the same bytes; importing again changes nothing.
    for path in exports:
        path.unlink()
    call_command("export_runs", stdout=StringIO())
    assert {path: path.read_bytes() for path in exports} == exports
    again = StringIO()
    call_command("import_runs", str(checkout.root / "experiments"), stdout=again)
    assert "0 run(s) imported, 2 already here" in again.getvalue()


def test_an_import_is_refused_when_it_cannot_be_trusted(checkout: Checkout, tmp_path: Path) -> None:
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    _run(str(config), "--final")
    final = ExperimentRun.objects.get(purpose="final")
    final_export = checkout.root / final.artifacts["export"]
    document = json.loads(final_export.read_text())

    # An export the repository does not hold as it is: not committed, or changed since.
    with pytest.raises(CommandError, match="Commit these exports as they are first"):
        call_command("import_runs", str(final_export), stdout=StringIO())
    checkout.commit("the runs' exports")
    final_export.write_text(json.dumps({**document, "run": {**document["run"], "seed": 99}}))
    with pytest.raises(CommandError, match="Commit these exports as they are first"):
        call_command("import_runs", str(final_export), stdout=StringIO())
    git(checkout.root, "checkout", "--", final.artifacts["export"])
    # A run that is here and differs from its export.
    altered = checkout.write(
        "elsewhere/altered.json",
        json.dumps({**document, "run": {**document["run"], "name": "renamed"}}),
    )
    checkout.commit()
    with pytest.raises(CommandError, match="differs from its export"):
        call_command("import_runs", str(altered), stdout=StringIO())
    # A final run whose selection run is not in this database.
    forget_research_rows()
    with pytest.raises(CommandError, match="import that one first"):
        call_command("import_runs", str(final_export), stdout=StringIO())
    # A file that says it is an export and is not one.
    broken = checkout.write("elsewhere/broken.json", json.dumps({"format": document["format"]}))
    checkout.commit()
    with pytest.raises(CommandError, match="not a valid run export"):
        call_command("import_runs", str(broken), stdout=StringIO())
    with pytest.raises(CommandError, match="no such file or folder"):
        call_command("import_runs", str(checkout.root / "missing"), stdout=StringIO())
    # An export outside the repository.
    outside = tmp_path / "outside.json"
    outside.write_bytes((checkout.root / final.artifacts["export"]).read_bytes())
    with pytest.raises(CommandError, match="inside the repository"):
        call_command("import_runs", str(outside), stdout=StringIO())
    assert _runs() == []


def test_a_forged_final_with_invented_figures_is_refused(checkout: Checkout) -> None:
    """With the real configuration's key, it would have taken the first look's slot."""
    val = _val_run(checkout)
    invented = {"n": 23, "accuracy": 1.0, "macro_f1": 1.0}

    for forged in (
        _forged(val, purpose="final", split="test", selected_by_id=val.pk, rows=[]),
        _forged(
            val,
            purpose="final",
            split="test",
            selected_by_id=val.pk,
            rows=_test_rows(val),
            metrics=invented,
        ),
    ):
        with pytest.raises(RunRefusedError, match=r"no rows|do not follow from its rows"):
            import_run(forged)

    _run(str(checkout.root / "experiments" / "bench" / "both.toml"), "--final")
    assert ExperimentRun.objects.filter(purpose="final").count() == 1


def test_a_final_on_the_val_split_is_refused(checkout: Checkout) -> None:
    val = _val_run(checkout)

    with pytest.raises(RunRefusedError, match="read the test split"):
        import_run(_forged(val, purpose="final", selected_by_id=val.pk, config_key="a" * 64))
    # Nor can a row say so: final and reproduction runs read the test split only.
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        ExperimentRun.objects.create(
            name="raw",
            model_name="m",
            model_version="v",
            dataset_version="1",
            split="val",
            purpose="reproduction",
        )
    assert violated_constraint(refused.value) == "ck_experimentrun_split_purpose"


def test_a_project_run_never_follows_a_tenants_run(checkout: Checkout, org: Organization) -> None:
    val = _val_run(checkout)
    tenant_val = small_run(tenant_dataset(org), owner=org)

    forged = _forged(
        val,
        purpose="final",
        split="test",
        selected_by_id=tenant_val.pk,
        rows=_test_rows(val),
        config_key="b" * 64,
    )
    with pytest.raises(RunRefusedError, match="follows a run of its own owner only"):
        import_run(forged)


@pytest.mark.parametrize("evil", ["../../escape/c.toml", "/elsewhere/c.toml", "experiments/x.toml"])
def test_an_imported_config_path_never_leads_out_of_the_repository(
    checkout: Checkout, evil: str
) -> None:
    val = _val_run(checkout)

    with pytest.raises(RunRefusedError, match=r"inside the repository|folder under experiments"):
        import_run(_forged(val, config_path=evil))
    assert ExperimentRun.objects.count() == 1


def test_an_export_is_written_inside_the_repository_only(
    checkout: Checkout, tmp_path: Path
) -> None:
    val = _val_run(checkout)

    with pytest.raises(RunRefusedError, match="inside the repository"):
        write_export(val, repo_root=checkout.root, out_dir=tmp_path / "elsewhere")
    inside = write_export(val, repo_root=checkout.root, out_dir=checkout.root / "exports")
    assert inside.parent == checkout.root / "exports"


def test_rows_that_are_not_the_items_of_the_split_are_refused(checkout: Checkout) -> None:
    val = _val_run(checkout)
    rows = run_record(val).rows
    index = next(i for i, row in enumerate(rows) if row.expected != "INTERESTED")
    relabelled = list(rows)
    relabelled[index] = rows[index].model_copy(
        update={"expected": "INTERESTED", "predicted": "INTERESTED"}
    )

    for forged_rows in (rows[1:], relabelled, [*rows, rows[0]]):
        with pytest.raises(RunRefusedError, match="rows are not the val items"):
            import_run(_forged(val, rows=forged_rows))


def test_a_split_hash_that_is_not_its_items_is_refused(checkout: Checkout) -> None:
    val = _val_run(checkout)

    with pytest.raises(RunRefusedError, match="split hash is not that of its items"):
        import_run(_forged(val, split_sha256="c" * 64))


def test_a_reproduction_that_claims_a_match_it_did_not_have_is_refused(
    checkout: Checkout,
) -> None:
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    _run(str(config), "--final")
    final = ExperimentRun.objects.get(purpose="final")
    rows = run_record(final).rows
    flipped = "UNCERTAIN" if rows[0].predicted != "UNCERTAIN" else "INTERESTED"
    changed = [rows[0].model_copy(update={"predicted": flipped}), *rows[1:]]
    claim = {"purpose": "reproduction", "selected_by_id": final.selected_by_id}

    with pytest.raises(RunRefusedError, match="does not follow from its rows"):
        import_run(_forged(final, rows=changed, reproduced=True, **claim))
    with pytest.raises(RunRefusedError, match="names its final run's selection"):
        import_run(_forged(final, rows=rows, reproduced=True, **{**claim, "selected_by_id": None}))
    honest = import_run(_forged(final, rows=changed, reproduced=False, **claim))
    assert honest.created and honest.run.reproduced is False


def test_a_tenants_dataset_version_is_never_restored_as_the_projects(org: Organization) -> None:
    tenant = tenant_dataset(org)
    record = dataset_selectors.version_record(tenant.version)

    with pytest.raises(DatasetMismatchError, match="belongs to an organization"):
        restore_version(record)
    with pytest.raises(DatasetMismatchError, match="Only the project's"):
        restore_version(record, owner=org)
