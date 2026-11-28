"""Live code reaches the guards only through the communication's set (ADR-0037).

Ingest reads `GUARD_SET` once, writes the name on the communication and routes its job by it;
the worker, a shadow job, a retry and a provider batch read that name (`core.guards.
guards_named(communication.guard_set)`), never their own process's setting. A mixed rollout
(the api on `v2`, a worker still on `v1`) then decides each communication by the set that
routed it. These scans hold the code to it: a hard-coded set, a direct call of a `v1` rule
or a read of the setting anywhere else would route by one set and decide by another."""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterator
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
SRC = REPO / "apps" / "api" / "src" / "intentguard"
LIVE = ("communications", "decisions", "worker")
PIPELINE = SRC / "scoring" / "pipeline.py"
INGEST = SRC / "communications" / "services" / "ingestion.py"

GUARDED = {"assess", "decided_by_guard", "needs_model", "opt_out_guard"}
# The position of the guard set among a function's positional arguments.
POSITIONAL = {"decided_by_guard": 2, "needs_model": 2, "opt_out_guard": 3}
# What `domain.signals` holds of the guards: reaching it from live code skips the set.
RULES = {
    "opt_out_detected",
    "bare_response_detected",
    "guard_definition",
    "OPT_OUT_PATTERNS",
    "BARE_TOKENS",
    "BARE_WORD_RE",
    "MIN_SUBSTANTIVE_WORDS",
}
GUARD_MODULES = ("intentguard.domain.guards_hindi", "intentguard.domain.hindi_words")


def _live_files() -> Iterator[Path]:
    for name in LIVE:
        for path in sorted((SRC / name).rglob("*.py")):
            if "migrations" not in path.parts:
                yield path
    yield PIPELINE


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _where(path: Path, node: ast.AST) -> str:
    return f"{path.relative_to(REPO)}:{getattr(node, 'lineno', 0)}"


def test_the_live_code_is_found() -> None:
    files = list(_live_files())
    assert INGEST in files and PIPELINE in files and len(files) > 30


def _unnamed_calls(path: Path, tree: ast.Module) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        target = node.func
        if target.attr not in GUARDED or getattr(target.value, "id", "") != "pipeline":
            continue
        positional = POSITIONAL.get(target.attr, 99)  # assess: by keyword alone
        named = len(node.args) >= positional or any(
            keyword.arg == "guards" for keyword in node.keywords
        )
        if not named:
            found.append(f"{_where(path, node)} {target.attr}")
    return found


def _bypasses(path: Path, tree: ast.Module) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            names = {alias.name for alias in node.names}
            if node.module == "intentguard.domain.signals" and names & RULES:
                found.append(f"{_where(path, node)} imports {sorted(names & RULES)}")
            if node.module in GUARD_MODULES:
                found.append(f"{_where(path, node)} imports {node.module}")
            if node.module == "intentguard.domain" and names & {"guards_hindi", "hindi_words"}:
                found.append(f"{_where(path, node)} imports {sorted(names)}")
            if node.module == "intentguard.domain.guards":
                allowed = {"GuardSet", "V1"} if path == PIPELINE else {"GuardSet"}
                if names - allowed:
                    found.append(f"{_where(path, node)} imports {sorted(names - allowed)}")
        elif isinstance(node, ast.Attribute) and node.attr in RULES:
            if getattr(node.value, "id", "") == "signals":
                found.append(f"{_where(path, node)} reads signals.{node.attr}")
    return found


def _settings_reads(path: Path, tree: ast.Module) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "GUARD_SET":
            found.append(f"{_where(path, node)} reads the setting")
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id == "configured_guards" and path != INGEST:
            found.append(f"{_where(path, node)} reads the process's guard set")
        if node.func.id == "guards_named":
            argument = node.args[0] if node.args else None
            if not (isinstance(argument, ast.Attribute) and argument.attr == "guard_set"):
                found.append(f"{_where(path, node)} names a set that is no communication's")
    return found


def _rewrites(path: Path, tree: ast.Module) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr == "update" and "guard_set" in {kw.arg for kw in node.keywords}:
            found.append(f"{_where(path, node)} updates guard_set")
        if node.func.attr == "save":
            for keyword in node.keywords:
                strings = (n for n in ast.walk(keyword.value) if isinstance(n, ast.Constant))
                if keyword.arg == "update_fields" and any(n.value == "guard_set" for n in strings):
                    found.append(f"{_where(path, node)} saves guard_set")
    return found


def _scan(check: Callable[[Path, ast.Module], list[str]]) -> list[str]:
    return [problem for path in _live_files() for problem in check(path, _tree(path))]


def test_every_live_call_of_the_guards_names_a_set() -> None:
    """A call that falls back to the default would route by one set and decide by another."""
    assert _scan(_unnamed_calls) == []


def test_live_code_reaches_the_rules_only_through_a_guard_set() -> None:
    """No live module imports a rule of `domain.signals`, a Hindi list or a set by name
    (`V1`, `V2`, `guard_set`, `GUARD_SETS`): the set comes from `core.guards`. The pipeline
    alone names `v1`, as the default of a parameter."""
    assert _scan(_bypasses) == []


def test_the_pipeline_names_v1_only_as_a_default() -> None:
    tree = _tree(PIPELINE)
    allowed: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.arguments):
            defaults = [*node.defaults, *(d for d in node.kw_defaults if d is not None)]
            for default in defaults:
                allowed.update(id(n) for n in ast.walk(default))
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "guard_set":
            assert node.value is not None
            allowed.update(id(n) for n in ast.walk(node.value))
    names = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in {"V1", "V2"}]
    assert names and [_where(PIPELINE, n) for n in names if id(n) not in allowed] == []


def test_the_setting_is_read_by_ingest_alone() -> None:
    """`configured_guards()` (the setting) is called where a communication is created; every
    `guards_named(...)` is given a `guard_set` attribute, a communication's own name; nothing
    else reads `settings.GUARD_SET`."""
    assert _scan(_settings_reads) == []


def test_a_communications_set_is_written_once_at_ingest() -> None:
    """Nothing updates `Communication.guard_set` after the row is created: no `update(
    guard_set=...)` and no `save(update_fields=[..."guard_set"...])` in the live code."""
    assert _scan(_rewrites) == []


BAD = """
from intentguard.domain.signals import opt_out_detected, split_evidence
from intentguard.domain.guards import V2, guard_set, GuardSet
from intentguard.domain import guards_hindi
from intentguard.domain.guards_hindi import hindi_opt_out
from django.conf import settings

def run(communication, text):
    pipeline.assess(prepared, scorer, params)
    pipeline.needs_model(text)
    pipeline.opt_out_guard(prepared, scorer)
    signals.opt_out_detected(text)
    guards = guards_named("v2")
    other = configured_guards()
    name = settings.GUARD_SET
    Communication.objects.filter(pk=1).update(guard_set="v1")
    communication.save(update_fields=["guard_set", "updated_at"])
"""
GOOD = """
from intentguard.domain.guards import GuardSet
from intentguard.core.guards import guards_named

def run(communication, text):
    pipeline.assess(prepared, scorer, params, guards=guards_named(communication.guard_set))
    pipeline.needs_model(text, guards_named(communication.guard_set))
    pipeline.opt_out_guard(prepared, scorer, guards_named(communication.guard_set))
    communication.save(update_fields=["status", "updated_at"])
"""


def test_the_scans_find_what_they_look_for() -> None:
    """A snippet that breaks every rule is reported by each scan, and one that keeps them is
    not, so a scan that never finds anything would fail here."""
    bad, good = ast.parse(BAD), ast.parse(GOOD)
    where = SRC / "communications" / "services" / "x.py"

    assert len(_unnamed_calls(where, bad)) == 3
    # signals' rule, guards' V2 and guard_set, the Hindi module twice
    assert len(_bypasses(where, bad)) == 5
    assert len(_settings_reads(where, bad)) == 3  # the setting, configured_guards, "v2"
    assert len(_rewrites(where, bad)) == 2
    for check in (_unnamed_calls, _bypasses, _settings_reads, _rewrites):
        assert check(where, good) == []
