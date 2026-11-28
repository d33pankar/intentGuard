"""The formula guard for text cells, shared by every CSV reader and writer.

A spreadsheet evaluates a cell that starts with `=`, `+`, `-`, `@`, a tab or a
carriage return. The writer prefixes such a cell with `'`, so the spreadsheet shows
the text instead of evaluating it, and the reader strips that prefix again. A cell
that starts with the guard itself is guarded too, so `unguard(guard(text)) == text`
for every text. Numbers are never touched.
"""

from __future__ import annotations

FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
GUARD = "'"
# What the writer prefixes with the guard: a formula start, or a guard itself, so
# that the reader's stripping of one guard always gives the text back.
GUARDED_STARTS = (*FORMULA_STARTS, GUARD)


def unguard(value: str) -> str:
    """The text the writer guarded, as it was: one guard stripped when what follows is
    a formula start or another guard (`unguard(guard(text)) == text` for every text)."""
    if len(value) > 1 and value[0] == GUARD and value[1] in GUARDED_STARTS:
        return value[1:]
    return value


def guard(value: str) -> str:
    """Text that a spreadsheet would otherwise read as a formula, made inert; text that
    starts with a guard is guarded too, so that the reader's stripping gives it back."""
    return GUARD + value if value[:1] in GUARDED_STARTS else value
