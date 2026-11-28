"""The two functions every row-security policy reads (ADR-0039), so the rule is written once.

`intentguard_org()` is the organization the session works for, or NULL; `intentguard_scope()`
is the kind of scope (`org`, `auth`, `system`), or '' for none. Both read a session setting
that `core/tenancy.py` sets with `set_config(..., false)`. `current_setting(name, true)` is
NULL for a name the session never set, and '' once it was set and cleared, so both are read
as no scope. They run as their caller (no SECURITY DEFINER) and read no table. Each body is
a SQL-standard `RETURN` (PostgreSQL 14 and later), which is parsed when the function is
created and stored with the functions and operators it resolved to, so no `search_path` of a
later caller changes what it means; a `SET search_path` clause would do the same and stop the
planner inlining it. `PARALLEL SAFE`: they only read a setting, which a parallel worker
inherits from its leader, and without it (the default is unsafe) no statement on a table
whose policy calls them could use a parallel plan. A policy calls them inside a scalar
subquery, so each runs once per statement, not once per row.
"""

from django.db import migrations

CREATE = """
CREATE FUNCTION intentguard_org() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
    RETURN NULLIF(pg_catalog.current_setting('app.org_id', true), '')::pg_catalog.uuid;
CREATE FUNCTION intentguard_scope() RETURNS text LANGUAGE sql STABLE PARALLEL SAFE
    RETURN COALESCE(pg_catalog.current_setting('app.scope', true), '');
"""

DROP = """
DROP FUNCTION intentguard_scope();
DROP FUNCTION intentguard_org();
"""


class Migration(migrations.Migration):
    initial = True

    dependencies: list[tuple[str, str]] = []

    operations = [migrations.RunSQL(CREATE, reverse_sql=DROP)]
