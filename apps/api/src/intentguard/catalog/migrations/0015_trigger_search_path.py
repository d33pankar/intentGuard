"""A fixed `search_path` and schema-qualified tables for `intentguard_policy_model_active`
(ADR-0038, "Left for 5.1a"; ADR-0039).

It reads `catalog_policy`, `catalog_campaign` and `modelregistry_modelversion` by bare name, so
the caller's `search_path` chose the table, and a temporary table of that name stood in for it
(the review of 5.0 showed it on the reviews' triggers). It is created again with `SET
search_path = pg_catalog, public, pg_temp` (`pg_temp` last, so nothing temporary is found first)
and every table it reads named `public.`. Nothing else changes: the body below is the one
`catalog/0004` wrote, and `tests/integration/test_trigger_search_path.py` holds the two to each
other. It still runs as its caller (no SECURITY DEFINER), so it reads under the session's
tenancy scope.

`CREATE OR REPLACE` keeps a function's owner and privileges, so no grant changes and the role
script need not run again (it must after a migration that creates or replaces a view). Reversed,
the function is created again as it was, which also clears the setting.
"""

from django.db import migrations

POLICY_MODEL_ACTIVE = """
CREATE OR REPLACE FUNCTION intentguard_policy_model_active() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = pg_catalog, public, pg_temp
    AS $$
DECLARE
    found_id uuid;
BEGIN
    IF TG_TABLE_NAME = 'catalog_policy' THEN
        -- The campaign's newest version at the check, which may be newer than NEW.
        SELECT p.id INTO found_id
          FROM public.catalog_policy p
          JOIN public.catalog_campaign c ON c.id = p.campaign_id
          JOIN public.modelregistry_modelversion m ON m.id = p.model_version_id
         WHERE p.campaign_id = NEW.campaign_id
           AND p.version = (SELECT max(q.version) FROM public.catalog_policy q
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
          FROM public.catalog_policy p
          JOIN public.catalog_campaign c ON c.id = p.campaign_id
          JOIN public.modelregistry_modelversion m ON m.id = p.model_version_id
         WHERE p.model_version_id = NEW.id
           AND p.version = (SELECT max(q.version) FROM public.catalog_policy q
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
$$;
"""
POLICY_MODEL_ACTIVE_BEFORE = """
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

# Each function with the definition this migration gives it, and the one it had.
FUNCTIONS = {
    "intentguard_policy_model_active": (POLICY_MODEL_ACTIVE, POLICY_MODEL_ACTIVE_BEFORE),
}


class Migration(migrations.Migration):
    dependencies = [("catalog", "0014_policy_learned_schema_number")]

    operations = [
        migrations.RunSQL(after, reverse_sql=before) for after, before in FUNCTIONS.values()
    ]
