"""`manage.py run_experiment` on a `threshold` config (ADR-0033): a selection run that
reads a recorded val run's rows and chooses each threshold and band by cost ratio and
objective, and its final run, which scores test with the frozen values and names the
selection run in `selected_by`. Recording and importing meet one rule set.

The command tests work in a throwaway git checkout holding the frozen benchmark
(`support.research`), as the run tests do, so the commit and the exports are real; the
baseline scores the texts.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from intentguard.domain.costs import Costs, Objective, select_band, select_threshold
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import V1
from intentguard.experiments.export_format import load
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import (
    RunRefusedError,
    SelectionMissingError,
    export_of,
    import_run,
    record_run,
)
from intentguard.experiments.services import thresholds as service
from intentguard.experiments.services.rules import rows_of, run_keys
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership, Organization
from intentguard.scoring import pipeline
from intentguard.scoring.thresholds import ThresholdError, identity, items_of
from support.calibration import calibrate
from support.models import candidate
from support.research import (
    BASELINE,
    Checkout,
    entry,
    forget_research_rows,
    make_checkout,
    rows_for,
)
from support.thresholds import SETTINGS, entry_of, loaded, selection_new, source_run

pytestmark = pytest.mark.django_db

THRESHOLDS = """\
name = "{name}"
kind = "threshold"
seed = 3

[dataset]
name = "wts-synthetic"
version = 1
path = "datasets/synthetic"

[thresholds]
cost_ratios = [1, 2, 5, 10]
review_costs = [0.1, 0.5]
"""
# Per cost ratio: two two-way choices, two bands per review cost (and, calibrated, one
# analytic row).
RAW_CHOICES = 4 * (2 + 2 * 2)


@pytest.fixture
def checkout(tmp_path: Path) -> Iterator[Checkout]:
    repo = make_checkout(tmp_path)
    with override_settings(REPO_ROOT=repo.root):
        yield repo


def _run(config: Path, *args: str) -> str:
    out = StringIO()
    call_command("run_experiment", str(config), *args, stdout=out)
    return out.getvalue()


def _baseline() -> ModelVersion:
    sync_registry()
    return ModelVersion.objects.owned_by(None).get(name="baseline")


def _source(checkout: Checkout) -> ExperimentRun:
    """The baseline's clean val run, recorded from an eval config."""
    config = checkout.config("source", entry("baseline", "val"))
    checkout.commit("source config")
    _run(config)
    return ExperimentRun.objects.get(kind="eval", split="val")


def _thresholds(checkout: Checkout, source: ExperimentRun, *, name: str = "h2") -> Path:
    body = THRESHOLDS.format(name=name) + (
        f'\n[[runs]]\nmodel = "baseline"\nsplit = "val"\nsource_run = "{source.pk}"\n'
        '\n[[runs]]\nmodel = "baseline"\nsplit = "test"\n'
    )
    path = checkout.write(f"experiments/h2/{name}.toml", body)
    checkout.commit(f"thresholds {name}")
    return path


def test_a_selection_run_and_its_final_run(checkout: Checkout) -> None:
    source = _source(checkout)
    config = _thresholds(checkout, source)

    said = _run(config, "--final")

    selection = ExperimentRun.objects.get(kind="threshold", purpose="selection")
    final = ExperimentRun.objects.get(kind="threshold", purpose="final")
    chosen = selection.threshold
    assert chosen is not None and selection.split == "val"
    assert (chosen["stage"], chosen["source_run_id"], chosen["score_kind"]) == (
        "selection",
        str(source.pk),
        "raw",
    )
    assert chosen["calibration"] is None
    # Its rows are its source's, row for row; it scored nothing.
    assert selection.rows == source.rows and selection.selected_by_id is None
    assert len(chosen["choices"]) == RAW_CHOICES
    assert not [c for c in chosen["choices"] if c["policy"] == "analytic"]

    # Each choice is what the cost rules choose on the val rows' stop-or-continue items.
    judged = [i for i in items_of(rows_of(source), None) if i.gold.value != "UNCERTAIN"]
    for choice in chosen["choices"]:
        costs = Costs(**choice["costs"])
        select = select_band if choice["policy"] == "three_way" else select_threshold
        expected = select(judged, costs, Objective(choice["objective"]))
        assert (choice["threshold"], choice["review_low"], choice["review_high"]) == (
            expected.params.threshold,
            expected.params.review_low,
            expected.params.review_high,
        )
        assert choice["figures"]["false_stop"] == expected.tally.false_stop
        assert choice["figures"]["loss"]["estimate"] == round(float(expected.tally.loss(costs)), 4)
    assert chosen["counts"]["stop_or_continue"] == len(judged) == 8

    # The final run scores test with exactly those values and follows the selection.
    frozen = final.threshold
    assert frozen is not None and final.split == "test"
    assert final.selected_by_id == selection.pk and final.config_key == selection.config_key
    assert [identity(c) for c in frozen["choices"]] == [identity(c) for c in chosen["choices"]]
    assert frozen["stage"] == "test" and frozen["source_run_id"] is None
    assert final.rows != selection.rows  # it read the test split itself
    assert {c["verdict"] for c in frozen["comparisons"]} <= {
        "supported",
        "not_supported",
        "inconclusive",
    }
    assert len(frozen["comparisons"]) == 4 * (1 + 2)  # per ratio: two-way and each band
    assert "inconclusive" in said or "supported" in said
    # Both are exported beside the config.
    for run in (selection, final):
        assert (checkout.root / run.artifacts["export"]).is_file()

    # Running it again: a new selection (a fact), and a reproduction of the final run
    # with the values its final's selection froze.
    _run(config, "--final")
    repeat = ExperimentRun.objects.get(kind="threshold", purpose="reproduction")
    assert repeat.reproduced is True and repeat.selected_by_id == selection.pk
    assert repeat.metrics["threshold"] == frozen


def test_the_scores_are_calibrated_when_the_model_has_a_calibration(checkout: Checkout) -> None:
    source = _source(checkout)
    numbers = {"x": [0.0, 1.0], "y": [0.1, 0.9]}
    calibrate(_baseline(), numbers)
    config = _thresholds(checkout, source)

    _run(config, "--final")

    selection = ExperimentRun.objects.get(kind="threshold", purpose="selection")
    chosen = selection.threshold
    assert chosen is not None
    assert chosen["score_kind"] == "calibrated"
    assert chosen["calibration"] == {"method": "isotonic", "params": numbers}
    analytic = [c for c in chosen["choices"] if c["policy"] == "analytic"]
    assert [c["threshold"] for c in analytic] == [1 / 2, 1 / 3, 1 / 6, 1 / 11]
    assert all(c["objective"] is None and c["tied"] is None for c in analytic)
    # The thresholds sit between calibrated scores (0.1 + 0.8 * raw), never raw ones.
    judged = [
        i for i in items_of(rows_of(source), chosen["calibration"]) if i.gold.value != "UNCERTAIN"
    ]
    expected = select_threshold(judged, Costs(5, 1), Objective.EXPECTED_LOSS)
    five = next(
        c
        for c in chosen["choices"]
        if (c["policy"], c["cost_ratio"], c["objective"]) == ("two_way", 5.0, "expected_loss")
    )
    assert five["threshold"] == expected.params.threshold
    final = ExperimentRun.objects.get(kind="threshold", purpose="final")
    assert final.metrics["threshold"]["calibration"] == chosen["calibration"]
    assert {c["chosen_by"] for c in final.metrics["threshold"]["comparisons"]} == {
        "expected_loss",
        "analytic",
    }


def test_a_model_calibrated_after_its_selection_is_a_new_configuration(
    checkout: Checkout,
) -> None:
    """A calibration changes the scores a threshold reads: the raw selection's final run
    can no longer be taken, and a new selection is needed first."""
    source = _source(checkout)
    val_only = checkout.write(
        "experiments/h2/val-only.toml",
        THRESHOLDS.format(name="h2")
        + f'\n[[runs]]\nmodel = "baseline"\nsplit = "val"\nsource_run = "{source.pk}"\n',
    )
    test_only = checkout.write(
        "experiments/h2/test-only.toml",
        THRESHOLDS.format(name="h2") + '\n[[runs]]\nmodel = "baseline"\nsplit = "test"\n',
    )
    checkout.commit("val and test apart")
    _run(val_only)
    calibrate(_baseline(), {"x": [0.0, 1.0], "y": [0.1, 0.9]})

    with pytest.raises(CommandError, match="a final run follows a clean val run"):
        _run(test_only, "--final")
    assert not ExperimentRun.objects.filter(kind="threshold", split="test").exists()


def test_a_threshold_selection_is_refused_without_its_test_split_flag(
    checkout: Checkout,
) -> None:
    source = _source(checkout)
    config = _thresholds(checkout, source)

    with pytest.raises(CommandError, match="reads the test split: run it with --final"):
        _run(config)
    assert not ExperimentRun.objects.filter(kind="threshold").exists()


def test_a_threshold_run_round_trips_through_its_export(checkout: Checkout) -> None:
    source = _source(checkout)
    calibrate(_baseline(), {"x": [0.0, 1.0], "y": [0.1, 0.9]})
    _run(_thresholds(checkout, source), "--final")
    runs = list(ExperimentRun.objects.filter(kind__in=["eval", "threshold"]).order_by("created_at"))
    exports = [
        load((checkout.root / run.artifacts["export"]).read_bytes(), source="t") for run in runs
    ]
    before = {run.pk: (run.metrics, run.rows, run.config_key) for run in runs}
    forget_research_rows()

    selection, final = exports[1], exports[2]
    assert selection is not None and final is not None
    with pytest.raises(RunRefusedError, match="import that one first"):
        import_run(selection)
    for export in exports:
        assert export is not None
        assert import_run(export).created
    for run in ExperimentRun.objects.all():
        assert (run.metrics, run.rows, run.config_key) == before[run.pk]
    assert import_run(final).created is False


def test_an_export_whose_thresholds_do_not_follow_is_refused(checkout: Checkout) -> None:
    source = _source(checkout)
    _run(_thresholds(checkout, source), "--final")
    selection = ExperimentRun.objects.get(kind="threshold", purpose="selection")
    final = ExperimentRun.objects.get(kind="threshold", purpose="final")
    exports = {run.pk: export_of(run) for run in (source, selection, final)}
    forget_research_rows()
    import_run(exports[source.pk])

    record = exports[selection.pk].run
    block = record.metrics["threshold"]
    moved = {**block["choices"][0], "threshold": 0.123}
    forged = record.model_copy(
        update={
            "metrics": {
                **record.metrics,
                "threshold": {**block, "choices": [moved, *block["choices"][1:]]},
            }
        }
    )
    with pytest.raises(RunRefusedError, match="do not follow from its rows"):
        import_run(exports[selection.pk].model_copy(update={"run": forged}))
    # Settings that are not its config's are refused too: the block is computed again
    # from the config's settings.
    other = {**block, "settings": {**block["settings"], "cost_ratios": [3.0]}}
    forged = record.model_copy(update={"metrics": {**record.metrics, "threshold": other}})
    with pytest.raises(RunRefusedError, match="do not follow from its rows"):
        import_run(exports[selection.pk].model_copy(update={"run": forged}))
    assert not ExperimentRun.objects.filter(kind="threshold").exists()


# ---- the rules, through the service ------------------------------------------------------


def test_a_threshold_reads_a_clean_eval_val_run_of_its_own_model(org: Organization) -> None:
    baseline = _baseline()
    zeroshot = ModelVersion.objects.owned_by(None).get(name="zeroshot")

    dirty = source_run(baseline, git=None)  # `eval --save`: no commit recorded
    with pytest.raises(RunRefusedError, match="config file at a clean commit"):
        record_run(selection_new(dirty, baseline))
    calibrate_kind = source_run(baseline, kind="calibrate")
    with pytest.raises(RunRefusedError, match="not an eval run on val"):
        record_run(selection_new(calibrate_kind, baseline))
    theirs = source_run(baseline, owner=org)
    with pytest.raises(RunRefusedError, match="the project's runs or its own"):
        record_run(selection_new(theirs, baseline))  # a project run reads no tenant's
    other_model = source_run(zeroshot, prompt_style="direct")
    with pytest.raises(RunRefusedError, match="another model or prompt style"):
        record_run(selection_new(other_model, baseline, rows=rows_of(other_model)))

    clean = source_run(baseline)
    shifted = rows_of(clean)
    shifted[0] = replace(shifted[0], score=0.99)
    with pytest.raises(RunRefusedError, match="its rows are not run"):
        record_run(selection_new(clean, baseline, rows=shifted))
    with pytest.raises(RunRefusedError, match="from a config file and holds its thresholds"):
        record_run(selection_new(clean, baseline, config=None))
    with pytest.raises(RunRefusedError, match="only a threshold run holds thresholds"):
        record_run(selection_new(clean, baseline, kind="eval"))
    # An organization's threshold run may read the project's val run.
    assert record_run(selection_new(clean, baseline), owner=org).org == org


def test_a_test_threshold_run_scores_with_what_its_selection_froze() -> None:
    baseline = _baseline()
    source = source_run(baseline)
    selection = record_run(selection_new(source, baseline))
    data = selection.data_version
    assert data is not None
    rows = rows_for(data, "test")
    frozen: dict[str, Any] = service.frozen(rows, selection, seed=3)
    other = {
        **frozen,
        "choices": [{**frozen["choices"][0], "threshold": 0.98765}, *frozen["choices"][1:]],
    }

    final = selection_new(
        source,
        baseline,
        purpose="final",
        split="test",
        rows=rows,
        threshold=other,
        source_run=None,
        selected_by=selection,
    )
    with pytest.raises(RunRefusedError, match="other values than run"):
        record_run(final)
    eval_selection = source  # an eval val run froze no threshold
    with pytest.raises(SelectionMissingError):
        record_run(
            selection_new(
                source,
                baseline,
                purpose="final",
                split="test",
                rows=rows,
                threshold=frozen,
                source_run=None,
                selected_by=eval_selection,
            )
        )
    with pytest.raises(ThresholdError, match="froze no threshold"):
        service.frozen(rows, source, seed=3)
    assert (
        record_run(
            selection_new(
                source,
                baseline,
                purpose="final",
                split="test",
                rows=rows,
                threshold=frozen,
                source_run=None,
                selected_by=selection,
            )
        ).selected_by_id
        == selection.pk
    )


def test_a_calibration_the_block_names_is_its_models() -> None:
    baseline = _baseline()
    source = source_run(baseline)
    invented: dict[str, object] = {"method": "platt", "params": {"a": 2.0, "b": -1.0}}

    with pytest.raises(RunRefusedError, match="is not baseline"):
        record_run(selection_new(source, baseline, calibration=invented))
    assert not ExperimentRun.objects.filter(kind="threshold").exists()


def test_a_trained_models_threshold_reads_a_run_of_its_bundle(
    owner: Membership, tmp_path: Path
) -> None:
    """A trained model's source run must have scored its bundle's bytes, and the selection
    records that checksum as its source did (ADR-0031)."""
    model = candidate(owner, tmp_path)
    elsewhere = source_run(model, owner=owner.org, bundle_sha256="f" * 64)

    with pytest.raises(RunRefusedError, match="did not score"):
        record_run(selection_new(elsewhere, model), owner=owner.org)
    run = record_run(selection_new(source_run(model, owner=owner.org), model), owner=owner.org)
    assert run.artifacts == {"bundle_sha256": model.artifact_sha256}


# ---- the source's configuration and the settings (review round 1) -----------------------


def _with_cap(monkeypatch: pytest.MonkeyPatch, cap: float) -> None:
    """The guards as another build had them: another opt-out cap in the pipeline's
    parameters, which every key hashes."""
    real = pipeline.parameters()
    monkeypatch.setattr(
        pipeline, "parameters", lambda guards=V1: {**real, "opt_out_score_cap": cap}
    )


def test_a_source_scored_by_another_pipeline_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    baseline = _baseline()
    _with_cap(monkeypatch, 0.99)
    stale = source_run(baseline)
    monkeypatch.undo()
    data = stale.data_version
    assert data is not None
    now = run_keys(
        kind="eval", scorer=BASELINE, params=PolicyParams(), version=data, behaviour=None
    )
    assert stale.config_key != now.config

    with pytest.raises(RunRefusedError, match="another configuration than this build's"):
        record_run(selection_new(stale, baseline))
    # The config path refuses it before anything is recorded.
    with pytest.raises(RunRefusedError, match="another configuration than this one"):
        service.source_of(
            stale.pk,
            label="pick",
            owner=None,
            version=data,
            entry=entry_of(baseline),
            params=PolicyParams(),
        )
    assert not ExperimentRun.objects.filter(kind="threshold").exists()


def test_an_old_export_still_imports_after_the_guards_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An import checks the source against the key the block recorded, not this build's:
    the committed exports outlive a guard change."""
    baseline = _baseline()
    _with_cap(monkeypatch, 0.99)
    source = source_run(baseline)
    selection = record_run(selection_new(source, baseline))
    monkeypatch.undo()
    assert selection.threshold is not None
    assert selection.threshold["source_config_key"] == source.config_key
    exports = [export_of(source), export_of(selection)]
    forget_research_rows()

    assert [import_run(export).created for export in exports] == [True, True]
    # A block that names another key than its source's is refused.
    forget_research_rows()
    record = exports[1].run
    block = {**record.metrics["threshold"], "source_config_key": "0" * 64}
    forged = record.model_copy(update={"metrics": {**record.metrics, "threshold": block}})
    import_run(exports[0])
    with pytest.raises(RunRefusedError, match="another configuration than this one"):
        import_run(exports[1].model_copy(update={"run": forged}))


def test_a_selection_holds_its_configs_settings_or_the_defaults() -> None:
    """A config that states no `[thresholds]` takes the defaults: a block chosen with
    other settings is refused, recorded or imported."""
    baseline = _baseline()
    source = source_run(baseline)
    unstated = selection_new(source, baseline, config=loaded("threshold", settings=None))

    with pytest.raises(RunRefusedError, match="settings are not its config's"):
        record_run(unstated)
    stated = record_run(selection_new(source, baseline))
    assert stated.config["thresholds"] == SETTINGS.model_dump(mode="json")
    exports = [export_of(source), export_of(stated)]
    forget_research_rows()
    import_run(exports[0])
    record = exports[1].run
    blank = record.model_copy(update={"config": {**record.config, "thresholds": None}})
    with pytest.raises(RunRefusedError, match="do not follow from its rows"):
        import_run(exports[1].model_copy(update={"run": blank}))
