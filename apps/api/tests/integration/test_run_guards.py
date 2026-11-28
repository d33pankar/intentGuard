"""A run config names its guard set (ADR-0037): `guards = "v2"` scores with the Hindi rules and
moves both keys; a config that names none is `v1`, and its run holds the keys and the config
it always held.

Each test works in a throwaway git checkout holding a copy of the frozen benchmark
(`support.research`), as `test_run_experiment.py` does."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.test import override_settings

from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import V1, V2, GuardSet
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import execute, run_keys
from intentguard.scoring import artifacts
from intentguard.scoring.benchmark import Record, Row, evaluate
from intentguard.scoring.protocol import Scorer
from support.research import (
    BASELINE,
    HEADER,
    Checkout,
    entry,
    make_checkout,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Checkout]:
    repo = make_checkout(tmp_path)
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "models")
    with override_settings(REPO_ROOT=repo.root):
        yield repo


def _config(checkout: Checkout, name: str, guards: str | None) -> Path:
    header = HEADER.format(name=name)
    if guards is not None:  # a top-level key comes before the first table
        header = header.replace("\n[dataset]", f'guards = "{guards}"\n\n[dataset]', 1)
    return checkout.write(f"experiments/bench/{name}.toml", header + entry("baseline", "val"))


def _run(path: Path) -> ExperimentRun:
    call_command("run_experiment", str(path), stdout=StringIO())
    return ExperimentRun.objects.get(config_path=f"experiments/bench/{path.name}")


def test_a_v2_config_moves_both_keys_and_records_its_set(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    plain = _config(checkout, "plain", None)
    named = _config(checkout, "named", "v2")
    checkout.commit()
    sets: list[str] = []

    def spy(
        records: Sequence[Record], scorer: Scorer, params: PolicyParams, guards: GuardSet
    ) -> list[Row]:
        sets.append(guards.name)
        return evaluate(records, scorer, params, guards)

    monkeypatch.setattr(execute, "evaluate", spy)
    first, second = _run(plain), _run(named)

    assert sets == ["v1", "v2"]
    assert "guards" not in first.config and second.config["guards"] == "v2"
    assert first.config_key != second.config_key and first.method_key != second.method_key
    # The English benchmark is decided by the same guards under both, so the numbers match.
    assert first.rows == second.rows and first.metrics == second.metrics


def test_a_config_that_names_no_set_keeps_the_keys_it_always_had(checkout: Checkout) -> None:
    config = _config(checkout, "plain", None)
    checkout.commit()
    run = _run(config)
    version = run.data_version
    assert version is not None

    again = run_keys(kind="eval", scorer=BASELINE, params=PolicyParams(), version=version)
    named = run_keys(
        kind="eval", scorer=BASELINE, params=PolicyParams(), version=version, guards=V1
    )
    other = run_keys(
        kind="eval", scorer=BASELINE, params=PolicyParams(), version=version, guards=V2
    )

    assert (run.config_key, run.method_key) == (again.config, again.method)
    assert again == named and other != again
