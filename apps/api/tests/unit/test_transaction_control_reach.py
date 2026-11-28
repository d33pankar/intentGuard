"""Live code has no transaction control of its own (ADR-0039, the limit of layer 4).

Postgres undoes a `SET` made in a transaction or savepoint that rolls back, and the tenancy
scope is a `SET`. `core/tenancy.py` learns of a rollback in two ways: Django's transaction
API drops the witness it left in the commit hooks, and a statement that goes through
Django's cursor is read for `ROLLBACK` or `ABORT`. A rollback sent on the driver's own
connection is seen by neither, and a transaction or savepoint made by hand is one the
witness was not registered under. So live code makes transactions with `atomic()` alone,
and this file fails for anything else:

- Django's transaction calls below `atomic` (`savepoint_create`, `savepoint_rollback`,
  `savepoint_commit`, `transaction.savepoint`, `clean_savepoints`, `set_autocommit`), a
  connection of the backend's own making (`get_new_connection`), and `commit()` or
  `rollback()` called on anything;
- the driver's connection behind Django's (`connection.connection`,
  `connections[...].connection`, `cursor.connection`);
- SQL text that controls a transaction: `ROLLBACK`, `ABORT`, `BEGIN`, `SAVEPOINT`, `COMMIT`,
  `START TRANSACTION`, and a procedure (`CALL`, `PROCEDURE`), which may end the
  transaction itself. In upper case in any string that is not a docstring (the project
  writes SQL keywords so), and in any case, with `END` as a statement, in a string handed
  to `execute`, `RunSQL` or `SQL`, directly or by a name assigned in the same file.

Each real use is in `ALLOWED` with its reason. What the scan cannot see is a statement put
together elsewhere and executed under a name it cannot follow; through Django's cursor
layer 4 still reads that one's text when it runs.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "intentguard"

CALLS = frozenset(
    {
        "savepoint_create",
        "savepoint_rollback",
        "savepoint_commit",
        "savepoint",
        "clean_savepoints",
        "set_autocommit",
        "get_new_connection",
    }
)
ENDS = frozenset({"commit", "rollback"})  # called on anything: a connection's, Django's or not
RAW = "the driver's connection"
# The names Django's connection goes by where one is in hand.
WRAPPERS = frozenset({"connection", "wrapper", "cursor"})
WORDS = r"ROLLBACK|ABORT|BEGIN|SAVEPOINT|COMMIT|START\s+TRANSACTION|CALL|PROCEDURE"
AS_WRITTEN = re.compile(rf"\b(?:{WORDS})\b")
ANY_CASE = re.compile(rf"\b(?:{WORDS})\b", re.IGNORECASE)
# `END` commits too, but only as a statement: a `CASE ... END` in a query is not one.
END_STATEMENT = re.compile(r"(?:\A|;)\s*(END)\b\s*(?:TRANSACTION\b|WORK\b|AND\b|;|\Z)", re.I)
EXECUTES = frozenset({"execute", "executemany", "RunSQL", "SQL", "raw", "RawSQL"})
PLPGSQL = re.compile(r"LANGUAGE\s+plpgsql", re.IGNORECASE)

# (file under src/intentguard, what) -> why it is not transaction control of live code's own.
# A file is listed whole only where its job is the scope's statements themselves.
ALLOWED: dict[tuple[str, str], str] = {
    ("core/tenancy.py", "*"): (
        "the scope's own layers: the driver's cursor carries the SET, so no query count and "
        "no wrapper sees it, and the two words are the ones it reads statements for"
    ),
    ("core/tenancy_session.py", "commit"): (
        "the pool's reset, on the driver's connection the pool hands it: the cleared "
        "settings are committed when a connection came back inside a transaction"
    ),
}
# In a migration, `BEGIN` opens a PL/pgSQL function's block (`BEGIN ... END`): it starts no
# transaction. Allowed only in a string that declares the language, and no other word is.
BLOCK_OPENER = "BEGIN"


def _files() -> Iterator[Path]:
    yield from sorted(SRC.rglob("*.py"))


def _docstrings(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _strings(node: ast.AST) -> Iterator[str]:
    for part in ast.walk(node):
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            yield part.value


def _is_raw_connection(node: ast.Attribute) -> bool:
    """`<Django's connection>.connection`: the proxy's, a wrapper's, one of `connections`,
    a cursor's, or the attribute twice in a row on anything."""
    if node.attr != "connection":
        return False
    base = node.value
    return (
        (isinstance(base, ast.Name) and base.id in WRAPPERS)
        or (isinstance(base, ast.Attribute) and base.attr == "connection")
        or (
            isinstance(base, ast.Subscript)
            and isinstance(base.value, ast.Name)
            and base.value.id == "connections"
        )
    )


def _called(node: ast.Call) -> str | None:
    target = node.func
    return getattr(target, "id", None) or getattr(target, "attr", None)


def _sql_words(text: str, *, executed: bool) -> set[str]:
    found = AS_WRITTEN.findall(text)
    if executed:
        found += ANY_CASE.findall(text) + END_STATEMENT.findall(text)
    return {" ".join(word.upper().split()) for word in found}


def _assigned(tree: ast.AST) -> dict[str, list[str]]:
    """The strings each plain name is assigned anywhere in the file."""
    assigned: dict[str, list[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    assigned.setdefault(target.id, []).extend(_strings(node.value))
    return assigned


def _named(tree: ast.AST) -> set[str]:
    """The transaction calls and the driver's connection, wherever they are named."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if node.attr in CALLS:
                found.add(node.attr)
            if _is_raw_connection(node):
                found.add(RAW)
        elif isinstance(node, ast.Name) and node.id in CALLS:
            found.add(node.id)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ENDS:
                found.add(node.func.attr)
    return found


def _written(tree: ast.AST) -> set[str]:
    """The words in upper case, in any string that is not a docstring."""
    docstrings = _docstrings(tree)
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or id(node) in docstrings:
            continue
        if isinstance(node.value, str):
            found |= _sql_words(node.value, executed=False)
    return found


def _executed(tree: ast.AST) -> set[str]:
    """The words in any case, in what is handed to `execute`, `RunSQL` or `SQL`: the
    strings in the arguments, and those assigned to a name the arguments use."""
    assigned = _assigned(tree)
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or _called(node) not in EXECUTES:
            continue
        for argument in (*node.args, *(keyword.value for keyword in node.keywords)):
            texts = list(_strings(argument))
            for part in ast.walk(argument):
                if isinstance(part, ast.Name):
                    texts += assigned.get(part.id, [])
            for text in texts:
                found |= _sql_words(text, executed=True)
    return found


def control_in(source: str) -> set[str]:
    """What `source` holds of the above: the calls' names, `RAW`, and the SQL words."""
    tree = ast.parse(source)
    return _named(tree) | _written(tree) | _executed(tree)


def _block_openers_only(source: str) -> bool:
    """Every string of a migration that says `BEGIN` declares PL/pgSQL."""
    tree = ast.parse(source)
    return all(PLPGSQL.search(text) for text in _strings(tree) if AS_WRITTEN.search(text))


def _allowed(relative: str, found: set[str], source: str) -> set[str]:
    if (relative, "*") in ALLOWED:
        return set()
    left = {what for what in found if (relative, what) not in ALLOWED}
    if "migrations" in Path(relative).parts and _block_openers_only(source):
        # `END` closes the same block, and is read only in an executed string.
        left -= {BLOCK_OPENER, "END"}
    return left


def test_live_code_controls_no_transaction_by_hand() -> None:
    found = {}
    for path in _files():
        source = path.read_text(encoding="utf-8")
        relative = str(path.relative_to(SRC))
        left = _allowed(relative, control_in(source), source)
        if left:
            found[relative] = sorted(left)
    assert found == {}


def test_every_exception_is_still_a_real_use_with_a_reason() -> None:
    for (relative, what), reason in ALLOWED.items():
        assert reason.strip()
        held = control_in((SRC / relative).read_text(encoding="utf-8"))
        assert held if what == "*" else what in held, (relative, what)


def test_a_migrations_only_word_is_a_function_bodys_block() -> None:
    """The rule for migrations is what the migrations hold today: `BEGIN`, in strings that
    declare PL/pgSQL, and nothing else. A `COMMIT` or a `ROLLBACK` in one fails above."""
    words: set[str] = set()
    for path in _files():
        if "migrations" in path.parts:
            source = path.read_text(encoding="utf-8")
            words |= control_in(source) - {"END"}
            assert _block_openers_only(source), path
    assert words == {BLOCK_OPENER}


SEEN = {
    "a savepoint made by hand": (
        "def f(connection):\n    sid = connection.savepoint_create()\n"
        "    connection.savepoint_rollback(sid)\n",
        {"savepoint_create", "savepoint_rollback"},
    ),
    "the transaction module's own": (
        "from django.db import transaction\ndef f():\n    return transaction.savepoint()\n",
        {"savepoint"},
    ),
    "the name, imported": ("from django.db.transaction import savepoint_commit\n", set()),
    "the name, imported and used": (
        "from django.db.transaction import savepoint_commit\n"
        "def f(sid):\n    savepoint_commit(sid)\n",
        {"savepoint_commit"},
    ),
    "autocommit switched off": (
        "def f(connection):\n    connection.set_autocommit(False)\n",
        {"set_autocommit"},
    ),
    "a rollback called on a connection": (
        "def f(connection):\n    connection.rollback()\n",
        {"rollback"},
    ),
    "the driver's connection": (
        "from django.db import connection\n"
        "def f():\n    connection.connection.execute('select 1')\n",
        {RAW},
    ),
    "the driver's connection, by alias": (
        "from django.db import connections\n"
        "def f():\n    return connections['default'].connection\n",
        {RAW},
    ),
    "the driver's connection, off a cursor": (
        "def f(cursor):\n    cursor.connection.rollback()\n",
        {RAW, "rollback"},
    ),
    "a connection of the backend's own making": (
        "def f(connection):\n    return connection.get_new_connection({})\n",
        {"get_new_connection"},
    ),
    "the words, as the project writes SQL": (
        "UNDO = 'ROLLBACK TO SAVEPOINT s1'\nOPEN = 'START  TRANSACTION'\n",
        {"ROLLBACK", "SAVEPOINT", "START TRANSACTION"},
    ),
    "lower case, executed": (
        "def f(cursor):\n    cursor.execute('begin')\n    cursor.execute('abort')\n",
        {"BEGIN", "ABORT"},
    ),
    "lower case, executed by a name": (
        "undo = 'rollback to savepoint s1'\ndef f(cursor):\n    cursor.execute(undo)\n",
        {"ROLLBACK", "SAVEPOINT"},
    ),
    "composed, then executed": (
        "from psycopg import sql\n"
        "def f(cursor, name):\n"
        "    cursor.execute(sql.SQL('release savepoint {}; commit').format(name))\n",
        {"SAVEPOINT", "COMMIT"},
    ),
    "end, the other spelling of commit": (
        "def f(cursor):\n    cursor.execute('select 1; end')\n    cursor.execute('END WORK')\n",
        {"END"},
    ),
    "a procedure, which may end the transaction": (
        "def f(cursor):\n    cursor.execute('call settle()')\n",
        {"CALL"},
    ),
}
UNSEEN = '''"""A docstring may say ROLLBACK, COMMIT and BEGIN."""
from django.db import transaction

HELP = "Commit these exports as they are first"  # prose, in its own case
FIELD = "commit"


def f(storage, cursor):
    """SAVEPOINT in a docstring."""
    client = storage.connection.meta.client  # the object store's, not the database's
    with transaction.atomic(savepoint=False):
        cursor.execute("SELECT CASE WHEN a THEN 1 END FROM t")
    transaction.on_commit(lambda: None)
    return client
'''


@pytest.mark.parametrize("case", SEEN)
def test_the_scan_sees(case: str) -> None:
    source, expected = SEEN[case]
    assert control_in(source) == expected


def test_the_scan_leaves_prose_docstrings_and_atomic_alone() -> None:
    assert control_in(UNSEEN) == set()
