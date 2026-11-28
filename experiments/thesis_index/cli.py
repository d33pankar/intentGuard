"""The command line: `experiments/thesis_numbers.py`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable

from .files import changes, write_all
from .render import markdown, readme_verdicts
from .tracks import build_all

DESCRIPTION = "The thesis-number index: every number the thesis cites, from the run exports."


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--markdown", action="store_true", help="print the tables")
    group.add_argument("--readme", action="store_true", help="print the README's verdict table")
    group.add_argument("--check", action="store_true", help="fail when a file differs")
    group.add_argument(
        "--write", action="store_true", help="refresh the report, the README and the summaries"
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    built, runs = build_all()
    if args.markdown:
        sys.stdout.write(markdown(built, runs))
    elif args.readme:
        sys.stdout.write(readme_verdicts(built, runs))
    elif args.check:
        differing = changes(built, runs)
        for name in differing:
            sys.stderr.write(f"{name} is not what the exports give: run --write\n")
        return 1 if differing else 0
    else:
        write_all(built, runs)
    return 0
