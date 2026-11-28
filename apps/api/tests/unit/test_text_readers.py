"""Who may read the benchmark's texts (ADR-0028).

Texts reach code through `FileDataset.records` alone, which hands the test split to
final and reproduction runs only. Two older readers skip that guard:
`scoring.benchmark.load_benchmark` and `split_records`, kept for the Phase 1 harness
(`tests/unit/test_benchmark_harness.py`). This scan holds the application code and
the research scripts under `experiments/` to the rule: neither names those two
readers, nor the texts `FileDataset` keeps for `records`. Tests may.
"""

from __future__ import annotations

import ast
from dataclasses import fields
from pathlib import Path

import pytest

from intentguard.domain.research import SplitRefusedError
from intentguard.scoring.dataset_files import FileDataset, FileItem, read_folder

REPO = Path(__file__).resolve().parents[4]
SOURCES = REPO / "apps" / "api" / "src" / "intentguard"
SCRIPTS = REPO / "experiments"
BENCHMARK = SOURCES / "scoring" / "benchmark.py"
DATASET_FILES = SOURCES / "scoring" / "dataset_files.py"
UNGUARDED = frozenset({"load_benchmark", "split_records"})
TEXTS = "_texts"
MULTICHANNEL = REPO / "apps" / "api" / "tests" / "fixtures" / "multichannel" / "v0"


def _names(tree: ast.AST) -> list[tuple[int, str]]:
    """Every name a module imports or reads as an attribute, with its line."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.Attribute):
            found.append((node.lineno, node.attr))
        elif isinstance(node, ast.Name):
            found.append((node.lineno, node.id))
    return found


def _offenders(path: Path, forbidden: frozenset[str]) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return [
        f"{path.relative_to(REPO)}:{line} {name}"
        for line, name in _names(tree)
        if name in forbidden
    ]


def test_no_application_code_or_script_reads_texts_past_the_guard() -> None:
    modules = [*SOURCES.rglob("*.py"), *SCRIPTS.rglob("*.py")]
    assert BENCHMARK in modules and DATASET_FILES in modules

    offenders = [
        offence for path in modules if path != BENCHMARK for offence in _offenders(path, UNGUARDED)
    ]
    offenders += [
        offence
        for path in modules
        if path != DATASET_FILES
        for offence in _offenders(path, frozenset({TEXTS}))
    ]

    assert offenders == []


def test_an_item_carries_its_texts_hash_never_its_text() -> None:
    assert "text" not in {field.name for field in fields(FileItem)}
    assert "text_sha256" in {field.name for field in fields(FileItem)}
    texts = next(field for field in fields(FileDataset) if field.name == TEXTS)
    assert texts.repr is False


def test_a_multichannel_text_is_read_through_the_same_guard() -> None:
    """Slice 4.9: a case's texts come through `FileDataset.records` too, each with its
    case, the case's label, its channel and its order, and the test split only for a
    final or a reproduction run; a fusion run scores nothing else."""
    files = read_folder(MULTICHANNEL)

    train = files.records("train", purpose="selection")
    assert {(r.case, r.channel) for r in train} == {
        (i.case_key, i.channel) for i in files.items if i.split == "train"
    }
    assert all(r.case_label and r.order >= 1 for r in train)
    with pytest.raises(SplitRefusedError):
        files.records("test", purpose="selection")
    assert len(files.records("test", purpose="final")) == files.split_size("test")
    assert "case_label" in {field.name for field in fields(FileItem)}


FUSION_SERVICE = SOURCES / "experiments" / "services" / "fusion.py"


def _case_reads(path: Path) -> list[str]:
    """Each call of `records` that passes `cases` other than a plain False."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else None
        if name != "records":
            continue
        for keyword in node.keywords:
            if keyword.arg == "cases" and not (
                isinstance(keyword.value, ast.Constant) and keyword.value.value is False
            ):
                found.append(f"{path.relative_to(REPO)}:{node.lineno}")
    return found


def test_only_a_fusion_run_reads_a_cases_texts() -> None:
    """`records(cases=True)` reads a multichannel text with no label of its own; a
    fusion run alone may (`experiments/services/fusion.py`), every other reader is
    text-level."""
    modules = [*SOURCES.rglob("*.py"), *SCRIPTS.rglob("*.py")]

    readers = {line for path in modules for line in _case_reads(path)}

    assert readers and {line.split(":")[0] for line in readers} == {
        str(FUSION_SERVICE.relative_to(REPO))
    }
