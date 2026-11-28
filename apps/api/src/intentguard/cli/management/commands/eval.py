"""Score train or val of the frozen benchmark exactly as the worker would, for ad-hoc
looks while choosing a configuration.

    manage.py eval --split val --models baseline,zeroshot --styles direct --save

The test split is read only by `manage.py run_experiment <config> --final`
(ADR-0028), so `--split test` is refused here. `--save` records a selection run with
its dataset version (registered on demand), commit and environment; it has no config
file, so it can never be a final run. A model whose files are not cached is skipped
unless `--download` lets it fetch them: nothing reaches the network unasked.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import CommandError, CommandParser

from intentguard.cli.paths import repo_root
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.datasets.services import register_files, source_path_of
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.research import TEST_SPLIT, RunPurpose
from intentguard.experiments.provenance import (
    GitState,
    NotACheckoutError,
    environment,
    git_state,
)
from intentguard.experiments.services import DataUsed, NewRun, ScorerIdentity, record_run
from intentguard.modelregistry.services import registered_version
from intentguard.scoring import registry
from intentguard.scoring.benchmark import BOOTSTRAP_SEED, SPLITS, Record, Row, metrics
from intentguard.scoring.dataset_files import (
    FROZEN_NAME,
    INTENT,
    DatasetFileError,
    FileDataset,
    read_folder,
)
from intentguard.scoring.protocol import ScorerError

TEST_REFUSED = (
    "The test split is read only by `manage.py run_experiment <config> --final` "
    "(ADR-0028); eval scores train and val"
)


class Command(ScopedCommand):
    help = "Evaluate scorers on train or val of the frozen synthetic benchmark"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--split", default="val", choices=SPLITS)
        parser.add_argument("--models", default="baseline,zeroshot", help="comma-separated names")
        parser.add_argument(
            "--styles", default="direct", help="comma-separated prompt styles (models with styles)"
        )
        parser.add_argument("--threshold", type=float, default=0.5)
        parser.add_argument("--review-low", type=float, default=0.4)
        parser.add_argument("--review-high", type=float, default=0.6)
        parser.add_argument("--save", action="store_true", help="record a selection run per config")
        parser.add_argument("--name", default="benchmark")
        parser.add_argument(
            "--download", action="store_true", help="fetch a model's pinned files if not cached"
        )

    def handle(self, *args: Any, **options: Any) -> None:
        split = options["split"]
        if split == TEST_SPLIT:
            raise CommandError(TEST_REFUSED)
        root = Path(settings.DATASETS_DIR)
        try:
            files = read_folder(root)
            if files.task != INTENT:
                raise CommandError(
                    f"{root} holds a multichannel dataset version: only a fusion config reads one"
                )
            params = PolicyParams(
                threshold=options["threshold"],
                review_low=options["review_low"],
                review_high=options["review_high"],
            )
        except (DatasetFileError, ValueError) as exc:
            raise CommandError(str(exc)) from None
        chosen = files.records(split, purpose=RunPurpose.SELECTION)
        if not chosen:
            raise CommandError(f"The {split} split of {root} holds no item")
        self.stdout.write(f"split={split} n={len(chosen)} (frozen manifest v{files.version})")
        saving = _Saving(files, root) if options["save"] else None
        models = [m.strip() for m in options["models"].split(",") if m.strip()]
        styles = [s.strip() for s in options["styles"].split(",") if s.strip()]
        for name in models:
            try:
                spec = registry.spec_for(name)
            except ValueError as exc:
                raise CommandError(str(exc)) from None
            for style in styles if spec.prompt_styles else [None]:
                self._run_one(
                    name=name,
                    style=style,
                    chosen=chosen,
                    params=params,
                    saving=saving,
                    options=options,
                )

    def _run_one(
        self,
        *,
        name: str,
        style: str | None,
        chosen: list[Record],
        params: PolicyParams,
        saving: _Saving | None,
        options: dict[str, Any],
    ) -> None:
        from intentguard.scoring.benchmark import evaluate

        tag = f"{name}/{style}" if style else name
        if not options["download"] and not registry.cached(name):
            self.stderr.write(
                f"- {tag}: SKIPPED (its files are not cached; --download fetches them)"
            )
            return
        try:
            scorer = registry.get_scorer(name, style)
            started = time.perf_counter()
            rows: list[Row] = evaluate(chosen, scorer, params)
        except (ScorerError, ValueError, OSError) as exc:
            self.stderr.write(f"- {tag}: SKIPPED ({type(exc).__name__}: {exc})")
            return
        duration_ms = round((time.perf_counter() - started) * 1000)
        self._report(tag, scorer.version, metrics(rows))
        if saving is not None:
            run = record_run(
                NewRun(
                    name=options["name"],
                    purpose=RunPurpose.SELECTION,
                    split=options["split"],
                    scorer=ScorerIdentity(scorer.name, scorer.version, scorer.prompt_style),
                    params=params,
                    rows=rows,
                    data=saving.data(),
                    seed=BOOTSTRAP_SEED,
                    duration_ms=duration_ms,
                    git=saving.git,
                    environment=saving.environment,
                    registered_model=registered_version(None, scorer.name, scorer.version),
                )
            )
            self.stdout.write(self.style.SUCCESS(f"saved experiment run {run.pk}"))

    def _report(self, tag: str, version: str, m: dict[str, object]) -> None:
        self.stdout.write(f"\n== {tag} ({version}) ==")
        self.stdout.write(
            f"acc={m['accuracy']} macroF1={m['macro_f1']} false_stop={m['false_stop']} "
            f"false_continue={m['false_continue']} review={m['review_rate']}"
        )
        intervals = m["intervals"]
        assert isinstance(intervals, dict)  # noqa: S101 - metrics() shape is tested
        self.stdout.write(
            "95% intervals: "
            + " ".join(
                f"{name}=[{figure['low']}, {figure['high']}]"
                for name, figure in intervals.items()
                if isinstance(figure, dict)
            )
        )
        by_scenario = m["by_scenario"]
        assert isinstance(by_scenario, dict)  # noqa: S101 - metrics() shape is tested
        self.stdout.write("scenario: " + " ".join(f"{k}={v}" for k, v in by_scenario.items()))
        errors = m["errors"]
        assert isinstance(errors, list)  # noqa: S101
        for line in errors:
            self.stdout.write(f"  MISS {line}")


class _Saving:
    """What every saved run of one invocation shares: the commit, the environment and
    the benchmark's registered version, registered on demand at the first save."""

    def __init__(self, files: FileDataset, root: Path) -> None:
        self._files = files
        self._root = root
        self._data: DataUsed | None = None
        self.git: GitState | None
        try:
            self.git = git_state(repo_root())
        except NotACheckoutError:
            self.git = None
        self.environment = environment(repo_root())

    def data(self) -> DataUsed:
        if self._data is None:
            try:
                registration = register_files(
                    files=self._files,
                    name=FROZEN_NAME,
                    source_path=source_path_of(self._root, repo_root()),
                )
            except DomainError as exc:
                raise CommandError(str(exc)) from None
            self._data = DataUsed(registration.version, self._files.content_sha256)
        return self._data
