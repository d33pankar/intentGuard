"""CSV and JSONL, read and written the same way by imports and exports.

A table is UTF-8 (a byte-order mark is accepted), with a header naming exactly the
format's columns, at most 10,000 rows and 10 MiB. Errors name the row by its line
in the file, as an editor shows it: the CSV header is line 1. The formula guard:
the writer prefixes a text cell that starts with `=`, `+`, `-`, `@`, a tab or a
carriage return with `'`, so a spreadsheet shows it instead of evaluating it, and
the reader strips that prefix; numbers are never touched.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from intentguard.core.errors import InvalidInputError
from intentguard.domain.cells import guard, unguard

MAX_ROWS = 10_000
MAX_BYTES = 10 * 1024 * 1024
MAX_CELL_CHARS = 10_000
ALLOWED_SUFFIXES = (".csv", ".jsonl")
# A header word that may be repeated in an error: a data row offered as the header
# (a file without one) holds phones, emails and names, which are never echoed.
_COLUMN_LIKE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}")
# The csv module stops at 128 KiB per field; the file cap bounds a cell instead, and
# `MAX_CELL_CHARS` refuses it with the row named.
csv.field_size_limit(MAX_BYTES)


@dataclass(frozen=True, slots=True)
class Row:
    """One data row: its line in the file, and every column's text."""

    number: int
    values: dict[str, str]


def read_table(*, filename: str, data: bytes, columns: Sequence[str]) -> list[Row]:
    """The rows of a `.csv` or `.jsonl` upload, each with every column of the format."""
    name = filename.lower()
    if not name.endswith(ALLOWED_SUFFIXES):
        raise InvalidInputError("Upload a .csv or .jsonl file")
    if len(data) > MAX_BYTES:
        raise InvalidInputError(f"The file exceeds {MAX_BYTES // (1024 * 1024)} MiB")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidInputError("The file is not UTF-8 text") from exc
    rows = _read_jsonl(text, columns) if name.endswith(".jsonl") else _read_csv(text, columns)
    if len(rows) > MAX_ROWS:
        raise InvalidInputError(f"The file has more than {MAX_ROWS:,} rows")
    return rows


def _unknown_phrase(unknown: Sequence[str]) -> str | None:
    """The unknown column names worth repeating (they look like column names), with a
    count of the rest; None when none can be repeated."""
    named = [name for name in unknown if _COLUMN_LIKE.fullmatch(name)]
    hidden = len(unknown) - len(named)
    if not named:
        return None
    return ", ".join(named) + (f", and {hidden} more" if hidden else "")


def _check_header(header: Sequence[str], columns: Sequence[str]) -> None:
    unknown = sorted(set(header) - set(columns))
    if unknown:
        phrase = _unknown_phrase(unknown)
        if phrase is None:
            raise InvalidInputError(
                f"The header has {len(unknown)} unknown column(s); expected: {', '.join(columns)}"
            )
        raise InvalidInputError(f"Unknown column(s): {phrase}")
    missing = [column for column in columns if column not in header]
    if missing:
        raise InvalidInputError(f"Missing column(s): {', '.join(missing)}")


def _check_width(number: int, values: Iterable[str]) -> None:
    if any(len(value) > MAX_CELL_CHARS for value in values):
        raise InvalidInputError(
            f"Row {number} has a value longer than {MAX_CELL_CHARS:,} characters"
        )


def _read_csv(text: str, columns: Sequence[str]) -> list[Row]:
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        return _read_csv_rows(reader, columns)
    except csv.Error as exc:
        raise InvalidInputError(f"Row {reader.line_num} is not valid CSV") from exc


def _read_csv_rows(reader: Iterable[list[str]], columns: Sequence[str]) -> list[Row]:
    header = [cell.strip() for cell in next(iter(reader), [])]
    if not any(header):
        raise InvalidInputError("The file has no header row")
    _check_header(header, columns)
    rows: list[Row] = []
    for record in reader:
        # The line the record started on: a quoted cell may span several lines.
        line_num: int = reader.line_num  # type: ignore[attr-defined]
        number = line_num - sum(cell.count("\n") for cell in record)
        if not any(cell.strip() for cell in record):
            continue
        if len(record) != len(header):
            raise InvalidInputError(
                f"Row {number} has {len(record)} values; the header has {len(header)}"
            )
        _check_width(number, record)
        rows.append(Row(number, {c: unguard(v) for c, v in zip(header, record, strict=True)}))
        if len(rows) > MAX_ROWS:
            break
    return rows


def _read_jsonl(text: str, columns: Sequence[str]) -> list[Row]:
    rows: list[Row] = []
    # A row is a `\n`-terminated line: U+2028, U+2029 and U+0085, which `str.splitlines`
    # would split on, are text inside a cell (the writer escapes them).
    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.rstrip("\r")
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError, RecursionError:  # a JSONDecodeError is a ValueError
            record = None
        if not isinstance(record, dict):
            raise InvalidInputError(f"Row {number} is not a JSON object")
        unknown = sorted(set(record) - set(columns))
        if unknown:
            phrase = _unknown_phrase(unknown)
            if phrase is None:
                raise InvalidInputError(
                    f"Row {number} has {len(unknown)} unknown column(s); expected: "
                    f"{', '.join(columns)}"
                )
            raise InvalidInputError(f"Row {number}: unknown column(s): {phrase}")
        # A key left out is an empty value, as an empty CSV cell would be.
        values = {c: _text(record.get(c)) for c in columns}
        _check_width(number, values.values())
        rows.append(Row(number, values))
        if len(rows) > MAX_ROWS:
            break
    return rows


def _text(value: object) -> str:
    """A JSON value as the string a CSV cell would hold."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value) if isinstance(value, float) else str(value)
    return str(value)


def write_csv(columns: Sequence[str], rows: Iterable[Mapping[str, object]]) -> bytes:
    """The rows as UTF-8 CSV with the format's header; text cells guarded, numbers and
    empty cells as they are."""
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_cell(row.get(column)) for column in columns])
    return out.getvalue().encode("utf-8")


def _cell(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return value
    return guard(str(value))


# Line separators JSON leaves raw with `ensure_ascii=False` but line-based tools split on:
# escaped on the way out, so that one line is always one row.
_JSON_LINE_SEPARATORS = (("\u2028", "\\u2028"), ("\u2029", "\\u2029"), ("\x85", "\\u0085"))


def write_jsonl(columns: Sequence[str], rows: Iterable[Mapping[str, object]]) -> bytes:
    """The rows as UTF-8 JSON Lines, one object per row with the format's columns in
    order: the lossless form (null stays null, numbers stay numbers, text is never
    guarded, since nothing evaluates it). A line is a row: the three Unicode line
    separators are escaped, and the reader splits on `\n` alone."""
    lines = []
    for row in rows:
        line = json.dumps({column: row.get(column) for column in columns}, ensure_ascii=False)
        for raw, escaped in _JSON_LINE_SEPARATORS:
            line = line.replace(raw, escaped)
        lines.append(line)
    return ("".join(line + "\n" for line in lines)).encode("utf-8")
