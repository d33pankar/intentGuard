"""LLM scorers as model versions (ADR-0036): `modelregistry_modelversion.credential`,
the provider credential an `llm` version scores with (`PROTECT`, null for every other
family), and `ck_modelversion_llm_credential`: an `llm` version is an organization's and
has its credential, and nothing else has one. `trg_modelversion_pinned` now holds the
credential too, so the endpoint and model a version was registered, measured and
promoted with are the ones it scores with.

A column added with no default value to write (null), so no row version is written for
the existing rows, none of which is an `llm` version (none could be: the family had no
scorer). Reversed, the function goes back to 0006's and the column is dropped; the
migration refuses while an `llm` version exists."""

import django.db.models.deletion
from django.db import migrations, models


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
       OR NEW.base_model IS DISTINCT FROM OLD.base_model
       OR NEW.credential_id IS DISTINCT FROM OLD.credential_id THEN
        RAISE EXCEPTION 'modelregistry_modelversion %: its id, owner, name, version, family, bundle and credential never change',
            OLD.id
            USING ERRCODE = 'integrity_constraint_violation',
                  CONSTRAINT = 'model_version_pinned';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
# 0006's function, as it was.
VERSION_PINNED_0006 = """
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


def refuse_to_drop_llm_versions(apps, schema_editor):  # type: ignore[no-untyped-def]
    rows = apps.get_model("modelregistry", "ModelVersion").objects.filter(family="llm").count()
    if rows:
        raise RuntimeError(f"{rows} llm model version(s) name a credential; reversing drops it")


class Migration(migrations.Migration):

    dependencies = [
        ('modelregistry', '0008_project_candidates'),
        ('orgs', '0009_llm'),
    ]

    operations = [
        migrations.AddField(
            model_name='modelversion',
            name='credential',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='model_versions', to='orgs.providercredential'),
        ),
        migrations.AddConstraint(
            model_name='modelversion',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('credential__isnull', False), ('family', 'llm'), ('org__isnull', False)), models.Q(models.Q(('family', 'llm'), _negated=True), ('credential__isnull', True)), _connector='OR'), name='ck_modelversion_llm_credential'),
        ),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_llm_versions),
        migrations.RunSQL(VERSION_PINNED, reverse_sql=VERSION_PINNED_0006),
    ]
