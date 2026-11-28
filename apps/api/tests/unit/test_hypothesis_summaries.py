"""The hypotheses' summary files (slice 4.12) are read strictly: a file that is not what the
Experiments page shows is refused, never shown. Their figures are held to the run exports
by `test_thesis_numbers_index.py`."""

from __future__ import annotations

from pathlib import Path

import pytest

from intentguard.experiments import summaries

GOOD = """\
id = "HX"
title = "t"
question = "q"
metric = "m"
protocol = "experiments/hx/README.md"

[[analyses]]
dataset = "wts-x"
dataset_version = "1"
provisional = true
verdict = "mixed"
supported = 1
not_supported = 0
inconclusive = 1

[[analyses.results]]
key = "hx.a"
label = "a"
verdict = "supported"
estimate = 0.5
low = 0.1
high = 0.9
n = 10

[[analyses.results.runs]]
id = "01a20136-33b1-7618-851b-81f23aea1f1d"
purpose = "final"
model = "baseline"
commit = "abc"

[[analyses.results]]
key = "hx.b"
label = "b"
verdict = "inconclusive"
estimate = 0.0
low = -0.2
high = 0.2
n = 10

[[analyses.results.runs]]
id = "01a20136-33b1-7618-851b-81f23aea1f1d"
purpose = "final"
model = "baseline"
commit = "abc"
"""


def test_the_committed_summaries_load_in_order() -> None:
    loaded = summaries.load()

    assert [summary.id for summary in loaded] == ["H1", "H2", "H3"]
    assert all(analysis.results for summary in loaded for analysis in summary.analyses)


def test_a_summary_file_is_parsed_into_its_analyses_and_results() -> None:
    summary = summaries.parse(GOOD, source="hx.toml")

    (analysis,) = summary.analyses
    assert (analysis.provisional, analysis.verdict, len(analysis.results)) == (True, "mixed", 2)
    assert analysis.results[0].runs[0].purpose == "final"
    assert (analysis.supported, analysis.not_supported, analysis.inconclusive) == (1, 0, 1)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("supported = 1", "supported = 2"),  # a tally that is not its results'
        ('verdict = "inconclusive"\nestimate', 'verdict = "likely"\nestimate'),
        ('verdict = "mixed"', 'verdict = "great"'),
        ('title = "t"\n', ""),  # a missing field
        ("[[analyses.results.runs]]\nid", "[[analyses.results.runs]]\nname"),
        ('id = "HX"', "id = "),  # not TOML
    ],
)
def test_a_summary_that_is_not_what_the_page_shows_is_refused(old: str, new: str) -> None:
    assert old in GOOD

    with pytest.raises(summaries.SummaryError):
        summaries.parse(GOOD.replace(old, new, 1), source="hx.toml")


def test_a_folder_is_read_whole(tmp_path: Path) -> None:
    (tmp_path / "hx.toml").write_text(GOOD)
    (tmp_path / "notes.txt").write_text("not a summary")

    assert [summary.id for summary in summaries.load(tmp_path)] == ["HX"]
