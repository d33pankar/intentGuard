"""Contact attempts are history: forbid UPDATE and DELETE at the database level
(ADR-0020). A correction is a new event under a new id."""

from django.db import migrations

CREATE_TRIGGER = """
CREATE TRIGGER trg_contactattempt_append_only
    BEFORE UPDATE OR DELETE ON contacts_contactattempt
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("contacts", "0001_initial"),
        ("catalog", "0002_policy_append_only"),  # creates intentguard_forbid_change()
    ]

    operations = [
        migrations.RunSQL(
            CREATE_TRIGGER,
            reverse_sql=(
                "DROP TRIGGER IF EXISTS trg_contactattempt_append_only ON contacts_contactattempt;"
            ),
        ),
    ]
