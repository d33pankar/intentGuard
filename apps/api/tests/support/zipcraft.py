"""Zips written byte by byte, for the hostile-bundle tests (ADR-0030): an entry may lie
about its name, its payload and its compression, and the archive may carry a zip64
end record and locator that its ordinary end record does not admit to. Python's
`zipfile` writes none of these, which is why they are built here."""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

S_IFREG = 0o100000
UTF8_NAMES = 0x800
DEFLATED = 8


@dataclass
class Entry:
    """One member: `name` as the zip spells it (bytes, so it may hold a NUL), `data` its
    uncompressed bytes, and `raw_payload`, when set, the bytes stored instead of the
    compressed `data` (a corrupt deflate stream)."""

    name: bytes
    data: bytes
    method: int = 0  # 0 stored, 8 deflated
    raw_payload: bytes | None = None
    version_needed: int = 20


def deflate_raw(data: bytes) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    return compressor.compress(data) + compressor.flush()


def local_header(entry: Entry, payload: bytes, crc: int) -> bytes:
    return (
        struct.pack(
            "<4sHHHHHIIIHH",
            b"PK\x03\x04",
            entry.version_needed,
            UTF8_NAMES,
            entry.method,
            0,
            0x21,
            crc,
            len(payload),
            len(entry.data),
            len(entry.name),
            0,
        )
        + entry.name
    )


def central_entry(entry: Entry, payload: bytes, crc: int, offset: int) -> bytes:
    return (
        struct.pack(
            "<4sBBHHHHHIIIHHHHHII",
            b"PK\x01\x02",
            20,
            3,  # made on Unix
            entry.version_needed,
            UTF8_NAMES,
            entry.method,
            0,
            0x21,
            crc,
            len(payload),
            len(entry.data),
            len(entry.name),
            0,
            0,
            0,
            0,
            (S_IFREG | 0o644) << 16,
            offset,
        )
        + entry.name
    )


def end_record(entries: int, directory_size: int, directory_at: int, comment: bytes = b"") -> bytes:
    return (
        struct.pack(
            "<4sHHHHIIH",
            b"PK\x05\x06",
            0,
            0,
            entries,
            entries,
            directory_size,
            directory_at,
            len(comment),
        )
        + comment
    )


def zip64_end_record(entries: int, directory_size: int, directory_at: int) -> bytes:
    return struct.pack(
        "<4sQHHIIQQQQ",
        b"PK\x06\x06",
        44,
        45,
        45,
        0,
        0,
        entries,
        entries,
        directory_size,
        directory_at,
    )


def zip64_locator(zip64_end_at: int) -> bytes:
    return struct.pack("<4sIQI", b"PK\x06\x07", 0, zip64_end_at, 1)


def _payload(entry: Entry) -> bytes:
    if entry.raw_payload is not None:
        return entry.raw_payload
    return deflate_raw(entry.data) if entry.method == DEFLATED else entry.data


def build(entries: list[Entry], *, comment: bytes = b"") -> bytes:
    """A zip of `entries`, each entry's headers honest about its data except where the
    entry says otherwise."""
    out = bytearray()
    directory = bytearray()
    for entry in entries:
        payload = _payload(entry)
        crc = zlib.crc32(entry.data) & 0xFFFFFFFF
        directory += central_entry(entry, payload, crc, len(out))
        out += local_header(entry, payload, crc) + payload
    directory_at = len(out)
    out += directory
    out += end_record(len(entries), len(directory), directory_at, comment)
    return bytes(out)


def forged_directory(entries: list[Entry], extra: int, *, comment_length: int) -> bytes:
    """A zip whose ordinary end record admits to `entries` alone, while a zip64 end
    record, found through a locator just before it, claims `extra` more central
    directory entries (all of them pointing at the first member). A comment of
    65,516 bytes or more puts the locator outside the last 65,557 bytes of the file."""
    out = bytearray()
    directory = bytearray()
    for entry in entries:
        crc = zlib.crc32(entry.data) & 0xFFFFFFFF
        directory += central_entry(entry, entry.data, crc, len(out))
        out += local_header(entry, entry.data, crc) + entry.data
    admitted = len(directory)
    for index in range(extra):
        directory += central_entry(Entry(b"%07d" % index, b""), b"", 0, 0)
    directory_at = len(out)
    out += directory
    zip64_end_at = len(out)
    out += zip64_end_record(len(entries) + extra, len(directory), directory_at)
    out += zip64_locator(zip64_end_at)
    out += end_record(len(entries), admitted, directory_at, b"A" * comment_length)
    return bytes(out)
