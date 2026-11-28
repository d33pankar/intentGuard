"""The test split is opened once per configuration and per method (ADR-0028).

Without `--final` a config cannot read it; a final run needs a clean val run of its
configuration and there is one per owner on a dataset version, and per owner and
method on the same test items; running it again is a reproduction that records
whether it matched; `manage.py eval` never reads it. Each rule holds in the command,
in the service and, where a row can say it, in the database.
"""

from __future__ import annotations

from collections.abc import Iterator
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import override_settings

from intentguard.accounts.models import User
from intentguard.core.db import violated_constraint
from intentguard.domain.decisions import PolicyParams
from intentguard.experiments import selectors
from intentguard.experiments.configs import load_config
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.provenance import GitState
from intentguard.experiments.services import (
    DataUsed,
    FinalRunExistsError,
    NewRun,
    RunRefusedError,
    SelectionMissingError,
    SplitGuardError,
    record_run,
)
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Organization
from intentguard.orgs.services import create_organization
from intentguard.scoring import registry
from intentguard.scoring.baseline import BaselineScorer
from intentguard.scoring.protocol import ScoreResult
from support.research import (
    BASELINE,
    HEADER,
    Checkout,
    entry,
    make_checkout,
    register_frozen,
    rows_for,
    small_run,
)
from support.thresholds import selection_new

pytestmark = pytest.mark.django_db

CLEAN = GitState(commit="f" * 40, dirty=False)


@pytest.fixture
def checkout(tmp_path: Path) -> Iterator[Checkout]:
    repo = make_checkout(tmp_path)
    with override_settings(REPO_ROOT=repo.root):
        yield repo


def _run(config: Path, *args: str) -> str:
    out = StringIO()
    call_command("run_experiment", str(config), *args, stdout=out)
    return out.getvalue()


def _new(**fields: object) -> NewRun:
    """A run of the baseline over every item of its split, at a clean commit, to hand
    the service directly."""
    data = register_frozen()
    split = str(fields.get("split", "val"))
    defaults: dict[str, object] = {
        "name": "guard",
        "purpose": "selection",
        "split": split,
        "scorer": BASELINE,
        "params": PolicyParams(),
        "rows": rows_for(data.version, split),
        "data": data,
        "seed": 0,
        "duration_ms": 1,
        "git": CLEAN,
        "environment": {},
    }
    return NewRun(**{**defaults, **fields})  # type: ignore[arg-type]


def test_the_test_split_is_refused_without_final(checkout: Checkout) -> None:
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()

    with pytest.raises(CommandError, match="reads the test split: run it with --final"):
        _run(config)

    assert not ExperimentRun.objects.exists()


def test_a_selection_run_never_reads_the_test_split() -> None:
    with pytest.raises(SplitGuardError, match="not by a selection run"):
        record_run(_new(split="test"))

    # Nor can a row say it did: the database keeps the test split for the two purposes.
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        ExperimentRun.objects.create(
            name="raw", model_name="m", model_version="v", dataset_version="1", split="test"
        )
    assert violated_constraint(refused.value) == "ck_experimentrun_test_split"


def test_a_final_run_is_refused_without_its_val_run(checkout: Checkout) -> None:
    config = checkout.config("bench", entry("baseline", "test"))
    checkout.commit()

    with pytest.raises(CommandError, match="a final run follows a clean val run"):
        _run(config, "--final")
    assert not ExperimentRun.objects.exists()

    loaded = load_config(config, repo_root=checkout.root)
    with pytest.raises(SelectionMissingError, match="no val run"):
        record_run(_new(split="test", purpose="final", config=loaded))
    # A val run `manage.py eval` saved has no config file: a final run cannot follow it.
    adhoc = small_run(register_frozen())
    with pytest.raises(SelectionMissingError, match="not a val run of this configuration"):
        record_run(_new(split="test", purpose="final", config=loaded, selected_by=adhoc))
    with pytest.raises(RunRefusedError, match="comes from a config file"):
        record_run(_new(split="test", purpose="final"))
    with pytest.raises(RunRefusedError, match="at a clean commit"):
        record_run(_new(split="test", purpose="final", config=loaded, git=None))


def test_a_final_follows_only_a_clean_val_run(checkout: Checkout) -> None:
    val_only = checkout.config("val", entry("baseline", "val"))
    test_only = checkout.config("test", entry("baseline", "test"))
    checkout.commit()
    stray = checkout.write("notes.txt", "an uncommitted change")
    _run(val_only, "--allow-dirty")
    dirty = ExperimentRun.objects.get()
    assert dirty.dirty is True
    stray.unlink()

    with pytest.raises(CommandError, match="a final run follows a clean val run"):
        _run(test_only, "--final")
    loaded = load_config(test_only, repo_root=checkout.root)
    with pytest.raises(SelectionMissingError, match="recorded with uncommitted changes"):
        record_run(_new(split="test", purpose="final", config=loaded, selected_by=dirty))
    assert not ExperimentRun.objects.filter(split="test").exists()


def test_a_second_final_run_is_refused(checkout: Checkout) -> None:
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    _run(config, "--final")
    final = ExperimentRun.objects.get(purpose="final")
    assert final.selected_by is not None
    loaded = load_config(config, repo_root=checkout.root)
    second = _new(
        name="bench", split="test", purpose="final", config=loaded, selected_by=final.selected_by
    )

    with pytest.raises(FinalRunExistsError, match="had their final run"):
        record_run(second)
    # The database refuses one too, should two final runs race past the check.
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        ExperimentRun.objects.create(
            name="bench",
            model_name="baseline",
            model_version=final.model_version,
            dataset_version="1",
            split="test",
            purpose="final",
            config_sha256=final.config_sha256,
            config_key=final.config_key,
            method_key=final.method_key,
            split_sha256=final.split_sha256,
            commit=final.commit,
            dirty=False,
            data_version=final.data_version,
            selected_by=final.selected_by,
        )
    assert violated_constraint(refused.value) == "uniq_experimentrun_final"
    assert ExperimentRun.objects.filter(purpose="final").count() == 1


def test_a_final_row_names_a_clean_commit() -> None:
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        ExperimentRun.objects.create(
            name="raw",
            model_name="m",
            model_version="v",
            dataset_version="1",
            split="test",
            purpose="final",
            config_sha256="a" * 64,
            config_key="b" * 64,
            method_key="c" * 64,
            split_sha256="d" * 64,
            commit="e" * 40,
            dirty=None,
            data_version=register_frozen().version,
            selected_by=small_run(register_frozen()),
        )
    assert violated_constraint(refused.value) == "ck_experimentrun_final"


def test_another_organizations_final_never_blocks_this_ones(
    checkout: Checkout, org: Organization
) -> None:
    """Final runs are counted per owner: a tenant's first look at the project's test
    split leaves the next tenant's, and the project's, alone."""
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    loaded = load_config(config, repo_root=checkout.root)
    other = create_organization(
        name="Elsewhere",
        slug="elsewhere",
        owner=User.objects.create_user(email="outsider@example.com", password=None),
    )

    for owner in (org, other, None):
        val = record_run(_new(config=loaded), owner=owner)
        test = _new(split="test", purpose="final", config=loaded, selected_by=val)
        assert record_run(test, owner=owner).org == owner
    assert ExperimentRun.objects.filter(purpose="final").count() == 3


class _Shifted(BaselineScorer):
    """The baseline, scoring every text 0.9: a reproduction that no longer matches."""

    def score(self, text: str) -> ScoreResult:
        return ScoreResult(score=0.9, verdict="shifted")


def test_a_reproduction_records_a_match_and_a_mismatch(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    _run(config, "--final")
    final = ExperimentRun.objects.get(purpose="final")

    output = _run(config, "--final")
    match = ExperimentRun.objects.get(purpose="reproduction")
    assert (match.reproduced, match.selected_by_id) == (True, final.selected_by_id)
    assert match.config_key == final.config_key and match.rows == final.rows
    assert "reproduced" in output

    monkeypatch.setattr(registry, "get_scorer", lambda name, style=None: _Shifted())
    out = StringIO()
    with pytest.raises(CommandError, match="differ from what they reproduce"):
        call_command("run_experiment", str(config), "--final", stdout=out)
    mismatch = ExperimentRun.objects.filter(purpose="reproduction").latest("created_at")
    assert mismatch.reproduced is False and mismatch.pk != match.pk
    assert f"its rows differ from final run {final.pk}" in out.getvalue()
    assert ExperimentRun.objects.filter(purpose="final").count() == 1


def test_only_a_reproduction_records_whether_it_matched() -> None:
    with pytest.raises(RunRefusedError, match="only a reproduction records"):
        record_run(_new(reproduced=True))
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        ExperimentRun.objects.create(
            name="raw", model_name="m", model_version="v", dataset_version="1", reproduced=True
        )
    assert violated_constraint(refused.value) == "ck_experimentrun_reproduced"


def test_a_run_reads_the_content_its_dataset_version_holds() -> None:
    """Recorded now or imported, a run whose checksum is not its version's is refused:
    it read other bytes than the registry vouches for."""
    data = register_frozen()

    with pytest.raises(RunRefusedError, match="read other content than"):
        record_run(_new(data=DataUsed(data.version, "0" * 64)))
    assert not ExperimentRun.objects.exists()


def test_eval_refuses_the_test_split() -> None:
    with pytest.raises(CommandError, match="run_experiment <config> --final"):
        call_command("eval", "--split", "test", "--models", "baseline", stdout=StringIO())
    assert not ExperimentRun.objects.exists()


def test_each_purpose_keeps_its_shape(checkout: Checkout) -> None:
    """The service's rules for what a selection, a final and a reproduction may name."""
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    loaded = load_config(config, repo_root=checkout.root)
    adhoc = small_run(register_frozen())

    with pytest.raises(RunRefusedError, match="follows no other run"):
        record_run(_new(selected_by=adhoc))
    with pytest.raises(RunRefusedError, match="read the test split"):
        record_run(_new(purpose="final", config=loaded))
    with pytest.raises(RunRefusedError, match="there is none"):
        record_run(_new(split="test", purpose="reproduction", config=loaded, reproduced=True))
    with pytest.raises(RunRefusedError, match="at least one item"):
        record_run(_new(rows=[]))

    _run(config, "--final")
    final = ExperimentRun.objects.get(purpose="final")
    repeat = _new(
        name="bench",
        split="test",
        purpose="reproduction",
        config=loaded,
        selected_by=final.selected_by,
    )
    with pytest.raises(RunRefusedError, match="records whether it matched"):
        record_run(repeat)


def test_a_final_run_that_loses_a_race_is_refused_by_the_index(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two final runs that both pass the check: the second insert meets a partial
    unique index, and the service answers as its check would have."""
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    _run(config, "--final")
    final = ExperimentRun.objects.get(purpose="final")
    monkeypatch.setattr(selectors, "final_run", lambda *args, **kwargs: None)
    monkeypatch.setattr(selectors, "final_for_items", lambda *args, **kwargs: None)

    with pytest.raises(FinalRunExistsError, match="committed first"):
        record_run(
            _new(
                name="bench",
                split="test",
                purpose="final",
                config=load_config(config, repo_root=checkout.root),
                selected_by=final.selected_by,
            )
        )
    assert ExperimentRun.objects.filter(purpose="final").count() == 1


def test_a_threshold_config_that_names_a_test_run_is_refused(checkout: Checkout) -> None:
    """A threshold is chosen on a val run's rows (ADR-0033): a config that names a test
    run is refused before anything is recorded, and the service refuses such a run
    whoever records it."""
    config = checkout.config("bench", entry("baseline", "val"), entry("baseline", "test"))
    checkout.commit()
    _run(config, "--final")
    looked = ExperimentRun.objects.get(purpose="final")
    thresholds = checkout.write(
        "experiments/h2/pick.toml",
        HEADER.format(name="pick").replace("seed = 3", 'kind = "threshold"\nseed = 3')
        + f'\n[[runs]]\nmodel = "baseline"\nsplit = "val"\nsource_run = "{looked.pk}"\n',
    )
    checkout.commit("a threshold config")

    with pytest.raises(CommandError, match="never a test run"):
        _run(thresholds)
    assert not ExperimentRun.objects.filter(kind="threshold").exists()

    sync_registry()
    baseline = ModelVersion.objects.owned_by(None).get(name="baseline")
    with pytest.raises(SplitGuardError, match="never a test run"):
        record_run(selection_new(looked, baseline))
    assert not ExperimentRun.objects.filter(kind="threshold").exists()
