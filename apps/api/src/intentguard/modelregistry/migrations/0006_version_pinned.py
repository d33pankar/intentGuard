"""A model version's identity and bytes never change (ADR-0030):
`trg_modelversion_pinned` refuses, at once, a change to a version's id, owner, name,
version, family, bundle key, checksum, size or base model, so the bytes a version was
registered, measured and promoted with are the bytes it scores with (the bundle's key
is computed from the id and the owner). Its status, label and description may change;
the built-ins' sync writes their family again, unchanged."""

from django.db import migrations

# A version's identity and bytes never change: its id, owner, name, version and family,
# and its bundle's key, checksum, size and base model. Its status, label and
# description may; the built-ins' sync writes their family again, unchanged.
VERSION_PINNED = """
CREATE OR REPLACE FUNCTION intentguard_modelversion_pinned() RETURNS trigger AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.org_id IS DISTINCT FROM OLD.org_id
       OR NEW.name IS DISTINCT FROM OLD.name
       OR NEW.version IS DISTINCT FROM OLD.version
       OR NEW.family IS DISTINCT FROM OLD.family
       OR NEW.artifact_uri IS DISTINCT FROM OLD.artifact_uri
       OR NEW.artifact_sha256 IS DISTINCT FROM OLD.artifact_sha256
       OR NEW.artifact_size IS DISTINCT FROM OLD.artifact_size
       OR NEW.base_model IS DISTINCT FROM OLD.base_model THEN
        RAISE EXCEPTION 'modelregistry_modelversion %: its id, owner, name, version, family and bundle never change',
            OLD.id
            USING ERRCODE = 'integrity_constraint_violation',
                  CONSTRAINT = 'model_version_pinned';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
CREATE_PINNED_TRIGGER = """
CREATE TRIGGER trg_modelversion_pinned
    BEFORE UPDATE ON modelregistry_modelversion
    FOR EACH ROW EXECUTE FUNCTION intentguard_modelversion_pinned();
"""
DROP_PINNED_TRIGGER = (
    "DROP TRIGGER IF EXISTS trg_modelversion_pinned ON modelregistry_modelversion;"
)


class Migration(migrations.Migration):
    dependencies = [("modelregistry", "0005_promotions")]

    operations = [
        migrations.RunSQL(
            VERSION_PINNED,
            reverse_sql="DROP FUNCTION IF EXISTS intentguard_modelversion_pinned();",
        ),
        migrations.RunSQL(CREATE_PINNED_TRIGGER, reverse_sql=DROP_PINNED_TRIGGER),
    ]
