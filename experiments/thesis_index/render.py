"""The tables of the report, and the README's table of verdicts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .model import PROVISIONAL, Export, Row, fixed
from .summaries import hypothesis
from .tracks import Track

HEAD = ("Key", "Number", "Value", "95% interval", "n", "Verdict", "Run(s)", "Config(s)")
HEAD += ("Dataset", "Commit(s)")
REPORT_PAGE = "../docs/benchmark-results.md#"
THESIS_LINK = REPORT_PAGE + "2026-11-23-thesis-numbers-every-number-the-thesis-cites"
REPORT_LINKS = {
    "h1": REPORT_PAGE
    + "2026-11-22-h1-a-model-trained-on-labelled-calls-against-the-baseline-and-zero-shot",
    "h2": REPORT_PAGE
    + "2026-11-22-h2-a-threshold-chosen-for-expected-loss-against-one-chosen-for-accuracy",
    "h3": REPORT_PAGE
    + "2026-11-23-h3-weights-chosen-on-val-and-a-learned-fusion-against-the-plain-average"
    + "-of-the-channels",
}
EMPTY_TRACK = (
    "No row yet: this track's runs are not recorded. Its row builder in "
    "`experiments/thesis_index/` renders them here once they are."
)


def _dataset_cell(row: Row) -> str:
    cell = f"`{row.dataset}` v{row.version}"
    if row.provisional:
        cell += f" {PROVISIONAL}"
    if row.trained_on:
        cell += f"; model trained on `{row.trained_on}` {PROVISIONAL}"
    return cell


def _verdict_cell(row: Row) -> str:
    if not row.verdict:
        return ""
    return f"**{row.verdict}**" + (f" {PROVISIONAL}" if row.provisional else "")


def cells(row: Row, runs: Mapping[str, Export]) -> list[str]:
    value = fixed(row.value, row.digits)
    if row.k is not None:
        value += f" ({row.k}/{row.n})"
    interval = ""
    if row.low is not None and row.high is not None:
        interval = f"[{fixed(row.low, row.digits)}, {fixed(row.high, row.digits)}]"
    configs: list[str] = []
    for ref in row.refs:
        path = runs[ref.run]["config_path"]
        if path not in configs:
            configs.append(path)
    return [
        f"`{row.key}`",
        row.number,
        value,
        interval,
        str(row.n),
        _verdict_cell(row),
        "<br>".join(f"`{ref.run}` ({ref.purpose})" for ref in row.refs),
        "<br>".join(f"`{path}`" for path in configs),
        _dataset_cell(row),
        "<br>".join(f"`{runs[ref.run]['commit'][:9]}`" for ref in row.refs),
    ]


def _table(rows: Sequence[Row], runs: Mapping[str, Export]) -> list[str]:
    lines = ["| " + " | ".join(HEAD) + " |", "|" + "---|" * len(HEAD)]
    lines += ["| " + " | ".join(cells(row, runs)) + " |" for row in rows]
    return lines


def markdown(built: Sequence[tuple[Track, list[Row]]], runs: Mapping[str, Export]) -> str:
    lines: list[str] = []
    for track, rows in built:
        lines += [f"### {track.title}", "", track.lead, ""]
        lines += [*_table(rows, runs), ""] if rows else [EMPTY_TRACK, ""]
    return "\n".join(lines)


def _verdicts_cell(summary: Mapping[str, object]) -> str:
    verdicts = []
    for analysis in summary["analyses"]:  # type: ignore[attr-defined]
        mark = f" {PROVISIONAL}" if analysis["provisional"] else ""
        tally = (
            f"{analysis['supported']} supported, {analysis['inconclusive']} inconclusive, "
            f"{analysis['not_supported']} not supported"
        )
        verdicts.append(
            f"`{analysis['dataset']}` v{analysis['dataset_version']}{mark}: "
            f"**{analysis['verdict']}**{mark} ({tally})"
        )
    return "<br>".join(verdicts)


def readme_verdicts(built: Sequence[tuple[Track, list[Row]]], runs: Mapping[str, Export]) -> str:
    """The README's table of verdicts, one row per hypothesis, from the summaries."""
    lines = [
        "| Hypothesis | Primary figure | Verdict, by dataset version | Report |",
        "|---|---|---|---|",
    ]
    for track, rows in built:
        summary = hypothesis(track.id, rows, runs)
        if summary is None:
            lines.append(
                f"| {track.title.split(' (')[0]} | per-style accuracy and macro F1 | "
                "exploratory: no verdict, no hypothesis rests on it | "
                f"[Thesis numbers]({THESIS_LINK}) |"
            )
            continue
        lines.append(
            f"| {summary['id']}: {summary['title']} | {summary['metric']} | "
            f"{_verdicts_cell(summary)} | [{summary['id']}]({REPORT_LINKS[track.id]}) |"
        )
    return "\n".join(lines) + "\n"
