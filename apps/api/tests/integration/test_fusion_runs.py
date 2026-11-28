"""`manage.py run_experiment` on a `fusion` config (slice 4.9, H3): a selection run that
scores the train and val texts of a multichannel version once and chooses `weighted`'s
weights and `learned`'s numbers on val, and its final run, which scores test once and
applies the frozen choices. The weights and numbers never see a test row; recording and
importing meet one rule set; a policy version can take its numbers from the run.

The tests work in a throwaway git checkout holding the frozen benchmark and the small
multichannel fixture (`tests/fixtures/multichannel/v0`), as the run tests do; the baseline
scores the texts.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import replace
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import PolicyRunMismatchError, add_policy_version
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.fusion import learned_from_config
from intentguard.experiments.export_format import load
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import RunRefusedError, export_of, import_run
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership
from intentguard.scoring import fusion_choices
from intentguard.scoring.fusion_runs import Settings, selection_block, text_of
from support.calibration import calibrate
from support.research import Checkout, forget_research_rows, make_checkout

pytestmark = pytest.mark.django_db

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "multichannel" / "v0"
FOLDER = "fixtures/multichannel"
JSON = "application/json"
FUSION = """\
name = "{name}"
kind = "fusion"
seed = 3

[dataset]
name = "{dataset}"
version = 0
path = "{folder}/v0"
{fusion}
[[runs]]
model = "baseline"
split = "val"
{calibrated}
[[runs]]
model = "baseline"
split = "test"
{calibrated}"""


@pytest.fixture
def checkout(tmp_path: Path) -> Iterator[Checkout]:
    repo = make_checkout(tmp_path)
    shutil.copytree(FIXTURE, repo.root / FOLDER / "v0")
    repo.commit("the multichannel fixture")
    with override_settings(REPO_ROOT=repo.root):
        yield repo


def _run(config: Path, *args: str) -> str:
    out = StringIO()
    call_command("run_experiment", str(config), *args, stdout=out)
    return out.getvalue()


def _config(
    checkout: Checkout,
    *,
    name: str = "h3",
    dataset: str = "fixture-multichannel",
    folder: str = FOLDER,
    calibrated: bool = False,
    fusion: str = "",
) -> Path:
    body = FUSION.format(
        name=name,
        dataset=dataset,
        folder=folder,
        fusion=fusion,
        calibrated="calibrated = true\n" if calibrated else "",
    )
    path: Path = checkout.write(f"experiments/h3/{name}.toml", body)
    checkout.commit(f"fusion {name}")
    return path


def _runs() -> tuple[ExperimentRun, ExperimentRun]:
    return (
        ExperimentRun.objects.get(kind="fusion", purpose="selection"),
        ExperimentRun.objects.get(kind="fusion", purpose="final"),
    )


def _baseline() -> ModelVersion:
    sync_registry()
    return ModelVersion.objects.owned_by(None).get(name="baseline")


def test_a_selection_run_and_its_final_run(checkout: Checkout) -> None:
    said = _run(_config(checkout), "--final")

    selection, final = _runs()
    chosen, frozen = selection.fusion, final.fusion
    assert chosen is not None and frozen is not None
    assert (selection.split, final.split, final.selected_by_id) == ("val", "test", selection.pk)
    assert selection.rows == [] and set(selection.metrics) == {"fusion"}
    # The selection scored every train and val text once, and no test text.
    assert sorted({t["split"] for t in chosen["texts"]}) == ["train", "val"]
    assert len(chosen["texts"]) == 3 * (8 + 5)
    assert {t["split"] for t in frozen["texts"]} == {"test"} and len(frozen["texts"]) == 15
    # Rows per case, pattern and method; ids and labels, never text.
    assert len(chosen["rows"]) == 5 * 7 * 3 and len(frozen["rows"]) == 5 * 7 * 3
    assert set(chosen["rows"][0]) == {
        "case",
        "pattern",
        "method",
        "case_label",
        "score",
        "aggregate",
        "rule",
        "outcome",
        "right",
    }
    texts = {t["key"] for t in chosen["texts"]}
    for line in (FIXTURE / "items.jsonl").read_text().splitlines():
        assert json.loads(line)["text"] not in json.dumps(chosen) + said
    assert all(key.startswith("m-") for key in texts)

    weighted, learned = chosen["choices"]["weighted"], chosen["choices"]["learned"]
    assert weighted["weights"] == {"call": 0.5, "email": 0.0, "form": 0.0}
    assert learned["status"] == "fitted" and learned["C"] == 100.0
    assert sum(learned["fit_rows"].values()) < 8 * 7  # rules 1 to 3 decide the rest
    numbers = learned_from_config(learned["learned"])
    assert numbers is not None and numbers.fitted_by == str(selection.pk)
    # The test run applies exactly what the selection froze.
    assert frozen["choices"] == chosen["choices"]
    assert frozen["selection_run_id"] == str(selection.pk)
    assert [c["method"] for c in frozen["comparisons"]] == ["weighted", "learned"]
    assert all(c["difference"]["resamples"] == 10_000 for c in frozen["comparisons"])
    assert (chosen["costs"], chosen["score_kind"]) == (
        {"false_stop": 5.0, "false_continue": 1.0, "review": 0.2},
        "raw",
    )
    assert selection.config_key == final.config_key
    assert (checkout.root / final.artifacts["export"]).is_file()
    assert "weighted: call=0.5, email=0, form=0" in said


def test_the_choices_never_see_a_test_row(checkout: Checkout) -> None:
    """The leak proof. Were the test cases read as val, the fixture's choices would
    change; and a version whose test labels differ makes the same selection, number for
    number."""
    _run(_config(checkout), "--final")
    selection, final = _runs()
    chosen, frozen = selection.fusion, final.fusion
    assert chosen is not None and frozen is not None

    texts = [text_of(t) for t in [*chosen["texts"], *frozen["texts"]]]
    leaked = [replace(t, split="val") if t.split == "test" else t for t in texts]
    settings = Settings(5.0, 0.2, PolicyParams())
    if_leaked = selection_block(leaked, settings, None, seed=3, run_id=str(selection.pk))
    assert if_leaked["choices"]["weighted"]["weights"] != chosen["choices"]["weighted"]["weights"]  # type: ignore[index]
    assert if_leaked["choices"]["learned"]["C"] != chosen["choices"]["learned"]["C"]  # type: ignore[index]

    # The same texts with every test case's label turned over: another dataset version.
    lines = [json.loads(line) for line in (FIXTURE / "items.jsonl").read_text().splitlines()]
    flipped = {"INTERESTED": "DISENGAGED", "DISENGAGED": "INTERESTED", "UNCERTAIN": "UNCERTAIN"}
    other = checkout.root / "fixtures" / "flipped" / "v0"
    other.mkdir(parents=True)
    (other / "items.jsonl").write_text(
        "".join(
            json.dumps(
                {**line, "case_label": flipped[line["case_label"]]}
                if line["split"] == "test"
                else line
            )
            + "\n"
            for line in lines
        )
    )
    shutil.copy(FIXTURE / "manifest.json", other / "manifest.json")
    config = _config(checkout, name="h3-flipped", dataset="flipped", folder="fixtures/flipped")
    # Its val entry alone: its test items are the fixture's, which had their final run.
    val_only = config.read_text().split("[[runs]]")
    config.write_text("[[runs]]".join(val_only[:2]))
    checkout.commit("the val entry alone")
    _run(config)

    twin = ExperimentRun.objects.get(kind="fusion", purpose="selection", name="h3-flipped")
    assert twin.fusion is not None
    mine, theirs = dict(chosen), dict(twin.fusion)
    for block, run in ((mine, selection), (theirs, twin)):
        assert block["choices"]["learned"]["learned"]["fitted_by"] == str(run.pk)
        block["choices"] = json.loads(json.dumps(block["choices"]).replace(str(run.pk), ""))
    assert mine == theirs


def test_the_scores_are_calibrated_when_the_entry_asks(checkout: Checkout) -> None:
    config = _config(checkout, calibrated=True)
    with pytest.raises(CommandError, match="has no calibration"):
        _run(config, "--final")
    assert not ExperimentRun.objects.filter(kind="fusion").exists()

    numbers = {"x": [0.0, 1.0], "y": [0.1, 0.9]}
    calibrate(_baseline(), numbers)
    _run(config, "--final")

    selection, final = _runs()
    assert selection.fusion is not None and final.fusion is not None
    assert selection.fusion["score_kind"] == "calibrated"
    assert selection.fusion["calibration"] == {"method": "isotonic", "params": numbers}
    assert final.fusion["calibration"] == selection.fusion["calibration"]
    calls = [r for r in selection.fusion["rows"] if r["pattern"] == "call"]
    texts = {t["case"]: t for t in selection.fusion["texts"] if t["channel"] == "call"}
    for row in calls:
        text = texts[row["case"]]
        if row["method"] == "average" and text["guard"] is None:
            assert row["score"] == pytest.approx(round(0.1 + 0.8 * text["score"], 6))


def test_a_fusion_config_is_refused_before_anything_is_scored(checkout: Checkout) -> None:
    config = _config(checkout)
    with pytest.raises(CommandError, match="reads the test split: run it with --final"):
        _run(config)
    frozen = checkout.write(
        "experiments/h3/benchmark.toml",
        FUSION.format(
            name="bench",
            dataset="wts-synthetic",
            folder="datasets/synthetic",
            fusion="",
            calibrated="",
        )
        .replace("version = 0", "version = 1")
        .replace("datasets/synthetic/v0", "datasets/synthetic"),
    )
    checkout.commit("a fusion config on the benchmark")
    with pytest.raises(CommandError, match="reads a multichannel dataset version"):
        _run(frozen, "--final")
    costs = _config(checkout, name="h3-costs", fusion="\n[fusion]\ncost_ratio = 0\n")
    with pytest.raises(CommandError, match="cost ratio"):
        _run(costs, "--final")
    assert not ExperimentRun.objects.filter(kind="fusion").exists()


def test_a_second_final_run_is_a_reproduction(checkout: Checkout) -> None:
    config = _config(checkout)
    _run(config, "--final")

    said = _run(config, "--final")

    reproduction = ExperimentRun.objects.get(kind="fusion", purpose="reproduction")
    final = ExperimentRun.objects.get(kind="fusion", purpose="final")
    assert reproduction.reproduced is True and "reproduced" in said
    assert reproduction.selected_by_id == final.selected_by_id
    assert reproduction.fusion is not None and final.fusion is not None
    assert reproduction.fusion["rows"] == final.fusion["rows"]


def _exports(checkout: Checkout) -> list[Any]:
    runs = list(ExperimentRun.objects.filter(kind="fusion").order_by("created_at"))
    return [
        load((checkout.root / run.artifacts["export"]).read_bytes(), source="t") for run in runs
    ]


def test_a_fusion_run_round_trips_through_its_export(checkout: Checkout) -> None:
    _run(_config(checkout), "--final")
    exports = _exports(checkout)
    before = {run.pk: (run.metrics, run.config_key) for run in ExperimentRun.objects.all()}
    forget_research_rows()

    selection, final = exports
    with pytest.raises(RunRefusedError, match="import that one first"):
        import_run(final)
    assert import_run(selection).created and import_run(final).created
    for run in ExperimentRun.objects.all():
        assert (run.metrics, run.config_key) == before[run.pk]
    assert import_run(final).created is False


def test_an_export_whose_block_does_not_follow_is_refused(checkout: Checkout) -> None:
    _run(_config(checkout), "--final")
    selection, _ = _runs()
    export = export_of(selection)
    forget_research_rows()
    record = export.run
    block = record.metrics["fusion"]

    def forged(changed: Any) -> Any:
        run = record.model_copy(update={"metrics": {"fusion": changed}})
        return export.model_copy(update={"run": run})

    weights = {**block["choices"]["weighted"], "weights": {"call": 2.0, "email": 1.0, "form": 0.0}}
    moved = {**block, "choices": {**block["choices"], "weighted": weights}}
    with pytest.raises(RunRefusedError, match="does not follow from its texts"):
        import_run(forged(moved))
    # Other scores refit to other numbers than it records: refused before anything else.
    rescored = {**block, "texts": [{**block["texts"][0], "score": 0.01}, *block["texts"][1:]]}
    with pytest.raises(RunRefusedError, match="not what a fit gives"):
        import_run(forged(rescored))
    reordered = {**block, "texts": [{**block["texts"][0], "order": 9}, *block["texts"][1:]]}
    with pytest.raises(RunRefusedError):
        import_run(forged(reordered))
    huge = {**block, "texts": [{**block["texts"][0], "score": 10**400}, *block["texts"][1:]]}
    with pytest.raises(RunRefusedError, match="cannot be computed again"):
        import_run(forged(huge))
    junks: list[object] = [None, [], {"stage": "selection"}, {**block, "calibration": [1]}]
    for junk in junks:
        with pytest.raises(RunRefusedError):
            import_run(forged(junk))
    dropped = {**block, "texts": block["texts"][1:]}
    with pytest.raises(RunRefusedError):
        import_run(forged(dropped))
    assert not ExperimentRun.objects.filter(kind="fusion").exists()


def test_the_run_page_shows_the_block(checkout: Checkout, owner_client: Client) -> None:
    _run(_config(checkout), "--final")
    selection, final = _runs()

    page = owner_client.get(f"/api/v1/experiments/runs/{final.pk}").json()["data"]

    assert page["kind"] == "fusion" and page["rows"] == []
    assert page["fusion"]["stage"] == "test"
    assert page["fusion"]["selection_run_id"] == str(selection.pk)
    assert len(page["fusion"]["figures"]) == 3 * 8
    assert page["fusion"]["choices"]["learned"]["learned"]["schema"] == 1


# ---- "Fill from a run" (4.5) -------------------------------------------------------------

WEIGHTS = {"call": 0.5, "email": 0.0, "form": 0.0}  # the fixture's chosen weights


@pytest.fixture
def campaign(owner: Membership, product: Product) -> Campaign:
    return Campaign.objects.get(product=product, is_default=True)


def _fill(campaign: Campaign, run: ExperimentRun, **fields: Any) -> object:
    return add_policy_version(
        campaign=campaign,
        created_by=None,
        model_version_id=_baseline().pk,
        source_run_id=run.pk,
        **fields,
    )


def test_a_policy_version_takes_its_numbers_from_a_fusion_run(
    checkout: Checkout, campaign: Campaign
) -> None:
    _run(_config(checkout), "--final")
    selection, _ = _runs()
    assert selection.fusion is not None
    choices = selection.fusion["choices"]

    weighted = _fill(
        campaign, selection, fusion="weighted", channel_weights=choices["weighted"]["weights"]
    )
    learned = _fill(
        campaign, selection, fusion="learned", config={"learned": choices["learned"]["learned"]}
    )

    assert weighted.source_run_id == selection.pk  # type: ignore[attr-defined]
    assert learned.learned == choices["learned"]["learned"]  # type: ignore[attr-defined]
    # Its costs are the version's own: the engine never reads them.
    _fill(
        campaign,
        selection,
        fusion="weighted",
        channel_weights=choices["weighted"]["weights"],
        cost_false_stop=9.0,
        cost_review=0.5,
    )


@pytest.mark.parametrize(
    ("fields", "field"),
    [
        (
            {"fusion": "weighted", "channel_weights": {"call": 1, "email": 1, "form": 1}},
            "channel_weights",
        ),
        ({"fusion": "average"}, "fusion"),
        # The band, `latest` and review on conflict are what the run decided with.
        ({"fusion": "weighted", "channel_weights": WEIGHTS, "threshold": 0.55}, "threshold"),
        ({"fusion": "weighted", "channel_weights": WEIGHTS, "review_high": 0.7}, "review_high"),
        (
            {"fusion": "weighted", "channel_weights": WEIGHTS, "within_channel": "mean"},
            "within_channel",
        ),
        (
            {"fusion": "weighted", "channel_weights": WEIGHTS, "review_on_conflict": False},
            "review_on_conflict",
        ),
        (
            {
                "fusion": "weighted",
                "channel_weights": {"call": 0.5, "email": 0, "form": 0},
                "score_kind": "calibrated",
            },
            "score_kind",
        ),
    ],
)
def test_a_version_that_is_not_its_fusion_runs_is_refused(
    checkout: Checkout, campaign: Campaign, fields: dict[str, Any], field: str
) -> None:
    _run(_config(checkout), "--final")
    selection, _ = _runs()
    if fields.get("score_kind") == "calibrated":
        calibrate(_baseline())

    with pytest.raises(PolicyRunMismatchError) as refused:
        _fill(campaign, selection, **fields)

    assert [f.field for f in refused.value.fields] == [field]


def test_learned_numbers_that_are_not_the_runs_are_refused(
    checkout: Checkout, campaign: Campaign
) -> None:
    _run(_config(checkout), "--final")
    selection, _ = _runs()
    assert selection.fusion is not None
    block = selection.fusion["choices"]["learned"]["learned"]
    moved = {**block, "intercept": block["intercept"] + 0.5}

    with pytest.raises(PolicyRunMismatchError) as refused:
        _fill(campaign, selection, fusion="learned", config={"learned": moved})

    assert [f.field for f in refused.value.fields] == ["config.learned"]


REAL_FIT = fusion_choices.fit


def _shifted(monkeypatch: pytest.MonkeyPatch, by: float) -> None:
    """Every refit `by` away from what the run recorded, as another platform's BLAS."""
    real = REAL_FIT

    def fit(*args: Any, **kwargs: Any) -> Any:
        found = real(*args, **kwargs)
        return replace(found, intercept=found.intercept + by)

    monkeypatch.setattr(fusion_choices, "fit", fit)


def test_an_import_takes_a_refit_within_its_tolerance(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An import refits every C and keeps the recorded numbers when each lies within
    3e-6 of its own; everything after follows from the recorded numbers."""
    _run(_config(checkout), "--final")
    exports = _exports(checkout)
    before = {run.pk: run.metrics for run in ExperimentRun.objects.all()}
    forget_research_rows()

    _shifted(monkeypatch, 1e-5)
    with pytest.raises(RunRefusedError, match="not what a fit gives"):
        import_run(exports[0])
    _shifted(monkeypatch, 1e-7)
    assert all(import_run(export).created for export in exports)
    assert {run.pk: run.metrics for run in ExperimentRun.objects.all()} == before
