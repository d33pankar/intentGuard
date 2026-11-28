"""A fixed `search_path` and schema-qualified tables for `intentguard_model_status_promoted` and
`intentguard_calibration_owner` (ADR-0038, "Left for 5.1a"; ADR-0039).

They read `modelregistry_modelversion` and `modelregistry_modelpromotion` by bare name, so the
caller's `search_path` chose the table, and a temporary table of that name stood in for it (the
review of 5.0 showed it on the reviews' triggers). Each is created again with `SET search_path =
pg_catalog, public, pg_temp` (`pg_temp` last, so nothing temporary is found first) and every
table it reads named `public.`. Nothing else changes: each body below is the one
`modelregistry/0008` and `0007` wrote, and `tests/integration/test_trigger_search_path.py` holds
the two to each other. They still run as their caller (no SECURITY DEFINER), so they read under
the session's tenancy scope.

`CREATE OR REPLACE` keeps a function's owner and privileges, so no grant changes and the role
script need not run again (it must after a migration that creates or replaces a view). Reversed,
each function is created again as it was, which also clears the setting.
"""

from django.db import migrations

MODEL_STATUS_PROMOTED = """
CREATE OR REPLACE FUNCTION intentguard_model_status_promoted() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = pg_catalog, public, pg_temp
    AS $$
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
      FROM public.modelregistry_modelversion WHERE id = model_id;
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
        SELECT id, org_id, from_status, to_status FROM public.modelregistry_modelpromotion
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
$$;
"""
MODEL_STATUS_PROMOTED_BEFORE = """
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

CALIBRATION_OWNER = """
CREATE OR REPLACE FUNCTION intentguard_calibration_owner() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = pg_catalog, public, pg_temp
    AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.modelregistry_modelversion m
         WHERE m.id = NEW.model_version_id AND m.org_id IS NOT DISTINCT FROM NEW.org_id
    ) THEN
        RAISE EXCEPTION 'modelregistry_calibration %: a calibration belongs to its model version''s owner',
            NEW.id
            USING ERRCODE = 'integrity_constraint_violation',
                  CONSTRAINT = 'calibration_owner';
    END IF;
    RETURN NEW;
END;
$$;
"""
CALIBRATION_OWNER_BEFORE = """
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

# Each function with the definition this migration gives it, and the one it had.
FUNCTIONS = {
    "intentguard_model_status_promoted": (MODEL_STATUS_PROMOTED, MODEL_STATUS_PROMOTED_BEFORE),
    "intentguard_calibration_owner": (CALIBRATION_OWNER, CALIBRATION_OWNER_BEFORE),
}


class Migration(migrations.Migration):
    dependencies = [("modelregistry", "0009_llm_models")]

    operations = [
        migrations.RunSQL(after, reverse_sql=before) for after, before in FUNCTIONS.values()
    ]
