"""Shadow assessments (ADR-0032): `communications_shadowassessment`, another model
version's output for a communication the active model already scored. No decision reads
it: `decisions_decisioninput.assessment` points at `communications_assessment` only.

A new table, so no existing row changes, and `trg_shadowassessment_append_only` refuses
UPDATE and DELETE (`intentguard_forbid_change`), as on the assessments it shadows.
`uniq_shadowassessment_model_style` makes a second run of a job a no-op; the evidence
text lives in the communication's `evidence_text` under `shadow:<id>`, which the
retention purge empties with the rest.

Reversed, the migration refuses while a shadow assessment exists: they are history, and
their evidence text would stay behind under keys nothing reads."""

import uuid

import django.db.models.deletion
from django.db import migrations, models

APPEND_ONLY = """
CREATE TRIGGER trg_shadowassessment_append_only
    BEFORE UPDATE OR DELETE ON communications_shadowassessment
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""
DROP_APPEND_ONLY = (
    "DROP TRIGGER IF EXISTS trg_shadowassessment_append_only ON communications_shadowassessment;"
)


def refuse_to_drop_history(apps, schema_editor):  # type: ignore[no-untyped-def]
    rows = apps.get_model("communications", "ShadowAssessment").objects.count()
    if rows:
        raise RuntimeError(
            f"communications_shadowassessment holds {rows} row(s); reversing would drop them"
        )


class Migration(migrations.Migration):
    # The earliest nodes that give what it needs (the policy table and the trigger function,
    # the model version table), so reversing a later registry or catalogue migration never
    # has to reverse this one.
    dependencies = [
        ("communications", "0008_requested_model_version"),
        ("catalog", "0002_policy_append_only"),  # creates intentguard_forbid_change()
        ("modelregistry", "0005_promotions"),
        ("orgs", "0008_inbox"),
    ]

    operations = [
        migrations.CreateModel(
            name="ShadowAssessment",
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
                ("scored_scope", models.CharField(max_length=16)),
                ("label", models.CharField(max_length=16)),
                ("score", models.FloatField()),
                ("calibrated_score", models.FloatField(blank=True, null=True)),
                ("score_kind", models.CharField(default="raw", max_length=16)),
                ("calibration_missing", models.BooleanField(default=False)),
                ("guard", models.CharField(blank=True, max_length=16)),
                ("insufficient_signal", models.BooleanField(default=False)),
                ("opt_out_detected", models.BooleanField(default=False)),
                (
                    "evidence_structure",
                    models.JSONField(blank=True, db_column="evidence", default=dict),
                ),
                ("latency_ms", models.PositiveIntegerField(default=0)),
                (
                    "communication",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="shadow_assessments",
                        to="communications.communication",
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
                (
                    "policy",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.policy",
                    ),
                ),
                (
                    "primary",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="shadows",
                        to="communications.assessment",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
                "indexes": [
                    models.Index(
                        fields=["org", "model_version", "-created_at"],
                        name="ix_shadow_org_model_created",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("communication", "model_version", "prompt_style"),
                        name="uniq_shadowassessment_model_style",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("label__in", ["INTERESTED", "UNCERTAIN", "DISENGAGED"])
                        ),
                        name="ck_shadowassessment_label",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("score_kind__in", ["raw", "calibrated"])),
                        name="ck_shadowassessment_score_kind",
                    ),
                ],
            },
        ),
        migrations.RunSQL(APPEND_ONLY, reverse_sql=DROP_APPEND_ONLY),
        # Last forward (a no-op), so first on the way back: shadow assessments are history.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_history),
    ]
