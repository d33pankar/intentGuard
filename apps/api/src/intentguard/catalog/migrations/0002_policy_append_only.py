"""Policies are versions: forbid UPDATE and DELETE at the database level (ADR-0008)."""

from django.db import migrations

FORBID_FUNCTION = """
CREATE OR REPLACE FUNCTION intentguard_forbid_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% rows are append-only (%)', TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;
"""

CREATE_TRIGGER = """
CREATE TRIGGER trg_policy_append_only
    BEFORE UPDATE OR DELETE ON catalog_policy
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_initial")]

    operations = [
        migrations.RunSQL(
            FORBID_FUNCTION, reverse_sql="DROP FUNCTION IF EXISTS intentguard_forbid_change();"
        ),
        migrations.RunSQL(
            CREATE_TRIGGER,
            reverse_sql="DROP TRIGGER IF EXISTS trg_policy_append_only ON catalog_policy;",
        ),
    ]
