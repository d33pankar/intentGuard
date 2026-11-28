"""A policy version's review cost and the run its numbers came from (ADR-0033):
`catalog_policy.cost_review` (0 or more, default 0) and `source_run_id` (a uuid, null; a
plain id, since `experiments` sits above this slice).

Both columns are added by `ADD COLUMN ... DEFAULT` (`cost_review` NOT NULL with a
database default of 0, `source_run_id` NULL), which writes no row version, so the
append-only trigger never fires: every existing version costs nothing to review and
was stated by hand. `ck_policy_cost_review` holds the cost to 0 or more.

Reversed, the migration refuses while a version names a run or a review cost: dropping
the columns would lose where its numbers came from."""

from django.db import migrations, models


def refuse_while_used(apps, schema_editor):  # type: ignore[no-untyped-def]
    policies = apps.get_model("catalog", "Policy").objects
    used = policies.filter(source_run_id__isnull=False) | policies.exclude(cost_review=0.0)
    if count := used.count():
        raise RuntimeError(
            f"{count} policy version(s) name a run or a review cost; reversing would lose them"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0006_shadow_rules"),
    ]

    operations = [
        migrations.AddField(
            model_name="policy",
            name="cost_review",
            field=models.FloatField(db_default=0.0, default=0.0),
        ),
        migrations.AddField(
            model_name="policy",
            name="source_run_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=models.Q(("cost_review__gte", 0.0)), name="ck_policy_cost_review"
            ),
        ),
        # Last forward (a no-op), so first on the way back: nothing is dropped while a
        # version names a run or a review cost.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_used),
    ]
