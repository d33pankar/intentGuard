"""What a run records about where it ran (ADR-0028): which changed paths make a tree
dirty, which inputs count as committed, the code fingerprint, and the environment."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from intentguard.experiments.provenance import (
    CODE_TREES,
    changed_paths,
    code_fingerprint,
    environment,
    git_state,
    is_run_output,
    uncommitted,
)
from support.research import REPO, make_checkout

RUN_ID = "0192f0c4-7e5a-7d2b-9c1e-3a4b5c6d7e8f"


def test_porcelain_paths_include_both_names_of_a_rename() -> None:
    porcelain = " M apps/api/x.py\0R  new.py\0old.py\0?? experiments/h1/results/a.json\0"

    assert changed_paths(porcelain) == [
        "apps/api/x.py",
        "new.py",
        "old.py",
        "experiments/h1/results/a.json",
    ]
    assert changed_paths("") == []


@pytest.mark.parametrize(
    ("path", "output"),
    [
        (f"experiments/benchmark/results/{RUN_ID}.json", True),
        ("experiments/benchmark/results/0192.json", False),  # not a run id
        (f"experiments/benchmark/results/{RUN_ID}.toml", False),
        ("experiments/benchmark/results/shadow.toml", False),
        (f"experiments/results/{RUN_ID}.json", False),  # not beside a config
        (f"experiments/h4/local/results/{RUN_ID}.json", False),  # deeper than a config
        ("experiments/benchmark/phase1-parity.toml", False),
        (f"apps/api/results/{RUN_ID}.json", False),
        ("datasets/synthetic/manifest.json", False),
    ],
)
def test_only_a_runs_own_export_leaves_a_tree_clean(path: str, output: bool) -> None:
    assert is_run_output(path) is output


def test_inputs_count_as_committed_when_tracked_and_equal_to_head(tmp_path: Path) -> None:
    checkout = make_checkout(tmp_path)
    checkout.write(".gitignore", "ignored/\n")
    checkout.write("experiments/bench/c.toml", 'name = "c"\n')
    checkout.commit()
    checkout.write("experiments/ignored/d.toml", 'name = "d"\n')
    checkout.write("experiments/bench/new.toml", 'name = "new"\n')
    manifest = checkout.root / "datasets/synthetic/manifest.json"
    manifest.write_text(manifest.read_text() + "\n")

    paths = [
        "experiments/bench/c.toml",
        "experiments/ignored/d.toml",
        "experiments/bench/new.toml",
        "datasets/synthetic/manifest.json",
    ]
    assert uncommitted(checkout.root, paths) == paths[1:]
    # The ignored file leaves the status clean: only the check of the input sees it.
    assert git_state(checkout.root).dirty  # the modified manifest and the new config


def test_a_callers_git_variables_never_redirect_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = make_checkout(tmp_path)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nowhere"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path))

    state = git_state(checkout.root)

    assert re.fullmatch(r"[0-9a-f]{40}", state.commit) and not state.dirty


def test_the_code_fingerprint_names_the_trees_at_head(tmp_path: Path) -> None:
    fingerprint = code_fingerprint(REPO)

    assert set(fingerprint) == set(CODE_TREES)
    assert all(re.fullmatch(r"[0-9a-f]{40}", str(value)) for value in fingerprint.values())
    # A checkout without those trees records them as absent.
    assert set(code_fingerprint(make_checkout(tmp_path).root).values()) == {None}


def test_the_environment_names_python_the_device_and_the_numeric_packages() -> None:
    recorded = environment()

    assert recorded["device"] == "cpu" and recorded["python"]
    packages = recorded["packages"]
    assert isinstance(packages, dict)
    assert {"numpy", "scikit-learn", "intentguard-api"} <= set(packages)
    assert "node" not in recorded and "hostname" not in recorded
    assert recorded["code_fingerprint"] is None  # no checkout named
    with_repo = environment(REPO)["code_fingerprint"]
    assert isinstance(with_repo, dict) and set(with_repo) == set(CODE_TREES)
