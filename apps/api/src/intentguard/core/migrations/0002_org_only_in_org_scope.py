"""`intentguard_org()` is NULL unless the session is in `org` scope (ADR-0039; found in the
review of slice 5.1a).

`core/0001`'s function read `app.org_id` alone, so a session that held an organization's id
with `app.scope` set to `auth`, to `''` or to anything else was that organization's as far as
a policy's `org_id = (SELECT intentguard_org())` goes. `core/tenancy.py` cannot produce that
pair: one statement sets both settings, and only an `org` scope carries an id. This makes the
second line exact on its own: `auth` scope and no scope read no organization's rows as a fact
of the function, not of its caller's care.

The id is read only under `org`, so a malformed `app.org_id` there is still an error (22P02),
which fails closed, and under any other kind it is not read at all. `CREATE OR REPLACE` keeps
the function's owner and privileges and its place in the policies that call it; a replace
assigns every other property anew, so `STABLE` and `PARALLEL SAFE` are said again, and the
body is again a SQL-standard `RETURN`, bound when it is created. Reversed, the function is
created again as `core/0001` wrote it.
"""

from django.db import migrations

ONLY_IN_ORG_SCOPE = """
CREATE OR REPLACE FUNCTION intentguard_org() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
    RETURN CASE WHEN pg_catalog.current_setting('app.scope', true) = 'org'
                THEN NULLIF(pg_catalog.current_setting('app.org_id', true), '')::pg_catalog.uuid
           END;
"""

WHATEVER_THE_SCOPE = """
CREATE OR REPLACE FUNCTION intentguard_org() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
    RETURN NULLIF(pg_catalog.current_setting('app.org_id', true), '')::pg_catalog.uuid;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0001_tenancy")]

    operations = [migrations.RunSQL(ONLY_IN_ORG_SCOPE, reverse_sql=WHATEVER_THE_SCOPE)]
