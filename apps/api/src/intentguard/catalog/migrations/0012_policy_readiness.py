"""A policy version's readiness (ADR-0035, slice 4.8): `catalog_policy.min_channels`
(default 1) and `cutoff_hours` (default 72). A windowed campaign reads them: a window
with no version waits until it holds an assessment of `min_channels` channels (an
opt-out never waits), and is decided with what it has `cutoff_hours` after its first
communication was received. A per-communication campaign never reads them.

Both columns are added by `ADD COLUMN ... DEFAULT ... NOT NULL`, which writes no row
version, so the append-only trigger never fires: every existing version keeps the
defaults, which change nothing (every window is ready at its first assessment).
`ck_policy_min_channels` holds 1 to 4 (every channel) and `ck_policy_cutoff_hours` 1 to
720 (30 days), as the service and the API do.

Reversed, the migration refuses while a version says anything but the defaults:
dropping the columns would change when its windows were decided."""

from django.db import migrations, models


def refuse_while_used(apps, schema_editor):  # type: ignore[no-untyped-def]
    policies = apps.get_model("catalog", "Policy").objects
    used = policies.exclude(min_channels=1) | policies.exclude(cutoff_hours=72)
    if count := used.count():
        raise RuntimeError(
            f"{count} policy version(s) set when windows are ready; reversing would lose it"
        )


class Migration(migrations.Migration):
    dependencies = [("catalog", "0011_policy_weights_strict")]

    operations = [
        migrations.AddField(
            model_name="policy",
            name="min_channels",
            field=models.PositiveSmallIntegerField(db_default=1, default=1),
        ),
        migrations.AddField(
            model_name="policy",
            name="cutoff_hours",
            field=models.PositiveSmallIntegerField(db_default=72, default=72),
        ),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=models.Q(("min_channels__gte", 1), ("min_channels__lte", 4)),
                name="ck_policy_min_channels",
            ),
        ),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=models.Q(("cutoff_hours__gte", 1), ("cutoff_hours__lte", 720)),
                name="ck_policy_cutoff_hours",
            ),
        ),
        # Last forward (a no-op), so first on the way back: nothing is dropped while a
        # version sets when its windows are ready.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_used),
    ]
