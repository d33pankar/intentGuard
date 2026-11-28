"""Batch records and batch files: communication import format v1 (ADR-0025).

A batch record carries the fields of one communication submission, flat: the
transcript and its campaign, timing, customer and keys. Records arrive as JSON from
the API or in a file: `.jsonl` (one object per line), `.csv` (a header naming any
of the columns, `text` among them) or `.zip` (one `.txt` transcript per member,
whose fields come from the transcript's own header block, or one `.eml` email, read by
`domain.email_text` into its reply, sender, date and message reference; ADR-0034).

Parsing is pure: bytes in, one `ParsedRecord` per record out, or `BatchFileError`
when the file as a whole cannot be read (not UTF-8, a header naming unknown columns,
a CSV quoting error, too large, too many records). A record that cannot be read
alone (a JSONL line that is not an object, a CSV row of the wrong width, a zip member
that is not a `.txt` or a `.eml`, a `.txt` that is not UTF-8, an email that cannot be
read, a field that is too long) is a rejected record
with its line or member, and the other records go ahead. Messages never repeat a
value from the file: they name lines, members, fields and limits.
"""

from __future__ import annotations

import csv
import io
import json
import re
import struct
import uuid
import warnings
import zipfile
import zlib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, field_validator
from pydantic_core import PydanticCustomError

from intentguard.domain.cells import unguard
from intentguard.domain.email_text import (
    MAX_EML_BYTES,
    MAX_HEADER_CHARS,
    EmailRefusedError,
    parse_eml,
)
from intentguard.domain.text import (
    MAX_TRANSCRIPT_BYTES,
    MAX_TRANSCRIPT_CHARS,
    contains_nul,
    contains_surrogate,
)

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_RECORDS = 10_000
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # a zip's members together
# What a file may make the parser walk before its records are counted: lines and rows
# blank or not, and zip entries skipped or not. Checked as they are read, so a file of
# millions of empty lines or entries is refused before it costs memory or time.
MAX_SCANNED_LINES = 100_000
MAX_ZIP_ENTRIES = 30_000  # 10,000 files, their macOS forks, folders
MAX_CENTRAL_DIRECTORY_BYTES = 4 * 1024 * 1024
SUFFIXES = (".jsonl", ".csv", ".zip")
TEXT_SUFFIX = ".txt"  # a transcript of its own: a zip's member, or a file in an inbox
EMAIL_SUFFIX = ".eml"  # an email of its own, the same
LOOSE_SUFFIXES = (TEXT_SUFFIX, EMAIL_SUFFIX)
EMAIL_CHANNEL = "email"

# The columns of format v1, in the order a template lists them. `text` is required.
COLUMNS: tuple[str, ...] = (
    "text",
    "channel",
    "product_code",
    "product_id",
    "campaign_id",
    "event_time",
    "date_of_call",
    "mid",
    "phone",
    "email",
    "full_name",
    "address",
    "interaction_ref",
    "idempotency_key",
    "model",
    "prompt_style",
)
REQUIRED_COLUMNS: tuple[str, ...] = ("text",)
JSONL_ONLY_FIELDS: tuple[str, ...] = ("metadata",)  # an object has no CSV form
# Optional text fields that are absent when blank (the others default to "").
_ABSENT_WHEN_BLANK = (
    "channel",
    "product_code",
    "product_id",
    "campaign_id",
    "event_time",
    "date_of_call",
    "mid",
    "phone",
    "email",
    "idempotency_key",
    "model",
    "prompt_style",
)
# A header word or key that may be repeated in a message: a data row offered as the
# header (a file without one) holds phones, emails and names, which are never echoed.
_COLUMN_LIKE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}")
# macOS resource forks, and dot-files in any folder (not the `./` some archivers prefix).
_SKIPPED_MEMBER = re.compile(r"(^|/)(__MACOSX/|\.(?!/|$))")

csv.field_size_limit(MAX_FILE_BYTES)


class BatchFileError(ValueError):
    """The file as a whole cannot be read. The message is safe to show its uploader once;
    `stored` is what may be kept (an inbox's file is refused with no one watching, and
    its reason stays): it never repeats a value from the file."""

    def __init__(self, message: str, *, stored: str | None = None) -> None:
        super().__init__(message)
        self.stored = stored or message


class RecordFields(BaseModel):
    """One communication submission, flat. The limits are those of the JSON API.

    `filename` names the file a transcript came from (a zip member, a discovered
    `.txt`); `extract` says the fields come from the transcript's header block, as
    the score page's preview reads them. `subject` is set (blank when the message had
    none) for a record read from a `.eml`: its product, when the batch names none, is
    read from the subject and the text as a transcript's is from its header (ADR-0034)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_TRANSCRIPT_CHARS)
    channel: str | None = Field(default=None, max_length=16)
    product_code: str | None = Field(default=None, max_length=64)
    product_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = None
    event_time: datetime | None = None
    date_of_call: str | None = Field(default=None, max_length=40)
    mid: str | None = Field(default=None, max_length=32)
    phone: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=320)
    full_name: str = Field(default="", max_length=240)
    address: str = Field(default="", max_length=2000)
    interaction_ref: str = Field(default="", max_length=200)
    idempotency_key: str | None = Field(default=None, max_length=128)
    model: str | None = Field(default=None, max_length=64)
    prompt_style: str | None = Field(default=None, max_length=32)
    metadata: dict[str, JsonValue] = Field(default_factory=dict)
    filename: str = Field(default="", max_length=255)
    extract: bool = False
    subject: str | None = Field(default=None, max_length=MAX_HEADER_CHARS)

    @field_validator("*", mode="before")
    @classmethod
    def _no_nul(cls, value: object) -> object:
        # Postgres keeps no NUL or unpaired surrogate in text or jsonb: one refuses this
        # record, not the file (an inbox's scan would fail on it every hour).
        if contains_nul(value):
            raise PydanticCustomError("nul_character", "contains a NUL character")
        if contains_surrogate(value):
            raise PydanticCustomError("surrogate_character", "contains an unpaired surrogate")
        return value

    @field_validator(*_ABSENT_WHEN_BLANK, mode="before")
    @classmethod
    def _blank_is_absent(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    def payload(self) -> dict[str, Any]:
        """The record as it is staged: JSON, without the defaults it did not set."""
        return self.model_dump(mode="json", exclude_defaults=True)


@dataclass(frozen=True, slots=True)
class FieldProblem:
    field: str
    message: str


@dataclass(frozen=True, slots=True)
class ParsedRecord:
    """One record of a file: its fields, or why it cannot be read on its own."""

    line: int | None  # where it started in a CSV or JSONL file
    member: str  # a zip member's name ("" otherwise)
    fields: RecordFields | None
    problems: tuple[FieldProblem, ...] = ()
    message: str = ""  # a record-level reason, such as "not a JSON object"

    @property
    def readable(self) -> bool:
        return self.fields is not None


@dataclass(frozen=True, slots=True)
class ParsedFile:
    format: Literal["jsonl", "csv", "zip"]
    records: tuple[ParsedRecord, ...]


def discovered_format(name: str) -> Literal["jsonl", "csv", "zip", "txt", "eml"] | None:
    """The format of a file found in an inbox: a batch file's, `txt` for a loose
    transcript, `eml` for a loose email, or None for a type discovery does not read."""
    lowered = name.lower()
    if lowered.endswith(TEXT_SUFFIX):
        return "txt"
    if lowered.endswith(EMAIL_SUFFIX):
        return "eml"
    try:
        return file_format(name)
    except BatchFileError:
        return None


def file_format(filename: str) -> Literal["jsonl", "csv", "zip"]:
    name = filename.lower()
    if name.endswith(".jsonl"):
        return "jsonl"
    if name.endswith(".csv"):
        return "csv"
    if name.endswith(".zip"):
        return "zip"
    raise BatchFileError("Upload a .jsonl, .csv or .zip file")


def parse_batch_file(*, filename: str, data: bytes) -> ParsedFile:
    """Every record of a batch file, readable or not, in file order."""
    kind = file_format(filename)
    if len(data) > MAX_FILE_BYTES:
        raise BatchFileError(f"The file exceeds {MAX_FILE_BYTES // (1024 * 1024)} MiB")
    if kind == "zip":
        records = _read_zip(data)
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise BatchFileError("The file is not UTF-8 text") from exc
        records = _read_jsonl(text) if kind == "jsonl" else _read_csv(text)
    if not records:
        raise BatchFileError("The file holds no records")
    return ParsedFile(format=kind, records=tuple(records))


def read_record(
    values: Mapping[str, object], *, line: int | None = None, member: str = ""
) -> ParsedRecord:
    """A record from field values (a CSV row, a JSONL object, a zip member's text),
    validated against the format's limits; field problems never quote a value."""
    try:
        fields = RecordFields.model_validate(dict(values))
    except ValidationError as exc:
        problems = tuple(_problem(error) for error in exc.errors(include_input=False))
        return ParsedRecord(line=line, member=member, fields=None, problems=problems)
    return ParsedRecord(line=line, member=member, fields=fields)


def template_csv() -> str:
    """The header of format v1, for a template download."""
    return ",".join(COLUMNS) + "\r\n"


# ---- CSV ---------------------------------------------------------------------------


def _read_csv(text: str) -> list[ParsedRecord]:
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        return _read_csv_rows(reader)
    except csv.Error as exc:
        raise BatchFileError(f"Row {reader.line_num} is not valid CSV") from exc


def _read_csv_rows(reader: Any) -> list[ParsedRecord]:
    header = [cell.strip() for cell in next(reader, [])]
    if not any(header):
        raise BatchFileError("The file has no header row")
    _check_header(header)
    records: list[ParsedRecord] = []
    for scanned, row in enumerate(reader, start=2):
        _check_scanned(scanned)
        # The line the record started on: a quoted cell may span several lines.
        line = reader.line_num - sum(cell.count("\n") for cell in row)
        if not any(cell.strip() for cell in row):
            continue
        _count(records)
        if len(row) != len(header):
            message = f"has {len(row)} values; the header has {len(header)}"
            records.append(ParsedRecord(line=line, member="", fields=None, message=message))
            continue
        values = {column: unguard(cell) for column, cell in zip(header, row, strict=True)}
        records.append(read_record(values, line=line))
    return records


def _check_header(header: Sequence[str]) -> None:
    unknown = sorted(set(header) - set(COLUMNS))
    if unknown:
        phrase = _named(unknown)
        if phrase is None:
            raise BatchFileError(
                f"The header has {len(unknown)} unknown column(s); the columns are: "
                f"{', '.join(COLUMNS)}"
            )
        # A file without a header row names its first record's values here.
        raise BatchFileError(
            f"Unknown column(s): {phrase}",
            stored="The header names columns that import format v1 does not have",
        )
    repeated = sorted({column for column in header if header.count(column) > 1})
    if repeated:
        raise BatchFileError(f"Repeated column(s): {', '.join(repeated)}")
    missing = [column for column in REQUIRED_COLUMNS if column not in header]
    if missing:
        raise BatchFileError(f"Missing column(s): {', '.join(missing)}")


# ---- JSON Lines ------------------------------------------------------------------------


def _read_jsonl(text: str) -> list[ParsedRecord]:
    records: list[ParsedRecord] = []
    for line, raw in _lines(text):
        if not raw.strip():
            continue
        _count(records)
        try:
            value = json.loads(raw)
        except ValueError, RecursionError:  # a JSONDecodeError is a ValueError
            value = None
        if not isinstance(value, dict):
            records.append(
                ParsedRecord(line=line, member="", fields=None, message="is not a JSON object")
            )
            continue
        unknown = sorted(set(value) - set(COLUMNS) - set(JSONL_ONLY_FIELDS))
        if unknown:
            phrase = _named(unknown)
            message = (
                f"has unknown field(s): {phrase}"
                if phrase
                else f"has {len(unknown)} unknown field(s)"
            )
            records.append(ParsedRecord(line=line, member="", fields=None, message=message))
            continue
        values = {key: _text(item) if key in COLUMNS else item for key, item in value.items()}
        records.append(read_record(values, line=line))
    return records


def _lines(text: str) -> Iterator[tuple[int, str]]:
    """Each `\n`-terminated line with its number, read lazily and counted: U+2028,
    U+2029 and U+0085, which `str.splitlines` would split on, are text inside a value
    (JSON escapes them)."""
    start = 0
    number = 0
    while start < len(text):
        number += 1
        _check_scanned(number)
        end = text.find("\n", start)
        if end < 0:
            end = len(text)
        yield number, text[start:end].rstrip("\r")
        start = end + 1


def _text(value: object) -> object:
    """A JSON scalar as the string a CSV cell would hold; anything else as it is, for
    validation to refuse (an object where text belongs)."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value) if isinstance(value, float) else str(value)
    return value


# ---- zip of .txt and .eml ----------------------------------------------------------


def _read_zip(data: bytes) -> list[ParsedRecord]:
    _check_central_directory(data)
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError) as exc:
        raise BatchFileError("The file is not a valid zip archive") from exc
    records: list[ParsedRecord] = []
    expanded = 0
    with archive:
        if len(archive.infolist()) > MAX_ZIP_ENTRIES:
            raise BatchFileError(f"The archive has more than {MAX_ZIP_ENTRIES:,} entries")
        for info in _members(archive):
            _count(records)
            name = info.filename[:255]
            if not info.filename.lower().endswith(LOOSE_SUFFIXES):
                records.append(_unreadable(name, _NOT_LOOSE))
                continue
            if info.flag_bits & 0x1:
                records.append(_unreadable(name, "is encrypted"))
                continue
            raw = _read_member(archive, info, limit=loose_read_limit(info.filename))
            if raw is None:
                records.append(_unreadable(name, "could not be read"))
                continue
            expanded += len(raw)
            if expanded > MAX_UNCOMPRESSED_BYTES:
                limit = MAX_UNCOMPRESSED_BYTES // (1024 * 1024)
                raise BatchFileError(f"The archive expands to more than {limit} MiB")
            records.append(read_loose_file(name, raw))
    return records


_NOT_LOOSE = "is not a .txt file or a .eml email; only those members are read"


def loose_read_limit(name: str) -> int:
    """Where the read of a loose file (a zip's member, a file of an inbox) stops: one byte
    past what its kind may hold, so a larger one is refused without being read whole."""
    if name.lower().endswith(EMAIL_SUFFIX):
        return MAX_EML_BYTES + 1
    return MAX_TRANSCRIPT_BYTES + 1


def read_loose_file(name: str, raw: bytes, *, filename: str | None = None) -> ParsedRecord:
    """A loose `.eml` email or `.txt` transcript as a record (`read_email_file`,
    `read_text_file`)."""
    if name.lower().endswith(EMAIL_SUFFIX):
        return read_email_file(name, raw, filename=filename)
    return read_text_file(name, raw, filename=filename)


def read_email_file(name: str, raw: bytes, *, filename: str | None = None) -> ParsedRecord:
    """One `.eml` email as an `email` record: its scored text, its sender as the email
    identifier, its date as the event time, its Message-ID's hash as the interaction ref
    (a resent email is a replay), its attachment count as metadata, and its subject, for
    the product. The MIME bytes go no further: only the extracted text is staged. An
    email that cannot be read is a rejected record with the reason, which never quotes
    the message."""
    if len(raw) > MAX_EML_BYTES:
        return _unreadable(name, f"is larger than {MAX_EML_BYTES // 1024:,} KiB")
    try:
        parsed = parse_eml(raw)
    except EmailRefusedError as exc:
        return _unreadable(
            name, f"cannot be read as an email: {exc.message[:1].lower()}{exc.message[1:]}"
        )
    values: dict[str, object] = {
        "text": parsed.text,
        "channel": EMAIL_CHANNEL,
        "email": parsed.sender,
        "event_time": parsed.sent_at,
        "interaction_ref": parsed.message_ref or "",
        "metadata": parsed.metadata(),
        "filename": (filename or name)[:255],
        "subject": parsed.subject,
    }
    return read_record(values, member=name)


def read_text_file(name: str, raw: bytes, *, filename: str | None = None) -> ParsedRecord:
    """One `.txt` transcript (a zip's member, or a file of an inbox) as a record whose
    fields its header block fills, as a single upload's are; `name` is where it came
    from, `filename` what the communication keeps (`name` unless given). The caller's
    read stops one byte past what a transcript may hold."""
    if len(raw) > MAX_TRANSCRIPT_BYTES:
        return _unreadable(name, f"is larger than {MAX_TRANSCRIPT_BYTES // 1024} KiB")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return _unreadable(name, "is not UTF-8 text")
    kept = (filename or name)[:255]
    return read_record({"text": text, "filename": kept, "extract": True}, member=name)


# The end of central directory record: signature, disk numbers, entry counts, the
# directory's size and offset, and the comment's length (APPNOTE 4.3.16).
_EOCD = struct.Struct("<4s4H2LH")
_EOCD_SIGNATURE = b"PK\x05\x06"
_ZIP64_LOCATOR_SIGNATURE = b"PK\x06\x07"
_ZIP64_LOCATOR_SIZE = 20
_ZIP64_MARKERS = (0xFFFF, 0xFFFFFFFF)


def _check_central_directory(data: bytes) -> None:
    """Refuse an archive whose central directory is too big before `zipfile` reads it:
    the module builds an object per entry, so a small file of a million entries costs
    hundreds of MiB. A ZIP64 directory (over 65,535 entries or 4 GiB) is beyond every
    limit here, so its markers refuse the archive too."""
    tail = data[-(_EOCD.size + 0xFFFF) :]
    at = tail.rfind(_EOCD_SIGNATURE)
    if at < 0 or len(tail) - at < _EOCD.size:
        raise BatchFileError("The file is not a valid zip archive")
    # zipfile prefers a ZIP64 record, found through a locator just before this one, to
    # the counts below: such an archive is refused, since none under 50 MiB needs one.
    locator = tail[max(at - _ZIP64_LOCATOR_SIZE, 0) : at]
    _, _, _, on_disk, entries, size, offset, _ = _EOCD.unpack_from(tail, at)
    if (
        locator.startswith(_ZIP64_LOCATOR_SIGNATURE)
        or _ZIP64_MARKERS[0] in (on_disk, entries)
        or _ZIP64_MARKERS[1] in (size, offset)
    ):
        raise BatchFileError("ZIP64 archives are not accepted; a batch needs none")
    if entries > MAX_ZIP_ENTRIES:
        raise BatchFileError(f"The archive has more than {MAX_ZIP_ENTRIES:,} entries")
    if size > MAX_CENTRAL_DIRECTORY_BYTES:
        limit = MAX_CENTRAL_DIRECTORY_BYTES // (1024 * 1024)
        raise BatchFileError(f"The archive's directory is larger than {limit} MiB")


def _members(archive: zipfile.ZipFile) -> Iterator[zipfile.ZipInfo]:
    """The archive's files in order, without directories, macOS resource forks and
    hidden files (dot-files), which archivers add without being asked."""
    for info in archive.infolist():
        if info.is_dir() or _SKIPPED_MEMBER.search(info.filename):
            continue
        yield info


def _read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, *, limit: int) -> bytes | None:
    """At most `limit` bytes (one more than the member may hold), whatever the member's
    header claims: a member that inflates further is refused without being inflated."""
    try:
        with warnings.catch_warnings():
            # zipfile only warns of entries that overlap: a crafted archive, refused.
            warnings.simplefilter("error")
            with archive.open(info) as handle:
                return handle.read(limit)
    except (  # a damaged or unsupported member, not a damaged batch
        UserWarning,
        zipfile.BadZipFile,
        NotImplementedError,
        RuntimeError,
        ValueError,
        OSError,
        EOFError,
        zlib.error,
    ):
        return None


def _unreadable(member: str, message: str) -> ParsedRecord:
    return ParsedRecord(line=None, member=member, fields=None, message=message)


# ---- shared --------------------------------------------------------------------------


def _check_scanned(scanned: int) -> None:
    if scanned > MAX_SCANNED_LINES:
        raise BatchFileError(f"The file has more than {MAX_SCANNED_LINES:,} lines")


def _count(records: Sequence[ParsedRecord]) -> None:
    if len(records) >= MAX_RECORDS:
        raise BatchFileError(f"The file has more than {MAX_RECORDS:,} records")


def _named(unknown: Sequence[str]) -> str | None:
    """The unknown names worth repeating (they look like column names), with a count of
    the rest; None when none can be repeated."""
    named = [name for name in unknown if _COLUMN_LIKE.fullmatch(name)]
    hidden = len(unknown) - len(named)
    if not named:
        return None
    return ", ".join(named) + (f", and {hidden} more" if hidden else "")


_MESSAGES = {
    "missing": "is required",
    "string_too_short": "is empty",
    "string_type": "must be text",
    "uuid_parsing": "is not a valid UUID",
    "uuid_type": "is not a valid UUID",
    "uuid_version": "is not a valid UUID",
    "datetime_parsing": "is not a valid date and time",
    "datetime_from_date_parsing": "is not a valid date and time",
    "datetime_type": "is not a valid date and time",
    "timezone_aware": "needs a UTC offset",
    "dict_type": "must be an object",
    "extra_forbidden": "is not a field of the format",
    "bool_parsing": "must be true or false",
    "bool_type": "must be true or false",
    "nul_character": "contains a NUL character",
    "surrogate_character": "contains an unpaired surrogate",
}


def _problem(error: Mapping[str, Any]) -> FieldProblem:
    """A validation error as a field and a message of our own: pydantic's messages may
    quote the input (a character of a phone, a fragment of a date)."""
    location = error.get("loc") or ()
    field = str(location[0]) if location else "record"
    kind = str(error.get("type", ""))
    if kind == "string_too_long":
        limit = (error.get("ctx") or {}).get("max_length")
        message = f"is longer than {limit:,} characters" if limit else "is too long"
    else:
        message = _MESSAGES.get(kind, "is not valid")
    return FieldProblem(field=field, message=message)
