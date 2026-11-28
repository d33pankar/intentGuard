"""Assessments are history: forbid UPDATE and DELETE at the database level (ADR-0008)."""

from django.db import migrations

CREATE_TRIGGER = """
CREATE TRIGGER trg_assessment_append_only
    BEFORE UPDATE OR DELETE ON communications_assessment
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("communications", "0001_initial"),
        ("catalog", "0002_policy_append_only"),  # defines intentguard_forbid_change()
    ]

    operations = [
        migrations.RunSQL(
            CREATE_TRIGGER,
            reverse_sql="DROP TRIGGER IF EXISTS trg_assessment_append_only ON communications_assessment;",
        ),
    ]
