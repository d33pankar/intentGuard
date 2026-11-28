"""The pilot policy's system arm, written so the planner can estimate it (ADR-0039; found in
the review of slice 5.1a).

`communications/0018` wrote the arm as `(SELECT intentguard_scope()) = 'system'`: a subquery's
result compared with a constant. The planner cannot see into the subquery, so it gives the
comparison its default for an equality with an unknown value, 0.005, and the whole `OR` about
`1 / (organizations) + 0.005`. That factor multiplied every row estimate of every scan of the
table, in every scope, on top of the selector's own `org_id = ...`: an organization holding
thousands of rows was planned for a few dozen, and the first page of its list was read by
fetching and sorting all of its rows instead of walking the newest first.

With the comparison inside the subquery, `(SELECT intentguard_scope() = 'system')`, the arm is
a boolean the planner estimates at one half, so the `OR` is about one half and an estimate is
off by a factor of two, not fifty to two hundred. The truth table is the same
(`intentguard_scope()` is never NULL) and each function still runs once per statement.
`tests/integration/test_rls_estimate.py` holds the estimate, and shows the old expression
failing it. This is the expression the other tables' policies copy (5.1b).

`ALTER POLICY` takes an exclusive lock on the table for the statement. Reversed, the policy
has `0018`'s expressions again, exactly.
"""

from django.db import migrations

ESTIMABLE = """
ALTER POLICY tenant ON communications_communication
    USING (org_id = (SELECT intentguard_org())
           OR (SELECT intentguard_scope() = 'system'))
    WITH CHECK (org_id = (SELECT intentguard_org())
                OR (SELECT intentguard_scope() = 'system'));
"""

AS_0018_WROTE_IT = """
ALTER POLICY tenant ON communications_communication
    USING (org_id = (SELECT intentguard_org())
           OR (SELECT intentguard_scope()) = 'system')
    WITH CHECK (org_id = (SELECT intentguard_org())
                OR (SELECT intentguard_scope()) = 'system');
"""


class Migration(migrations.Migration):
    dependencies = [("communications", "0018_rls_pilot")]

    operations = [migrations.RunSQL(ESTIMABLE, reverse_sql=AS_0018_WROTE_IT)]
