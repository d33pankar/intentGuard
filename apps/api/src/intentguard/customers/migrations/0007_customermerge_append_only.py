"""Merge records are history (ADR-0022): forbid UPDATE and DELETE at the database
level. The redirection itself lives on `customers_customer.merged_into`."""

from django.db import migrations

CREATE_TRIGGER = """
CREATE TRIGGER trg_customermerge_append_only
    BEFORE UPDATE OR DELETE ON customers_customermerge
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("customers", "0006_conflict_resolution_and_merge"),
        ("catalog", "0002_policy_append_only"),  # creates intentguard_forbid_change()
    ]

    operations = [
        migrations.RunSQL(
            CREATE_TRIGGER,
            reverse_sql=(
                "DROP TRIGGER IF EXISTS trg_customermerge_append_only ON customers_customermerge;"
            ),
        ),
    ]
