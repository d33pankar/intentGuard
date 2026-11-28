"""Database helpers for tests."""

from __future__ import annotations

from django.db import connection
from psycopg import sql


def db_fingerprint(*tables: str) -> dict[str, str]:
    """One md5 per table over its rows as text, ordered, so that two snapshots compare:
    equal fingerprints mean the same rows, ids and timestamps included. Table names are
    composed as identifiers, never spliced into the query."""
    fingerprints: dict[str, str] = {}
    with connection.cursor() as cursor:
        for table in tables:
            query = sql.SQL(
                "SELECT coalesce(md5(string_agg(t::text, '|' ORDER BY t::text)), '') FROM {} t"
            ).format(sql.Identifier(table))
            cursor.execute(query.as_string(connection.connection))
            row = cursor.fetchone()
            assert row is not None
            fingerprints[table] = str(row[0])
    return fingerprints


def columns_holding(needle: str) -> list[str]:
    """Every `table.column` of the public schema (views included) whose text, varchar
    or json values contain `needle`: the proof that a purge left nothing behind.
    Identifiers are composed, never spliced."""
    found: list[str] = []
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "AND data_type IN ('text', 'character varying', 'jsonb', 'json') "
            "ORDER BY table_name, column_name"
        )
        columns = cursor.fetchall()
        for table, column in columns:
            query = sql.SQL("SELECT 1 FROM {} WHERE {}::text LIKE %s LIMIT 1").format(
                sql.Identifier(table), sql.Identifier(column)
            )
            cursor.execute(query.as_string(connection.connection), [f"%{needle}%"])
            if cursor.fetchone():
                found.append(f"{table}.{column}")
    return found
