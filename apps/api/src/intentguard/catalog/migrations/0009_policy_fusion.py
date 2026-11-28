"""What a policy version says about fusing a window's channels (ADR-0035):
`catalog_policy.channel_weights` (jsonb object, default `{}`: equal weights),
`expected_channels` (jsonb array, default `[]`: none reported missing), `within_channel`
(`latest` or `mean`, default `latest`) and `review_on_conflict` (default true). A
windowed campaign reads them; a per-communication campaign never does.

Every column is added by `ADD COLUMN ... DEFAULT ... NOT NULL`, which writes no row
version, so the append-only trigger never fires: every existing version fuses with the
defaults, which are open question 12's. `ck_policy_within_channel` holds the
vocabulary, and the two `jsonb_typeof` checks the shapes; the service checks the
channels and the weights.

Reversed, the migration refuses while a version says anything but the defaults:
dropping the columns would change how its windows were fused."""

import django.db.models.lookups
from django.db import migrations, models

import intentguard.core.db


def refuse_while_used(apps, schema_editor):  # type: ignore[no-untyped-def]
    policies = apps.get_model("catalog", "Policy").objects
    used = (
        policies.exclude(channel_weights={})
        | policies.exclude(expected_channels=[])
        | policies.exclude(within_channel="latest")
        | policies.exclude(review_on_conflict=True)
    )
    if count := used.count():
        raise RuntimeError(
            f"{count} policy version(s) set how windows fuse; reversing would lose it"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0008_policy_finite_costs"),
    ]

    operations = [
        migrations.AddField(
            model_name="policy",
            name="channel_weights",
            field=models.JSONField(
                blank=True, db_default=models.Value({}, models.JSONField()), default=dict
            ),
        ),
        migrations.AddField(
            model_name="policy",
            name="expected_channels",
            field=models.JSONField(
                blank=True, db_default=models.Value([], models.JSONField()), default=list
            ),
        ),
        migrations.AddField(
            model_name="policy",
            name="review_on_conflict",
            field=models.BooleanField(db_default=True, default=True),
        ),
        migrations.AddField(
            model_name="policy",
            name="within_channel",
            field=models.CharField(
                choices=[
                    ("latest", "The channel's newest communication"),
                    ("mean", "The mean of the channel's communications"),
                ],
                db_default="latest",
                default="latest",
                max_length=16,
            ),
        ),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=models.Q(("within_channel__in", ["latest", "mean"])),
                name="ck_policy_within_channel",
            ),
        ),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=django.db.models.lookups.Exact(
                    intentguard.core.db.JsonbTypeof(models.F("channel_weights")),
                    models.Value("object"),
                ),
                name="ck_policy_channel_weights_object",
            ),
        ),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=django.db.models.lookups.Exact(
                    intentguard.core.db.JsonbTypeof(models.F("expected_channels")),
                    models.Value("array"),
                ),
                name="ck_policy_expected_channels_array",
            ),
        ),
        # Last forward (a no-op), so first on the way back: nothing is dropped while a
        # version sets how its windows fuse.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_used),
    ]
