"""The thesis-number index (slice 4.12): every number the thesis cites, from the run exports.

    uv run --project apps/api python experiments/thesis_numbers.py --markdown  # the tables
    uv run --project apps/api python experiments/thesis_numbers.py --check    # fail on a difference
    uv run --project apps/api python experiments/thesis_numbers.py --write    # refresh the files

The work is in the `thesis_index` package beside this file; its docstring says what it
renders and what it leaves out.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from thesis_index import main

if __name__ == "__main__":
    raise SystemExit(main())
