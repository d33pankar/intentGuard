"""Reviews are history: forbid UPDATE and DELETE at the database level (ADR-0014,
ADR-0019). Assignments stay mutable: they are the queue's only working state."""

from django.db import migrations

CREATE_TRIGGER = """
CREATE TRIGGER trg_review_append_only
    BEFORE UPDATE OR DELETE ON reviews_review
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("reviews", "0001_initial"),
        ("catalog", "0002_policy_append_only"),  # creates intentguard_forbid_change()
    ]

    operations = [
        migrations.RunSQL(
            CREATE_TRIGGER,
            reverse_sql="DROP TRIGGER IF EXISTS trg_review_append_only ON reviews_review;",
        ),
    ]
