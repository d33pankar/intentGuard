"""Every unmanaged model matches the view it reads, column for column.

Django's autodetector writes a `CreateModel` without foreign keys for a new
unmanaged model and ignores every later field change, so `makemigrations
--check` cannot tell when a view and its model drift apart. This test can: it
compares each unmanaged IntentGuard model's columns (names and types, as the
model would create them) with `information_schema.columns`.
"""

from __future__ import annotations

import re

import pytest
from django.apps import apps
from django.db import connection, models

VARCHAR = re.compile(r"^varchar\((\d+)\)$")


def unmanaged_models() -> list[type[models.Model]]:
    return [
        model
        for config in apps.get_app_configs()
        if config.name.startswith("intentguard.")
        for model in config.get_models()
        if not model._meta.managed
    ]


def declared_columns(model: type[models.Model]) -> dict[str, tuple[str, int | None]]:
    """Each column as the model declares it: the Postgres type name
    `information_schema` reports, and the length for `varchar(n)`."""
    columns: dict[str, tuple[str, int | None]] = {}
    for field in model._meta.concrete_fields:
        db_type, column = field.db_type(connection), field.column
        assert db_type is not None and column is not None, field
        if match := VARCHAR.match(db_type):
            columns[column] = ("character varying", int(match.group(1)))
        else:
            columns[column] = (db_type, None)
    return columns


def view_columns(table: str) -> dict[str, tuple[str, int | None]]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT column_name, data_type, character_maximum_length
              FROM information_schema.columns
             WHERE table_schema = current_schema() AND table_name = %s
            """,
            [table],
        )
        return {name: (data_type, length) for name, data_type, length in cursor.fetchall()}


@pytest.mark.django_db
def test_every_unmanaged_model_matches_its_view() -> None:
    found = unmanaged_models()
    assert {model._meta.db_table for model in found} >= {"decisions_current"}

    for model in found:
        table = model._meta.db_table
        actual = view_columns(table)
        assert actual, f"{table} does not exist in the database"
        assert declared_columns(model) == actual, f"{model.__name__} does not match {table}"
