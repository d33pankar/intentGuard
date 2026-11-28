"""A decision's input says which score it used (ADR-0031):
`decisions_decisioninput.score_kind`, `raw` (the assessment's `score`) or `calibrated`
(its `calibrated_score`, when the policy read calibrated scores); and
`review_reason`, a code saying why it sent its decision to review when the band could
not read it (`calibration_missing`, `calibration_missing_for_style`), blank otherwise.

Both columns are added by `ADD COLUMN ... DEFAULT ... NOT NULL`, which writes no row
version, so the append-only trigger never fires: every existing input used the raw
score and gave no such reason, which is what the defaults say.
`ck_decisioninput_score_kind` and `ck_decisioninput_review_reason` hold the
vocabularies.

Reversed, the migration refuses while an input used a calibrated score: dropping the
column would leave its `score_used` unexplained."""

from django.db import migrations, models


def refuse_while_calibrated(apps, schema_editor):  # type: ignore[no-untyped-def]
    inputs = apps.get_model("decisions", "DecisionInput").objects.filter(score_kind="calibrated")
    if count := inputs.count():
        raise RuntimeError(
            f"{count} decision input(s) used a calibrated score; reversing would hide which"
        )


class Migration(migrations.Migration):
    dependencies = [("decisions", "0005_decision_provenance")]

    operations = [
        migrations.AddField(
            model_name="decisioninput",
            name="score_kind",
            field=models.CharField(db_default="raw", default="raw", max_length=16),
        ),
        migrations.AddField(
            model_name="decisioninput",
            name="review_reason",
            field=models.CharField(blank=True, db_default="", default="", max_length=32),
        ),
        migrations.AddConstraint(
            model_name="decisioninput",
            constraint=models.CheckConstraint(
                condition=models.Q(("score_kind__in", ["raw", "calibrated"])),
                name="ck_decisioninput_score_kind",
            ),
        ),
        migrations.AddConstraint(
            model_name="decisioninput",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "review_reason__in",
                        ["", "calibration_missing", "calibration_missing_for_style"],
                    )
                ),
                name="ck_decisioninput_review_reason",
            ),
        ),
        # Last forward (a no-op), so first on the way back.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_calibrated),
    ]
