"""The data dictionary (`docs/data-dictionary.md`) covers the schema.

Every table an IntentGuard model is stored in (managed or unmanaged, and the
tables Django creates for many-to-many fields) and every view in the schema has a
section whose heading names it. Every trigger on an IntentGuard table is named in
that table's section, and the function it calls has a section of its own. Views
and functions that third-party apps create (Procrastinate's, for instance) are
left out. The dictionary changes in the same commit as any migration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest
from django.apps import apps
from django.db import connection

DICTIONARY = Path(__file__).resolve().parents[4] / "docs" / "data-dictionary.md"
INTENTGUARD = "intentguard."
FENCED_BLOCK = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class Section:
    heading: str
    body: str  # everything down to the next heading of the same or a higher level


def dictionary_sections() -> list[Section]:
    assert DICTIONARY.is_file(), f"{DICTIONARY} is missing"
    text = FENCED_BLOCK.sub("", DICTIONARY.read_text(encoding="utf-8"))
    found = [(len(m.group(1)), m.group(2), m.start(), m.end()) for m in HEADING.finditer(text)]
    sections = []
    for index, (level, heading, _, end) in enumerate(found):
        stop = next((start for lvl, _, start, _ in found[index + 1 :] if lvl <= level), len(text))
        sections.append(Section(heading, text[end:stop]))
    return sections


def names(text: str, name: str) -> bool:
    """Whether `text` names `name` as a whole word: `decisions_decision` is not
    named by `decisions_decisioninput`."""
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text) is not None


def without_section(found: set[str], sections: list[Section]) -> list[str]:
    return sorted(name for name in found if not any(names(s.heading, name) for s in sections))


def intentguard_tables() -> set[str]:
    """The table of every IntentGuard model, managed or not, auto-created
    many-to-many tables included."""
    return {
        model._meta.db_table
        for config in apps.get_app_configs()
        if config.name.startswith(INTENTGUARD)
        for model in config.get_models(include_auto_created=True)
    }


def third_party_prefixes() -> tuple[str, ...]:
    """Table-name prefixes of the installed apps that are not IntentGuard's, as
    Django names their tables (`<app label>_`), plus `django_` for Django's own."""
    labels = (c.label for c in apps.get_app_configs() if not c.name.startswith(INTENTGUARD))
    return ("django_", *sorted(f"{label}_" for label in labels))


def schema_objects(query: str) -> set[str]:
    with connection.cursor() as cursor:
        cursor.execute(query)
        found = {name for (name,) in cursor.fetchall()}
    return {name for name in found if not name.startswith(third_party_prefixes())}


def test_every_model_table_has_a_section() -> None:
    tables = intentguard_tables()
    # Unmanaged models (views) and auto-created many-to-many tables count too.
    assert {"decisions_current", "customers_identityconflict_candidate_customers"} <= tables

    missing = without_section(tables, dictionary_sections())

    assert not missing, f"no section in docs/data-dictionary.md for the tables {missing}"


@pytest.mark.django_db
def test_every_view_has_a_section() -> None:
    views = schema_objects(
        """
        SELECT viewname FROM pg_views WHERE schemaname = current_schema()
         UNION
        SELECT matviewname FROM pg_matviews WHERE schemaname = current_schema()
        """
    )
    assert "decisions_current" in views

    missing = without_section(views, dictionary_sections())

    assert not missing, f"no section in docs/data-dictionary.md for the views {missing}"


@pytest.mark.django_db
def test_every_trigger_is_in_its_table_section_and_its_function_has_one() -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT c.relname, t.tgname, p.proname
              FROM pg_trigger t
              JOIN pg_class c ON c.oid = t.tgrelid
              JOIN pg_proc p ON p.oid = t.tgfoid
             WHERE NOT t.tgisinternal
               AND c.relnamespace = current_schema()::regnamespace
            """
        )
        tables = intentguard_tables()
        triggers = sorted(row for row in cursor.fetchall() if row[0] in tables)
    functions = schema_objects(
        "SELECT proname FROM pg_proc WHERE pronamespace = current_schema()::regnamespace"
    )
    assert ("catalog_policy", "trg_policy_append_only", "intentguard_forbid_change") in triggers
    sections = dictionary_sections()

    problems = [
        f"{trigger} is not named in the section of {table}"
        for table, trigger, _ in triggers
        if not any(names(s.heading, table) and names(s.body, trigger) for s in sections)
    ]
    problems += [
        f"no section for the function {name}()"
        for name in without_section(functions | {function for _, _, function in triggers}, sections)
    ]

    assert not problems, "docs/data-dictionary.md: " + "; ".join(problems)
