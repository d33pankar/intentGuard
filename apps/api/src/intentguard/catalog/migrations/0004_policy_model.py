"""A policy version names its model (ADR-0030): `catalog_policy.model_version`, null
for the default model.

The column is added by `ADD COLUMN ... NULL`, which writes no row version, so the
append-only trigger never fires and every existing version keeps the default model.

A deferred constraint trigger, like `reviews/0003`'s, holds at commit (or at `SET
CONSTRAINTS ... IMMEDIATE`) that a campaign's newest policy version names no model,
or one that is `active` and visible to the campaign's organization (the project's, or
the organization's own). It checks the campaign of every policy version inserted
(`ctrg_policy_model_active`, refused as `policy_model_active`) and every campaign
whose newest version names a model whose status or owner changed
(`ctrg_modelversion_in_use`, refused as `model_in_use`, which a demotion turns into its
409). The trigger lives here, not in `modelregistry`, because the registry sits below
the catalogue: only the catalogue's migrations name both tables.

Reversed, the migration refuses while a policy version names a model: dropping the
column would put its campaign back on the default model unrecorded."""

import django.db.models.deletion
from django.db import migrations, models

POLICY_MODEL_ACTIVE = """
CREATE OR REPLACE FUNCTION intentguard_policy_model_active() RETURNS trigger AS $$
DECLARE
    found_id uuid;
BEGIN
    IF TG_TABLE_NAME = 'catalog_policy' THEN
        -- The campaign's newest version at the check, which may be newer than NEW.
        SELECT p.id INTO found_id
          FROM catalog_policy p
          JOIN catalog_campaign c ON c.id = p.campaign_id
          JOIN modelregistry_modelversion m ON m.id = p.model_version_id
         WHERE p.campaign_id = NEW.campaign_id
           AND p.version = (SELECT max(q.version) FROM catalog_policy q
                             WHERE q.campaign_id = NEW.campaign_id)
           AND (m.status <> 'active' OR (m.org_id IS NOT NULL AND m.org_id <> c.org_id));
        IF FOUND THEN
            RAISE EXCEPTION 'catalog_policy %: a campaign''s newest policy version names a model that is not active and visible to its organization',
                found_id
                USING ERRCODE = 'integrity_constraint_violation',
                      CONSTRAINT = 'policy_model_active';
        END IF;
    ELSE
        SELECT p.id INTO found_id
          FROM catalog_policy p
          JOIN catalog_campaign c ON c.id = p.campaign_id
          JOIN modelregistry_modelversion m ON m.id = p.model_version_id
         WHERE p.model_version_id = NEW.id
           AND p.version = (SELECT max(q.version) FROM catalog_policy q
                             WHERE q.campaign_id = p.campaign_id)
           AND (m.status <> 'active' OR (m.org_id IS NOT NULL AND m.org_id <> c.org_id))
         LIMIT 1;
        IF FOUND THEN
            RAISE EXCEPTION 'modelregistry_modelversion % is named by a campaign''s current policy version (catalog_policy %)',
                NEW.id, found_id
                USING ERRCODE = 'integrity_constraint_violation',
                      CONSTRAINT = 'model_in_use';
        END IF;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""

CREATE_TRIGGERS = """
CREATE CONSTRAINT TRIGGER ctrg_policy_model_active
    AFTER INSERT ON catalog_policy
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION intentguard_policy_model_active();
CREATE CONSTRAINT TRIGGER ctrg_modelversion_in_use
    AFTER UPDATE OF status, org_id ON modelregistry_modelversion
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION intentguard_policy_model_active();
"""
DROP_TRIGGERS = """
DROP TRIGGER IF EXISTS ctrg_modelversion_in_use ON modelregistry_modelversion;
DROP TRIGGER IF EXISTS ctrg_policy_model_active ON catalog_policy;
"""


def refuse_to_drop_named_models(apps, schema_editor):  # type: ignore[no-untyped-def]
    named = apps.get_model("catalog", "Policy").objects.filter(model_version__isnull=False)
    if named.exists():
        raise RuntimeError(
            f"catalog_policy holds {named.count()} version(s) that name a model; reversing "
            "0004_policy_model would put their campaigns on the default model unrecorded"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0003_policy_fks_protect"),
        ("modelregistry", "0005_promotions"),
    ]

    operations = [
        migrations.AddField(
            model_name="policy",
            name="model_version",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="modelregistry.modelversion",
            ),
        ),
        migrations.RunSQL(
            POLICY_MODEL_ACTIVE,
            reverse_sql="DROP FUNCTION IF EXISTS intentguard_policy_model_active();",
        ),
        migrations.RunSQL(CREATE_TRIGGERS, reverse_sql=DROP_TRIGGERS),
        # Last forward (a no-op), so first on the way back, before the column is dropped.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_named_models),
    ]
