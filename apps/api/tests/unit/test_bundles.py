"""Model bundles are hostile input (ADR-0030, `scoring.bundles`): only the family's
members, bounded reads, no name from the zip used as a path, the SHA-256 checked before
the first use. Each rule refuses on its own."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import struct
import threading
import tracemalloc
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from intentguard.cli.demo import candidate as demo
from intentguard.scoring import bundles, tfidf
from intentguard.scoring.bundles import BundleError, Manifest
from support import zipcraft
from support.models import raw_zip
from support.zipcraft import Entry

GOOD = demo.members()
MANIFEST = GOOD["manifest.json"]
TFIDF = GOOD["tfidf.json"]


def _open(data: bytes, *, expected: str | None = None) -> bundles.Bundle:
    return bundles.open_bundle(io.BytesIO(data), expected_sha256=expected)


def _refused(data: bytes, match: str | None = None, *, expected: str | None = None) -> None:
    with pytest.raises(BundleError, match=match):
        _open(data, expected=expected)


def _info(name: str, *, mode: int = 0o100644) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = mode << 16
    return info


def test_a_good_bundle_opens_with_its_checksum_and_members() -> None:
    data = bundles.bundle_bytes(GOOD)

    bundle = _open(data, expected=hashlib.sha256(data).hexdigest())

    assert bundle.sha256 == hashlib.sha256(data).hexdigest() and bundle.size == len(data)
    assert bundle.manifest.family == "tfidf"
    assert dict(bundle.members) == {"manifest.json": len(MANIFEST), "tfidf.json": len(TFIDF)}
    assert bundle.read("tfidf.json") == TFIDF


def test_writing_a_bundle_twice_writes_the_same_bytes() -> None:
    assert bundles.bundle_bytes(GOOD) == bundles.bundle_bytes(dict(reversed(GOOD.items())))


def test_a_wrong_checksum_refuses_before_anything_is_read() -> None:
    _refused(bundles.bundle_bytes(GOOD), "SHA-256 differs", expected="0" * 64)


def test_an_unknown_member_refuses() -> None:
    _refused(bundles.bundle_bytes({**GOOD, "notes.txt": b""}), "does not")
    _refused(bundles.bundle_bytes({**GOOD, "model.onnx": b"x"}), "does not")


def test_a_missing_member_refuses() -> None:
    _refused(bundles.bundle_bytes({"manifest.json": MANIFEST}), "holds tfidf.json")
    _refused(bundles.bundle_bytes({"tfidf.json": TFIDF}), "holds no manifest.json")


@pytest.mark.parametrize(
    "name",
    [
        "../tfidf.json",
        "/tfidf.json",
        "x/../tfidf.json",
        "tfidf.json/",
        "sub/tfidf.json",
        "TFIDF.JSON",
    ],
)
def test_a_path_like_or_unknown_name_refuses(name: str) -> None:
    data = raw_zip([(_info("manifest.json"), MANIFEST), (_info(name), TFIDF)])
    _refused(data)


def test_two_entries_under_one_name_refuse() -> None:
    with pytest.warns(UserWarning, match="Duplicate name"):
        data = raw_zip(
            [
                (_info("manifest.json"), MANIFEST),
                (_info("tfidf.json"), TFIDF),
                (_info("tfidf.json"), b"{}"),
            ]
        )
    _refused(data, "two entries under one name")


def test_a_link_or_a_folder_refuses() -> None:
    link = raw_zip(
        [
            (_info("manifest.json"), MANIFEST),
            (_info("tfidf.json", mode=stat.S_IFLNK | 0o777), b"/etc/passwd"),
        ]
    )
    _refused(link, "a folder or a link")
    folder = raw_zip(
        [(_info("manifest.json"), MANIFEST), (_info("tfidf.json/", mode=stat.S_IFDIR | 0o755), b"")]
    )
    _refused(folder)


def test_an_oversized_member_refuses() -> None:
    big = b" " * (bundles.MEMBER_LIMITS["manifest.json"] + 1)
    _refused(bundles.bundle_bytes({**GOOD, "manifest.json": big}), "larger than its cap")


def test_a_zip_bomb_inflates_no_further_than_its_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deflated zeros under a small cap: the entry declares its true size, past the cap,
    and is refused before a byte is inflated; and the reader stops at the cap whatever an
    entry declares."""
    monkeypatch.setitem(bundles.MEMBER_LIMITS, "tfidf.json", 1024)
    bomb = raw_zip(
        [(_info("manifest.json"), MANIFEST), (_info("tfidf.json"), b"\0" * 10_000_000)],
        compression=zipfile.ZIP_DEFLATED,
    )
    assert len(bomb) < 50_000
    _refused(bomb, "larger than its cap")


def test_a_member_that_inflates_past_what_it_declared_refuses() -> None:
    """An entry whose size field was lowered after writing: the reader stops at the
    declared size, and the checksum or the stream's end refuses it."""
    data = bytearray(
        raw_zip(
            [(_info("manifest.json"), MANIFEST), (_info("tfidf.json"), b"\0" * 100_000)],
            compression=zipfile.ZIP_DEFLATED,
        )
    )
    entry = data.rfind(b"PK\x01\x02")  # the last central directory entry: tfidf.json
    size_at = entry + 24  # uncompressed size, in the central directory
    struct.pack_into("<L", data, size_at, 1000)
    _refused(bytes(data))


def test_too_many_entries_refuse_before_parsing() -> None:
    entries = [(_info("manifest.json"), MANIFEST), (_info("tfidf.json"), TFIDF)]
    entries += [(_info(f"x{n}"), b"") for n in range(bundles.MAX_ENTRIES)]
    _refused(raw_zip(entries), "more than 8 entries")


def test_a_nested_archive_refuses() -> None:
    inner = bundles.bundle_bytes(GOOD)
    _refused(bundles.bundle_bytes({**GOOD, "inner.zip": inner}), "not a member")
    # Under a member's own name it is that member's parser's to refuse: its shape before
    # parsing, or the JSON.
    nested = _open(bundles.bundle_bytes({**GOOD, "tfidf.json": inner}))
    with pytest.raises(BundleError, match=r"^tfidf\.json(: holds more| is not a JSON)"):
        tfidf.parse(nested.read("tfidf.json"))


def test_an_encrypted_entry_and_other_compressions_refuse() -> None:
    data = bytearray(bundles.bundle_bytes(GOOD))
    entry = data.rfind(b"PK\x01\x02")
    struct.pack_into("<H", data, entry + 8, 0x1)  # general purpose flags: encrypted
    _refused(bytes(data))
    bzip = raw_zip(
        [(_info("manifest.json"), MANIFEST), (_info("tfidf.json"), TFIDF)],
        compression=zipfile.ZIP_BZIP2,
    )
    _refused(bzip, "stored or deflated")


def test_what_is_not_a_zip_refuses() -> None:
    _refused(b"", "not a zip")
    _refused(b"PK\x05\x06" + b"\0" * 10, "not a zip")
    _refused(json.dumps({"a": 1}).encode(), "not a zip")


def test_a_zip64_end_record_refuses() -> None:
    data = bytearray(bundles.bundle_bytes(GOOD))
    end = data.rfind(b"PK\x05\x06")
    struct.pack_into("<H", data, end + 10, 0xFFFF)  # total entries: zip64's marker
    _refused(bytes(data), "zip64")


def test_a_file_past_the_total_cap_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bundles, "MAX_BUNDLE_BYTES", 100)
    _refused(bundles.bundle_bytes(GOOD), "larger than")


@pytest.mark.parametrize(
    ("document", "match"),
    [
        ({"format": "x", "family": "tfidf"}, "not a intentguard.bundle/1"),
        ({"format": bundles.BUNDLE_FORMAT, "family": "pickle"}, "names no family"),
        ({"format": bundles.BUNDLE_FORMAT, "family": "tfidf", "code": "x"}, "keys a manifest"),
        ({"format": bundles.BUNDLE_FORMAT, "family": "tfidf", "config": []}, "config is"),
        (
            {"format": bundles.BUNDLE_FORMAT, "family": "tfidf", "base_model": "x" * 300},
            "base_model",
        ),
    ],
)
def test_a_manifest_is_checked(document: dict[str, object], match: str) -> None:
    with pytest.raises(BundleError, match=match):
        bundles.parse_manifest(json.dumps(document).encode())


@pytest.mark.parametrize(
    "text",
    [
        '{"format": "intentguard.bundle/1", "family": "tfidf", "config": {"x": NaN}}',
        '{"format": "intentguard.bundle/1", "family": "tfidf", "config": {"x": 1e400}}',
        '{"format": "intentguard.bundle/1", "family": "tfidf", "family": "tfidf"}',
        '{"format": "intentguard.bundle/1", "family": "tfidf", "config": {"x": "\\u0000"}}',
        '{"format": "intentguard.bundle/1", "family": "tfidf", "config": '
        + "[" * 5000
        + "]" * 5000
        + "}",
        "\udcff not utf-8",
    ],
)
def test_a_manifest_holds_strict_json(text: str) -> None:
    with pytest.raises(BundleError):
        bundles.parse_manifest(text.encode("utf-8", "surrogateescape"))


def test_the_manifest_round_trips() -> None:
    manifest = Manifest(family="tfidf", base_model="repo@abc", config={"a": [1, 2]})
    assert bundles.parse_manifest(bundles.manifest_bytes(manifest)) == manifest


def _peak_bytes(call: Callable[[], object]) -> int:
    """The most memory Python allocated while `call` ran (what it raised is ignored)."""
    tracemalloc.start()
    try:
        call()
    except BundleError:
        pass
    finally:
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    return peak


def _members(**overrides: bytes) -> list[Entry]:
    return [Entry(name.encode(), data) for name, data in {**GOOD, **overrides}.items()]


# ---- the end record is read before `zipfile` parses anything (security review 4.2) ----


@pytest.mark.parametrize("comment_length", [0, 65_515, 65_516, 65_535])
def test_a_forged_central_directory_is_refused_unread(comment_length: int) -> None:
    """A zip64 end record claims 50,000 more entries than the ordinary end record admits
    to. Behind a comment of 65,516 bytes or more its locator sat outside the tail the
    pre-check read, and `zipfile` built every entry before the count was checked."""
    data = zipcraft.forged_directory(_members(), 50_000, comment_length=comment_length)
    handle = io.BytesIO(data)

    with pytest.raises(BundleError, match="zip64"):
        bundles.open_bundle(handle)
    peak = _peak_bytes(lambda: bundles.open_bundle(handle))

    assert peak < 4 * bundles.MIB  # a chunk of the hash and the tail, never the entries


# ---- a member's JSON is bounded before it is parsed (security review 4.2) ---------------

_HEAD = (
    b'{"format":"intentguard.tfidf/1","labels":["INTERESTED","UNCERTAIN","DISENGAGED"],"terms":['
)
_TAIL = (
    b'],"idf":[1.0],"coef":[[1.0],[1.0],[1.0]],"intercept":[0,0,0],"lowercase":true,'
    b'"ngram_range":[1,1],"sublinear_tf":false,"norm":null}'
)


@pytest.mark.parametrize("item", [b"[]", b"{}", b'"ab"', b"0.5", b"0"])
def test_a_small_bundle_that_inflates_into_millions_of_values_is_refused_unparsed(
    item: bytes,
) -> None:
    """8 MiB of `[],` deflates to a few kilobytes and would parse into millions of
    lists: the member's brackets, braces and commas are counted before it is parsed."""
    body = b",".join([item] * ((8 * bundles.MIB) // (len(item) + 1)))
    data = zipcraft.build(
        [
            Entry(b"manifest.json", MANIFEST, method=zipcraft.DEFLATED),
            Entry(b"tfidf.json", _HEAD + body + _TAIL, method=zipcraft.DEFLATED),
        ]
    )
    assert len(data) < 256 * bundles.KIB
    member = _open(data).read("tfidf.json")

    with pytest.raises(BundleError, match="more arrays, objects or values"):
        tfidf.parse(member)
    assert _peak_bytes(lambda: tfidf.parse(member)) < bundles.MIB


def test_the_largest_model_the_family_takes_fits_its_member_cap() -> None:
    """200,000 terms of 64 characters and the longest floats, as a trainer writes them
    (`json.dumps`' default separators): under `MEMBER_LIMITS`, and through the shape
    check and the parser."""
    width = tfidf.MAX_FEATURES
    longest = -1.2345678901234567e-300  # 24 characters, the longest repr of a float
    document = tfidf.document_of(
        labels=["INTERESTED", "UNCERTAIN", "DISENGAGED"],
        terms=[f"{index:064d}" for index in range(width)],
        idf=[-longest] * width,
        coef=[[longest] * width for _ in range(3)],
        intercept=[longest] * 3,
        lowercase=True,
        ngram_range=(1, 1),
        sublinear_tf=True,
        norm="l2",
    )
    data = json.dumps(document).encode()

    assert len(data) <= bundles.MEMBER_LIMITS["tfidf.json"]
    assert len(tfidf.parse(data).terms) == width


# ---- what `zipfile` and `json` raise of a hostile member is a refusal -------------------


@pytest.mark.parametrize(
    "payload",
    [
        b"\xff" * 32,
        b"\x00" * 7,
        b"\x01\x00\x00\xff\xff" + b"x" * 5,
        bytes(
            byte ^ 0xFF if index == 40 else byte
            for index, byte in enumerate(zipcraft.deflate_raw(TFIDF))
        ),
    ],
)
def test_a_corrupt_deflate_stream_refuses(payload: bytes) -> None:
    entries = [Entry(name.encode(), data, method=zipcraft.DEFLATED) for name, data in GOOD.items()]
    entries[1].raw_payload = payload  # tfidf.json
    _refused(zipcraft.build(entries), "cannot be read|holds other than")


def test_a_zip_version_zipfile_cannot_read_refuses() -> None:
    entries = _members()
    entries[1].version_needed = 250  # 25.0: zipfile raises NotImplementedError
    _refused(zipcraft.build(entries), "not a readable zip|cannot be read")


def test_a_name_cut_short_at_a_nul_refuses() -> None:
    """`zipfile` reads "tfidf.json\\0x" as "tfidf.json"."""
    entries = [Entry(b"manifest.json", MANIFEST), Entry(b"tfidf.json\x00.exe", TFIDF)]
    _refused(zipcraft.build(entries), "not what it seems")


@pytest.mark.parametrize(
    "manifest",
    [
        b'{"format":"intentguard.bundle/1","family":"tfidf","base_model":"\\ud800"}',
        b'{"format":"intentguard.bundle/1","family":"tfidf","config":{"a":"\\udfff"}}',
        b'{"format":"intentguard.bundle/1","family":"tfidf","config":{"\\ud800":1}}',
    ],
)
def test_text_that_is_not_utf8_refuses(manifest: bytes) -> None:
    """A lone surrogate escape parses, but no database column or log line takes it."""
    with pytest.raises(BundleError, match="not UTF-8"):
        bundles.parse_manifest(manifest)
    _refused(bundles.bundle_bytes({**GOOD, "manifest.json": manifest}), "not UTF-8")


# ---- files in the cache are opened only when they are regular files ---------------------


def test_only_a_regular_file_is_opened(tmp_path: Path) -> None:
    regular = tmp_path / "bundle.zip"
    regular.write_bytes(bundles.bundle_bytes(GOOD))
    link = tmp_path / "link.zip"
    link.symlink_to(regular)
    pipe = tmp_path / "pipe.zip"
    os.mkfifo(pipe)
    outcomes: dict[str, str] = {}

    def attempt(path: Path) -> None:
        try:
            with bundles.open_regular(path) as handle:
                outcomes[path.name] = f"opened {len(handle.read())}"
        except BundleError as exc:
            outcomes[path.name] = str(exc)

    # A pipe opened for reading blocks until a writer comes, unless it is opened
    # without blocking: on a thread, so a regression fails instead of hanging.
    threads = [
        threading.Thread(target=attempt, args=(path,), daemon=True)
        for path in (regular, link, pipe)
    ]
    for thread in threads:
        thread.start()
        thread.join(5)
    assert not any(thread.is_alive() for thread in threads)
    assert outcomes == {
        "bundle.zip": f"opened {regular.stat().st_size}",
        "link.zip": "the bundle is not a readable file",
        "pipe.zip": "the bundle is not a regular file",
    }
