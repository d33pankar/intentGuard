"""Batch files, format v1 (ADR-0025): pure parsing, no database."""

from __future__ import annotations

import io
import json
import re
import uuid
import zipfile

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.core.tabular import write_csv
from intentguard.domain import batch_files
from intentguard.domain.batch_files import (
    COLUMNS,
    MAX_RECORDS,
    BatchFileError,
    discovered_format,
    loose_read_limit,
    parse_batch_file,
    read_email_file,
    read_loose_file,
    read_record,
    read_text_file,
    template_csv,
)
from intentguard.domain.email_text import MAX_EML_BYTES, message_ref
from intentguard.domain.text import MAX_TRANSCRIPT_BYTES
from support.emails import GMAIL_OWN, GMAIL_REPLY, MESSAGE_ID, SENDER, eml, raw_eml

TEXT = "Agent: Hello. Customer: Yes, I'm interested."
# A NUL refuses its record (tested below), so the round trip draws none.
NO_NUL = st.characters(codec="utf-8", exclude_characters="\x00")


def _zip(members: dict[str, bytes | str], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


# ---- JSON Lines -------------------------------------------------------------------------


def test_jsonl_records_come_back_with_their_lines() -> None:
    data = (
        json.dumps({"text": TEXT, "phone": "+91 98765 43210", "metadata": {"crm": 7}})
        + "\n\n"
        + json.dumps({"text": TEXT, "mid": 42, "event_time": "2026-11-20T10:00:00+05:30"})
        + "\r\n"
    ).encode()
    parsed = parse_batch_file(filename="calls.JSONL", data=data)
    assert parsed.format == "jsonl"
    first, second = parsed.records
    assert first.line == 1 and first.fields is not None
    assert first.fields.phone == "+91 98765 43210" and first.fields.metadata == {"crm": 7}
    assert second.line == 3 and second.fields is not None
    assert second.fields.mid == "42"  # a JSON number reads as the text a CSV cell would hold
    assert second.fields.event_time is not None and second.fields.event_time.utcoffset()


def test_a_bad_jsonl_line_is_one_rejected_record_and_the_rest_go_ahead() -> None:
    data = (
        json.dumps({"text": TEXT})
        + "\nnot json at all +91 98765 43210\n[1, 2]\n"
        + json.dumps({"text": TEXT, "colour": "red", "x-y": 1})
        + "\n"
        + json.dumps({"text": TEXT})
        + "\n"
    ).encode()
    records = parse_batch_file(filename="calls.jsonl", data=data).records
    assert [r.readable for r in records] == [True, False, False, False, True]
    assert records[1].line == 2 and records[1].message == "is not a JSON object"
    assert records[2].message == "is not a JSON object"
    # Unknown keys that look like column names are named; the rest only counted.
    assert records[3].message == "has unknown field(s): colour, and 1 more"
    assert "98765" not in " ".join(r.message for r in records)


def test_field_problems_name_the_field_never_the_value() -> None:
    record = read_record(
        {
            "text": TEXT,
            "campaign_id": "not-a-uuid-98765",
            "event_time": "yesterday at 98765",
            "full_name": "x" * 241,
            "metadata": "not an object",
        }
    )
    assert record.fields is None
    problems = {p.field: p.message for p in record.problems}
    assert problems == {
        "campaign_id": "is not a valid UUID",
        "event_time": "is not a valid date and time",
        "full_name": "is longer than 240 characters",
        "metadata": "must be an object",
    }


def test_blank_optional_values_are_absent() -> None:
    record = read_record({"text": TEXT, "mid": "  ", "campaign_id": "", "full_name": ""})
    assert record.fields is not None
    assert record.fields.mid is None and record.fields.campaign_id is None
    assert record.fields.payload() == {"text": TEXT}


# ---- CSV ---------------------------------------------------------------------------------


def test_csv_with_a_subset_of_columns_and_multiline_text() -> None:
    data = write_csv(
        ("phone", "text"),
        [
            {"phone": "+91 98765 43210", "text": "Agent: Hi.\nCustomer: Yes, please."},
            {"phone": "=HYPERLINK(1)", "text": TEXT},
        ],
    )
    records = parse_batch_file(filename="calls.csv", data=data).records
    assert [r.line for r in records] == [2, 4]  # the first record spans lines 2-3
    assert records[0].fields is not None and records[0].fields.text.count("\n") == 1
    # The formula guard the writer added is stripped again.
    assert records[1].fields is not None and records[1].fields.phone == "=HYPERLINK(1)"


def test_a_csv_row_of_the_wrong_width_is_rejected_alone() -> None:
    data = b'text,phone\n"' + TEXT.encode() + b'",+91 98765 43210\nonly one value\n'
    first, second = parse_batch_file(filename="calls.csv", data=data).records
    assert first.readable and not second.readable
    assert second.line == 3 and second.message == "has 1 values; the header has 2"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"phone,colour\n1,2\n", "Unknown column(s): colour"),
        (b"+91 98765 43210,riya@example.com\n1,2\n", "The header has 2 unknown column(s)"),
        (b"phone,email\n1,2\n", "Missing column(s): text"),
        (b"text,text\na,b\n", "Repeated column(s): text"),
        (b"\n", "The file has no header row"),
        (b'text\n"unterminated\n', "is not valid CSV"),
        (b"text\n", "The file holds no records"),
        ("text\nolá".encode("latin-1"), "The file is not UTF-8 text"),
    ],
)
def test_a_csv_that_cannot_be_read_is_refused_whole(data: bytes, message: str) -> None:
    with pytest.raises(BatchFileError, match=re.escape(message)) as raised:
        parse_batch_file(filename="calls.csv", data=data)
    assert "98765" not in str(raised.value) and "riya" not in str(raised.value)


def test_the_template_names_every_column() -> None:
    assert template_csv().strip().split(",") == list(COLUMNS)


@settings(max_examples=40, deadline=None)
@given(
    st.lists(
        st.fixed_dictionaries(
            {
                "text": st.text(NO_NUL, min_size=1, max_size=200).filter(str.strip),
                "full_name": st.text(NO_NUL, max_size=40),
                "interaction_ref": st.text(NO_NUL, max_size=40),
            }
        ),
        min_size=1,
        max_size=8,
    )
)
def test_csv_and_jsonl_give_the_same_records(rows: list[dict[str, str]]) -> None:
    """The same records read the same from either format (CSV through the 2.4 writer)."""
    columns = ("text", "full_name", "interaction_ref")
    from_csv = parse_batch_file(filename="r.csv", data=write_csv(columns, rows)).records
    from_jsonl = parse_batch_file(
        filename="r.jsonl",
        data="".join(json.dumps(row) + "\n" for row in rows).encode(),
    ).records
    assert [r.fields for r in from_csv] == [r.fields for r in from_jsonl]
    assert all(r.fields is not None for r in from_csv)


# ---- zip ---------------------------------------------------------------------------------


def test_zip_members_are_transcripts_read_from_their_headers() -> None:
    data = _zip(
        {
            "calls/a.txt": "Customer Phone: +91 98765 43210\n\n" + TEXT,
            "calls/": "",
            "__MACOSX/calls/._a.txt": b"\x00\x01",
            ".DS_Store": b"\x00",
            "calls/notes.pdf": b"%PDF",
            "calls/latin.txt": "olá".encode("latin-1"),
        }
    )
    records = parse_batch_file(filename="calls.zip", data=data).records
    assert [r.member for r in records] == ["calls/a.txt", "calls/notes.pdf", "calls/latin.txt"]
    first, pdf, latin = records
    assert first.fields is not None and first.fields.extract
    assert first.fields.filename == "calls/a.txt" and first.line is None
    assert pdf.message == "is not a .txt file or a .eml email; only those members are read"
    assert latin.message == "is not UTF-8 text"


def test_zip_emails_are_records_of_their_reply_sender_date_and_reference() -> None:
    """ADR-0034: a `.eml` member is staged as its extracted text and fields; the MIME
    bytes, its headers and its attachments go no further."""
    imageless = raw_eml(
        "From: a@example.com\nContent-Type: multipart/mixed; boundary=m",
        b"--m\r\nContent-Type: image/png\r\n\r\nx\r\n--m--\r\n",
    )
    data = _zip(
        {
            "mail/reply.eml": eml(GMAIL_REPLY, attachments=[("offer.pdf", b"%PDF-1.7 secret")]),
            "mail/picture.EML": imageless,
            "calls/a.txt": TEXT,
        }
    )
    reply, picture, call = parse_batch_file(filename="mail.zip", data=data).records

    assert reply.fields is not None and reply.member == "mail/reply.eml"
    fields = reply.fields
    assert (fields.text, fields.channel, fields.email) == (GMAIL_OWN, "email", SENDER)
    assert fields.event_time is not None and fields.event_time.isoformat() == (
        "2026-11-17T10:15:00+05:30"
    )
    assert fields.interaction_ref == message_ref(MESSAGE_ID, SENDER)
    assert fields.metadata == {"email": {"attachments": 1, "quoted_lines": 3}}
    assert fields.filename == "mail/reply.eml" and not fields.extract
    staged = json.dumps(fields.payload())
    for mime in ("Content-Type", "MIME-Version", "Message-ID", "PDF", "offer.pdf", "wrote:"):
        assert mime not in staged, mime
    assert picture.message == "cannot be read as an email: the email has no text part"
    assert call.fields is not None and call.fields.channel is None and call.fields.extract


def test_loose_files_are_read_by_their_kind() -> None:
    assert discovered_format("inbox/Reply.EML") == "eml"
    assert discovered_format("inbox/call.txt") == "txt"
    assert loose_read_limit("a.eml") == MAX_EML_BYTES + 1
    assert loose_read_limit("a.txt") == MAX_TRANSCRIPT_BYTES + 1
    email = read_loose_file("in/a.eml", eml("Yes please"), filename="a.eml")
    assert email.fields is not None and email.fields.channel == "email"
    assert email.fields.filename == "a.eml"
    text = read_loose_file("in/a.txt", TEXT.encode(), filename="a.txt")
    assert text.fields is not None and text.fields.extract
    assert read_email_file("a.eml", b"\xff\xfe").message == (
        "cannot be read as an email: the email holds bytes that cannot be decoded as text"
    )


def test_an_email_member_past_its_limit_is_refused_unread(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batch_files, "MAX_EML_BYTES", 2048)
    data = _zip({"big.eml": eml("y " * 50_000), "ok.eml": eml("Yes please")})
    big, ok = parse_batch_file(filename="mail.zip", data=data).records
    assert big.message == "is larger than 2 KiB" and ok.readable


def test_a_member_that_inflates_past_the_limit_is_refused_unread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(batch_files, "MAX_TRANSCRIPT_BYTES", 1024)
    data = _zip({"big.txt": "a" * 100_000, "ok.txt": TEXT})
    big, ok = parse_batch_file(filename="calls.zip", data=data).records
    assert big.message == "is larger than 1 KiB" and ok.readable


def test_an_archive_that_expands_too_far_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batch_files, "MAX_UNCOMPRESSED_BYTES", 2048)
    data = _zip({f"{n}.txt": TEXT * 10 for n in range(10)})
    with pytest.raises(BatchFileError, match="expands to more than"):
        parse_batch_file(filename="calls.zip", data=data)


def test_a_damaged_member_is_rejected_alone() -> None:
    data = bytearray(_zip({"a.txt": TEXT * 50, "b.txt": TEXT}))
    # Corrupt a.txt's compressed bytes (they follow its 30-byte header and name).
    start = 30 + len("a.txt")
    data[start + 5 : start + 25] = b"\xff" * 20
    records = parse_batch_file(filename="calls.zip", data=bytes(data)).records
    assert records[0].message == "could not be read"
    assert records[1].readable


def test_not_a_zip_is_refused() -> None:
    with pytest.raises(BatchFileError, match="not a valid zip archive"):
        parse_batch_file(filename="calls.zip", data=b"PK but not really")


# ---- limits ------------------------------------------------------------------------------


def test_unknown_suffix_and_size_and_count_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(BatchFileError, match=r"Upload a \.jsonl, \.csv or \.zip file"):
        parse_batch_file(filename="calls.txt", data=b"text\nx\n")
    monkeypatch.setattr(batch_files, "MAX_FILE_BYTES", 10)
    with pytest.raises(BatchFileError, match="exceeds"):
        parse_batch_file(filename="calls.csv", data=b"text\n" + b"x" * 20)


def test_more_than_the_record_limit_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batch_files, "MAX_RECORDS", 3)
    data = "".join(json.dumps({"text": TEXT}) + "\n" for _ in range(4)).encode()
    with pytest.raises(BatchFileError, match="more than 3 records"):
        parse_batch_file(filename="calls.jsonl", data=data)
    three = "".join(json.dumps({"text": TEXT}) + "\n" for _ in range(3)).encode()
    assert len(parse_batch_file(filename="calls.jsonl", data=three).records) == 3
    assert MAX_RECORDS == 10_000


def test_payload_round_trips_through_json() -> None:
    record = read_record(
        {"text": TEXT, "campaign_id": str(uuid.UUID(int=7)), "event_time": "2026-11-20T10:00:00Z"}
    )
    assert record.fields is not None
    payload = record.fields.payload()
    assert payload == {
        "text": TEXT,
        "campaign_id": str(uuid.UUID(int=7)),
        "event_time": "2026-11-20T10:00:00Z",
    }
    again = read_record(payload)
    assert again.fields == record.fields


def test_a_nul_anywhere_rejects_its_record_and_names_the_field() -> None:
    """Postgres keeps no NUL in text or jsonb: the record is rejected, not the file."""
    data = (
        json.dumps({"text": TEXT + "\x00"})
        + "\n"
        + json.dumps({"text": TEXT, "metadata": {"k\x00": "v"}})
        + "\n"
        + json.dumps({"text": TEXT})
        + "\n"
    ).encode()
    first, second, third = parse_batch_file(filename="calls.jsonl", data=data).records
    assert [(p.field, p.message) for p in first.problems] == [("text", "contains a NUL character")]
    assert [(p.field, p.message) for p in second.problems] == [
        ("metadata", "contains a NUL character")
    ]
    assert third.readable


def test_lines_and_rows_are_counted_blank_or_not(monkeypatch: pytest.MonkeyPatch) -> None:
    """A file of empty lines is refused once it has made the parser walk too far, before
    it costs memory or time."""
    monkeypatch.setattr(batch_files, "MAX_SCANNED_LINES", 50)
    with pytest.raises(BatchFileError, match="more than 50 lines"):
        parse_batch_file(filename="calls.jsonl", data=b"\n" * 60)
    with pytest.raises(BatchFileError, match="more than 50 lines"):
        parse_batch_file(filename="calls.csv", data=b"text\n" + b"\n" * 60)
    ten = "".join(json.dumps({"text": TEXT}) + "\n" for _ in range(10)).encode()
    assert len(parse_batch_file(filename="calls.jsonl", data=ten + b"\n" * 30).records) == 10


def test_an_archive_with_too_many_entries_is_refused_before_it_is_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(batch_files, "MAX_ZIP_ENTRIES", 5)
    # Directories and dot-files count too: they cost as much to list.
    data = _zip({**{f"d{n}/": "" for n in range(5)}, "a.txt": TEXT})
    with pytest.raises(BatchFileError, match="more than 5 entries"):
        parse_batch_file(filename="calls.zip", data=data)
    monkeypatch.setattr(batch_files, "MAX_CENTRAL_DIRECTORY_BYTES", 10)
    with pytest.raises(BatchFileError, match="directory is larger than"):
        parse_batch_file(filename="calls.zip", data=_zip({"a.txt": TEXT}))


def test_overlapping_entries_are_a_damaged_member() -> None:
    """Two central-directory entries naming the same bytes: zipfile only warns."""
    single = _zip({"a.txt": TEXT}, compression=zipfile.ZIP_STORED)
    at = single.rfind(b"PK\x01\x02")
    end = single.rfind(b"PK\x05\x06")
    entry = single[at:end]
    eocd = bytearray(single[end:])
    eocd[8:10] = (2).to_bytes(2, "little")  # entries on this disk
    eocd[10:12] = (2).to_bytes(2, "little")  # entries in total
    eocd[12:16] = (len(entry) * 2).to_bytes(4, "little")  # the directory's size
    doubled = single[:at] + entry + entry + bytes(eocd)
    records = parse_batch_file(filename="calls.zip", data=doubled).records
    # zipfile warns of the overlap while one of the two is read; that member is refused
    # as damaged, and the upload goes ahead (the suite turns warnings into errors).
    assert [r.message for r in records if not r.readable] == ["could not be read"]


def test_a_zip64_record_is_refused_before_zipfile_reads_it() -> None:
    """zipfile prefers the counts of a ZIP64 record, found through a locator just before
    the end record, to the end record's own: an archive with one is refused."""
    plain = _zip({"a.txt": TEXT})
    end = plain.rfind(b"PK\x05\x06")
    locator = b"PK\x06\x07" + bytes(16)  # signature, disk, offset, disk count
    with pytest.raises(BatchFileError, match="ZIP64 archives are not accepted"):
        parse_batch_file(filename="calls.zip", data=plain[:end] + locator + plain[end:])


def test_dot_files_are_skipped_but_not_members_under_dot_slash() -> None:
    data = _zip({"./a.txt": TEXT, "dir/.hidden.txt": TEXT, ".DS_Store": b"\x00"})
    records = parse_batch_file(filename="calls.zip", data=data).records
    assert [r.member for r in records] == ["./a.txt"]
    assert records[0].readable


def test_a_nul_check_survives_deep_nesting() -> None:
    from intentguard.domain.text import contains_nul

    deep: object = "x\x00"
    for _ in range(50_000):
        deep = [deep]
    assert contains_nul(deep) is True
    assert contains_nul({"a": [{"b": ["c" * 3]}]}) is False


# ---- an inbox's files (ADR-0027) -------------------------------------------------------------


def test_the_formats_an_inbox_reads() -> None:
    assert discovered_format("2026-11/calls.JSONL") == "jsonl"
    assert discovered_format("calls.csv") == "csv"
    assert discovered_format("calls.zip") == "zip"
    assert discovered_format("call-1.TXT") == "txt"
    assert discovered_format("notes.docx") is None
    assert discovered_format("calls.csv.part") is None  # a copy still arriving


def test_a_loose_text_file_is_one_record_read_from_its_header() -> None:
    raw = f"Customer Phone: +91 98765 40001\nProduct ID: gold-card\n\n{TEXT}".encode()
    record = read_text_file("2026-11/call-1.txt", raw)
    assert record.fields is not None and record.member == "2026-11/call-1.txt"
    assert record.fields.extract and record.fields.filename == "2026-11/call-1.txt"
    assert read_text_file("a.txt", "\ufeff".encode() + raw).fields is not None  # a BOM
    assert read_text_file("b.txt", b"\xff\xfe not UTF-8").message == "is not UTF-8 text"
    too_long = read_text_file("c.txt", b"a" * (MAX_TRANSCRIPT_BYTES + 1))
    assert too_long.fields is None and too_long.message.startswith("is larger than")


def test_an_unpaired_surrogate_refuses_its_record_not_the_file() -> None:
    """JSON's `\\ud800` escape carries a character no UTF-8 text holds; Postgres refuses
    it as it refuses a NUL, so the record is rejected before it is staged (an inbox's
    scan would otherwise fail on it every hour)."""
    data = b'{"text": "Customer: yes.", "metadata": {"k": "\\ud800"}}\n{"text": "Customer: no."}\n'
    parsed = parse_batch_file(filename="calls.jsonl", data=data)
    first, second = parsed.records
    assert first.fields is None and second.fields is not None
    assert [(p.field, p.message) for p in first.problems] == [
        ("metadata", "contains an unpaired surrogate")
    ]
