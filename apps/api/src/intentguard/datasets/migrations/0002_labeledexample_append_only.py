"""Labelled examples are history: forbid UPDATE and DELETE at the database level
(ADR-0014, ADR-0019)."""

from django.db import migrations

CREATE_TRIGGER = """
CREATE TRIGGER trg_labeledexample_append_only
    BEFORE UPDATE OR DELETE ON datasets_labeledexample
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""


def refuse_to_drop_history(apps, schema_editor):  # type: ignore[no-untyped-def]
    """`datasets_labeledexample` is history (ADR-0019): a reverse that would drop it is refused."""
    rows = apps.get_model("datasets", "LabeledExample").objects.count()
    if rows:
        raise RuntimeError(f"datasets_labeledexample holds {rows} row(s); reversing would drop them")


class Migration(migrations.Migration):
    dependencies = [
        ("datasets", "0001_initial"),
        ("catalog", "0002_policy_append_only"),  # creates intentguard_forbid_change()
    ]

    operations = [
        migrations.RunSQL(
            CREATE_TRIGGER,
            reverse_sql=(
                "DROP TRIGGER IF EXISTS trg_labeledexample_append_only"
                " ON datasets_labeledexample;"
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_history),
    ]
