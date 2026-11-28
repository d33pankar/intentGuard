"""Where live code starts a thread (ADR-0039): the whole list.

A tenancy scope lives in a context variable, and a thread nobody gave a context starts with
an empty one: no scope, so a table under a policy shows it no row. That is the safe side, but
the suite cannot see it. `tests/conftest.py` gives every thread started during a test its
starter's scope, because the tests themselves race calls on threads of their own, and a
thread live code started gets that scope too: code that reads tenant rows on a new thread
would pass its tests and read nothing when deployed.

So each place live code starts a thread, or hands work to an executor, is listed here with
what it does there. A new one fails this file until it is listed, which is the moment to
decide how its work gets a scope: enter one inside the thread's own function, on the thread
that runs the queries. `asgiref`'s `sync_to_async` and `async_to_sync` are not listed: they
copy the caller's context to the thread and back (`core/tenancy.py`).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "intentguard"

# A name that starts a thread or hands a callable to one, however it is reached.
STARTS = frozenset(
    {
        "Thread",
        "Timer",
        "ThreadPoolExecutor",
        "ProcessPoolExecutor",
        "run_in_executor",
        "to_thread",
        "start_new_thread",
    }
)

# (file under src/intentguard, the name) -> what runs there, and why it needs no scope.
THREADS: dict[tuple[str, str], str] = {
    ("cli/management/commands/scoring_worker.py", "Thread"): (
        "the warm-up: loads the built-in scorers' weights beside the worker's start; "
        "it reads no table"
    ),
    ("scoring/llm/exchange.py", "ThreadPoolExecutor"): (
        "a provider exchange's event loop, when the caller's thread already runs one: "
        "HTTP only, and `scoring` imports no Django, so it holds no connection"
    ),
}


def starts_in(source: str) -> set[str]:
    """The names of `STARTS` that `source` refers to: used, imported, or as an attribute."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name) and node.id in STARTS:
            found.add(node.id)
        elif isinstance(node, ast.Attribute) and node.attr in STARTS:
            found.add(node.attr)
        elif isinstance(node, ast.ImportFrom):
            found |= {alias.name for alias in node.names if alias.name in STARTS}
    return found


def test_live_code_starts_a_thread_only_where_this_file_lists() -> None:
    found = {
        (str(path.relative_to(SRC)), name)
        for path in sorted(SRC.rglob("*.py"))
        for name in starts_in(path.read_text(encoding="utf-8"))
    }
    assert found == set(THREADS), sorted(found ^ set(THREADS))
    assert all(reason.strip() for reason in THREADS.values())


SEEN = {
    "a thread": ("import threading\nthreading.Thread(target=print).start()\n", {"Thread"}),
    "a thread, imported under another name": (
        "from threading import Thread as Worker\nWorker(target=print).start()\n",
        {"Thread"},
    ),
    "a timer": ("import threading\nthreading.Timer(1, print).start()\n", {"Timer"}),
    "an executor": (
        "from concurrent.futures import ThreadPoolExecutor\n"
        "with ThreadPoolExecutor() as pool:\n    pool.submit(print)\n",
        {"ThreadPoolExecutor"},
    ),
    "the loop's executor": (
        "async def f(loop):\n    await loop.run_in_executor(None, print)\n",
        {"run_in_executor"},
    ),
    "asyncio's thread": (
        "import asyncio\nasync def f():\n    await asyncio.to_thread(print)\n",
        {"to_thread"},
    ),
    "the low-level start": (
        "import _thread\n_thread.start_new_thread(print, ())\n",
        {"start_new_thread"},
    ),
}
UNSEEN = (
    "import threading\nfrom asgiref.sync import sync_to_async\n"
    "LOCK = threading.Lock()\n"
    "async def f():\n    await sync_to_async(print)()\n    return threading.current_thread()\n"
)


@pytest.mark.parametrize("case", SEEN)
def test_the_scan_sees(case: str) -> None:
    source, expected = SEEN[case]
    assert starts_in(source) == expected


def test_the_scan_leaves_locks_and_the_context_copying_bridge_alone() -> None:
    assert starts_in(UNSEEN) == set()
