"""Audit events are history: forbid UPDATE and DELETE at the database level (ADR-0016)."""

from django.db import migrations

CREATE_TRIGGER = """
CREATE TRIGGER trg_auditevent_append_only
    BEFORE UPDATE OR DELETE ON audit_auditevent
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0001_initial"),
        ("catalog", "0002_policy_append_only"),  # creates intentguard_forbid_change()
    ]

    operations = [
        migrations.RunSQL(
            CREATE_TRIGGER,
            reverse_sql="DROP TRIGGER IF EXISTS trg_auditevent_append_only ON audit_auditevent;",
        ),
    ]
