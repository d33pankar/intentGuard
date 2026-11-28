"""The CSV/JSONL codec behind imports and exports (`core/tabular.py`)."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.core.errors import InvalidInputError
from intentguard.core.tabular import (
    MAX_BYTES,
    MAX_ROWS,
    Row,
    read_table,
    write_csv,
    write_jsonl,
)
from intentguard.domain.cells import guard, unguard

COLUMNS = ("event_id", "note", "amount")


def _csv(text: str, filename: str = "rows.csv") -> list[Row]:
    return read_table(filename=filename, data=text.encode("utf-8"), columns=COLUMNS)


def test_reads_a_csv_with_an_optional_bom_commas_quotes_and_newlines() -> None:
    text = (
        "﻿event_id,note,amount\n"
        'e1,"said ""yes"", twice",12\n'
        'e2,"two\nlines",0\n'
        "\n"  # a blank line is skipped, not a row
        "e3,,-5\n"
    )

    rows = _csv(text)

    assert rows == [
        Row(2, {"event_id": "e1", "note": 'said "yes", twice', "amount": "12"}),
        Row(3, {"event_id": "e2", "note": "two\nlines", "amount": "0"}),
        Row(6, {"event_id": "e3", "note": "", "amount": "-5"}),
    ]


def test_reads_jsonl_objects_one_per_line() -> None:
    text = "\n".join(
        [
            json.dumps({"event_id": "e1", "note": "fine", "amount": 12}),
            "",
            json.dumps({"event_id": "e2", "note": None, "amount": 0.5}),
        ]
    )

    rows = read_table(filename="rows.jsonl", data=text.encode(), columns=COLUMNS)

    assert rows == [
        Row(1, {"event_id": "e1", "note": "fine", "amount": "12"}),
        Row(3, {"event_id": "e2", "note": "", "amount": "0.5"}),
    ]


@pytest.mark.parametrize(
    ("filename", "text", "message"),
    [
        ("rows.txt", "event_id,note,amount\n", "Upload a .csv or .jsonl file"),
        ("rows.csv", "", "The file has no header row"),
        ("rows.csv", "event_id,note,amount,extra\n", "Unknown column(s): extra"),
        ("rows.csv", "event_id,note\n", "Missing column(s): amount"),
        (
            "rows.csv",
            "event_id,note,amount\ne1,x,1\ne2,x\n",
            "Row 3 has 2 values; the header has 3",
        ),
        ("rows.jsonl", "[1, 2]\n", "Row 1 is not a JSON object"),
        ("rows.jsonl", '{"event_id": "e1", "other": 1}\n', "Row 1: unknown column(s): other"),
        ("rows.jsonl", "not json\n", "Row 1 is not a JSON object"),
    ],
)
def test_refuses_what_it_cannot_read_and_says_where(filename: str, text: str, message: str) -> None:
    with pytest.raises(InvalidInputError) as refused:
        read_table(filename=filename, data=text.encode(), columns=COLUMNS)
    assert refused.value.detail == message


@pytest.mark.parametrize(
    ("filename", "text", "message"),
    [
        (
            "rows.csv",
            "event_id,note,amount\ne1," + "x" * 140_000 + ",1\n",
            "Row 2 has a value longer than",
        ),
        ("rows.csv", 'event_id,note,amount\ne1,"unterminated,1\n', "Row 2 is not valid CSV"),
        (
            "rows.jsonl",
            '{"event_id": "e1", "amount": ' + "9" * 5_000 + "}\n",
            "Row 1 is not a JSON object",
        ),
        ("rows.jsonl", "[" * 200_000 + "\n", "Row 1 is not a JSON object"),
        ("rows.jsonl", '{"event_id": "' + "x" * 140_000 + '"}\n', "Row 1 has a value longer than"),
    ],
)
def test_what_the_parsers_choke_on_is_refused_with_a_row(
    filename: str, text: str, message: str
) -> None:
    with pytest.raises(InvalidInputError) as refused:
        read_table(filename=filename, data=text.encode(), columns=COLUMNS)
    assert refused.value.detail is not None and refused.value.detail.startswith(message)


def test_a_header_error_never_echoes_a_data_row() -> None:
    """A file without a header offers its first row as the header: the message names
    the columns expected, and repeats only words that look like column names."""
    data_row = "+91 98765 43210,asha@example.com,Asha Verma\n"
    with pytest.raises(InvalidInputError) as refused:
        read_table(filename="rows.csv", data=data_row.encode(), columns=COLUMNS)
    detail = refused.value.detail or ""
    assert "3 unknown column(s)" in detail and "event_id, note, amount" in detail
    for value in ("98765", "asha", "Asha Verma"):
        assert value not in detail
    with pytest.raises(InvalidInputError, match=r"Unknown column\(s\): evnt_id"):
        read_table(filename="rows.csv", data=b"evnt_id,note,amount\n", columns=COLUMNS)
    with pytest.raises(InvalidInputError) as jsonl:
        read_table(
            filename="rows.jsonl",
            data=b'{"event_id": "e1", "asha@example.com": 1, "typo": 2}\n',
            columns=COLUMNS,
        )
    assert jsonl.value.detail == "Row 1: unknown column(s): typo, and 1 more"


@given(text=st.text(max_size=12))
@settings(max_examples=200)
def test_the_guard_is_undone_by_the_reader_for_every_text(text: str) -> None:
    assert unguard(guard(text)) == text


def test_refuses_text_that_is_not_utf8() -> None:
    with pytest.raises(InvalidInputError, match="UTF-8"):
        read_table(filename="rows.csv", data=b"event_id,note,amount\n\xff,x,1\n", columns=COLUMNS)


def test_caps_rows_and_bytes() -> None:
    too_many = "event_id,note,amount\n" + "".join(f"e{i},x,1\n" for i in range(MAX_ROWS + 1))
    with pytest.raises(InvalidInputError, match=f"more than {MAX_ROWS:,} rows"):
        _csv(too_many)
    assert (
        len(_csv("event_id,note,amount\n" + "".join(f"e{i},x,1\n" for i in range(MAX_ROWS))))
        == MAX_ROWS
    )
    with pytest.raises(InvalidInputError, match="MiB"):
        read_table(filename="rows.csv", data=b"x" * (MAX_BYTES + 1), columns=COLUMNS)


def test_the_formula_guard_round_trips_text_and_leaves_numbers_alone() -> None:
    rows = [
        {"event_id": "e1", "note": '=HYPERLINK("https://evil.example")', "amount": -5},
        {"event_id": "e2", "note": "+91 98765 43210", "amount": 12},
        {"event_id": "e3", "note": "@mention", "amount": 0},
        {"event_id": "e4", "note": "plain", "amount": 1},
    ]

    written = write_csv(COLUMNS, rows)

    text = written.decode("utf-8")
    assert "'=HYPERLINK" in text and "'+91 98765 43210" in text and "'@mention" in text
    assert ",-5\r\n" in text  # the numeric cell is not prefixed
    read = read_table(filename="export.csv", data=written, columns=COLUMNS)
    assert [row.values["note"] for row in read] == [
        '=HYPERLINK("https://evil.example")',
        "+91 98765 43210",
        "@mention",
        "plain",
    ]
    assert [row.values["amount"] for row in read] == ["-5", "12", "0", "1"]
    # An unquoted phone in a file someone else wrote reads back unchanged too.
    assert _csv("event_id,note,amount\ne1,+91 98765 43210,1\n")[0].values["note"] == (
        "+91 98765 43210"
    )


def test_writes_jsonl_one_object_per_row_losslessly() -> None:
    """The lossless form: nulls stay null, numbers stay numbers, text is neither guarded
    nor escaped, and a row's keys follow the format's columns."""
    rows: list[dict[str, object]] = [
        {"event_id": "e-1", "note": "=SUM(A1)", "amount": 12.5},
        {"amount": 3, "note": None, "event_id": 'é, "quoted"\nline'},
    ]

    data = write_jsonl(COLUMNS, rows)

    lines = data.decode("utf-8").split("\n")
    assert lines[-1] == "" and len(lines) == 3
    assert json.loads(lines[0]) == {"event_id": "e-1", "note": "=SUM(A1)", "amount": 12.5}
    assert json.loads(lines[1]) == {"event_id": 'é, "quoted"\nline', "note": None, "amount": 3}
    assert list(json.loads(lines[1])) == list(COLUMNS)
    assert "\\u00e9" not in lines[1] and "'=SUM" not in lines[0]


def test_jsonl_written_here_reads_back_as_the_csv_would() -> None:
    rows: list[dict[str, object]] = [
        {"event_id": "e-1", "note": "=SUM(A1)", "amount": 12.5},
        {"event_id": "e-2"},
    ]

    read = read_table(filename="rows.jsonl", data=write_jsonl(COLUMNS, rows), columns=COLUMNS)

    assert [r.values for r in read] == [
        {"event_id": "e-1", "note": "=SUM(A1)", "amount": "12.5"},
        {"event_id": "e-2", "note": "", "amount": ""},
    ]
    assert [unguard(r.values["note"]) for r in read] == ["=SUM(A1)", ""]
    via_csv = read_table(filename="rows.csv", data=write_csv(COLUMNS, rows), columns=COLUMNS)
    assert [{k: unguard(v) for k, v in r.values.items()} for r in via_csv] == [
        r.values for r in read
    ]


def test_an_empty_jsonl_export_is_an_empty_file() -> None:
    assert write_jsonl(COLUMNS, []) == b""


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85"])
def test_a_unicode_line_separator_inside_a_cell_stays_in_its_row(separator: str) -> None:
    """`str.splitlines` would break a line on these; a JSONL row is a `\\n` line, so the
    writer escapes them and the reader keeps them inside the cell, as the CSV side does."""
    rows: list[dict[str, object]] = [{"event_id": f"a{separator}b", "note": "x", "amount": 1}]

    jsonl = write_jsonl(COLUMNS, rows)

    assert separator.encode("utf-8") not in jsonl and jsonl.count(b"\n") == 1
    for filename, data in (("rows.jsonl", jsonl), ("rows.csv", write_csv(COLUMNS, rows))):
        [read] = read_table(filename=filename, data=data, columns=COLUMNS)
        assert read.values["event_id"] == f"a{separator}b", filename


def test_jsonl_lines_may_end_in_crlf() -> None:
    data = b'{"event_id": "e-1"}\r\n\r\n{"event_id": "e-2"}\r\n'

    read = read_table(filename="rows.jsonl", data=data, columns=COLUMNS)

    assert [(r.number, r.values["event_id"]) for r in read] == [(1, "e-1"), (3, "e-2")]
