"""The thesis-number index: every number the thesis cites, as a row of a table whose
value, interval and `n` come from a committed run export (slice 4.12, EC1, EC4).

    uv run --project apps/api python experiments/thesis_numbers.py --markdown  # the tables
    uv run --project apps/api python experiments/thesis_numbers.py --check    # fail on a difference
    uv run --project apps/api python experiments/thesis_numbers.py --write    # refresh the files

It reads every run export under `experiments/*/results/` and renders:

- the tables between the markers of "Thesis numbers" in `docs/benchmark-results.md`: one
  row per number, with its value, 95% interval (by the method each track's runs record) and
  `n`, its verdict where it has one, the run(s) it comes from, their config paths, its dataset
  version (marked provisional where it is, or where the model trained on one that is) and the
  commits of the runs;
- the table of verdicts in `experiments/README.md` (between its markers);
- the hypotheses' summary files (`apps/api/src/intentguard/experiments/hypotheses/*.toml`),
  which `/experiments` shows: per hypothesis and analysis, the verdicts, the primary metric
  with its interval and the runs. They live in the API package because the image carries no
  `experiments/` folder (`.dockerignore`).

No number is typed here. H1's figures are H1's `compare.build` over the exports (the
protocol's own derivations: the figures a run does not record, the paired bootstraps);
H2's and H3's are read from the final runs' threshold and fusion blocks. Which figure each
row holds, and where it is read from, is in the row builders below, and
`tests/unit/test_thesis_numbers_index.py` reads each row's figure from its export again, by its
own route, and refuses any difference at the printed precision.

Scope. Indexed: every test figure the protocols list for H1 (macro F1 and polite-deflection
accuracy as primary; accuracy, false stops, review rate and accuracy on unguarded items
beside them), its comparisons, the transfer check and the calibrations; for H2 the primary
analysis at every cost ratio (the paired loss difference, each policy's test loss); for H3
each method's test loss, action accuracy and UNCERTAIN rows forced, and the two paired
differences; for the Hinglish track each model's accuracy and macro F1 on the `wts-hinglish` test
split, overall and in each style cell of at least 10 items (a smaller cell is too few to compare).
Not indexed: selection (val) figures, H2's extension and analytic rows and H3's
per-pattern rows, which the hypotheses' sections tabulate and their own tests hold to the
exports. A thesis that cites a number outside the index adds its builder here first.

Like every script here it imports `intentguard.scoring` only (through H1's and the Hinglish
track's `compare.py`), runs without Django or a database, and reads no text: the exports hold
ids, labels and scores.

Layout. `experiments/thesis_numbers.py` is the entry point; this package holds `model` (a row
and the exports), a module per track (`h1`, `h2`, `h3` and `hinglish`, the exploratory
Hinglish track's, which has no hypothesis and so no verdict), `tracks`, `render` (the tables),
`summaries` (the hypotheses' files) and `files` (what is written where).
"""

from __future__ import annotations

from .cli import main
from .files import (
    README,
    README_BEGIN,
    README_END,
    README_HEADING,
    REPORT,
    block_of,
    changes,
    write_all,
)
from .model import IndexingError, Row, load_exports
from .render import markdown, readme_verdicts
from .summaries import HYPOTHESES, hypothesis, hypothesis_files
from .tracks import Track, build_all, tracks

__all__ = [
    "HYPOTHESES",
    "README",
    "README_BEGIN",
    "README_END",
    "README_HEADING",
    "REPORT",
    "IndexingError",
    "Row",
    "Track",
    "block_of",
    "build_all",
    "changes",
    "hypothesis",
    "hypothesis_files",
    "load_exports",
    "main",
    "markdown",
    "readme_verdicts",
    "tracks",
    "write_all",
]
