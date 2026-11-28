"""The guard set that read each assessment's text (ADR-0037): `communications_assessment.
guard_set` and `communications_shadowassessment.guard_set`, `v1` or `v2`.

Both columns are added by `ADD COLUMN ... DEFAULT 'v1'` (NOT NULL, a database default),
which writes no row version, so the append-only triggers never fire and no row is rewritten:
every assessment before this slice was read by the English rules, which is what `v1` is.
There is no backfill and no CHECK on the name: a later guard set needs no migration.

Reversed, the migration refuses while a row records another set than `v1`: dropping the
columns would lose which rules decided it."""

from django.db import migrations, models


def refuse_while_used(apps, schema_editor):  # type: ignore[no-untyped-def]
    used = 0
    for name in ("Assessment", "ShadowAssessment"):
        used += apps.get_model("communications", name).objects.exclude(guard_set="v1").count()
    if used:
        raise RuntimeError(
            f"{used} assessment row(s) were read by another guard set than v1; "
            "reversing would lose which"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("communications", "0015_backfill_reservation"),
    ]

    operations = [
        migrations.AddField(
            model_name="assessment",
            name="guard_set",
            field=models.CharField(db_default="v1", default="v1", max_length=16),
        ),
        migrations.AddField(
            model_name="shadowassessment",
            name="guard_set",
            field=models.CharField(db_default="v1", default="v1", max_length=16),
        ),
        # Last forward (a no-op), so first on the way back: nothing is dropped while a row
        # names another set.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_used),
    ]
