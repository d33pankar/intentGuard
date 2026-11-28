"""A project's trained model starts as a candidate (ADR-0031).

A model trained on a project dataset (the frozen benchmark, `wts-calls`: synthetic, the
project's) belongs to the project: `manage.py train --register` without `--org`
registers it with `org` null. `intentguard_model_status_promoted()` (`0005`) walked a
project version's promotions from `active`, as the built-ins start; from here a project
version of a bundle family (`tfidf`, `onnx_classifier`) starts from `candidate`, as an
organization's does, and every other project version (the built-ins, an `llm` row) from
`active`, as before. A project candidate is never promoted (`promote` looks the version
up among the organization's own), so it never decides.

The reverse restores `0005`'s function and is refused while a project version of a
bundle family exists: under the old rule its history would no longer hold.
"""

from django.db import migrations

STATUS_PROMOTED = """
CREATE OR REPLACE FUNCTION intentguard_model_status_promoted() RETURNS trigger AS $$
DECLARE
    model_id uuid;
    model_org uuid;
    model_status text;
    model_family text;
    expected text;
    promotion record;
BEGIN
    IF TG_TABLE_NAME = 'modelregistry_modelpromotion' THEN
        model_id := NEW.model_version_id;
    ELSE
        model_id := NEW.id;
    END IF;
    -- The version as it is at the check, not as the queued event saw it.
    SELECT org_id, status, family INTO model_org, model_status, model_family
      FROM modelregistry_modelversion WHERE id = model_id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    -- A version starts as a candidate, but the project's built-ins (and any project
    -- version that is not a trained bundle) start active.
    expected := CASE
        WHEN model_org IS NULL AND model_family NOT IN ('tfidf', 'onnx_classifier')
            THEN 'active'
        ELSE 'candidate'
    END;
    FOR promotion IN
        SELECT id, org_id, from_status, to_status FROM modelregistry_modelpromotion
         WHERE model_version_id = model_id
         ORDER BY created_at, id
    LOOP
        IF promotion.org_id IS DISTINCT FROM model_org THEN
            RAISE EXCEPTION 'modelregistry_modelpromotion % belongs to another owner than its model version %',
                promotion.id, model_id
                USING ERRCODE = 'integrity_constraint_violation',
                      CONSTRAINT = 'model_promotion_owner';
        END IF;
        IF promotion.from_status <> expected THEN
            RAISE EXCEPTION 'modelregistry_modelpromotion % moves model version % from %, which it was not (%)',
                promotion.id, model_id, promotion.from_status, expected
                USING ERRCODE = 'integrity_constraint_violation',
                      CONSTRAINT = 'model_promotion_history';
        END IF;
        expected := promotion.to_status;
    END LOOP;
    IF model_status <> expected THEN
        RAISE EXCEPTION 'modelregistry_modelversion % is %, but its promotions leave it %',
            model_id, model_status, expected
            USING ERRCODE = 'integrity_constraint_violation',
                  CONSTRAINT = 'model_status_promoted';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""

# 0005's function, as it was: a project version starts active.
STATUS_PROMOTED_0005 = """
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM modelregistry_modelversion
         WHERE org_id IS NULL AND family IN ('tfidf', 'onnx_classifier')
    ) THEN
        RAISE EXCEPTION 'modelregistry 0008 cannot be reversed while the project holds a trained model version'
            USING ERRCODE = 'object_in_use';
    END IF;
END;
$$;
CREATE OR REPLACE FUNCTION intentguard_model_status_promoted() RETURNS trigger AS $$
DECLARE
    model_id uuid;
    model_org uuid;
    model_status text;
    expected text;
    promotion record;
BEGIN
    IF TG_TABLE_NAME = 'modelregistry_modelpromotion' THEN
        model_id := NEW.model_version_id;
    ELSE
        model_id := NEW.id;
    END IF;
    -- The version as it is at the check, not as the queued event saw it.
    SELECT org_id, status INTO model_org, model_status
      FROM modelregistry_modelversion WHERE id = model_id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    expected := CASE WHEN model_org IS NULL THEN 'active' ELSE 'candidate' END;
    FOR promotion IN
        SELECT id, org_id, from_status, to_status FROM modelregistry_modelpromotion
         WHERE model_version_id = model_id
         ORDER BY created_at, id
    LOOP
        IF promotion.org_id IS DISTINCT FROM model_org THEN
            RAISE EXCEPTION 'modelregistry_modelpromotion % belongs to another owner than its model version %',
                promotion.id, model_id
                USING ERRCODE = 'integrity_constraint_violation',
                      CONSTRAINT = 'model_promotion_owner';
        END IF;
        IF promotion.from_status <> expected THEN
            RAISE EXCEPTION 'modelregistry_modelpromotion % moves model version % from %, which it was not (%)',
                promotion.id, model_id, promotion.from_status, expected
                USING ERRCODE = 'integrity_constraint_violation',
                      CONSTRAINT = 'model_promotion_history';
        END IF;
        expected := promotion.to_status;
    END LOOP;
    IF model_status <> expected THEN
        RAISE EXCEPTION 'modelregistry_modelversion % is %, but its promotions leave it %',
            model_id, model_status, expected
            USING ERRCODE = 'integrity_constraint_violation',
                  CONSTRAINT = 'model_status_promoted';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""


class Migration(migrations.Migration):
    dependencies = [("modelregistry", "0007_calibration")]

    operations = [migrations.RunSQL(STATUS_PROMOTED, reverse_sql=STATUS_PROMOTED_0005)]
