"""`manage.py eval`: ad-hoc scoring of train and val (ADR-0028). It defaults to val,
refuses the test split (`test_test_split_guard.py`), and saves selection runs that
name their dataset version and commit but no config, so none can become final."""

from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from intentguard.datasets.models import DatasetVersion
from intentguard.experiments.models import ExperimentRun
from intentguard.scoring import artifacts

pytestmark = pytest.mark.django_db


def test_eval_scores_the_baseline_and_records_a_run() -> None:
    out = StringIO()
    call_command("eval", "--split", "val", "--models", "baseline", "--save", stdout=out)
    text = out.getvalue()
    assert "split=val n=17" in text and "== baseline (baseline-tfidf-lr-v1) ==" in text
    assert "95% intervals: accuracy=[" in text
    run = ExperimentRun.objects.get()
    assert run.model_name == "baseline" and run.split == "val" and run.dataset_version == "1"
    assert set(run.metrics) >= {"accuracy", "macro_f1", "false_stop", "review_rate"}
    assert len(run.rows) == 17 and run.params["threshold"] == 0.5
    # Provenance: a selection run of the registered benchmark, without a config file.
    version = DatasetVersion.objects.get()
    assert (run.kind, run.purpose, run.org_id) == ("eval", "selection", None)
    assert (run.data_version, run.data_sha256) == (version, version.content_sha256)
    assert (version.dataset.name, version.version) == ("wts-synthetic", 1)
    assert (run.config_path, run.config_sha256) == ("", "")
    assert len(run.config_key) == 64 and run.registered_model is not None
    assert run.seed == 0 and run.environment["device"] == "cpu"
    # The repository's code trees at HEAD, so a number names the code that made it.
    fingerprint = run.environment["code_fingerprint"]
    assert set(fingerprint) == {
        "apps/api/src/intentguard/scoring",
        "apps/api/src/intentguard/domain",
    }
    assert all(len(tree) == 40 for tree in fingerprint.values())


def test_eval_defaults_to_val_and_saves_nothing_unless_asked() -> None:
    out = StringIO()
    call_command("eval", "--models", "baseline", stdout=out)

    assert "split=val n=17" in out.getvalue()
    assert not ExperimentRun.objects.exists() and not DatasetVersion.objects.exists()


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Offline with an empty cache. The hub client reads HF_HUB_OFFLINE once, when it is
    first imported, and an earlier test may have imported it: the flag it checks before
    each request is set too, so no test here downloads the model."""
    from huggingface_hub import constants

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", True)
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path)


def _eval_zeroshot(*extra: str) -> str:
    err = StringIO()
    call_command(
        "eval",
        "--models",
        "zeroshot",
        "--styles",
        "direct",
        *extra,
        stdout=StringIO(),
        stderr=err,
    )
    return err.getvalue()


@pytest.mark.usefixtures("offline")
def test_eval_skips_a_model_whose_files_are_not_cached() -> None:
    """Nothing reaches the network unasked: an uncached model is skipped at once."""
    assert "zeroshot/direct: SKIPPED (its files are not cached" in _eval_zeroshot()
    assert ExperimentRun.objects.count() == 0


@pytest.mark.usefixtures("offline")
def test_eval_fetches_a_model_only_with_download() -> None:
    """Asked to fetch, the hub client tries (and here, offline, fails): still skipped."""
    errors = _eval_zeroshot("--download")

    assert "zeroshot/direct: SKIPPED (" in errors and "not cached" not in errors
    assert ExperimentRun.objects.count() == 0


def test_eval_names_an_unknown_model_clearly() -> None:
    with pytest.raises(CommandError, match="Unknown model 'gpt'"):
        call_command("eval", "--models", "gpt", stdout=StringIO())
