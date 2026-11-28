"""Reproducing every committed number (slice 4.12, EC1): `manage.py reproduce`, `just
reproduce`.

The configs come from the committed exports, one source of truth: every export under
`experiments/*/results/` of a run that read the test split (a final run, or the
reproduction of one) names its config, so the configs to repeat are those paths, in the
order of their paths. Each is run as `run_experiment <config> --final` does, through
`run_config`, so the test split is read by the same reader and guard (a reproduction is
allowed to read it, ADR-0028), and each of its test entries is reported on one line:
matched, or what differs. A reproduction records its runs and writes no export unless
asked (`export`): its exports would be new files in the tree, and a tree with exports that
are not committed is refused the next time.

Before anything is scored, for every config, it refuses (and records nothing): a tree with
changes, an export that is not committed as it is, a committed final run that is not in this
database, a config whose file is not the one its runs recorded (`config_sha256`), and a test
entry whose keys in this build are not those of its committed final run. The last is what
makes a first look impossible: a run whose keys differ (a trained model that is not
registered, or whose calibration is not linked to it because its calibrate run was imported
before the model) would be a first look at the test split, a new final run, instead of a
reproduction.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from intentguard.core.errors import ConflictError, DomainError
from intentguard.domain.research import TEST_SPLIT, RunPurpose
from intentguard.experiments import selectors
from intentguard.experiments.configs import ConfigError, load_config
from intentguard.experiments.export_format import ExportError, load
from intentguard.experiments.provenance import NotACheckoutError, git_state, uncommitted
from intentguard.experiments.services.execute import (
    DirtyTreeError,
    Outcome,
    PlannedTest,
    planned_tests,
    run_config,
)
from intentguard.scoring.dataset_files import DatasetFileError

MATCHED = "matched"
DIFFERS = "DIFFERS"
FAILED = "FAILED"
SKIPPED = "SKIPPED"
FIRST_LOOK = "FIRST LOOK"


class ReproductionRefusedError(ConflictError):
    code = "reproduction_refused"
    title = "The runs cannot be reproduced here"


@dataclass(frozen=True, slots=True)
class CommittedRun:
    """A committed export of a run that read the test split."""

    run_id: uuid.UUID
    purpose: str
    config_path: str
    config_sha256: str
    config_key: str
    method_key: str
    export: str  # relative to the repository


@dataclass(frozen=True, slots=True)
class Reproduction:
    """One line of the report."""

    config: str
    tag: str
    status: str
    detail: str = ""
    run_id: uuid.UUID | None = None
    repeats: uuid.UUID | None = None

    @property
    def matched(self) -> bool:
        return self.status == MATCHED

    @property
    def text(self) -> str:
        parts = [f"{self.status:<10}", self.config]
        if self.tag:
            parts.append(self.tag)
        if self.run_id is not None:
            parts.append(f"run {self.run_id}")
        if self.repeats is not None:
            parts.append(f"repeats {self.repeats}")
        line = "  ".join(parts)
        return f"{line}: {self.detail}" if self.detail else line


def committed_test_runs(repo_root: Path) -> list[CommittedRun]:
    """Every export under `experiments/*/results/` of a run that read the test split and
    names its config, oldest path first."""
    found: list[CommittedRun] = []
    for path in sorted((repo_root / "experiments").glob("*/results/*.json")):
        try:
            export = load(path.read_bytes(), source=str(path))
        except (ExportError, OSError) as exc:
            raise ReproductionRefusedError(str(exc)) from None
        if export is None or export.run.split != TEST_SPLIT or not export.run.config_path:
            continue
        run = export.run
        found.append(
            CommittedRun(
                run.id,
                run.purpose,
                run.config_path,
                run.config_sha256,
                run.config_key,
                run.method_key,
                path.relative_to(repo_root).as_posix(),
            )
        )
    return found


def configs_to_repeat(repo_root: Path) -> dict[str, list[CommittedRun]]:
    """The committed test runs of each config, the configs in the order of their paths:
    the fixed order the configs are repeated in."""
    by_config: dict[str, list[CommittedRun]] = {}
    for item in committed_test_runs(repo_root):
        by_config.setdefault(item.config_path, []).append(item)
    return dict(sorted(by_config.items()))


def _check_tree(repo_root: Path, committed: dict[str, list[CommittedRun]]) -> list[CommittedRun]:
    """The tree is clean, and every committed export it reads is committed as it is."""
    try:
        if git_state(repo_root).dirty:
            msg = "The tree has changes: commit them first (a reproduction runs on a clean tree)"
            raise DirtyTreeError(msg)
        runs = [run for group in committed.values() for run in group]
        if not runs:
            msg = "No committed export read the test split: there is nothing to reproduce"
            raise ReproductionRefusedError(msg)
        if changed := uncommitted(repo_root, [run.export for run in runs]):
            msg = f"Commit these exports as they are first: {', '.join(changed)}"
            raise DirtyTreeError(msg)
    except NotACheckoutError as exc:
        raise ReproductionRefusedError(str(exc)) from None
    return runs


def _check_database(runs: list[CommittedRun]) -> None:
    finals = [run.run_id for run in runs if run.purpose == RunPurpose.FINAL]
    present = selectors.project_final_ids(finals)
    if missing := [run_id for run_id in finals if run_id not in present]:
        msg = (
            f"{len(missing)} committed final run(s) are not in this database, so their configs "
            "would record first looks at the test split, not reproductions: restore the runs "
            'first (`experiments/README.md`, "Reproducing every number")'
        )
        raise ReproductionRefusedError(msg)


FIRST_LOOK_CAUSE = (
    "its keys in this build are not those of its committed final run, so it would record a "
    "first look at the test split, not a reproduction. Likely a trained model that is not "
    "registered, or registered after the calibrate run that fits it was imported (that "
    "calibration is then linked to no model, and the scores are raw): restore the trained "
    "models' train runs, then `model_import`, then the other runs"
)


def _problems_of_config(repo_root: Path, path: str, runs: list[CommittedRun]) -> list[str]:
    """What stops a config from reproducing its committed runs, found without scoring."""
    try:
        loaded = load_config(repo_root / path, repo_root=repo_root)
        if {loaded.sha256} != {run.config_sha256 for run in runs}:
            return [
                f"{path}: its file is not the config its committed runs recorded (config_sha256)"
            ]
        planned = planned_tests(loaded, repo_root=repo_root)
    except (ConfigError, DatasetFileError, NotACheckoutError, DomainError) as exc:
        return [f"{path}: {exc}"]
    known = {(run.config_key, run.method_key) for run in runs}
    problems = []
    for entry in planned:
        if entry.skip:  # reported as skipped when the config runs
            continue
        if reason := _entry_problem(entry, known):
            problems.append(f"{path}: {entry.tag}: {reason}")
    return problems


def _entry_problem(entry: PlannedTest, known: set[tuple[str, str]]) -> str:
    if (entry.keys.config, entry.keys.method) not in known:
        return FIRST_LOOK_CAUSE
    if not entry.final_here:
        return "its final run is not in this database"
    return ""


def _check_configs(repo_root: Path, committed: dict[str, list[CommittedRun]]) -> None:
    """Every config as this build would run it, before any is: nothing is recorded when
    one would record a first look, or cannot be read."""
    problems: list[str] = []
    for path, runs in committed.items():
        problems += _problems_of_config(repo_root, path, runs)
    if problems:
        shown = problems[:12]
        more = [f"... and {len(problems) - len(shown)} more"] if len(problems) > len(shown) else []
        raise ReproductionRefusedError("\n".join([f"{len(problems)} problem(s):", *shown, *more]))


def _selection_line(path: str, outcome: Outcome) -> Reproduction | None:
    """A train or val entry is not a reproduction: it is reported only when it failed."""
    if outcome.failed:
        return Reproduction(path, outcome.tag, FAILED, outcome.failed)
    if outcome.mismatches:
        return Reproduction(path, outcome.tag, DIFFERS, "; ".join(outcome.mismatches))
    return None


def _line(
    path: str, finals: dict[tuple[str, str], uuid.UUID], outcome: Outcome
) -> Reproduction | None:
    """The report's line for an entry's outcome; none for a clean selection entry."""
    if outcome.split != TEST_SPLIT:
        return _selection_line(path, outcome)
    run = outcome.run
    if outcome.skipped:
        return Reproduction(path, outcome.tag, SKIPPED, f"not reproduced: {outcome.skipped}")
    if run is None:
        return Reproduction(path, outcome.tag, FAILED, outcome.failed or "no run was recorded")
    if run.purpose != RunPurpose.REPRODUCTION:
        detail = f"recorded as a {run.purpose} run: no earlier final run to repeat"
        return Reproduction(path, outcome.tag, FIRST_LOOK, detail, run_id=run.pk)
    status = DIFFERS if outcome.mismatches else MATCHED
    repeats = finals.get((run.config_key, run.method_key))
    return Reproduction(path, outcome.tag, status, "; ".join(outcome.mismatches), run.pk, repeats)


def _repeat_config(
    repo_root: Path, path: str, finals: dict[tuple[str, str], uuid.UUID], *, export: bool
) -> list[Reproduction]:
    try:
        loaded = load_config(repo_root / path, repo_root=repo_root)
        outcomes = run_config(loaded, repo_root=repo_root, final=True, export=export)
    except (ConfigError, DatasetFileError, NotACheckoutError, DomainError) as exc:
        return [Reproduction(path, "", FAILED, str(exc))]
    lines = (_line(path, finals, outcome) for outcome in outcomes)
    return [line for line in lines if line is not None]


def reproduce(
    repo_root: Path,
    report: Callable[[Reproduction], None] = lambda _: None,
    *,
    export: bool = False,
) -> list[Reproduction]:
    """Repeat every committed test config as a reproduction, in the order of their paths,
    calling `report` with each line as its config finishes. Refused first, scoring and
    recording nothing, when the tree, the exports, the database or any config is not as
    the module docstring needs. The runs' exports are written only with `export`."""
    committed = configs_to_repeat(repo_root)
    runs = _check_tree(repo_root, committed)
    _check_database(runs)
    _check_configs(repo_root, committed)
    # The final run each reproduction repeats, whichever config recorded it.
    finals = {(r.config_key, r.method_key): r.run_id for r in runs if r.purpose == RunPurpose.FINAL}
    lines: list[Reproduction] = []
    for path in committed:
        for line in _repeat_config(repo_root, path, finals, export=export):
            report(line)
            lines.append(line)
    return lines
