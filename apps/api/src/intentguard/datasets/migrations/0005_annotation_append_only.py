"""Annotations and adjudications are history: forbid UPDATE and DELETE at the database
level (ADR-0014, ADR-0029). Tasks and items stay mutable: their state moves on."""

from django.db import migrations

CREATE_TRIGGERS = """
CREATE TRIGGER trg_annotation_append_only
    BEFORE UPDATE OR DELETE ON datasets_annotation
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
CREATE TRIGGER trg_adjudication_append_only
    BEFORE UPDATE OR DELETE ON datasets_adjudication
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""
DROP_TRIGGERS = """
DROP TRIGGER IF EXISTS trg_adjudication_append_only ON datasets_adjudication;
DROP TRIGGER IF EXISTS trg_annotation_append_only ON datasets_annotation;
"""


def refuse_to_drop_history(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Annotations and adjudications are history (ADR-0029): a reverse that would leave
    them unguarded is refused while any exists."""
    for model in ("Annotation", "Adjudication"):
        rows = apps.get_model("datasets", model).objects.count()
        if rows:
            raise RuntimeError(
                f"datasets_{model.lower()} holds {rows} row(s); reversing would unguard them"
            )


class Migration(migrations.Migration):
    dependencies = [
        ("datasets", "0004_annotation"),
        ("catalog", "0002_policy_append_only"),  # creates intentguard_forbid_change()
    ]

    operations = [
        migrations.RunSQL(CREATE_TRIGGERS, reverse_sql=DROP_TRIGGERS),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_history),
    ]
