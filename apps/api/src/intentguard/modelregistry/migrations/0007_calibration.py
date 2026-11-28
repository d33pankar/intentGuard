"""One calibration per model version and prompt style (ADR-0031):
`modelregistry_calibration`, append-only and never replaced.

- `trg_calibration_append_only` refuses UPDATE and DELETE (`intentguard_forbid_change`).
- `trg_calibration_owner` refuses, at insert, a calibration whose owner is not its model
  version's (`calibration_owner`): a built-in's is the project's, an organization's
  model's is that organization's.
- `ck_calibration_params` holds the numbers to the method's shape: an isotonic
  calibration's `x` and `y` are arrays of one length, at least one knot; a Platt
  calibration's `a` and `b` are numbers.

Reversed, the migration refuses while a calibration exists: they are history."""

import uuid

import django.db.models.deletion
from django.db import migrations, models

PARAMS_CHECK = """
ALTER TABLE modelregistry_calibration ADD CONSTRAINT ck_calibration_params CHECK (COALESCE(
    (method = 'isotonic'
     AND jsonb_typeof(params -> 'x') = 'array'
     AND jsonb_typeof(params -> 'y') = 'array'
     AND jsonb_array_length(params -> 'x') >= 1
     AND jsonb_array_length(params -> 'x') = jsonb_array_length(params -> 'y'))
    OR (method = 'platt'
        AND jsonb_typeof(params -> 'a') = 'number'
        AND jsonb_typeof(params -> 'b') = 'number'),
    false  -- a missing member is NULL, which a CHECK would let through
));
"""
DROP_PARAMS_CHECK = (
    "ALTER TABLE modelregistry_calibration DROP CONSTRAINT IF EXISTS ck_calibration_params;"
)
APPEND_ONLY = """
CREATE TRIGGER trg_calibration_append_only
    BEFORE UPDATE OR DELETE ON modelregistry_calibration
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""
DROP_APPEND_ONLY = (
    "DROP TRIGGER IF EXISTS trg_calibration_append_only ON modelregistry_calibration;"
)
OWNER = """
CREATE OR REPLACE FUNCTION intentguard_calibration_owner() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM modelregistry_modelversion m
         WHERE m.id = NEW.model_version_id AND m.org_id IS NOT DISTINCT FROM NEW.org_id
    ) THEN
        RAISE EXCEPTION 'modelregistry_calibration %: a calibration belongs to its model version''s owner',
            NEW.id
            USING ERRCODE = 'integrity_constraint_violation',
                  CONSTRAINT = 'calibration_owner';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
CREATE_OWNER_TRIGGER = """
CREATE TRIGGER trg_calibration_owner
    BEFORE INSERT ON modelregistry_calibration
    FOR EACH ROW EXECUTE FUNCTION intentguard_calibration_owner();
"""
DROP_OWNER_TRIGGER = "DROP TRIGGER IF EXISTS trg_calibration_owner ON modelregistry_calibration;"


def refuse_to_drop_history(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Calibrations are history (ADR-0031): a reverse that would drop them is refused."""
    rows = apps.get_model("modelregistry", "Calibration").objects.count()
    if rows:
        raise RuntimeError(
            f"modelregistry_calibration holds {rows} row(s); reversing would drop them"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("modelregistry", "0006_version_pinned"),
        ("orgs", "0008_inbox"),
        ("catalog", "0002_policy_append_only"),  # creates intentguard_forbid_change()
    ]

    operations = [
        migrations.CreateModel(
            name="Calibration",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid7, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("prompt_style", models.CharField(blank=True, default="", max_length=32)),
                (
                    "method",
                    models.CharField(
                        choices=[("isotonic", "Isotonic regression"), ("platt", "Platt scaling")],
                        max_length=16,
                    ),
                ),
                ("params", models.JSONField()),
                ("fit", models.JSONField(default=dict)),
                ("metrics", models.JSONField(default=dict)),
                ("run_id", models.UUIDField()),
                (
                    "model_version",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="calibrations",
                        to="modelregistry.modelversion",
                    ),
                ),
                (
                    "org",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="%(class)s_set",
                        to="orgs.organization",
                    ),
                ),
            ],
            options={
                "ordering": ["model_version", "prompt_style"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("model_version", "prompt_style"),
                        name="uniq_calibration_version_style",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("method__in", ["isotonic", "platt"])),
                        name="ck_calibration_method",
                    ),
                ],
            },
        ),
        migrations.RunSQL(PARAMS_CHECK, reverse_sql=DROP_PARAMS_CHECK),
        migrations.RunSQL(APPEND_ONLY, reverse_sql=DROP_APPEND_ONLY),
        migrations.RunSQL(
            OWNER, reverse_sql="DROP FUNCTION IF EXISTS intentguard_calibration_owner();"
        ),
        migrations.RunSQL(CREATE_OWNER_TRIGGER, reverse_sql=DROP_OWNER_TRIGGER),
        # Last forward (a no-op), so first on the way back: calibrations are history.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_history),
    ]
