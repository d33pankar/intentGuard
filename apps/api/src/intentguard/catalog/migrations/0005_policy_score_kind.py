"""A policy version names the score its band and threshold read (ADR-0031):
`catalog_policy.score_kind`, `raw` (the model's score, as before) or `calibrated` (its
calibration's value).

The column is added by `ADD COLUMN ... DEFAULT 'raw' NOT NULL`, which writes no row
version, so the append-only trigger never fires and every existing version reads the
raw score, as it always did. `ck_policy_score_kind` holds the vocabulary.

Reversed, the migration refuses while a policy version reads calibrated scores:
dropping the column would put its campaign back on raw scores unrecorded."""

from django.db import migrations, models


def refuse_while_calibrated(apps, schema_editor):  # type: ignore[no-untyped-def]
    calibrated = apps.get_model("catalog", "Policy").objects.filter(score_kind="calibrated")
    if count := calibrated.count():
        raise RuntimeError(
            f"{count} policy version(s) read calibrated scores; reversing would make them raw"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0004_policy_model"),
        ("modelregistry", "0007_calibration"),
    ]

    operations = [
        migrations.AddField(
            model_name="policy",
            name="score_kind",
            field=models.CharField(
                choices=[("raw", "Raw model score"), ("calibrated", "Calibrated score")],
                db_default="raw",
                default="raw",
                max_length=16,
            ),
        ),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=models.Q(("score_kind__in", ["raw", "calibrated"])),
                name="ck_policy_score_kind",
            ),
        ),
        # Last forward (a no-op), so first on the way back: nothing is dropped while a
        # version reads calibrated scores.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_calibrated),
    ]
