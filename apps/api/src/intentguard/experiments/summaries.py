"""The hypotheses' summaries (slice 4.12): per hypothesis and analysis the verdicts as the
protocol reads them, each with its figure, interval, `n` and the runs behind it.

They are committed data, one file per hypothesis in `hypotheses/`, written by
`experiments/thesis_numbers.py` from the run exports and checked against them by
`tests/unit/test_thesis_numbers_index.py`: nothing here is typed by hand. They live in the
package because the image carries no `experiments/` folder (`.dockerignore`). The same
rows for every organization: they describe the project's runs, never a tenant's.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).with_name("hypotheses")
VERDICTS = ("supported", "not supported", "inconclusive")
OVERALL = (*VERDICTS, "mixed")


class SummaryError(ValueError):
    """A summary file that does not hold what the page shows."""


@dataclass(frozen=True, slots=True)
class RunLink:
    id: str
    purpose: str
    model: str
    commit: str


@dataclass(frozen=True, slots=True)
class ResultSummary:
    key: str
    label: str
    verdict: str
    estimate: float
    low: float
    high: float
    n: int
    runs: tuple[RunLink, ...]


@dataclass(frozen=True, slots=True)
class AnalysisSummary:
    dataset: str
    dataset_version: str
    provisional: bool
    verdict: str
    supported: int
    not_supported: int
    inconclusive: int
    results: tuple[ResultSummary, ...]


@dataclass(frozen=True, slots=True)
class HypothesisSummary:
    id: str
    title: str
    question: str
    metric: str
    protocol: str
    analyses: tuple[AnalysisSummary, ...]


def _run(data: dict[str, Any]) -> RunLink:
    return RunLink(data["id"], data["purpose"], data["model"], data["commit"])


def _result(data: dict[str, Any]) -> ResultSummary:
    if data["verdict"] not in VERDICTS:
        raise SummaryError(f"{data['key']}: unknown verdict {data['verdict']!r}")
    return ResultSummary(
        key=data["key"],
        label=data["label"],
        verdict=data["verdict"],
        estimate=data["estimate"],
        low=data["low"],
        high=data["high"],
        n=data["n"],
        runs=tuple(_run(run) for run in data["runs"]),
    )


def _analysis(data: dict[str, Any]) -> AnalysisSummary:
    results = tuple(_result(result) for result in data["results"])
    counted = {verdict: sum(1 for r in results if r.verdict == verdict) for verdict in VERDICTS}
    stated = (data["supported"], data["not_supported"], data["inconclusive"])
    if stated != (counted["supported"], counted["not supported"], counted["inconclusive"]):
        raise SummaryError(f"{data['dataset']}: the tally is not its results'")
    if data["verdict"] not in OVERALL:
        raise SummaryError(f"{data['dataset']}: unknown verdict {data['verdict']!r}")
    return AnalysisSummary(
        dataset=data["dataset"],
        dataset_version=data["dataset_version"],
        provisional=data["provisional"],
        verdict=data["verdict"],
        supported=data["supported"],
        not_supported=data["not_supported"],
        inconclusive=data["inconclusive"],
        results=results,
    )


def parse(text: str, *, source: str) -> HypothesisSummary:
    """One summary file's content, refused when it is not what the page reads."""
    try:
        data = tomllib.loads(text)
        return HypothesisSummary(
            id=data["id"],
            title=data["title"],
            question=data["question"],
            metric=data["metric"],
            protocol=data["protocol"],
            analyses=tuple(_analysis(analysis) for analysis in data["analyses"]),
        )
    except (tomllib.TOMLDecodeError, KeyError, TypeError) as exc:
        raise SummaryError(f"{source}: {type(exc).__name__}") from None


@cache
def load(folder: Path = FOLDER) -> tuple[HypothesisSummary, ...]:
    """Every summary under `folder`, in the order of their ids (H1, H2, H3, then any
    track added later)."""
    found = [
        parse(path.read_text(encoding="utf-8"), source=path.name)
        for path in sorted(folder.glob("*.toml"))
    ]
    return tuple(sorted(found, key=lambda summary: summary.id))
