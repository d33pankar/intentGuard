"""Runs are evidence: forbid UPDATE and DELETE at the database level (ADR-0014,
ADR-0028)."""

from django.db import migrations

CREATE_TRIGGER = """
CREATE TRIGGER trg_experimentrun_append_only
    BEFORE UPDATE OR DELETE ON experiments_experimentrun
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""


def refuse_to_drop_history(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Runs are history (ADR-0028): a reverse that would make them editable is refused."""
    rows = apps.get_model("experiments", "ExperimentRun").objects.count()
    if rows:
        raise RuntimeError(f"experiments_experimentrun holds {rows} row(s); reversing would drop them")


class Migration(migrations.Migration):
    dependencies = [
        ("experiments", "0002_run_provenance"),
        ("catalog", "0002_policy_append_only"),  # creates intentguard_forbid_change()
    ]

    operations = [
        migrations.RunSQL(
            CREATE_TRIGGER,
            reverse_sql=(
                "DROP TRIGGER IF EXISTS trg_experimentrun_append_only ON experiments_experimentrun;"
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_history),
    ]
