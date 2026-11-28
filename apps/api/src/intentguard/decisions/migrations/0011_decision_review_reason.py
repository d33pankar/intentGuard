"""`decisions_decision.review_reason` (ADR-0035, slice 4.8): why a version is in review
when no input can say. `no_valid_input` is a window decided at its cutoff with no
assessment at all (every communication failed or was skipped): a review with `to_stop`
null, no inputs and the no-signal score 0.5 (open question 14), which has no input row
to carry a code. Blank otherwise.

The column is added by `ADD COLUMN ... DEFAULT '' NOT NULL`, which writes no row version,
so the append-only trigger never fires; `ck_decision_review_reason` holds the vocabulary
(`domain.fusion.DECISION_REVIEW_REASONS`). Reversed, the migration refuses while a
version carries a code: dropping the column would lose why it is in review."""

from django.db import migrations, models


def refuse_while_used(apps, schema_editor):  # type: ignore[no-untyped-def]
    coded = apps.get_model("decisions", "Decision").objects.exclude(review_reason="")
    if count := coded.count():
        raise RuntimeError(
            f"{count} decision version(s) carry a review code; reversing would lose it"
        )


class Migration(migrations.Migration):
    dependencies = [("decisions", "0010_pending_window")]

    operations = [
        migrations.AddField(
            model_name="decision",
            name="review_reason",
            field=models.CharField(blank=True, db_default="", default="", max_length=32),
        ),
        migrations.AddConstraint(
            model_name="decision",
            constraint=models.CheckConstraint(
                condition=models.Q(("review_reason__in", ["", "no_valid_input"])),
                name="ck_decision_review_reason",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_used),
    ]
