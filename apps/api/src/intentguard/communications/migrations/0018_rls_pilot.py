"""Row Level Security on `communications_communication`, the pilot table (ADR-0039, slice
5.1a): every ingest, scoring, list and maintenance path touches it, so a path that runs
without its scope shows at once.

A row is seen, and may be written, when its `org_id` is the organization the session works
for (`intentguard_org()`), or the session is in system scope (`intentguard_scope()`); both
read session settings that `core/tenancy.py` sets (`core/0001`). With no scope neither holds:
no row is seen and none is written. One policy for every command, its `USING` and its
`WITH CHECK` the same, so a row can be neither read from nor moved into another organization.

`FORCE` binds the table's owner too: the test suite and `migrate` connect as the owner, and
a policy the owner skipped would prove nothing. The policy names no role: it binds whoever
is not a superuser and has no BYPASSRLS, which `check_database_role` refuses to serve as
(ADR-0038). The scalar subqueries make each function run once per statement, not per row.

Foreign-key and unique checks bypass row security, so constraints behave as before. A
statement the policy refuses is SQLSTATE 42501 and can only be a bug (`tenancy_refused`).
"""

from django.db import migrations

ENABLE = """
ALTER TABLE communications_communication ENABLE ROW LEVEL SECURITY;
ALTER TABLE communications_communication FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON communications_communication
    USING (org_id = (SELECT intentguard_org())
           OR (SELECT intentguard_scope()) = 'system')
    WITH CHECK (org_id = (SELECT intentguard_org())
                OR (SELECT intentguard_scope()) = 'system');
"""

DISABLE = """
DROP POLICY tenant ON communications_communication;
ALTER TABLE communications_communication NO FORCE ROW LEVEL SECURITY;
ALTER TABLE communications_communication DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("communications", "0017_communication_guard_set"),
        ("core", "0001_tenancy"),
    ]

    operations = [migrations.RunSQL(ENABLE, reverse_sql=DISABLE)]
