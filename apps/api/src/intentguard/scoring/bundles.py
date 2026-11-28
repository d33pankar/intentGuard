"""Model bundles (ADR-0030): one zip file holding `manifest.json` and the members its
family allows, checked as hostile input before any of its bytes is used.

- **Only the family's members.** `tfidf.json` for `tfidf`; `model.onnx`,
  `tokenizer.json` and `head.json` for `onnx_classifier`. Any other entry refuses the
  bundle: a folder, a link, a second entry under one name, an archive under any name,
  a member the family does not name. So does a member the family names that is
  missing.
- **Bounded.** The file, its central directory, its count of entries and each member
  have a cap, read from the end record before Python's `zipfile` parses anything, and
  again from the entries. Members are read in chunks that stop at the member's cap
  whatever its entry declares, so a zip bomb inflates no further than the cap. The
  members' total is capped at 600 MiB, as is the file. Encrypted entries, compression
  other than stored and deflated, zip64 and multi-disk archives are refused.
- **No name from the zip is used as a path.** Members are compared with the family's
  own names and read through their entries; nothing is extracted by name. A cached
  bundle's folder is named by its SHA-256, which the registry row holds.
- **The SHA-256 is verified before every first use.** `open_bundle` hashes the open
  file and parses that same file, so the bytes checked are the bytes read.

Pure: no Django, no network. Downloading a bundle into the cache is the registry
slice's (`modelregistry.services.artifacts`), through the object-store port.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import stat
import struct
import zipfile
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import BinaryIO

KIB = 1024
MIB = 1024 * KIB

BUNDLE_FORMAT = "intentguard.bundle/1"
MANIFEST = "manifest.json"
MAX_BUNDLE_BYTES = 600 * MIB  # the zip file, and the members' total once inflated
MAX_ENTRIES = 8  # more than any family names: a longer list is refused before parsing
MAX_CENTRAL_DIRECTORY = 64 * KIB
MAX_TEXT_FIELD = 255
CHUNK = 1 * MIB
SHA256_HEX = frozenset("0123456789abcdef")

# The members each family's bundle holds, and nothing else.
FAMILY_MEMBERS: Mapping[str, frozenset[str]] = {
    "tfidf": frozenset({MANIFEST, "tfidf.json"}),
    "onnx_classifier": frozenset({MANIFEST, "model.onnx", "tokenizer.json", "head.json"}),
}
# The most each member may hold once inflated. `tfidf.json` at its largest (200,000
# terms of at most 64 characters, `scoring.tfidf`): terms 200,000 x (64 + 2 quotes + 2
# for ", ") = 13.6 MB; idf 200,000 x (24, a float's longest repr, + 2) = 5.2 MB; coef
# three times that, 15.6 MB; the rest under 1 KiB. 34.4 MB in all, 32.8 MiB: 36 MiB
# leaves room for other whitespace. (A non-ASCII term escaped as `\uXXXX` costs six
# bytes a character: such a vocabulary at the caps is written as UTF-8.)
MEMBER_LIMITS: Mapping[str, int] = {
    MANIFEST: 64 * KIB,
    "tfidf.json": 36 * MIB,
    "head.json": 1 * MIB,
    "tokenizer.json": 64 * MIB,
    "model.onnx": MAX_BUNDLE_BYTES,
}
_MANIFEST_KEYS = frozenset({"format", "family", "base_model", "config"})
_COMPRESSIONS = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})

# The end of central directory record (APPNOTE 4.3.16) and the zip64 locator before it.
_END_SIGNATURE = b"PK\x05\x06"
_END_FORMAT = "<4s4H2LH"
_END_SIZE = struct.calcsize(_END_FORMAT)  # 22
_MAX_COMMENT = 0xFFFF
_ZIP64_LOCATOR = b"PK\x06\x07"
_ZIP64_LOCATOR_SIZE = 20
_ENCRYPTED = 0x1
# What a deterministic bundle's entries carry (`write_bundle`).
_FIXED_TIME = (1980, 1, 1, 0, 0, 0)
_UNIX = 3
_FILE_MODE = 0o100644


class BundleError(ValueError):
    """The bundle breaks a rule. The message names the rule and the member by the
    family's name for it, never the bundle's bytes or a name from the zip."""


def is_sha256(value: str) -> bool:
    return len(value) == 64 and set(value) <= SHA256_HEX


def open_regular(path: os.PathLike[str] | str) -> BinaryIO:
    """`path` opened for reading only when it is a regular file: never through a link
    (`O_NOFOLLOW`), and without blocking on a pipe left in its place (`O_NONBLOCK`)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        msg = "the bundle is not a readable file"
        raise BundleError(msg) from None
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        msg = "the bundle is not a regular file"
        raise BundleError(msg)
    return os.fdopen(descriptor, "rb")


@dataclass(frozen=True, slots=True)
class Manifest:
    """`manifest.json`: the family, the pinned base model (or blank) and the training
    configuration, plain JSON values."""

    family: str
    base_model: str = ""
    config: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Bundle:
    """A bundle that passed every rule: its hash, its size, its manifest and the size of
    each member once inflated. `read` reads a member again, bounded, from the file the
    checks read."""

    sha256: str
    size: int
    manifest: Manifest
    members: Mapping[str, int]
    _archive: zipfile.ZipFile = field(repr=False)

    def read(self, name: str) -> bytes:
        return b"".join(self.chunks(name))

    def chunks(self, name: str) -> Iterator[bytes]:
        """A member's bytes again, in bounded chunks, checked as `open_bundle` checked
        them: a large member need not be held in memory at once."""
        if name not in self.members:
            msg = f"the bundle holds no {name}"
            raise BundleError(msg)
        info = self._archive.getinfo(name)
        return _chunks(self._archive, info, min(MEMBER_LIMITS[info.filename], info.file_size))


def digest(handle: BinaryIO, *, limit: int | None = None) -> tuple[str, int]:
    """The SHA-256 and the size of what `handle` holds from its start, refused past
    `limit` bytes (the bundle's cap by default)."""
    limit = MAX_BUNDLE_BYTES if limit is None else limit
    handle.seek(0)
    hasher = hashlib.sha256()
    size = 0
    while chunk := handle.read(CHUNK):
        size += len(chunk)
        if size > limit:
            msg = f"the bundle is larger than {limit // MIB} MiB"
            raise BundleError(msg)
        hasher.update(chunk)
    return hasher.hexdigest(), size


def open_bundle(handle: BinaryIO, *, expected_sha256: str | None = None) -> Bundle:
    """The bundle in `handle` (a seekable binary file), after every rule: its hash
    first, compared with `expected_sha256` when one is given, then its structure and
    every member, read in full and bounded. The returned bundle reads from `handle`,
    which the caller keeps open while it reads."""
    sha256, size = digest(handle)
    if expected_sha256 is not None and sha256 != expected_sha256:
        msg = "the bundle's SHA-256 differs from the one recorded for it"
        raise BundleError(msg)
    _check_end_record(handle, size)
    try:
        archive = zipfile.ZipFile(handle)
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        OSError,
        ValueError,
        EOFError,
        NotImplementedError,
        zlib.error,
    ):
        msg = "the bundle is not a readable zip file"
        raise BundleError(msg) from None
    infos = archive.infolist()
    _check_entries(infos)
    by_name = {info.filename: info for info in infos}
    if MANIFEST not in by_name:
        msg = f"the bundle holds no {MANIFEST}"
        raise BundleError(msg)
    manifest = parse_manifest(_read_member(archive, by_name[MANIFEST]))
    allowed = FAMILY_MEMBERS[manifest.family]
    unknown = sorted(set(by_name) - allowed)
    if unknown:
        msg = f"the bundle holds {len(unknown)} member(s) a {manifest.family} bundle does not"
        raise BundleError(msg)
    missing = sorted(allowed - set(by_name))
    if missing:
        msg = f"a {manifest.family} bundle holds {', '.join(missing)}"
        raise BundleError(msg)
    members = _read_all(archive, [by_name[name] for name in sorted(allowed)])
    return Bundle(sha256, size, manifest, members, archive)


def _check_end_record(handle: BinaryIO, size: int) -> None:
    """The end record, read before `zipfile` parses anything: one disk, no zip64, few
    entries and a small central directory, so a forged directory of millions of
    entries is refused unread. The tail read reaches 20 bytes past the longest comment,
    so the zip64 locator `zipfile` would follow is always in it."""
    tail_size = min(size, _END_SIZE + _MAX_COMMENT + _ZIP64_LOCATOR_SIZE)
    handle.seek(size - tail_size)
    tail = handle.read(tail_size)
    at = tail.rfind(_END_SIGNATURE)
    if at < 0 or len(tail) - at < _END_SIZE:
        msg = "the bundle is not a zip file"
        raise BundleError(msg)
    _, disk, directory_disk, entries_here, entries, directory_size, directory_at, _ = struct.unpack(
        _END_FORMAT, tail[at : at + _END_SIZE]
    )
    zip64 = at >= _ZIP64_LOCATOR_SIZE and (
        tail[at - _ZIP64_LOCATOR_SIZE : at - _ZIP64_LOCATOR_SIZE + 4] == _ZIP64_LOCATOR
    )
    if zip64 or 0xFFFF in (entries, entries_here) or 0xFFFFFFFF in (directory_size, directory_at):
        msg = "the bundle is a zip64 archive, which a bundle never needs"
        raise BundleError(msg)
    if disk or directory_disk or entries_here != entries:
        msg = "the bundle spans more than one disk"
        raise BundleError(msg)
    if entries > MAX_ENTRIES:
        msg = f"the bundle holds more than {MAX_ENTRIES} entries"
        raise BundleError(msg)
    if directory_size > MAX_CENTRAL_DIRECTORY:
        msg = "the bundle's central directory is too large"
        raise BundleError(msg)


def _check_entries(infos: list[zipfile.ZipInfo]) -> None:
    if len(infos) > MAX_ENTRIES:
        msg = f"the bundle holds more than {MAX_ENTRIES} entries"
        raise BundleError(msg)
    names = [info.filename for info in infos]
    if len(set(names)) != len(names):
        msg = "the bundle holds two entries under one name"
        raise BundleError(msg)
    if any(info.orig_filename != info.filename for info in infos):
        # `zipfile` cuts a name at a NUL: "tfidf.json\0x" would pass as "tfidf.json".
        msg = "the bundle holds an entry whose name is not what it seems"
        raise BundleError(msg)
    declared = 0
    for info in infos:
        mode = info.external_attr >> 16
        if info.is_dir() or stat.S_ISDIR(mode) or stat.S_ISLNK(mode):
            msg = "the bundle holds a folder or a link"
            raise BundleError(msg)
        if info.flag_bits & _ENCRYPTED:
            msg = "the bundle holds an encrypted entry"
            raise BundleError(msg)
        if info.compress_type not in _COMPRESSIONS:
            msg = "the bundle's entries are stored or deflated, nothing else"
            raise BundleError(msg)
        if info.file_size > MEMBER_LIMITS.get(info.filename, 0):
            msg = "an entry is larger than its cap, or not a member of any bundle"
            raise BundleError(msg)
        declared += info.file_size
    if declared > MAX_BUNDLE_BYTES:
        msg = f"the members hold more than {MAX_BUNDLE_BYTES // MIB} MiB"
        raise BundleError(msg)


def _read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """A member's bytes, read in chunks up to its cap: an entry that inflates past the
    cap, or past what it declared, or whose checksum fails, is refused."""
    limit = min(MEMBER_LIMITS[info.filename], info.file_size)
    return b"".join(_chunks(archive, info, limit))


def _read_all(archive: zipfile.ZipFile, infos: list[zipfile.ZipInfo]) -> dict[str, int]:
    """Every member read through once (checksums and sizes checked, bytes dropped),
    within the bundle's total."""
    sizes: dict[str, int] = {}
    total = 0
    for info in infos:
        size = 0
        for chunk in _chunks(archive, info, min(MEMBER_LIMITS[info.filename], info.file_size)):
            size += len(chunk)
            total += len(chunk)
            if total > MAX_BUNDLE_BYTES:
                msg = f"the members hold more than {MAX_BUNDLE_BYTES // MIB} MiB"
                raise BundleError(msg)
        sizes[info.filename] = size
    return sizes


def _chunks(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> Iterator[bytes]:
    read = 0
    try:
        with archive.open(info) as member:
            while True:
                chunk = member.read(min(CHUNK, limit - read + 1))
                if not chunk:
                    break
                read += len(chunk)
                if read > limit:
                    msg = f"{info.filename} inflates past its cap"
                    raise BundleError(msg)
                yield chunk
    except BundleError:
        raise
    except (
        zipfile.BadZipFile,
        OSError,
        ValueError,
        EOFError,
        RuntimeError,  # NotImplementedError: a zip version or method zipfile cannot read
        zlib.error,
    ):
        # a corrupt deflate stream, a bad CRC, an entry overlapping another, a truncation
        msg = f"{info.filename} cannot be read from the bundle"
        raise BundleError(msg) from None
    if read != info.file_size:
        msg = f"{info.filename} holds other than it declared"
        raise BundleError(msg)


# ---- JSON members -----------------------------------------------------------------------


def _refuse_constant(name: str) -> object:
    msg = f"a bundle's JSON holds no {name}"
    raise BundleError(msg)


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):  # "1e400" reads as infinity
        msg = "a bundle's JSON holds finite numbers only"
        raise BundleError(msg)
    return value


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        msg = "a bundle's JSON object repeats a key"
        raise BundleError(msg)
    return dict(pairs)


def _strings(value: object) -> Iterator[str]:
    """Every string a JSON value holds, keys included, walked without recursion."""
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, str):
            yield current
        elif isinstance(current, dict):
            yield from current
            pending.extend(current.values())
        elif isinstance(current, list):
            pending.extend(current)


def load_json(data: bytes, *, member: str) -> object:
    """A JSON member, strictly: UTF-8, finite numbers, no repeated keys, no NUL (the
    database stores none, escaped or not)."""
    try:
        value = json.loads(
            data.decode("utf-8"),
            parse_constant=_refuse_constant,
            parse_float=_finite,
            object_pairs_hook=_unique_keys,
        )
    except BundleError:
        raise
    except UnicodeDecodeError, ValueError, RecursionError:
        msg = f"{member} is not a JSON document a bundle may hold"
        raise BundleError(msg) from None
    for text in _strings(value):
        if "\x00" in text:
            msg = f"{member} holds a NUL character"
            raise BundleError(msg)
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:  # a lone surrogate escape ("\\ud800")
            msg = f"{member} holds text that is not UTF-8"
            raise BundleError(msg) from None
    return value


def parse_manifest(data: bytes) -> Manifest:
    document = load_json(data, member=MANIFEST)
    if not isinstance(document, dict):
        msg = f"{MANIFEST} is not a JSON object"
        raise BundleError(msg)
    if set(document) - _MANIFEST_KEYS:
        # The keys are not repeated: nothing the bundle holds reaches a message.
        msg = f"{MANIFEST} holds keys a manifest does not ({', '.join(sorted(_MANIFEST_KEYS))})"
        raise BundleError(msg)
    if document.get("format") != BUNDLE_FORMAT:
        msg = f"{MANIFEST} is not a {BUNDLE_FORMAT} manifest"
        raise BundleError(msg)
    family = document.get("family")
    if not isinstance(family, str) or family not in FAMILY_MEMBERS:
        msg = f"{MANIFEST} names no family a bundle may hold"
        raise BundleError(msg)
    base_model = document.get("base_model", "")
    if not isinstance(base_model, str) or len(base_model) > MAX_TEXT_FIELD:
        msg = f"{MANIFEST}: base_model is a text of at most {MAX_TEXT_FIELD} characters"
        raise BundleError(msg)
    config = document.get("config", {})
    if not isinstance(config, dict):
        msg = f"{MANIFEST}: config is a JSON object"
        raise BundleError(msg)
    return Manifest(family=family, base_model=base_model, config=config)


def manifest_bytes(manifest: Manifest) -> bytes:
    """`manifest.json` as `write_bundle` stores it: sorted keys, two-space indents."""
    document = {
        "format": BUNDLE_FORMAT,
        "family": manifest.family,
        "base_model": manifest.base_model,
        "config": dict(manifest.config),
    }
    return (json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def write_bundle(members: Mapping[str, bytes], out: BinaryIO) -> None:
    """A bundle of `members`, byte for byte the same wherever it is written: entries in
    name order, stored uncompressed, with a fixed time and mode. The result is checked
    as any bundle is."""
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, date_time=_FIXED_TIME)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = _UNIX
            info.external_attr = _FILE_MODE << 16
            archive.writestr(info, members[name])


def bundle_bytes(members: Mapping[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    write_bundle(members, buffer)
    return buffer.getvalue()
