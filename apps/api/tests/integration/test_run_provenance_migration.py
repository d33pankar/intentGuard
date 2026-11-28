"""`experiments/0002_run_provenance` and `0003_run_append_only` over Phase 1's rows.

The test database is built fresh, so the suite never otherwise runs these migrations
over existing runs. This test migrates the experiments app back to 0001, writes a val
and a test run as `manage.py eval --save` wrote them, and migrates forward: both
become `eval` runs, the val run a selection and the test run a reproduction (it
repeated the published numbers), and the table refuses UPDATE. The reverse refuses
while runs exist.
"""

from __future__ import annotations

import pytest
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import StateApps

from intentguard.experiments.models import ExperimentRun

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE = [("experiments", "0001_initial")]


def _migrate(targets: list[tuple[str, str]]) -> StateApps:
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    executor.loader.build_graph()
    return executor.loader.project_state(targets).apps


def _migrate_to_head() -> None:
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def test_phase_1_runs_become_eval_runs_and_their_test_runs_reproductions() -> None:
    historic = _migrate(BEFORE).get_model("experiments", "ExperimentRun")
    try:
        for split in ("val", "test"):
            historic.objects.create(
                name="benchmark",
                model_name="baseline",
                model_version="baseline-tfidf-lr-v1",
                dataset_version="1",
                split=split,
                metrics={"accuracy": 0.652},
                rows=[{"id": "wts-004"}],
            )
    finally:
        _migrate_to_head()

    assert sorted(ExperimentRun.objects.values_list("split", "kind", "purpose")) == [
        ("test", "eval", "reproduction"),
        ("val", "eval", "selection"),
    ]
    # Nothing a Phase 1 run did not record is made up for it.
    assert not ExperimentRun.objects.exclude(reproduced=None, org=None, data_version=None).exists()
    with pytest.raises(IntegrityError, match="append-only"):
        ExperimentRun.objects.filter(split="val").update(name="renamed")
    with pytest.raises(RuntimeError, match="experiments_experimentrun holds 2"):
        _migrate(BEFORE)
    assert ExperimentRun.objects.count() == 2
