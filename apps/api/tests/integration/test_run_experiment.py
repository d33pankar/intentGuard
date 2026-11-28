"""`manage.py run_experiment` (ADR-0028): a run row is enough to reproduce its number.

Each test works in a throwaway git checkout holding a copy of the frozen benchmark
(`support.research`), so the commit, the dirty flag and the exports are real. The
model cache is emptied, so zero-shot entries skip as they do in CI, unless
IG_TEST_REAL_MODELS is set. Imports are tested in `test_run_import.py`, the rules
of the test split in `test_test_split_guard.py`.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from collections.abc import Iterator, Sequence
from io import StringIO
from pathlib import Path

import psycopg
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import override_settings

from intentguard.accounts.models import User
from intentguard.core.db import lock_key
from intentguard.datasets.models import DatasetVersion
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import GuardSet
from intentguard.experiments import selectors
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import (
    RunRefusedError,
    ScorerIdentity,
    execute,
    export_of,
    reproduction,
    run_keys,
)
from intentguard.orgs.models import Organization
from intentguard.orgs.services import create_organization
from intentguard.scoring import artifacts, baseline, registry
from intentguard.scoring.benchmark import Record, Row, evaluate
from intentguard.scoring.dataset_files import read_folder
from intentguard.scoring.protocol import Scorer, ScorerError, ScoreResult
from support.research import (
    FROZEN,
    HEADER,
    REPO,
    Checkout,
    entry,
    forget_research_rows,
    make_checkout,
    register_frozen,
    small_run,
    tenant_dataset,
)

pytestmark = pytest.mark.django_db

REAL_MODELS = bool(os.environ.get("IG_TEST_REAL_MODELS"))
CONTENT_SHA256 = "21ef0959be863d37817ca202c9ca6f4fb796e1ade36e92716a23ff2f05e991be"
PARITY = REPO / "experiments" / "benchmark" / "phase1-parity.toml"


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Checkout]:
    repo = make_checkout(tmp_path)
    if not REAL_MODELS:
        monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "models")
    with override_settings(REPO_ROOT=repo.root):
        yield repo


def _run(*args: str) -> str:
    out = StringIO()
    call_command("run_experiment", *args, stdout=out)
    return out.getvalue()


def _runs() -> list[ExperimentRun]:
    return list(ExperimentRun.objects.order_by("created_at", "id"))


def _config(checkout: Checkout, name: str, dataset: str, path: str, *entries: str) -> Path:
    header = HEADER.format(name=name).replace('"wts-synthetic"', f'"{dataset}"', 1)
    header = header.replace('"datasets/synthetic"', f'"{path}"', 1)
    return checkout.write(f"experiments/bench/{name}.toml", header + "".join(entries))


def _export_layout(
    checkout: Checkout, folder: str, *, extra: list[dict[str, str]], drop_split: str = ""
) -> None:
    """The frozen benchmark's items in the export layout (4.1) at `folder`, without the
    items of `drop_split`, with `extra` items."""
    manifest = json.loads((FROZEN / "manifest.json").read_text())
    split_of = {key: split for split, keys in manifest["splits"].items() for key in keys}
    lines = (FROZEN / "wts_benchmark.jsonl").read_text().splitlines()
    items = [
        {
            "key": record["id"],
            "split": split_of[record["id"]],
            "label": record["expected"],
            "scenario": record["scenario"],
            "text": record["text"],
        }
        for record in (json.loads(line) for line in lines if line.strip())
        if split_of[record["id"]] != drop_split
    ]
    checkout.write(f"{folder}/items.jsonl", "".join(json.dumps(i) + "\n" for i in items + extra))
    checkout.write(f"{folder}/manifest.json", json.dumps({"version": 1, "seed": 42}))


def test_a_run_records_its_config_data_version_checksum_and_commit(checkout: Checkout) -> None:
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    head = checkout.commit()

    output = _run(str(config), "--final")

    val, test = _runs()
    version = DatasetVersion.objects.get()
    files = read_folder(FROZEN)
    assert (val.purpose, test.purpose, test.selected_by_id) == ("selection", "final", val.pk)
    for run in (val, test):
        assert (run.name, run.kind, run.org_id) == ("bench", "eval", None)
        assert run.config_path == "experiments/bench/bench.toml"
        assert run.config_sha256 == hashlib.sha256(config.read_bytes()).hexdigest()
        assert run.config["dataset"] == {
            "name": "wts-synthetic",
            "version": 1,
            "path": "datasets/synthetic",
        }
        assert (run.data_version, run.data_sha256) == (version, CONTENT_SHA256)
        assert (run.commit, run.dirty) == (head, False)
        assert run.config_key == val.config_key and len(run.config_key) == 64
        assert run.method_key == val.method_key != run.config_key
        assert run.split_sha256 == files.split_sha256(run.split)
        assert (run.dataset, run.dataset_version) == ("wts-synthetic", "1")
        assert run.seed == 3 and run.duration_ms is not None
        assert run.environment["device"] == "cpu" and "numpy" in run.environment["packages"]
        # The checkout holds no code trees: their fingerprint is recorded as absent.
        assert set(run.environment["code_fingerprint"].values()) == {None}
        assert run.registered_model is not None and run.registered_model.name == "baseline"
        export = checkout.root / run.artifacts["export"]
        assert export == checkout.root / "experiments" / "bench" / "results" / f"{run.pk}.json"
        assert json.loads(export.read_text())["run"]["id"] == str(run.pk)
    # The published baseline numbers, on each split.
    assert (val.metrics["accuracy"], test.metrics["accuracy"]) == (0.824, 0.652)
    assert test.metrics["intervals"]["macro_f1"]["seed"] == 3
    assert "2 run(s) recorded, 0 skipped" in output


def test_the_parity_config_reproduces_the_published_numbers(checkout: Checkout) -> None:
    """The eight rows of docs/benchmark-results.md: the first run records the test rows as
    final runs, the second reproduces them. Without the cached model the zero-shot rows
    skip with a notice."""
    target = checkout.root / "experiments" / "benchmark" / PARITY.name
    target.parent.mkdir(parents=True)
    shutil.copyfile(PARITY, target)
    checkout.commit("the parity config")

    first = _run(str(target), "--final")
    second = _run(str(target), "--final")

    expected = 8 if REAL_MODELS else 2
    finals = ExperimentRun.objects.filter(purpose="final")
    reproductions = ExperimentRun.objects.filter(purpose="reproduction")
    assert finals.count() == reproductions.count() == expected // 2
    assert all(run.reproduced for run in reproductions)
    assert ExperimentRun.objects.filter(split="val").count() == expected
    if not REAL_MODELS:
        assert first.count("SKIPPED") == second.count("SKIPPED") == 6
    assert "MISMATCH" not in first + second
    # What the command prints names items by id: never a transcript, nor its turns.
    lines = (FROZEN / "wts_benchmark.jsonl").read_text().splitlines()
    texts = [json.loads(line)["text"] for line in lines if line.strip()]
    assert not any(text in first + second for text in texts)
    assert "Customer:" not in first + second


def test_a_dirty_tree_is_refused_unless_a_selection_run_allows_it(checkout: Checkout) -> None:
    config = checkout.config("bench", entry("baseline", "val"))
    checkout.commit()
    checkout.write("notes.txt", "an uncommitted change")

    with pytest.raises(CommandError, match="The tree has changes"):
        _run(str(config))
    assert _runs() == []

    _run(str(config), "--allow-dirty")
    (run,) = _runs()
    assert run.dirty is True and run.purpose == "selection"

    test_config = checkout.config("held", entry("baseline", "val"), entry("baseline", "test"))
    with pytest.raises(CommandError, match="never takes --allow-dirty"):
        _run(str(test_config), "--final", "--allow-dirty")


def test_only_a_runs_own_export_leaves_a_tree_clean(checkout: Checkout) -> None:
    config = checkout.config("bench", entry("baseline", "val"))
    checkout.commit()

    _run(str(config))
    _run(str(config))  # the first run's export is not committed
    assert [run.dirty for run in _runs()] == [False, False]

    checkout.write("experiments/bench/results/notes.toml", "# not an export")
    with pytest.raises(CommandError, match="The tree has changes"):
        _run(str(config))


def test_a_config_or_a_dataset_under_a_results_folder_is_refused(checkout: Checkout) -> None:
    shadow = checkout.write(
        "experiments/bench/results/shadow.toml",
        HEADER.format(name="shadow") + entry("baseline", "val") + entry("baseline", "test"),
    )
    shutil.copytree(FROZEN, checkout.root / "experiments/bench/results/data")
    hidden = _config(checkout, "hidden", "wts-hidden", "experiments/bench/results/data")
    hidden.write_text(hidden.read_text() + entry("baseline", "val"))
    checkout.commit()

    with pytest.raises(CommandError, match="under a results/ folder"):
        _run(str(shadow), "--final")
    with pytest.raises(CommandError, match="under a results/ folder"):
        _run(str(hidden))
    assert _runs() == []


def test_inputs_under_an_ignored_path_are_refused(checkout: Checkout) -> None:
    """A clean status says nothing of ignored files: the inputs are checked themselves."""
    checkout.write(".gitignore", "ignored/\n")
    ignored_config = checkout.write(
        "experiments/ignored/c.toml", HEADER.format(name="ignored") + entry("baseline", "val")
    )
    shutil.copytree(FROZEN, checkout.root / "experiments/datasets/ignored/v1")
    ignored_data = _config(
        checkout, "data", "wts-ignored", "experiments/datasets/ignored/v1", entry("baseline", "val")
    )
    checkout.commit()

    with pytest.raises(CommandError, match=r"experiments/ignored/c\.toml is not committed"):
        _run(str(ignored_config))
    with pytest.raises(CommandError, match="dataset's files are not committed"):
        _run(str(ignored_data))
    assert _runs() == [] and not DatasetVersion.objects.exists()


def test_the_data_is_committed_even_for_a_dirty_selection_run(checkout: Checkout) -> None:
    config = checkout.config("bench", entry("baseline", "val"))
    checkout.commit()
    manifest = checkout.root / "datasets/synthetic/manifest.json"
    manifest.write_text(manifest.read_text() + "\n")

    with pytest.raises(CommandError, match=r"datasets/synthetic/manifest\.json"):
        _run(str(config), "--allow-dirty")
    assert _runs() == [] and not DatasetVersion.objects.exists()


def test_a_figure_the_config_expects_that_differs_fails_but_is_recorded(
    checkout: Checkout,
) -> None:
    config = checkout.config("bench", entry("baseline", "val", expect={"accuracy": 0.5}))
    checkout.commit()
    out = StringIO()

    with pytest.raises(CommandError, match="1 run\\(s\\) failed or differ"):
        call_command("run_experiment", str(config), stdout=out)

    assert "MISMATCH: accuracy 0.824 (expected 0.5)" in out.getvalue()
    assert len(_runs()) == 1


def test_a_skipped_model_records_nothing(checkout: Checkout) -> None:
    if REAL_MODELS:
        pytest.skip("the zero-shot model is cached")
    config = checkout.config("bench", entry("zeroshot", "val", style="role"))
    checkout.commit()

    output = _run(str(config))

    assert "zeroshot/role on val: SKIPPED" in output and _runs() == []


def test_a_run_outside_a_git_checkout_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "plain"
    shutil.copytree(FROZEN, root / "datasets" / "synthetic")
    Checkout(root).config("bench", entry("baseline", "val"))

    with (
        override_settings(REPO_ROOT=root),
        pytest.raises(CommandError, match="not a git checkout"),
    ):
        _run(str(root / "experiments" / "bench" / "bench.toml"))


def test_a_config_that_does_not_fit_its_folder_or_models_is_refused(checkout: Checkout) -> None:
    wrong_version = checkout.config("bench", entry("baseline", "val")).read_text()
    checkout.write("experiments/bench/v2.toml", wrong_version.replace("version = 1", "version = 2"))
    checkout.config("unknown", entry("gpt", "val"))
    checkout.config("styled", entry("baseline", "val", style="role"))
    checkout.commit()

    for name, message in (
        ("v2", "holds version 1; the config names 2"),
        ("unknown", "Unknown model 'gpt'"),
        ("styled", "takes no prompt style"),
    ):
        with pytest.raises(CommandError, match=message):
            _run(str(checkout.root / "experiments" / "bench" / f"{name}.toml"))
    assert _runs() == []


def test_an_empty_split_is_a_clear_error(checkout: Checkout) -> None:
    _export_layout(checkout, "experiments/datasets/no-val/v1", extra=[], drop_split="val")
    config = _config(
        checkout, "noval", "no-val", "experiments/datasets/no-val/v1", entry("baseline", "val")
    )
    checkout.commit()

    with pytest.raises(CommandError, match="holds no item in its val split"):
        _run(str(config))
    assert _runs() == []


def test_a_model_that_cannot_score_fails_the_run(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(name: str, style: str | None = None) -> object:
        raise ScorerError("inference failed")

    config = checkout.config("bench", entry("baseline", "val"))
    checkout.commit()
    monkeypatch.setattr(registry, "get_scorer", broken)
    out = StringIO()

    with pytest.raises(CommandError, match="1 run\\(s\\) failed"):
        call_command("run_experiment", str(config), stdout=out)

    assert "FAILED (the model could not score (ScorerError))" in out.getvalue()
    assert _runs() == []


def test_a_run_without_a_config_is_exported_to_a_named_folder(checkout: Checkout) -> None:
    run = small_run(register_frozen())
    out = checkout.root / "exports"

    with pytest.raises(CommandError, match="has no config file"):
        call_command("export_runs", str(run.pk), stdout=StringIO())
    call_command("export_runs", str(run.pk), "--out", str(out), stdout=StringIO())
    assert json.loads((out / f"{run.pk}.json").read_text())["run"]["config_path"] == ""
    with pytest.raises(CommandError, match="Not every run named"):
        call_command("export_runs", str(run.pk), str(uuid.uuid4()), stdout=StringIO())


def test_the_same_test_items_get_one_first_look_per_method(checkout: Checkout) -> None:
    """A dataset that holds the frozen test items beside other items is other content,
    so it registers; its test split is the same, so it gets no second final run."""
    extra = {"key": "plus-1", "split": "train", "label": "UNCERTAIN", "text": "Customer: Hmm."}
    _export_layout(checkout, "experiments/datasets/wts-plus/v1", extra=[extra])
    first = checkout.config("first", entry("baseline", "val"), entry("baseline", "test"))
    plus = _config(
        checkout,
        "plus",
        "wts-plus",
        "experiments/datasets/wts-plus/v1",
        entry("baseline", "val"),
        entry("baseline", "test"),
    )
    checkout.commit()
    _run(str(first), "--final")

    with pytest.raises(
        CommandError, match="had their final run for this method under wts-synthetic"
    ):
        _run(str(plus), "--final")

    assert ExperimentRun.objects.filter(purpose="final").count() == 1
    assert ExperimentRun.objects.filter(name="plus").count() == 0  # refused before scoring


def test_a_second_process_reading_the_test_items_is_refused_before_scoring(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first look's slot is claimed before scoring: a process that cannot claim it
    scores nothing on the test split, instead of losing the race after reading it."""
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    data = register_frozen()
    keys = run_keys(
        kind="eval",
        scorer=ScorerIdentity("baseline", baseline.VERSION),
        params=PolicyParams(),
        version=data.version,
    )
    name = execute.final_lock_name(read_folder(FROZEN).split_sha256("test"), keys.method)
    scored: list[int] = []

    def spy(
        records: Sequence[Record], scorer: Scorer, params: PolicyParams, guards: GuardSet
    ) -> list[Row]:
        scored.append(len(records))
        return evaluate(records, scorer, params, guards)

    monkeypatch.setattr("intentguard.experiments.services.execute.evaluate", spy)
    out = StringIO()

    with psycopg.connect(**connection.get_connection_params()) as other:
        other.execute("SELECT pg_advisory_lock(%s)", [lock_key(name)])
        with pytest.raises(CommandError, match="1 run\\(s\\) failed"):
            call_command("run_experiment", str(config), "--final", stdout=out)

    assert "another process is reading these test items" in out.getvalue()
    assert scored == [17]  # the val split alone was scored
    assert [run.split for run in _runs()] == ["val"]


def test_a_changed_scorer_is_a_new_configuration(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What defines a scorer is in its keys: changed training data is a new
    configuration with its own first look, and both looks are counted."""
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    _run(str(config), "--final")
    monkeypatch.setattr(baseline, "CLEAR_CORPUS", (*baseline.CLEAR_CORPUS, ("Call me.", 1)))

    _run(str(config), "--final")

    finals = list(ExperimentRun.objects.filter(purpose="final"))
    assert len(finals) == 2 and finals[0].config_key != finals[1].config_key
    assert not ExperimentRun.objects.filter(purpose="reproduction").exists()
    reader = _an_org()
    # `test_looks` is an annotation of the selector's queryset, which the stubs cannot see.
    looks = {selectors.run_or_404(reader, f.pk).test_looks for f in finals}  # type: ignore[attr-defined]
    assert looks == {2}


def _an_org() -> Organization:
    owner = User.objects.create_user(email="reader@example.com", password=None)
    return create_organization(name="Readers", slug="readers", owner=owner)


def test_a_run_reads_the_projects_data_or_its_own_organizations(org: Organization) -> None:
    """A project run that named a tenant's dataset would show it to every organization;
    another organization's run may not read it either."""
    tenant = tenant_dataset(org)
    outsider = User.objects.create_user(email="outsider@example.com", password=None)
    other = create_organization(name="Elsewhere", slug="elsewhere", owner=outsider)

    assert small_run(tenant, owner=org).org_id == org.pk
    for owner in (None, other):
        with pytest.raises(RunRefusedError, match="its own organization's"):
            small_run(tenant, owner=owner)
    assert small_run(register_frozen(), owner=other).org_id == other.pk


def test_a_tenants_run_is_never_exported(org: Organization) -> None:
    data = register_frozen()
    run = small_run(data, owner=org)

    with pytest.raises(RunRefusedError, match="Only the project's runs"):
        export_of(run)
    assert export_of(small_run(data)).run.id != run.pk


# ---- `manage.py reproduce` (slice 4.12, EC1) ---------------------------------------------------


class _Shifted(baseline.BaselineScorer):
    """The baseline, scoring every text 0.9: a reproduction that no longer matches."""

    def score(self, text: str) -> ScoreResult:
        return ScoreResult(score=0.9, verdict="shifted")


def _policy(threshold: float) -> str:
    return f"\n[policy]\nthreshold = {threshold}\nreview_low = 0.4\nreview_high = 0.6\n"


def _reproduce(*args: str) -> str:
    out = StringIO()
    call_command("reproduce", *args, stdout=out)
    return out.getvalue()


def _reproduce_failing(match: str) -> str:
    out = StringIO()
    with pytest.raises(CommandError, match=match):
        call_command("reproduce", stdout=out)
    return out.getvalue()


@pytest.fixture
def finals(checkout: Checkout) -> list[Path]:
    """Three configs, each with its val run and final run recorded and the exports
    committed: the baseline under three thresholds, so each is a method of its own."""
    configs = [
        checkout.config(
            name, _policy(threshold), entry("baseline", "val"), entry("baseline", "test")
        )
        for name, threshold in (("alpha", 0.45), ("beta", 0.5), ("gamma", 0.55))
    ]
    checkout.commit("the configs")
    for config in configs:
        _run(str(config), "--final")
    checkout.commit("the final runs' exports")
    return configs


def test_reproduce_repeats_every_committed_config_and_reports_each_run(
    checkout: Checkout, finals: list[Path]
) -> None:
    before = {run.pk for run in _runs()}
    assert ExperimentRun.objects.filter(purpose="final").count() == 3

    output = _reproduce()

    lines = [line for line in output.splitlines() if line.startswith("matched")]
    assert [line.split()[1] for line in lines] == [
        f"experiments/bench/{name}.toml" for name in ("alpha", "beta", "gamma")
    ]  # the order of the paths
    assert "3 of 3 run(s) matched" in output and "differ" not in output.lower()
    new = [run for run in _runs() if run.pk not in before]
    # The test split is read as a reproduction, never as a first look: no final run is new.
    assert sorted(run.purpose for run in new) == ["reproduction"] * 3 + ["selection"] * 3
    assert all(run.reproduced for run in new if run.purpose == "reproduction")
    for line in lines:  # each names the final run it repeats
        name = line.split()[1].removeprefix("experiments/bench/").removesuffix(".toml")
        final = ExperimentRun.objects.get(purpose="final", name=name)
        assert f"repeats {final.pk}" in line
    assert ExperimentRun.objects.filter(purpose="final").count() == 3


def test_reproduce_reports_a_mismatch_beside_the_matches_and_fails(
    checkout: Checkout, finals: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, current = registry.get_scorer, {"shifted": False}
    monkeypatch.setattr(
        registry,
        "get_scorer",
        lambda name, style=None: _Shifted() if current["shifted"] else real(name, style),
    )
    repeat = execute.run_config

    def shifting(loaded: object, **options: object) -> list[execute.Outcome]:
        current["shifted"] = getattr(loaded, "path", "").endswith("gamma.toml")
        return repeat(loaded, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(reproduction, "run_config", shifting)
    gamma = ExperimentRun.objects.get(purpose="final", name="gamma")

    out = StringIO()
    with pytest.raises(CommandError, match=r"1 of 3 run\(s\) did not match"):
        call_command("reproduce", stdout=out)

    lines = out.getvalue().splitlines()
    assert [line.split()[0] for line in lines if line.split()[0] in {"matched", "DIFFERS"}] == [
        "matched",
        "matched",
        "DIFFERS",
    ]
    (differs,) = [line for line in lines if line.startswith("DIFFERS")]
    assert "gamma.toml" in differs and f"its rows differ from final run {gamma.pk}" in differs
    assert "2 of 3 run(s) matched" in out.getvalue()
    assert ExperimentRun.objects.filter(purpose="reproduction", reproduced=False).count() == 1
    assert ExperimentRun.objects.filter(purpose="final").count() == 3


def test_reproduce_refuses_a_dirty_tree_before_scoring_anything(
    checkout: Checkout, finals: list[Path]
) -> None:
    before = ExperimentRun.objects.count()
    checkout.write("notes.txt", "an uncommitted change")

    _reproduce_failing("The tree has changes")

    assert ExperimentRun.objects.count() == before


def test_reproduce_refuses_exports_that_are_not_committed(checkout: Checkout) -> None:
    config = checkout.config("alpha", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit("the config")
    _run(str(config), "--final")  # its exports are written, not committed

    _reproduce_failing("Commit these exports as they are first")

    assert ExperimentRun.objects.filter(purpose="reproduction").count() == 0


def test_reproduce_refuses_a_database_without_the_committed_final_runs(
    checkout: Checkout, finals: list[Path]
) -> None:
    """In a fresh database a config would record a first look at the test split, which a
    reproduction never does: the runs are imported first."""
    forget_research_rows()

    _reproduce_failing(r"3 committed final run\(s\) are not in this database")

    assert ExperimentRun.objects.count() == 0


def test_reproduce_refuses_when_no_export_read_the_test_split(checkout: Checkout) -> None:
    _reproduce_failing("nothing to reproduce")


def test_reproduce_refuses_a_config_changed_since_its_runs_before_scoring(
    checkout: Checkout, finals: list[Path]
) -> None:
    gamma = finals[2]
    gamma.write_text(gamma.read_text() + "# reworded\n")
    checkout.commit("a changed config")
    before = ExperimentRun.objects.count()

    _reproduce_failing(r"gamma\.toml: its file is not the config .*config_sha256")

    assert ExperimentRun.objects.count() == before  # alpha and beta did not run either


def test_reproduce_refuses_what_would_be_a_first_look_and_records_nothing(
    checkout: Checkout, finals: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scorer whose keys differ in this build (a trained model that is not registered, or
    whose calibration is not linked) would read the test split as a new final run: the
    reproduction refuses it for every config, naming each, before it scores any."""
    monkeypatch.setattr(baseline, "CLEAR_CORPUS", (*baseline.CLEAR_CORPUS, ("Call me.", 1)))
    before = ExperimentRun.objects.count()

    out = _reproduce_failing(r"3 problem\(s\)")

    assert out == ""  # nothing ran
    assert ExperimentRun.objects.count() == before
    assert ExperimentRun.objects.filter(purpose="final").count() == 3


def test_reproduce_names_each_problem_and_its_likely_cause(
    checkout: Checkout, finals: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(baseline, "CLEAR_CORPUS", (*baseline.CLEAR_CORPUS, ("Call me.", 1)))

    with pytest.raises(CommandError) as refused:
        call_command("reproduce", stdout=StringIO())

    message = str(refused.value)
    for name in ("alpha", "beta", "gamma"):
        assert f"experiments/bench/{name}.toml: baseline on test: its keys in this build" in message
    assert "calibrate run" in message and "model_import" in message


def test_a_second_reproduce_is_not_refused_for_the_first_ones_exports(
    checkout: Checkout, finals: list[Path]
) -> None:
    """A reproduction writes no export unless it is asked to, so the tree is as it was."""
    results = checkout.root / "experiments" / "bench" / "results"
    exports = sorted(path.name for path in results.glob("*.json"))
    assert len(exports) == 6

    first = _reproduce()
    second = _reproduce()

    assert "3 of 3 run(s) matched" in first and "3 of 3 run(s) matched" in second
    assert sorted(path.name for path in results.glob("*.json")) == exports
    assert ExperimentRun.objects.filter(purpose="reproduction").count() == 6


def test_reproduce_exports_its_runs_only_when_asked_and_the_next_run_wants_them_committed(
    checkout: Checkout, finals: list[Path]
) -> None:
    results = checkout.root / "experiments" / "bench" / "results"

    _reproduce("--export")

    assert len(list(results.glob("*.json"))) == 6 + 6  # three reproductions, three val runs
    _reproduce_failing("Commit these exports as they are first")
    checkout.commit("the reproductions' exports")
    assert "3 of 3 run(s) matched" in _reproduce()


def test_reproduce_names_the_final_run_even_when_another_config_recorded_it(
    checkout: Checkout, finals: list[Path]
) -> None:
    """A config whose test entry only repeats another config's final run (as H1's built-ins
    repeat Phase 1's) names that final run, not a reproduction of it."""
    again = checkout.config("delta", _policy(0.5), entry("baseline", "test"))
    checkout.commit("a config that repeats beta")
    _run(str(again), "--final")
    checkout.commit("its export")
    beta = ExperimentRun.objects.get(purpose="final", name="beta")
    assert ExperimentRun.objects.get(name="delta").purpose == "reproduction"

    output = _reproduce()

    (delta,) = [line for line in output.splitlines() if "delta.toml" in line]
    assert delta.startswith("matched") and f"repeats {beta.pk}" in delta


def test_a_model_that_is_not_cached_is_skipped_not_matched(checkout: Checkout) -> None:
    if REAL_MODELS:
        pytest.skip("the zero-shot model is cached")
    target = checkout.root / "experiments" / "benchmark" / PARITY.name
    target.parent.mkdir(parents=True)
    shutil.copyfile(PARITY, target)
    checkout.commit("the parity config")
    _run(str(target), "--final")  # only the baseline's final run is recorded
    checkout.commit("its exports")

    output = _reproduce_failing(r"3 of 4 run\(s\) did not match")

    assert output.count("SKIPPED") == 3 and output.count("matched  ") == 1
    assert "not reproduced: the model's files are not in the model cache" in output
    assert ExperimentRun.objects.filter(purpose="final").count() == 1


def test_reproduce_lists_its_configs_without_running_them(
    checkout: Checkout, finals: list[Path]
) -> None:
    before = ExperimentRun.objects.count()

    output = _reproduce("--list")

    assert output.splitlines() == [
        f"experiments/bench/{name}.toml: 1 committed test run(s)"
        for name in ("alpha", "beta", "gamma")
    ]
    assert ExperimentRun.objects.count() == before
