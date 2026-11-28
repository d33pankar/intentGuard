"""The frozen benchmark's bytes are pinned (ADR-0028).

`datasets/` is never written: a changed byte fails here before any number moves. The
registry's checksums of the folder are pinned too, so a change to how the reader
hashes items would show here rather than as a registered version that no longer
matches its folder.
"""

import hashlib
from pathlib import Path

from intentguard.scoring.dataset_files import FROZEN_LABEL_RULE, read_folder

DATASETS = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"
PINNED = {
    "manifest.json": "845a5ac8ec6fb782bf82bd25ccc228881e1d16f9818d7a5bdef61adeec6255d8",
    "wts_benchmark.jsonl": "9577ba052d8119766582c2cd17dec38ced5d49cd49e2d91edaf4f7c11cb4d2b6",
}
CONTENT_SHA256 = "21ef0959be863d37817ca202c9ca6f4fb796e1ade36e92716a23ff2f05e991be"
MANIFEST_SHA256 = "048a79516e24535e428612c25d66055b9d2fd396fec35dce555bc2e3661beb95"


def test_the_frozen_files_keep_their_bytes() -> None:
    hashes = {name: hashlib.sha256((DATASETS / name).read_bytes()).hexdigest() for name in PINNED}

    assert hashes == PINNED
    # Dotfiles (a `.DS_Store` Finder leaves) are not part of the dataset.
    listed = sorted(path.name for path in DATASETS.iterdir() if not path.name.startswith("."))
    assert listed == sorted(PINNED)


def test_the_reader_registers_the_pinned_bytes() -> None:
    files = read_folder(DATASETS)

    assert files.files == PINNED
    assert (files.layout, files.version, files.seed) == ("frozen", 1, 42)
    assert files.label_rule == FROZEN_LABEL_RULE and not files.provisional
    assert (files.content_sha256, files.manifest_sha256) == (CONTENT_SHA256, MANIFEST_SHA256)


def test_the_manifest_counts_what_the_checked_facts_say() -> None:
    """11-phase-4-plan.md, "Checked against the code": 62 items, 22 / 17 / 23, and the
    labels of each split."""
    counts = read_folder(DATASETS).manifest["counts"]

    assert counts == {
        "items": 62,
        "split": {"test": 23, "train": 22, "val": 17},
        "label": {"DISENGAGED": 17, "INTERESTED": 14, "UNCERTAIN": 31},
        "split_label": {
            "test": {"DISENGAGED": 6, "INTERESTED": 4, "UNCERTAIN": 13},
            "train": {"DISENGAGED": 6, "INTERESTED": 7, "UNCERTAIN": 9},
            "val": {"DISENGAGED": 5, "INTERESTED": 3, "UNCERTAIN": 9},
        },
        "scenario": {
            "clear_interest": 8,
            "contradictory": 8,
            "explicit_rejection": 8,
            "not_now": 8,
            "opt_out": 6,
            "polite_deflection": 10,
            "thin_reply": 6,
            "varied_style": 8,
        },
        "style": {},
        "channel": {},
    }
