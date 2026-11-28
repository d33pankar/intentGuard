"""Shadow rules (ADR-0032): `catalog_shadowrule`, a model version that scores a sample
of a campaign's live communications beside the one that decides.

A new table, so no existing row changes. Mutable: a stopped rule keeps its row
(`enabled` false, `stopped_at` set, `ck_shadowrule_stopped`), and `uniq_shadowrule_enabled`
holds one enabled rule per campaign, model and prompt style, so a model stopped once may
be shadowed again. `ck_shadowrule_sample_percent` holds the sample to 1 to 100 percent.
At most three enabled rules per campaign is the service's, counted under the campaign's
lock. `ix_shadowrule_enabled` serves the scoring transaction's read of a campaign's
enabled rules.

Reversed, the migration refuses while a rule exists: dropping the table would stop
shadowing unrecorded and lose the rules the audit trail names."""

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def refuse_to_drop_rules(apps, schema_editor):  # type: ignore[no-untyped-def]
    rules = apps.get_model("catalog", "ShadowRule").objects.count()
    if rules:
        raise RuntimeError(f"catalog_shadowrule holds {rules} rule(s); reversing would drop them")


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0005_policy_score_kind"),
        ("modelregistry", "0007_calibration"),  # what catalog/0005 needs already
        ("orgs", "0008_inbox"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ShadowRule",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid7, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("prompt_style", models.CharField(blank=True, max_length=32)),
                ("sample_percent", models.PositiveSmallIntegerField()),
                ("enabled", models.BooleanField(default=True)),
                ("stopped_at", models.DateTimeField(blank=True, null=True)),
                (
                    "campaign",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="shadow_rules",
                        to="catalog.campaign",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "model_version",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="modelregistry.modelversion",
                    ),
                ),
                (
                    "org",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="%(class)s_set",
                        to="orgs.organization",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
                "indexes": [
                    models.Index(
                        condition=models.Q(("enabled", True)),
                        fields=["campaign"],
                        name="ix_shadowrule_enabled",
                    )
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("sample_percent__gte", 1), ("sample_percent__lte", 100)),
                        name="ck_shadowrule_sample_percent",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("enabled", True), ("stopped_at__isnull", True)),
                            models.Q(("enabled", False), ("stopped_at__isnull", False)),
                            _connector="OR",
                        ),
                        name="ck_shadowrule_stopped",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(("enabled", True)),
                        fields=("campaign", "model_version", "prompt_style"),
                        name="uniq_shadowrule_enabled",
                    ),
                ],
            },
        ),
        # Last forward (a no-op), so first on the way back: nothing is dropped while a
        # rule exists.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_rules),
    ]
