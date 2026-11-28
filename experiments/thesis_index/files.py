"""The files the index writes: the blocks of the report and of the README, and the summaries."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .model import EXPERIMENTS, REPO, IndexingError, Row
from .render import markdown, readme_verdicts
from .summaries import HYPOTHESES, hypothesis_files
from .tracks import Track

REPORT = REPO / "docs" / "benchmark-results.md"
README = EXPERIMENTS / "README.md"
BEGIN = "<!-- thesis-numbers:begin (generated: experiments/thesis_numbers.py --markdown) -->\n"
END = "<!-- thesis-numbers:end -->"
HEADING = "## 2026-11-23, Thesis numbers"
README_HEADING = "## Hypotheses"
README_BEGIN = "<!-- verdicts:begin (generated: experiments/thesis_numbers.py --readme) -->\n"
README_END = "<!-- verdicts:end -->"

Built = Sequence[tuple[Track, list[Row]]]
Runs = Mapping[str, Any]


def block_of(text: str, heading: str, begin: str, end: str) -> tuple[int, int]:
    """The offsets of a generated block: after its begin marker, and at its end marker,
    the markers following `heading`."""
    place = text.index(heading)
    start = text.find(begin, place)
    if start == -1:
        raise IndexingError(f"{heading!r} holds no block that begins {begin.strip()!r}")
    return start + len(begin), text.index(end, start)


def rendered(text: str, generated: str, heading: str, begin: str, end: str) -> str:
    """`text` with the block after `heading` replaced by `generated`."""
    start, stop = block_of(text, heading, begin, end)
    return text[:start] + generated + text[stop:]


def _report_text(text: str, built: Built, runs: Runs) -> str:
    return rendered(text, markdown(built, runs), HEADING, BEGIN, END)


def _readme_text(text: str, built: Built, runs: Runs) -> str:
    generated = readme_verdicts(built, runs)
    return rendered(text, generated, README_HEADING, README_BEGIN, README_END)


def changes(built: Built, runs: Runs) -> list[str]:
    """The files that are not what the exports give."""
    differing = []
    for path, wanted in ((REPORT, _report_text), (README, _readme_text)):
        text = path.read_text(encoding="utf-8")
        if wanted(text, built, runs) != text:
            differing.append(str(path.relative_to(REPO)))
    for path, content in hypothesis_files(built, runs).items():
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            differing.append(str(path.relative_to(REPO)))
    return differing


def write_all(built: Built, runs: Runs) -> None:
    for path, wanted in ((REPORT, _report_text), (README, _readme_text)):
        path.write_text(wanted(path.read_text(encoding="utf-8"), built, runs), encoding="utf-8")
    HYPOTHESES.mkdir(parents=True, exist_ok=True)
    for path, content in hypothesis_files(built, runs).items():
        path.write_text(content, encoding="utf-8")
